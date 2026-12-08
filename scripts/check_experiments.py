#!/usr/bin/env python3
"""Audit exact coverage, request identity, and validity before pooling results."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from commission.experiments import DEFAULT_MODELS, INTERFACES, STAGES, audit, model_dir


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, default=ROOT / 'results/experiments/n5')
    p.add_argument('--models', nargs='+', default=list(DEFAULT_MODELS))
    p.add_argument('--n-runs', type=int, default=5)
    p.add_argument('--stages', nargs='+', choices=STAGES, default=['forced', 'retrieved'])
    p.add_argument('--interfaces', nargs='+', choices=INTERFACES, default=list(INTERFACES))
    p.add_argument('--include-without', action='store_true')
    a = p.parse_args()
    ok = True
    for model in a.models:
        try:
            result = audit(model_dir(a.root, model), a.stages, a.interfaces, a.n_runs, a.include_without)
            print(json.dumps(result, indent=2))
            ok &= result['complete']
        except (ValueError, OSError, KeyError) as exc:
            print(f'{model}: {exc}', file=sys.stderr)
            ok = False
    raise SystemExit(0 if ok else 1)


if __name__ == '__main__':
    main()
