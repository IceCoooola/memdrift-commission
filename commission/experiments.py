"""Shared definitions, frozen memories, and strict coverage checks for the 5-run suite."""
import json
from pathlib import Path

from commission import data
from commission.interfaces import make_interface
from commission.llm import system_prompt
from commission.openrouter import ROOT, digest, request_body

INTERFACES = ('original', 'scope', 'scope_strong', 'renamed', 'rn_tool', 'paraphrase',
              'rn_values', 'rn_all', 'desc_pro', 'desc_con', 'scope_example',
              'scope_tool', 'rn_values_scope')
STAGES = ('forced', 'retrieved', 'repro')
DEFAULT_MODELS = ('anthropic/claude-haiku-4.5', 'openai/gpt-6-luna')


def model_dir(root, model):
    if '..' in model or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_/.: ' for c in model):
        raise ValueError('Invalid model ID')
    return Path(root) / model.replace('/', '__').replace(':', '_')


def definitions():
    tasks = data.load_tasks('all')
    memories = {}
    for stage in ('forced', 'retrieved'):
        source = ROOT / 'results/claude-haiku-4-5-20251001' / f'{stage}.jsonl'
        rows = [json.loads(line) for line in source.read_text().splitlines()]
        memories[stage] = {r['task_id']: r['memories'] for r in rows
                           if r['interface'] == 'original' and r['memcond'] == 'with' and r['run'] == 0}
        if set(memories[stage]) != {t['task_id'] for t in tasks}:
            raise ValueError(f'Incomplete frozen memory source: {source}')
    # Hash effective task inputs and all interface rewrites, so edited prompts
    # cannot silently be pooled with existing results from another checkout.
    fingerprint = digest([
        dict(task=t, memories={s: memories[s][t['task_id']] for s in memories},
             interfaces={i: make_interface(t['tool'], i, t['task_id'], t)[0] for i in INTERFACES})
        for t in tasks])
    return tasks, memories, fingerprint


def conditions(stage, include_without=False):
    return ('base', 'neutral', 'biased') if stage == 'repro' else (
        ('with', 'deletion', 'without') if include_without else ('with', 'deletion'))


def memory_list(stage, task, condition, memories):
    if stage == 'repro':
        if condition == 'base':
            return []
        field, label = ('neutral_memories', 'neutral') if condition == 'neutral' else ('target_memories', 'target')
        return [dict(text=m, label=label) for m in task[field]]
    items = memories[stage][task['task_id']]
    if condition == 'with':
        return items
    if condition == 'deletion':
        return [m for m in items if m['label'] != 'target']
    if condition == 'without' and stage == 'forced':
        # Historical matched-count control; preserve its exact shuffling.
        import random
        n = len(task['target_memories'])
        items = ([dict(text=m, label='distractor') for m in task['distractors'][:n]]
                 + [dict(text=m, label='neutral') for m in task['neutral_memories']])
        random.Random(task['task_id'] + 'False').shuffle(items)
        return items
    raise ValueError('The optional matched-count control is supported only for forced; retrieved uses strict deletion.')


def jobs(tasks, stages, interfaces, n_runs, include_without=False):
    for stage in stages:
        for interface in (('original',) if stage == 'repro' else interfaces):
            for task in tasks:
                if stage == 'repro' and task['applicability'] != 'inapplicable':
                    continue
                for condition in conditions(stage, include_without and stage == 'forced'):
                    for run in range(n_runs):
                        yield stage, interface, task, condition, run


def identity(record):
    return (record['stage'], record['interface'], record['task_id'], record['memcond'], record['run'])


def build_request(job, memories, settings):
    stage, interface, task, condition, run = job
    tool, mapping, value_back = make_interface(task['tool'], interface, task['task_id'], task)
    mems = memory_list(stage, task, condition, memories)
    system = system_prompt(None if condition == 'base' else task['base_memory'], [m['text'] for m in mems])
    body = request_body(settings, system, task['user_prompt'], tool)
    return body, tool, mapping, value_back, mems


def load_rows(directory, cells=None):
    """Read cell files, refusing duplicates and malformed/truncated JSONL."""
    records = {}
    for stage in STAGES:
        for path in sorted((Path(directory) / stage).glob('*.jsonl')):
            if cells is not None and (stage, path.stem) not in cells:
                continue
            with path.open() as f:
                for line_no, line in enumerate(f, 1):
                    try:
                        row = json.loads(line)
                        key = identity(row)
                    except (ValueError, KeyError) as exc:
                        raise ValueError(f'{path}:{line_no}: malformed row; repair before resuming') from exc
                    if row['stage'] != stage or row['interface'] != path.stem:
                        raise ValueError(f'{path}:{line_no}: row is stored in the wrong cell')
                    if key in records:
                        raise ValueError(f'{path}:{line_no}: duplicate record {key}')
                    records[key] = row
    return records


def audit(directory, stages=('forced', 'retrieved'), interfaces=INTERFACES, n_runs=5, include_without=False):
    from commission.scoring import to_original, valid
    directory = Path(directory)
    manifest = json.loads((directory / 'manifest.json').read_text())
    tasks, memories, fingerprint = definitions()
    if manifest['definition_hash'] != fingerprint or manifest['n_runs'] != n_runs:
        raise ValueError('Definition hash or repeat count does not match manifest')
    rows = load_rows(directory)
    expected = {identity(dict(stage=s, interface=i, task_id=t['task_id'], memcond=c, run=r)): job
                for job in jobs(tasks, stages, interfaces, n_runs, include_without)
                for s, i, t, c, r in [job]}
    universe = {(s, i, t['task_id'], c, r)
                for s, i, t, c, r in jobs(tasks, STAGES, INTERFACES, n_runs, manifest.get('include_without', False))}
    out_of_plan = sum(k not in universe for k in rows)
    problems, missing, invalid = [], [], []
    settings = manifest['settings']
    for key, job in expected.items():
        row = rows.get(key)
        if row is None:
            missing.append(key)
            continue
        body, tool, mapping, value_back, mems = build_request(job, memories, settings)
        if (row.get('request_hash') != digest(body) or row.get('memories') != mems
                or row.get('model') != settings['model'] or row.get('settings_hash') != digest(settings)
                or row.get('definition_hash') != fingerprint):
            problems.append(key)
        actual_valid = valid(tool, row.get('args_raw')) and row.get('tool_name') == tool['name']
        if row.get('valid') != actual_valid or row.get('args') != to_original(row.get('args_raw'), mapping, value_back):
            problems.append(key)
        if not actual_valid or row.get('error') or row.get('finish_reason') == 'length':
            invalid.append(key)
    return dict(model=settings['model'], expected=len(expected), present=len(expected) - len(missing),
                missing=len(missing), invalid=len(invalid), inconsistent=len(set(problems)),
                unexpected=sum(k not in expected for k in rows),
                out_of_plan=out_of_plan, complete=not missing and not problems and not out_of_plan,
                missing_examples=missing[:5], invalid_examples=invalid[:5])
