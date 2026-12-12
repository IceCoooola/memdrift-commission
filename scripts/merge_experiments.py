#!/usr/bin/env python3
"""Merge collaborators' result roots; reject mismatched settings or overlapping fresh calls."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from commission.experiments import load_rows
from commission.openrouter import atomic_json


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--sources', nargs='+', type=Path, required=True, help='Extracted suite roots, each containing model directories')
    p.add_argument('--out', type=Path, required=True)
    a = p.parse_args()
    if any(src.resolve() == a.out.resolve() for src in a.sources):
        p.error('--out must differ from --sources')
    grouped = {}
    for source in [a.out] + a.sources:
        for path in sorted(source.glob('*/manifest.json')):
            if list(path.parent.glob('*/*.lock')):
                raise SystemExit(f'{path.parent}: active/stale lock found; merge only finished runs')
            manifest = json.loads(path.read_text())
            name = path.parent.name
            group = grouped.setdefault(name, {'manifest': manifest, 'rows': {}, 'trajectories': {}})
            if group['manifest'] != manifest:
                raise SystemExit(f'{name}: incompatible manifests; nothing written')
            for key, row in load_rows(path.parent).items():
                if key in group['rows'] and group['rows'][key] != row:
                    raise SystemExit(f'{name}: overlapping independent responses for {key}; nothing written')
                group['rows'][key] = row
            # Include HTTP/transport failure trajectories which have no result row, too.
            for trajectory in sorted((path.parent / 'trajectories').rglob('*.json')):
                if not trajectory.resolve().is_relative_to(path.parent.resolve()):
                    raise SystemExit(f'{trajectory}: trajectory escapes model directory')
                relative = trajectory.relative_to(path.parent).as_posix()
                value = json.loads(trajectory.read_text())
                if relative in group['trajectories'] and group['trajectories'][relative] != value:
                    raise SystemExit(f'{name}: conflicting trajectory {relative}; nothing written')
                group['trajectories'][relative] = value
    if not grouped:
        raise SystemExit('No manifests found')
    # Validate all sources before writing any model.
    import tempfile
    for name, group in grouped.items():
        directory = a.out / name
        atomic_json(directory / 'manifest.json', group['manifest'])
        for relative, value in group['trajectories'].items():
            atomic_json(directory / relative, value)
        cells = {}
        for key, row in sorted(group['rows'].items()):
            cells.setdefault((row['stage'], row['interface']), []).append(row)
        for (stage, interface), rows in cells.items():
            path = directory / stage / (interface + '.jsonl')
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as f:
                for row in rows:
                    f.write(json.dumps(row, ensure_ascii=False) + '\n')
                temporary = Path(f.name)
            temporary.replace(path)
        print(f'{name}: merged {len(group["rows"]):,} unique records')


if __name__ == '__main__':
    main()
