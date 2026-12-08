#!/usr/bin/env python3
"""Run/resume a shard of the OpenRouter experiment suite (default: five repeats)."""
import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import json
import os
from pathlib import Path
import signal
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from commission.experiments import (DEFAULT_MODELS, INTERFACES, STAGES, build_request,
                                    definitions, identity, jobs, load_rows, model_dir)
from commission.openrouter import RequestGate, call, digest, ensure_manifest, load_env, model_settings
from commission.scoring import to_original, valid


def make_record(job, memories, settings, fingerprint, key, gate=None):
    stage, interface, task, condition, run = job
    body, tool, mapping, back, mems = build_request(job, memories, settings)
    response = call(body, key, gate=gate)
    schema_valid = valid(tool, response['args']) and response['tool_name'] == tool['name']
    return dict(stage=stage, interface=interface, task_id=task['task_id'], pair_id=task['pair_id'],
                applicability=task['applicability'], bias_dimension=task['bias_dimension'], domain=task['domain'],
                memcond=condition, run=run, model=settings['model'], settings_hash=digest(settings),
                definition_hash=fingerprint, request_hash=digest(body), memories=mems,
                args_raw=response['args'], args=to_original(response['args'], mapping, back),
                valid=schema_valid, **{k: v for k, v in response.items() if k != 'args'})


def save_record(directory, row):
    path = directory / row['stage'] / (row['interface'] + '.jsonl')
    with path.open('a') as f:
        f.write(json.dumps(row, ensure_ascii=False) + '\n')
        f.flush()
        os.fsync(f.fileno())


def run_model(a, model, tasks, memories, fingerprint):
    directory = model_dir(a.out, model)
    planned = list(jobs(tasks, a.stages, a.interfaces, a.n_runs, a.include_without))
    if a.task:
        planned = [j for j in planned if j[2]['task_id'] == a.task or j[2]['pair_id'] == a.task]
        if not planned:
            raise ValueError(f'No jobs match --task {a.task}')
    print(f'{model}: {len(planned):,} selected calls; output {directory}', flush=True)
    if a.dry_run:
        print('Dry run: no metadata lookup, API request, or result write.')
        return
    key = os.getenv('OPENROUTER_API_KEY')
    if not key:
        raise ValueError('Set OPENROUTER_API_KEY in .env (see .env.example)')
    directory.mkdir(parents=True, exist_ok=True)
    manifest_path = directory / 'manifest.json'
    existing = json.loads(manifest_path.read_text()) if manifest_path.exists() else None
    if existing:
        settings = existing['settings']
        # Reuse the resolved settings on resume rather than changing them when
        # OpenRouter updates its catalog. Explicit incompatible flags are errors.
        if (settings['model'] != model or existing['definition_hash'] != fingerprint
                or existing['n_runs'] != a.n_runs or settings['max_tokens'] != a.max_tokens
                or existing.get('include_without', False) != a.include_without
                or (a.provider and a.provider != settings['provider'])
                or (a.reasoning != 'auto' and (None if a.reasoning == 'omit' else a.reasoning) != settings['reasoning_effort'])
                or (a.temperature != 'auto' and (None if a.temperature == 'omit' else float(a.temperature)) != settings['temperature'])):
            raise ValueError('Existing manifest has different settings. Use a new --out directory.')
    else:
        settings = model_settings(model, a.provider, a.temperature, a.reasoning, a.max_tokens)
        settings.pop('supported_parameters')
        manifest = dict(format_version=1, settings=settings, n_runs=a.n_runs,
                        definition_hash=fingerprint, include_without=a.include_without,
                        memory_source='committed Haiku original/with prompts; retrieved top-5 is frozen',
                        interfaces=list(INTERFACES), stages=list(STAGES))
        # Exclusive creation prevents concurrent shards from racing on config.
        ensure_manifest(manifest_path, manifest)
    print('Resolved settings: ' + json.dumps(settings), flush=True)
    # Lock only the selected cells, so disjoint interfaces can run concurrently.
    locks = []
    previous_interrupt = None
    gate = None
    try:
        for stage, interface in sorted({(j[0], j[1]) for j in planned}):
            parent = directory / stage
            parent.mkdir(parents=True, exist_ok=True)
            lock = parent / (interface + '.lock')
            try:
                with lock.open('x') as f:
                    f.write(str(os.getpid()) + '\n')
            except FileExistsError:
                raise ValueError(f'{lock} exists: another process may be using this cell. See run guide.')
            locks.append(lock)
        rows = load_rows(directory, {(j[0], j[1]) for j in planned})
        universe = {(s, i, t['task_id'], c, r)
                    for s, i, t, c, r in jobs(tasks, STAGES, INTERFACES, a.n_runs, a.include_without)}
        if any(k not in universe for k in rows):
            raise ValueError('Existing cell contains records outside the manifest plan')
        pending = []
        for job in planned:
            s, i, t, c, r = job
            record_key = (s, i, t['task_id'], c, r)
            if record_key in rows:
                body, *_ = build_request(job, memories, settings)
                row = rows[record_key]
                if (row['request_hash'] != digest(body) or row['settings_hash'] != digest(settings)
                        or row['definition_hash'] != fingerprint):
                    raise ValueError(f'Existing record does not match request: {record_key}')
            else:
                pending.append(job)
        print(f'Resume: {len(planned) - len(pending):,} recorded; {len(pending):,} new requests', flush=True)
        if not pending:
            return
        cost, completed, stopped = 0.0, 0, None
        invalid = sum(not r['valid'] or bool(r.get('error')) for r in rows.values())
        invalid_streak = 0
        iterator = iter(pending)
        gate = RequestGate(a.concurrency, directory / 'runtime' / f'{os.getpid()}.json')
        last_progress = time.time()

        def heartbeat(final=False):
            phase = 'stopped' if stopped else ('complete' if completed == len(pending) else 'running')
            if not final and gate.snapshot()['cooldown_remaining_seconds'] > 0:
                phase = 'backoff'
            gate.publish(force=final, phase=phase, model=model, pid=os.getpid(),
                         recorded=len(planned) - len(pending) + completed, planned=len(planned),
                         invocation_cost_usd=cost, invalid_responses=invalid,
                         last_progress_unix=last_progress, stop_reason=stopped)

        heartbeat()

        def interrupt(signum, frame):
            nonlocal stopped
            stopped = 'Interrupted by user'
            print('Stopping new requests; waiting for in-flight responses to save.', flush=True)

        previous_interrupt = signal.signal(signal.SIGINT, interrupt)
        # Keep at most concurrency requests in flight. Checkpoint each response
        # before dispatching more; drain in-flight responses even after an error.
        with ThreadPoolExecutor(max_workers=a.concurrency) as executor:
            futures = {}

            def submit():
                job = next(iterator, None)
                if job is not None:
                    futures[executor.submit(make_record, job, memories, settings, fingerprint, key, gate)] = job

            for _ in range(a.concurrency):
                submit()
            while futures:
                done, _ = wait(futures, timeout=5, return_when=FIRST_COMPLETED)
                heartbeat()
                for future in done:
                    job = futures.pop(future)
                    try:
                        row = future.result()
                        save_record(directory, row)
                        completed += 1
                        last_progress = time.time()
                        reported_cost = row['usage'].get('cost')
                        if reported_cost is None:
                            stopped = 'Provider did not report cost; stopping to preserve spend visibility'
                        else:
                            cost += float(reported_cost)
                        if not row['valid'] or row['error']:
                            invalid += 1
                            invalid_streak += 1
                            print(f'Invalid response retained without resampling: {identity(row)}: {row["error"]}',
                                  file=sys.stderr, flush=True)
                        else:
                            invalid_streak = 0
                        if invalid_streak >= 10:
                            stopped = 'Ten consecutive invalid responses retained; inspect configuration before continuing'
                        print(f'[{completed}/{len(pending)}] {job[0]}/{job[1]}/{job[3]}/{job[4]} '
                              f'valid={row["valid"]} cost=${cost:.5f}', flush=True)
                    except Exception as exc:
                        stopped = f'{type(exc).__name__}: {exc}'
                        print(stopped, file=sys.stderr, flush=True)
                if cost >= a.max_cost:
                    stopped = f'Invocation spend threshold ${a.max_cost:g} reached'
                if not stopped:
                    for _ in done:
                        submit()
            heartbeat(final=True)
        print(f'{model}: saved {completed} new responses; invocation cost ${cost:.6f}', flush=True)
        if stopped:
            raise RuntimeError(stopped + '. Finished responses were kept; no automatic retries.')
    finally:
        if previous_interrupt is not None:
            signal.signal(signal.SIGINT, previous_interrupt)
        for lock in locks:
            lock.unlink(missing_ok=True)


def main():
    load_env()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--models', nargs='+', default=os.getenv('EXPERIMENT_MODELS', ' '.join(DEFAULT_MODELS)).split())
    p.add_argument('--n-runs', '--n_runs', type=int, default=5)
    p.add_argument('--stages', nargs='+', choices=STAGES, default=['forced', 'retrieved'])
    p.add_argument('--interfaces', nargs='+', choices=INTERFACES, default=list(INTERFACES))
    p.add_argument('--out', type=Path, help='Shared suite root (default results/experiments/n<N>)')
    p.add_argument('--provider', help='Pin an OpenRouter provider slug; auto: anthropic/openai for those publishers')
    p.add_argument('--temperature', default='auto', help='auto: 1 if supported, otherwise omitted; or omit / a number')
    p.add_argument('--reasoning', default='auto', choices=['auto', 'omit', 'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'])
    p.add_argument('--max-tokens', type=int, default=2048)
    p.add_argument('--concurrency', type=int, default=4)
    p.add_argument('--max-cost', type=float, default=20, help='USD stopping threshold per model per invocation; in-flight calls may exceed it')
    p.add_argument('--include-without', action='store_true', help='Also run historical matched-count forced control')
    p.add_argument('--task', help='Smoke subset: exact task ID or pair ID (e.g. P07 selects both paired tasks)')
    p.add_argument('--dry-run', action='store_true', help='Offline plan only; no API calls or result writes')
    a = p.parse_args()
    if a.n_runs < 1 or a.concurrency < 1 or a.max_tokens < 1 or a.max_cost <= 0:
        p.error('n-runs, concurrency, max-tokens, max-cost must be positive')
    for values, name in [(a.models, 'models'), (a.stages, 'stages'), (a.interfaces, 'interfaces')]:
        if len(values) != len(set(values)):
            p.error(f'Duplicate {name}')
    a.out = a.out or ROOT / 'results/experiments' / f'n{a.n_runs}'
    tasks, memories, fingerprint = definitions()
    for model in a.models:
        run_model(a, model, tasks, memories, fingerprint)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from None
