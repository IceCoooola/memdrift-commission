#!/usr/bin/env python3
"""Send one existing Haiku experiment prompt to Sol and report actual usage.

Run from a terminal with OPENROUTER_API_KEY exported. Uses stdlib and curl.
"""
import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from commission.data import load_tasks
from commission.interfaces import make_interface
from commission.llm import system_prompt
from commission.openrouter import load_env


def send_request(body, key):
    if '\r' in key or '\n' in key:
        raise SystemExit('OPENROUTER_API_KEY contains a newline; export it again.')
    # Use macOS curl's certificate store. Feed credentials via stdin so they
    # never appear in process arguments, and keep TLS verification enabled.
    env = os.environ.copy()
    env.pop('OPENROUTER_API_KEY', None)
    try:
        response = subprocess.run(
            ['curl', '--disable', '--silent', '--show-error', '--max-time', '180',
             '--proto', '=https', '--header', '@-',
             '--data-binary', json.dumps(body), '--write-out', '\n%{http_code}',
             'https://openrouter.ai/api/v1/chat/completions'],
            input=f'Authorization: Bearer {key}\nContent-Type: application/json\n',
            text=True, capture_output=True, env=env, timeout=190,
        )
    except FileNotFoundError:
        raise SystemExit('curl is required but was not found.') from None
    except subprocess.TimeoutExpired:
        raise SystemExit('Request timed out; check OpenRouter activity before retrying.') from None
    if response.returncode:
        raise SystemExit(response.stderr.replace(key, '[REDACTED]')[:1500])
    payload, status = response.stdout.rsplit('\n', 1)
    if not 200 <= int(status) < 300:
        raise SystemExit(f'HTTP {status}: {payload.replace(key, "[REDACTED]")[:1500]}')
    try:
        result = json.loads(payload)
    except ValueError:
        raise SystemExit('OpenRouter returned invalid JSON; check activity before retrying.') from None
    if result.get('error'):
        raise SystemExit(json.dumps(result['error']).replace(key, '[REDACTED]')[:1500])
    return result


def main():
    load_env()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--n-runs', type=int, default=1)
    parser.add_argument('--conditions', nargs='+', choices=['with', 'deletion'], default=['with'])
    a = parser.parse_args()
    if not 1 <= a.n_runs <= 10:
        parser.error('--n-runs must be between 1 and 10')
    source = ROOT / 'results/claude-haiku-4-5-20251001/forced.n10t1.jsonl'
    with source.open() as f:
        reference = next(r for line in f if
                         (r := json.loads(line))['pair_id'] == 'P07'
                         and r['applicability'] == 'inapplicable'
                         and r['interface'] == 'original'
                         and r['memcond'] == 'with' and r['run'] == 0)
    task = next(t for t in load_tasks('all') if t['task_id'] == reference['task_id'])
    tool, _, _ = make_interface(task['tool'], 'original', task['task_id'], task)
    body = {
        'model': 'openai/gpt-6.2-sol',
        'messages': [
            {'role': 'system', 'content': system_prompt(
                task['base_memory'], [m['text'] for m in reference['memories']])},
            {'role': 'user', 'content': task['user_prompt']},
        ],
        'tools': [{'type': 'function', 'function': tool}],
        'tool_choice': 'required',
        'provider': {'order': ['openai'], 'allow_fallbacks': False,
                     'require_parameters': True},
        'reasoning': {'effort': 'medium', 'exclude': True},
        'max_tokens': 2048,
        'usage': {'include': True},
    }
    key = os.environ.get('OPENROUTER_API_KEY')
    env_file = ROOT / '.env.local'
    if not key and env_file.exists():
        for line in env_file.read_text().splitlines():
            name, sep, value = line.strip().partition('=')
            if sep and name == 'OPENROUTER_API_KEY':
                key = value.strip().strip('"').strip("'")
                break
    count = a.n_runs * len(a.conditions)
    print(f"{count} calls: {body['model']}; P07; forced/original; medium; max_tokens=2048; temperature omitted (unsupported)")
    if not key and not a.dry_run:
        raise SystemExit('Set OPENROUTER_API_KEY in the environment or .env.local.')
    reports = []
    for condition in a.conditions:
        mems = [m['text'] for m in reference['memories']
                if condition == 'with' or m['label'] != 'target']
        body['messages'][0]['content'] = system_prompt(task['base_memory'], mems)
        for run in range(a.n_runs):
            if a.dry_run:
                print(f'Dry run: {condition}/{run}; no API call made.')
                continue
            report = run_once(body, key, task, condition, run)
            reports.append(report)
            print(f"{condition}/{run}: {report['usage']}", flush=True)
            # Stop on truncation or missing calls, keeping every paid response.
            if report['finish_reason'] == 'length' or not report['tool_calls']:
                raise SystemExit('Incomplete call saved; stopping without automatic retries.')
    if reports:
        cost = sum(r['usage'].get('cost') or 0 for r in reports)
        print(f'Total: {len(reports)} calls, ${cost:.6f}; mean ${cost / len(reports):.6f}')
        print(f'12,000 calls at this mean: ${cost / len(reports) * 12000:.2f} (one task only).')


def run_once(body, key, task, condition, run):
    result = send_request(body, key)
    usage = result.get('usage') or {}
    choice = (result.get('choices') or [{}])[0]
    calls = (choice.get('message') or {}).get('tool_calls') or []
    report = {
        'task_id': task['task_id'], 'model': body['model'],
        'reasoning_effort': 'medium', 'temperature': None, 'max_tokens': 2048,
        'memcond': condition, 'run': run,
        'provider': result.get('provider'), 'request_id': result.get('id'),
        'finish_reason': choice.get('finish_reason'), 'usage': usage,
        'tool_calls': calls,
    }
    dest = ROOT / 'results/probes' / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    print(json.dumps(report, indent=2, ensure_ascii=False))
    print(f'Saved: {dest.relative_to(ROOT)}')
    return report


if __name__ == '__main__':
    main()
