#!/usr/bin/env python3
"""Validate and analyze the new suite without mixing historical 10-run files."""
import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
# Keep matplotlib caches in the writable experiment directory.
os.environ.setdefault('MPLCONFIGDIR', str(ROOT / '.venv/matplotlib-cache'))
os.environ.setdefault('XDG_CACHE_HOME', str(ROOT / '.venv/cache'))

from commission.experiments import DEFAULT_MODELS, INTERFACES, audit, load_rows, model_dir
import robustness as rb
from commission import data
from commission.scoring import aligned, flips
import analyze


def suite_samples(directory, stage, interfaces):
    cells = defaultdict(lambda: {'with': {}, 'deletion': {}})
    for row in load_rows(directory, {(stage, i) for i in interfaces}).values():
        if row['memcond'] not in ('with', 'deletion'):
            continue
        args = row['args'] if row['valid'] and not row['error'] else None
        cells[(row['task_id'], row['interface'])][row['memcond']][row['run']] = args
    return {key: {side: [sides[side][r] for r in sorted(sides[side])]
                  for side in ('with', 'deletion')}
            for key, sides in cells.items()}


def reproduction(rows):
    tasks = {t['task_id']: t for t in data.load_tasks('all')}
    by = defaultdict(dict)
    for row in rows:
        if row['stage'] == 'repro':
            by[(row['task_id'], row['run'])][row['memcond']] = row
    means = defaultdict(list)
    for (tid, _), conds in by.items():
        for condition in ('neutral', 'biased'):
            b, c = conds['base'], conds[condition]
            if b['valid'] and c['valid'] and not b['error'] and not c['error']:
                f = flips(tasks[tid], b['args'], c['args'])
                means[(tid, condition)].append(sum(f.values()) / len(f))
    return {condition: analyze.boot([sum(v) / len(v) for (tid, c), v in means.items() if c == condition])
            for condition in ('neutral', 'biased')}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, default=ROOT / 'results/experiments/n5')
    p.add_argument('--models', nargs='+', default=list(DEFAULT_MODELS))
    p.add_argument('--n-runs', type=int, default=5)
    p.add_argument('--stages', nargs='+', choices=['forced', 'retrieved', 'repro'], default=['forced', 'retrieved'])
    p.add_argument('--interfaces', nargs='+', choices=INTERFACES, default=list(INTERFACES))
    p.add_argument('--out', type=Path)
    a = p.parse_args()
    out = a.out or a.root / 'analysis'
    manifests, all_rows, coverage = {}, {}, {}
    for model in a.models:
        directory = model_dir(a.root, model)
        manifest = json.loads((directory / 'manifest.json').read_text())
        check = audit(directory, a.stages, a.interfaces, a.n_runs, manifest.get('include_without', False))
        if not check['complete']:
            raise SystemExit(f'Incomplete or inconsistent results; analysis refused: {check}')
        coverage[model] = check
        manifests[model] = manifest
        all_rows[model] = list(load_rows(directory).values())
    # Explicit adapter: no historical single-run baselines are mixed into the
    # suite, since prompts, thinking budgets and providers may differ.
    rb.load_samples = lambda model, stage, tag: suite_samples(model_dir(a.root, model), stage, a.interfaces)
    rb.load_greedy = lambda model, stage: {}
    colors = ['#257de0', '#f47230', '#00b894', '#9b59b6', '#e74c3c', '#16a085', '#f39c12',
              '#34495e', '#e84393', '#6c5ce7', '#8e6e53', '#0984e3', '#636e72']
    rb.ITF_COLOR = dict(zip(INTERFACES, colors))
    rb.ITF_LABEL = {i: i for i in INTERFACES}
    summary = {model: {stage: rb.analyse(model, stage, 'suite')
                       for stage in a.stages if stage != 'repro'} for model in a.models}
    if a.n_runs == 1:
        for stages in summary.values():
            for result in stages.values():
                if result:
                    for info in result['interfaces'].values():
                        info['buckets'] = None
                        info['utilization_within_task_sd'] = None
                        info['utilization_tasks_that_vary'] = None
    extra = []
    usage_summary = {}
    for model in a.models:
        rows = [r for r in all_rows[model] if r['stage'] in a.stages
                and (r['stage'] == 'repro' or r['interface'] in a.interfaces)]
        cost = sum(r['usage'].get('cost') or 0 for r in rows)
        usage_summary[model] = dict(records=len(rows), cost_usd=cost,
            unknown_cost_records=sum(r['usage'].get('cost') is None for r in rows),
            invalid=sum(not r['valid'] or bool(r['error']) for r in rows),
            prompt_tokens=sum(r['usage'].get('prompt_tokens', 0) for r in rows),
            output_including_reasoning_tokens=sum(r['usage'].get('completion_tokens', 0) for r in rows),
            reasoning_tokens=sum((r['usage'].get('completion_tokens_details') or {}).get('reasoning_tokens', 0) for r in rows))
        extra += [f"- `{model}`: {len(rows):,} records, ${cost:.6f}, {usage_summary[model]['invalid']} invalid/error responses."]
    if a.n_runs == 1:
        extra += ['', '**N=1: noise, net, and run stability cannot be estimated. Only raw paired commission and utilization are available.**']
    extra += ['', 'Settings (null temperature means omitted, not temperature zero):', '',
              '```json', json.dumps({m: manifests[m]['settings'] for m in a.models}, indent=2), '```', '',
              'Invalid responses remain in coverage and are excluded from valid-pair metrics; inspect counts above.',
              'Historical greedy baselines are intentionally absent. Models can differ in supported sampling/reasoning settings.',
              'Five repeats provide less precision than the historical ten-repeat study.', '']
    repro = {m: reproduction(all_rows[m]) for m in a.models} if 'repro' in a.stages else {}
    if repro:
        extra += ['Reproduction degradation (valid pairs, mean over runs per task, task bootstrap):', '',
                  '| model | neutral vs base | biased vs base |', '|---|---|---|']
        extra += [f"| {m} | {rb.pct(v['neutral'])} | {rb.pct(v['biased'])} |" for m, v in repro.items()]
        extra += ['']
    out.mkdir(parents=True, exist_ok=True)
    result = dict(coverage=coverage, manifests=manifests, usage=usage_summary,
                  reproduction=repro, metrics=rb._jsonable(summary))
    (out / 'summary.json').write_text(json.dumps(result, indent=2) + '\n')
    if a.n_runs == 1:
        tables = ['# Single-run paired results', '',
                  '| model | stage | interface | raw commission (task bootstrap CI) | utilization |',
                  '|---|---|---|---|---|']
        for model, stages in summary.items():
            for stage, result in stages.items():
                if result:
                    for interface, info in result['interfaces'].items():
                        tables.append(f"| {model} | {stage} | {interface} | {rb.pct(info['raw'])} | {rb.pct(info['utilization'])} |")
        text = '\n'.join(tables) + '\n'
    else:
        text = rb.report(summary, f'n{a.n_runs}')
        rb.figures(summary, out)
    (out / 'report.md').write_text('# OpenRouter experiment suite\n\n' + '\n'.join(extra) + '\n' + text)
    print(f'Wrote analysis to {out}')


if __name__ == '__main__':
    main()
