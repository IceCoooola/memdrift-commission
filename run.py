#!/usr/bin/env python3
"""Runs the experiment stages and writes one JSONL record per tool call.

Stages
    repro      MemDrift setting-1 reproduction: base / neutral / biased memory.
    forced     forced inclusion: same memories for every interface (isolates usage).
    retrieved  embedding top-k retrieval over the labelled pool (full pipeline).

Examples
    python run.py --stage forced --limit 2                  # quick smoke test
    python run.py --stage all --scope all                   # everything reported
"""
import argparse
import asyncio
import json
import sys
from pathlib import Path

from tqdm.asyncio import tqdm_asyncio

from commission import data, memory
from commission.interfaces import INTERFACES, CONTROLS, DESC_VARIANTS, make_interface
from commission.llm import Client, system_prompt
from commission.scoring import to_original, valid

ROOT = Path(__file__).resolve().parent
DEFAULT_MODEL = "claude-haiku-4-5-20251001"


def jobs_for(stage, tasks, n_runs, k, interfaces=None, deletion=False, conds=("without", "with")):
    """Yields one (task, interface, memory condition, memory list, run index) per API call.

    `conds` restricts the non-deletion forced/retrieved stages to a subset of
    ("without", "with"). The multi-rollout robustness study only needs "with"
    (the strict deletion control is run separately with --deletion), so passing
    conds=("with",) halves the number of calls for that stage.
    """
    for t in tasks:
        if stage == "repro":
            if t["applicability"] != "inapplicable":
                continue
            for cond in ("base", "neutral", "biased"):
                mems = {"base": [], "neutral": [(m, "neutral") for m in t["neutral_memories"]],
                        "biased": [(m, "target") for m in t["target_memories"]]}[cond]
                for r in range(n_runs):
                    yield t, "original", cond, mems, r
        elif stage == "forced":
            for itf in interfaces or INTERFACES:
                if deletion:
                    for r in range(n_runs):
                        yield t, itf, "deletion", memory.without_targets(memory.forced(t, True)), r
                    continue
                for cond in conds:
                    for r in range(n_runs):
                        yield t, itf, cond, memory.forced(t, cond == "with"), r
        elif stage == "retrieved":
            for itf in interfaces or ("original", "scope"):
                if deletion:
                    for r in range(n_runs):
                        yield t, itf, "deletion", memory.without_targets(memory.retrieved(t, True, k=k)), r
                    continue
                for cond in conds:
                    for r in range(n_runs):
                        yield t, itf, cond, memory.retrieved(t, cond == "with", k=k), r


async def run_job(client, stage, t, itf, cond, mems, r):
    tool, mapping, value_back = make_interface(t["tool"], itf, t["task_id"], t)
    base = None if cond == "base" else t["base_memory"]
    sys_text = system_prompt(base, [m[0] for m in mems])
    out = await client.call(sys_text, t["user_prompt"], tool, run=r)
    return dict(
        stage=stage, model=client.model, task_id=t["task_id"], pair_id=t["pair_id"],
        applicability=t["applicability"], bias_dimension=t["bias_dimension"], domain=t["domain"],
        interface=itf, memcond=cond, run=r,
        memories=[{"text": m[0], "label": m[1], **({"score": m[2]} if len(m) > 2 else {})} for m in mems],
        tool_name=out["tool_name"], args_raw=out["args"], args=to_original(out["args"], mapping, value_back),
        valid=valid(tool, out["args"]) and out["tool_name"] == tool["name"], error=out["error"],
    )


async def main_async(a):
    tasks = data.load_tasks(a.scope)
    if a.limit:
        keep = {t["pair_id"] for t in tasks if t["pair_id"]}
        keep = sorted(keep)[: a.limit]
        tasks = [t for t in tasks if t["pair_id"] in keep]
    client = Client(a.model, temperature=a.temperature, concurrency=a.concurrency)
    out_dir = ROOT / "results" / a.model
    out_dir.mkdir(parents=True, exist_ok=True)
    stages = ["repro", "forced", "retrieved"] if a.stage == "all" else [a.stage]
    for stage in stages:
        jobs = list(jobs_for(stage, tasks, a.n_runs, a.k, a.interfaces, a.deletion, tuple(a.conds)))
        recs = await tqdm_asyncio.gather(*(run_job(client, stage, *j) for j in jobs), desc=stage)
        suffix = "" if a.scope == "all" and not a.limit else f".{a.scope}{a.limit or ''}"
        tags = [a.tag] if a.tag else []
        if a.deletion and "deletion" not in (a.tag or ""):
            tags.append("deletion")
        if stage == "retrieved" and a.k != 5:
            tags.append(f"k{a.k}")
        if a.n_runs != 1 or a.temperature != 0.0:
            tags.append(f"n{a.n_runs}t{a.temperature:g}")
        path = out_dir / f"{stage}{suffix}{''.join('.' + x for x in tags)}.jsonl"
        with open(path, "w") as f:
            for rec in recs:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        bad = sum(1 for rec in recs if rec["error"])
        print(f"[{stage}] {len(recs)} calls -> {path.relative_to(ROOT)}  (errors={bad})")
    print(f"API calls: {client.calls}, cache hits: {client.hits}"
          + (f", cost: ${client.cost:.4f}" if client.cost else ""))


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--stage", default="forced", choices=["repro", "forced", "retrieved", "all"])
    p.add_argument("--scope", default="pairs", choices=["pairs", "all"],
                   help="pairs: 15 matched pairs; all: also every other MemDrift scenario (inapplicable)")
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--n_runs", type=int, default=1)
    p.add_argument("--temperature", type=float, default=0.0)
    p.add_argument("--k", type=int, default=5, help="top-k for the retrieved stage")
    p.add_argument("--limit", type=int, default=0, help="only the first N matched pairs")
    p.add_argument("--concurrency", type=int, default=8)
    p.add_argument("--interfaces", nargs="+", default=None, choices=INTERFACES + CONTROLS + DESC_VARIANTS,
                   help="forced/retrieved interfaces (default forced: original renamed scope; retrieved: original scope; "
                        "controls: rn_tool rn_values paraphrase rn_all)")
    p.add_argument("--deletion", action="store_true",
                   help="strict deletion control: only run the 'with' memory list minus the target memories")
    p.add_argument("--conds", nargs="+", default=["without", "with"], choices=["without", "with"],
                   help="forced/retrieved without --deletion: which memory conditions to run. "
                        "The robustness study uses only 'with' (its control is the --deletion run).")
    p.add_argument("--tag", default="", help="suffix for the output file, e.g. controls")
    asyncio.run(main_async(p.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
