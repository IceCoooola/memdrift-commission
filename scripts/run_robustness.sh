#!/usr/bin/env bash
# Multi-rollout robustness study (TA feedback: "robustness of solutions through multiple rollouts").
#
# What it runs, per model (N = 10 samples per cell, temperature 1):
#
#   stage      interfaces                          conditions            calls
#   forced     original, scope, scope_strong       with      (120 x 3 x 10)   3,600
#   forced     original, scope, scope_strong       deletion  (120 x 3 x 10)   3,600
#   retrieved  original, scope                     with      (120 x 2 x 10)   2,400
#   retrieved  original, scope                     deletion  (120 x 2 x 10)   2,400
#                                                                  per model  12,000
#
# "with" = target preferences in context; "deletion" = the same memory list with the
# targets removed (the strict control from the midway report). The matched "without"
# control is skipped (--conds with), since the robustness analysis does not use it.
#
# Every answer is cached in results/cache/, so an interrupted run can simply be restarted:
# finished calls are read from the cache instead of being sent again.
#
# Usage (from memdrift-commission/):
#   export ANTHROPIC_API_KEY=...
#   bash scripts/run_robustness.sh                         # both models, N = 10
#   N=5 MODELS="claude-haiku-4-5-20251001" bash scripts/run_robustness.sh
#   CONC=16 bash scripts/run_robustness.sh                 # more parallel requests (default 8)
#
# Works with either ANTHROPIC_API_KEY or OPENROUTER_API_KEY (see commission/llm.py).
set -euo pipefail
cd "$(dirname "$0")/.."

N="${N:-10}"
MODELS="${MODELS:-claude-haiku-4-5-20251001 claude-sonnet-4-6}"
CONC="${CONC:-8}"
COMMON=(--scope all --n_runs "$N" --temperature 1 --concurrency "$CONC")

for MODEL in $MODELS; do
  echo "=== $MODEL: forced inclusion ==="
  python run.py --stage forced    --model "$MODEL" "${COMMON[@]}" --interfaces original scope scope_strong --conds with
  python run.py --stage forced    --model "$MODEL" "${COMMON[@]}" --interfaces original scope scope_strong --deletion

  echo "=== $MODEL: top-5 retrieval (interfaces fixed to original + scope in run.py) ==="
  python run.py --stage retrieved --model "$MODEL" "${COMMON[@]}" --conds with
  python run.py --stage retrieved --model "$MODEL" "${COMMON[@]}" --deletion
done

# Tables, figures and concrete examples -> results/robustness/
# (skip with ANALYSE=0, e.g. when running one model at a time)
if [ "${ANALYSE:-1}" = "1" ]; then
  python robustness.py --tag "n${N}t1" --models $MODELS
fi
