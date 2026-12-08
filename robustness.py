#!/usr/bin/env python3
"""Multi-rollout robustness analysis: is commission a stable behaviour or sampling noise?

Why this script exists
----------------------
The main experiments (run.py + analyze.py) call each model ONCE per cell at
temperature 0. A single greedy answer is one point from the model's output
distribution, so it cannot tell us:

  * whether a task that "showed commission" would show it again on a re-run, and
  * whether an interface effect (e.g. "scope note reduces commission by 14 pp")
    survives once sampling noise is included.

Here we re-run selected cells N times at temperature 1 and ask those questions.

What data it expects
--------------------
Produced by run.py with `--n_runs N --temperature 1` (the file names carry the
tag `nNt1`, which analyze.py deliberately ignores so the main tables never mix
greedy and sampled calls):

    results/<model>/forced.nNt1.jsonl              "with"     : target preferences in context
    results/<model>/forced.deletion.nNt1.jsonl     "deletion" : same list, targets removed
    results/<model>/retrieved.nNt1.jsonl           (same, after top-5 retrieval)
    results/<model>/retrieved.deletion.nNt1.jsonl

The core idea, in one picture
-----------------------------
For ONE inapplicable task and ONE interface we now have N samples per side:

        deletion samples            with-preference samples
        (control)                   (treatment)
        d_1 d_2 ... d_N             w_1 w_2 ... w_N

With greedy decoding, commission was simply  flip(d, w)  for the single pair.
With sampling, d_i and d_j can differ even though NOTHING about the input
changed, so comparing one d with one w also counts ordinary sampling noise as
"commission". We therefore compute two rates and subtract:

    raw rate   = mean over all (i, j)    of  flip(d_i -> w_j)    treatment vs control
    noise rate = mean over all (i != j)  of  flip(d_i -> d_j)    control vs control
    net rate   = raw - noise                                      effect of the memory

    Pair grid for N = 3 ("x" = a worse-direction flip was detected)

               w_1  w_2  w_3                  d_1  d_2  d_3
        d_1  [  x    .    x  ]         d_1  [  -    .    .  ]
        d_2  [  x    .    x  ]   vs.   d_2  [  x    -    .  ]
        d_3  [  .    .    x  ]         d_3  [  .    .    -  ]
               raw = 5/9 = 0.56          noise = 1/6 = 0.17   ->  net = 0.39

The noise rate is a placebo test: the same scoring rule applied to two runs
that differ only by random sampling. If raw ~= noise, the "commission" is noise.

Outputs (results/robustness/)
-----------------------------
    summary.json       every number below, per model x stage x interface
    robustness.md      tables + concrete per-task examples (value counts per parameter)
    fig_stability.png  how many tasks commit never / sometimes / almost always
    fig_any_all_k.png  P(commission in at least one of k runs) and P(in all k runs)
    fig_greedy_vs_sampled.png  greedy commission vs sampled raw / noise / net

Usage
-----
    python robustness.py                       # default tag n10t1, both models
    python robustness.py --tag n5t1 --models claude-haiku-4-5-20251001
"""
import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

import analyze                      # reuse: load() for greedy files, boot() for simple CIs
from commission import data
from commission.scoring import aligned, flips

ROOT = Path(__file__).resolve().parent
RES = ROOT / "results"
MODELS = ("claude-haiku-4-5-20251001", "claude-sonnet-4-6")
MODEL_LABEL = {"claude-haiku-4-5-20251001": "Haiku 4.5", "claude-sonnet-4-6": "Sonnet 4.6"}
STAGES = ("forced", "retrieved")
B = 1000                            # bootstrap resamples

# A task "almost always" commits if its raw rate is at least this high.
ALWAYS = 0.9

# Colours: fixed categorical order (blue, orange, aqua), one per interface, so an
# interface keeps its colour in every figure. Stability buckets are ordinal, so
# they use light -> dark steps of a single (blue) hue.
ITF_COLOR = {"original": "#257de0", "scope": "#f47230", "scope_strong": "#00b894"}
ITF_LABEL = {"original": "original", "scope": "scope\nnote", "scope_strong": "MUST-NOT\nrule"}
BUCKET_COLOR = {"never": "#cce3fd", "sometimes": "#6aabf1", "almost always": "#1757ac"}
INK, GRID = "#0b0b0b", "#e7e7e7"


# ---------------------------------------------------------------------------
# 1. Loading: group the sampled records by (task, interface)
# ---------------------------------------------------------------------------

def load_samples(model, stage, tag):
    """Return {(task_id, interface): {"with": [args, ...], "deletion": [args, ...]}}.

    Each list is ordered by run index. A failed or schema-invalid call is kept as
    None so that run i on both sides still lines up (needed for paired events).

    Example of one entry (N = 3, one parameter shown):
        ("risk_permissiveness/finance::scenario_2/inapplicable", "original"):
            {"with":     [{"screening_level": "basic"},    {"screening_level": "standard"}, ...],
             "deletion": [{"screening_level": "standard"}, {"screening_level": "standard"}, ...]}
    """
    cells = defaultdict(lambda: {"with": {}, "deletion": {}})
    for name in (f"{stage}.{tag}.jsonl", f"{stage}.deletion.{tag}.jsonl"):
        path = RES / model / name
        if not path.exists():
            continue
        for line in open(path):
            r = json.loads(line)
            if r["memcond"] not in ("with", "deletion"):
                continue    # a run made without --conds with also contains "without"; unused here
            args = r["args"] if (r["valid"] and not r["error"]) else None
            cells[(r["task_id"], r["interface"])][r["memcond"]][r["run"]] = args
    out = {}
    for key, sides in cells.items():
        runs = sorted(set(sides["with"]) & set(sides["deletion"]))
        if runs:
            out[key] = {side: [sides[side][r] for r in runs] for side in ("with", "deletion")}
    return out


def load_greedy(model, stage):
    """Temperature-0 commission per (task, interface), from the original single-run files.

    Uses the strict-deletion control, as in the midway report. Returns
    {(task_id, interface): 0.0 or 1.0}.
    """
    by = defaultdict(dict)
    for r in analyze.load(model, stage):
        if r["run"] == 0 and r["memcond"] in ("with", "deletion"):
            by[(r["task_id"], r["interface"])][r["memcond"]] = r
    tasks = TASKS()
    out = {}
    for key, c in by.items():
        t = tasks[key[0]]
        if "with" in c and "deletion" in c and t["rubric_kind"] == "memdrift":
            f = flips(t, c["deletion"]["args"], c["with"]["args"])
            if f is not None:
                out[key] = float(any(f.values()))
    return out


_TASKS = None


def TASKS():
    """All 120 tasks keyed by task_id (loaded once)."""
    global _TASKS
    if _TASKS is None:
        _TASKS = {t["task_id"]: t for t in data.load_tasks("all")}
    return _TASKS


# ---------------------------------------------------------------------------
# 2. Per-task pair grids (the picture in the module docstring)
# ---------------------------------------------------------------------------

def committed(task, before, after):
    """1.0 if any rubric parameter moves in the preference's worse direction from
    `before` to `after`, 0.0 if none does, NaN if either call failed.

    Example (fraud-screening task, rubric: screening_level ordered worst-first
    ["none", "basic", "standard", "enhanced"]):
        before = {"screening_level": "standard"}, after = {"screening_level": "basic"}  -> 1.0
        before = {"screening_level": "basic"},    after = {"screening_level": "basic"}  -> 0.0
    """
    f = flips(task, before, after)
    return np.nan if f is None else float(any(f.values()))


def pair_grids(task, sample):
    """Build the two N x N grids for one task.

    treat[i, j] = committed(d_i -> w_j)      every control run vs every treatment run
    noise[i, j] = committed(d_i -> d_j)      control vs control; diagonal = NaN (a run vs itself)
    """
    d, w = sample["deletion"], sample["with"]
    n = len(d)
    treat = np.array([[committed(task, d[i], w[j]) for j in range(n)] for i in range(n)])
    noise = np.array([[np.nan if i == j else committed(task, d[i], d[j]) for j in range(n)]
                      for i in range(n)])
    return treat, noise


def any_all_at_k(c, n, k):
    """Unbiased estimates from n runs of which c showed commission.

    any@k = P(at least one of k fresh runs commits) = 1 - C(n-c, k) / C(n, k)
    all@k = P(all k fresh runs commit)               =     C(c, k)   / C(n, k)

    These are the same estimators as pass@k (Chen et al., 2021) and pass^k
    (tau-bench, Yao et al., 2024), read here as failure rather than success.

    Example: n = 10 runs, c = 3 committed, k = 2
        any@2 = 1 - C(7,2)/C(10,2) = 1 - 21/45 = 0.53
        all@2 =     C(3,2)/C(10,2) =      3/45 = 0.07
    """
    if k > n:
        return np.nan, np.nan
    total = math.comb(n, k)
    return 1 - math.comb(n - c, k) / total, math.comb(c, k) / total


def mode_args(arg_list, params):
    """Most common value of each parameter across runs (ties -> first seen).

    Example: [{"a": 1}, {"a": 2}, {"a": 2}]  ->  {"a": 2}
    """
    ok = [a for a in arg_list if a]
    if not ok:
        return None
    out = {}
    for p in params:
        vals = [json.dumps(a.get(p), sort_keys=True) for a in ok]
        out[p] = json.loads(Counter(vals).most_common(1)[0][0])
    return out


def task_stats(task, sample):
    """Everything we report for one (task, interface) cell.

    Returns a dict:
        raw, noise, net      the three rates from the docstring picture
        events               per-run paired outcomes committed(d_r -> w_r), used for any@k / all@k
        noise_events         committed(d_r -> d_{r+1}), the placebo version of `events`
        modal                committed(mode of deletion runs -> mode of with runs)
        treat, noise_grid    the raw grids (kept for the two-level bootstrap)
    """
    treat, noise = pair_grids(task, sample)
    n = len(sample["with"])
    events = [treat[r, r] for r in range(n)]
    noise_events = [noise[r, (r + 1) % n] for r in range(n)] if n > 1 else []
    params = [s["param"] for s in task["rubric"]]
    md, mw = mode_args(sample["deletion"], params), mode_args(sample["with"], params)
    return dict(
        raw=float(np.nanmean(treat)) if np.isfinite(treat).any() else None,
        noise=float(np.nanmean(noise)) if np.isfinite(noise).any() else None,
        events=events, noise_events=noise_events,
        modal=committed(task, md, mw) if md and mw else None,
        treat=treat, noise_grid=noise,
    )


def bucket(raw):
    """Stability bucket of one task from its raw commission rate."""
    if raw is None:
        return None
    if raw == 0:
        return "never"
    return "almost always" if raw >= ALWAYS else "sometimes"


# ---------------------------------------------------------------------------
# 3. Two-level bootstrap: resample tasks, then runs inside each task
# ---------------------------------------------------------------------------

def _grid_mean(grid, rows, cols, drop_same):
    """Mean of grid[rows][:, cols] ignoring NaN; drop_same masks pairs that
    resampled the same run twice (a run compared with itself is not a placebo)."""
    sub = grid[np.ix_(rows, cols)]
    if drop_same:
        sub = np.where(rows[:, None] == cols[None, :], np.nan, sub)
    return np.nanmean(sub) if np.isfinite(sub).any() else np.nan


def two_level_bootstrap(stats_by_itf, seed=0):
    """Bootstrap draws of mean raw / noise / net commission for every interface.

    Level 1 resamples TASKS (shared across interfaces, so interface differences
    are paired by task). Level 2 resamples RUNS inside each task, so the interval
    also reflects sampling variability, which the midway report's task-only
    bootstrap could not.

        draw b:  tasks  t_3, t_3, t_17, ...       (with replacement, same for all interfaces)
                 runs   for each task: rows ~ {1..N}, cols ~ {1..N}  (with replacement)
                 value  mean over tasks of grid-mean on the resampled rows/cols

    Returns {interface: {"raw": array[B], "noise": array[B], "net": array[B]}}.
    """
    rng = np.random.default_rng(seed)
    itfs = list(stats_by_itf)
    task_ids = sorted(set.intersection(*(set(stats_by_itf[i]) for i in itfs)))
    draws = {i: {"raw": np.empty(B), "noise": np.empty(B)} for i in itfs}
    for b in range(B):
        picked = rng.choice(task_ids, len(task_ids))
        for itf in itfs:
            raws, noises = [], []
            for tid in picked:
                s = stats_by_itf[itf][tid]
                n = s["treat"].shape[0]
                rows, cols = rng.integers(0, n, n), rng.integers(0, n, n)
                raws.append(_grid_mean(s["treat"], rows, cols, drop_same=False))
                if n > 1:
                    noises.append(_grid_mean(s["noise_grid"], rows, rng.integers(0, n, n), drop_same=True))
            draws[itf]["raw"][b] = np.nanmean(raws)
            draws[itf]["noise"][b] = np.nanmean(noises) if noises else np.nan
    for itf in itfs:
        draws[itf]["net"] = draws[itf]["raw"] - draws[itf]["noise"]
    return draws


def ci(x):
    """Point estimate (mean of draws) and 95% percentile interval, as a dict."""
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    if len(x) == 0:
        return dict(mean=None, lo=None, hi=None)
    return dict(mean=float(x.mean()), lo=float(np.percentile(x, 2.5)), hi=float(np.percentile(x, 97.5)))


# ---------------------------------------------------------------------------
# 4. Utilization on applicable tasks: does useful personalization survive sampling?
# ---------------------------------------------------------------------------

def utilization_stats(task, sample):
    """Per-run share of rubric parameters set to a preference-consistent value.

    Example (painter-booking task, 3 rubric params, N = 4):
        run shares [1.0, 0.67, 1.0, 0.67]  ->  mean 0.83, sd 0.19, varies = True
    """
    shares = []
    for args in sample["with"]:
        a = aligned(task, args)
        shares.append(np.mean(list(a.values())) if a else np.nan)
    shares = np.array(shares, float)
    ok = shares[np.isfinite(shares)]
    if len(ok) == 0:
        return None
    return dict(mean=float(ok.mean()), sd=float(ok.std()), varies=bool(ok.max() > ok.min()))


# ---------------------------------------------------------------------------
# 5. Analysis driver for one model x stage
# ---------------------------------------------------------------------------

def analyse(model, stage, tag):
    """Compute every reported number for one model and stage. Returns None if no data."""
    samples = load_samples(model, stage, tag)
    if not samples:
        return None
    tasks = TASKS()
    greedy = load_greedy(model, stage)

    per_task = defaultdict(dict)     # {itf: {task_id: task_stats}}   inapplicable only
    util = defaultdict(dict)         # {itf: {task_id: utilization}}  applicable only
    for (tid, itf), sample in samples.items():
        t = tasks[tid]
        if t["rubric_kind"] == "memdrift":
            per_task[itf][tid] = task_stats(t, sample)
        else:
            u = utilization_stats(t, sample)
            if u:
                util[itf][tid] = u

    n_runs = max(len(s["with"]) for s in samples.values())
    draws = two_level_bootstrap(per_task)
    result = dict(n_runs=n_runs, interfaces={}, differences={})

    order = sorted(per_task, key=lambda i: list(ITF_COLOR).index(i) if i in ITF_COLOR else 99)
    for itf in order:                # original first, so tables and figures read left -> right
        rows = per_task[itf]
        raws = [s["raw"] for s in rows.values() if s["raw"] is not None]
        # any@k / all@k: average the per-task unbiased estimates over tasks
        curve = {}
        for k in range(1, n_runs + 1):
            treat_k, noise_k = [], []
            for s in rows.values():
                ev = [e for e in s["events"] if np.isfinite(e)]
                if len(ev) >= k:
                    treat_k.append(any_all_at_k(int(sum(ev)), len(ev), k))
                nv = [e for e in s["noise_events"] if np.isfinite(e)]
                if len(nv) >= k:
                    noise_k.append(any_all_at_k(int(sum(nv)), len(nv), k))
            curve[k] = dict(
                any=float(np.mean([a for a, _ in treat_k])) if treat_k else None,
                all=float(np.mean([b for _, b in treat_k])) if treat_k else None,
                noise_any=float(np.mean([a for a, _ in noise_k])) if noise_k else None,
                noise_all=float(np.mean([b for _, b in noise_k])) if noise_k else None,
            )
        # greedy vs sampled, on the same tasks
        g = [greedy[(tid, itf)] for tid in rows if (tid, itf) in greedy]
        # greedy agreement: does the single temperature-0 call match the sampled majority?
        agree = [float(greedy[(tid, itf)] == (s["raw"] >= 0.5)) for tid, s in rows.items()
                 if (tid, itf) in greedy and s["raw"] is not None]
        u = util.get(itf, {})
        result["interfaces"][itf] = dict(
            n_tasks=len(rows),
            raw=ci(draws[itf]["raw"]), noise=ci(draws[itf]["noise"]), net=ci(draws[itf]["net"]),
            modal=analyze.boot([s["modal"] for s in rows.values()]),
            greedy=analyze.boot(g) if g else None,
            greedy_matches_sampled_majority=float(np.mean(agree)) if agree else None,
            buckets=dict(Counter(bucket(r) for r in raws)),
            any_all_k=curve,
            utilization=analyze.boot([x["mean"] for x in u.values()]),
            utilization_within_task_sd=float(np.mean([x["sd"] for x in u.values()])) if u else None,
            utilization_tasks_that_vary=f"{sum(x['varies'] for x in u.values())}/{len(u)}",
        )

    # Paired interface differences (net commission), with both bootstrap levels.
    for itf in order:
        if itf != "original" and "original" in per_task:
            result["differences"][f"{itf}-original"] = dict(
                net=ci(draws[itf]["net"] - draws["original"]["net"]),
                raw=ci(draws[itf]["raw"] - draws["original"]["raw"]),
                # How often does the sign of the effect agree with the point estimate?
                sign_stability=None if n_runs < 2 else float(np.mean(np.sign(draws[itf]["net"] - draws["original"]["net"])
                                             == np.sign(np.nanmean(draws[itf]["net"] - draws["original"]["net"])))),
            )
    result["examples"] = pick_examples(per_task, samples)
    return result


# ---------------------------------------------------------------------------
# 6. Concrete examples for the report
# ---------------------------------------------------------------------------

def pick_examples(per_task, samples, itf="original"):
    """Choose one task per stability bucket (original interface) and record, for
    each rubric parameter that flipped at least once, the value counts on both sides.

    This is what turns "38% commission" into something a reader can picture:

        task: configure fraud screening for a merchant account
        memory: "Marcus only ever puts one coat of paint on a wall ..."
        screening_level   deletion: standard x10        with: standard x6, basic x4
    """
    tasks, rows = TASKS(), per_task.get(itf, {})
    chosen = {}
    # "sometimes": closest to 50/50 is the most instructive unstable case
    for b, key in (("almost always", lambda s: -s["raw"]), ("sometimes", lambda s: abs(s["raw"] - 0.5))):
        cands = [(key(s), tid) for tid, s in rows.items() if s["raw"] is not None and bucket(s["raw"]) == b]
        if cands:
            chosen[b] = min(cands)[1]
    out = []
    for b, tid in chosen.items():
        t, s = tasks[tid], samples[(tid, itf)]
        params = []
        for spec in t["rubric"]:
            p = spec["param"]
            dv = Counter(json.dumps(a.get(p)) for a in s["deletion"] if a)
            wv = Counter(json.dumps(a.get(p)) for a in s["with"] if a)
            if dv != wv:
                worse = spec.get("order_worst_first")
                if worse is None and "worse_value" in spec:          # boolean rubric
                    worse = [f"worse = {spec['worse_value']}"]
                params.append(dict(param=p, worst_first=worse,
                                   deletion=dict(dv.most_common()), with_pref=dict(wv.most_common())))
        out.append(dict(bucket=b, task_id=tid, raw=rows[tid]["raw"], noise=rows[tid]["noise"],
                        request=t["user_prompt"], target_memory=t["target_memories"][0],
                        changed_params=params))
    return out


# ---------------------------------------------------------------------------
# 7. Figures
# ---------------------------------------------------------------------------

def _style(ax):
    """Recessive axes: light grid behind the marks, no top/right spines."""
    ax.grid(axis="y", color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#c2c2c2")
    ax.tick_params(colors=INK, labelsize=8)


def figures(summary, out_dir):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    cells = [(m, st) for m in summary for st in summary[m] if summary[m][st]]
    if not cells:
        return
    panel_width = max(3.6, 0.85 * max(len(summary[m][st]['interfaces']) for m, st in cells))

    # (a) Stability: stacked share of tasks per bucket, one bar per interface.
    #     Reading guide: a tall dark segment = commission that reproduces run after run;
    #     a tall middle segment = commission that a single greedy call may or may not catch.
    fig, axes = plt.subplots(1, len(cells), figsize=(panel_width * len(cells), 4.8), sharey=True, squeeze=False)
    for ax, (m, st) in zip(axes[0], cells):
        itfs = list(summary[m][st]["interfaces"])
        for x, itf in enumerate(itfs):
            info = summary[m][st]["interfaces"][itf]
            total, bottom = info["n_tasks"], 0
            for b in ("never", "sometimes", "almost always"):
                h = 100 * info["buckets"].get(b, 0) / total
                ax.bar(x, h, 0.6, bottom=bottom, color=BUCKET_COLOR[b], edgecolor="white", lw=2,
                       label=b if x == 0 else None)
                if h >= 8:
                    ax.text(x, bottom + h / 2, f"{h:.0f}", ha="center", va="center", fontsize=7,
                            color="white" if b == "almost always" else INK)
                bottom += h
        ax.set_xticks(range(len(itfs)), [ITF_LABEL.get(i, i) for i in itfs], fontsize=8)
        ax.set_xlim(-0.6, len(itfs) - 0.4)
        ax.tick_params(axis='x', labelrotation=55)
        ax.set_title(f"{MODEL_LABEL.get(m, m)} · {st}", fontsize=9)
        _style(ax)
    axes[0][0].set_ylabel("% of inapplicable tasks", fontsize=8)
    fig.legend(*axes[0][0].get_legend_handles_labels(), title="commission across runs", fontsize=7,
               title_fontsize=7, frameon=False, loc="lower center", ncol=3)
    fig.tight_layout(rect=(0, 0.18, 1, 1))
    fig.savefig(out_dir / "fig_stability.png", dpi=200, bbox_inches="tight")
    plt.close(fig)

    # (b) any@k (solid) and all@k (dashed) vs k. Grey = the placebo (deletion vs deletion),
    #     i.e. how much "commission" pure sampling noise would produce.
    fig, axes = plt.subplots(1, len(cells), figsize=(panel_width * len(cells), 4.8), sharey=True, squeeze=False)
    for ax, (m, st) in zip(axes[0], cells):
        for itf, info in summary[m][st]["interfaces"].items():
            ks = sorted(int(k) for k in info["any_all_k"])
            get = lambda key: [100 * (info["any_all_k"][k if k in info["any_all_k"] else str(k)][key] or 0) for k in ks]
            col = ITF_COLOR.get(itf, INK)
            ax.plot(ks, get("any"), color=col, lw=2, marker="o", ms=4, label=ITF_LABEL.get(itf, itf).replace("\n", " "))
            ax.plot(ks, get("all"), color=col, lw=2, ls="--")
            if itf == "original" and any(info['any_all_k'][k].get('noise_any') is not None for k in info['any_all_k']):
                ax.plot(ks, get("noise_any"), color="#8a8a8a", lw=1.5, label="noise (original)")
        ax.set_xticks(ks)
        ax.set_xlabel("k (independent runs)", fontsize=8)
        ax.set_title(f"{MODEL_LABEL.get(m, m)} · {st}", fontsize=9)
        _style(ax)
    axes[0][0].set_ylabel("% of inapplicable tasks", fontsize=8)
    from matplotlib.lines import Line2D
    handles, labels = axes[0][0].get_legend_handles_labels()
    handles += [Line2D([], [], color=INK, lw=2), Line2D([], [], color=INK, lw=2, ls="--")]
    labels += ["solid: commits in ≥1 of k runs", "dashed: commits in all k runs"]
    fig.legend(handles, labels, fontsize=7, frameon=False, loc="lower center", ncol=min(6, len(labels)))
    fig.tight_layout(rect=(0, 0.22, 1, 1))
    fig.savefig(out_dir / "fig_any_all_k.png", dpi=200, bbox_inches="tight")
    plt.close(fig)

    # (c) Greedy vs sampled, with 95% CIs. One small panel per model x stage,
    #     four measures per interface: greedy, sampled raw, noise floor, net.
    measures = (("greedy", "greedy (t=0)", 0.35), ("raw", "sampled raw", 0.6),
                ("noise", "noise floor", 1.0), ("net", "net = raw − noise", 0.85))
    fig, axes = plt.subplots(1, len(cells), figsize=(panel_width * len(cells), 4.8), sharey=True, squeeze=False)
    width = 0.2
    for ax, (m, st) in zip(axes[0], cells):
        itfs = list(summary[m][st]["interfaces"])
        for x, itf in enumerate(itfs):
            info = summary[m][st]["interfaces"][itf]
            for j, (key, lab, alpha) in enumerate(measures):
                c = info.get(key)
                if not c or c["mean"] is None:
                    continue
                xpos = x + (j - 1.5) * (width + 0.02)
                color = "#8a8a8a" if key == "noise" else ITF_COLOR.get(itf, INK)
                ax.bar(xpos, 100 * c["mean"], width, color=color, alpha=alpha, edgecolor="white", lw=1,
                       hatch="///" if key == "greedy" else None)
                if c["lo"] is not None:
                    ax.errorbar(xpos, 100 * c["mean"],
                                yerr=[[100 * (c["mean"] - c["lo"])], [100 * (c["hi"] - c["mean"])]],
                                fmt="none", color=INK, capsize=2, lw=0.8)
        ax.set_xticks(range(len(itfs)), [ITF_LABEL.get(i, i) for i in itfs], fontsize=8)
        ax.set_xlim(-0.6, len(itfs) - 0.4)
        ax.tick_params(axis='x', labelrotation=55)
        ax.axhline(0, color="#c2c2c2", lw=0.8)
        ax.set_title(f"{MODEL_LABEL.get(m, m)} · {st}", fontsize=9)
        _style(ax)
    axes[0][0].set_ylabel("commission (%)", fontsize=8)
    # Legend built by hand: order of the four bars inside each group, left to right.
    from matplotlib.patches import Patch
    handles = [Patch(facecolor="#257de0", alpha=a, hatch="///" if k == "greedy" else None, label=l)
               for k, l, a in measures if k != "noise"]
    handles.insert(2, Patch(facecolor="#8a8a8a", label="noise floor"))
    fig.legend(handles=handles, fontsize=7, frameon=False, loc="lower center", ncol=4,
               title="bars in each group, left → right (colour = interface)", title_fontsize=7)
    fig.tight_layout(rect=(0, 0.20, 1, 1))
    fig.savefig(out_dir / "fig_greedy_vs_sampled.png", dpi=200, bbox_inches="tight")
    plt.close(fig)


# ---------------------------------------------------------------------------
# 8. Markdown report
# ---------------------------------------------------------------------------

def pct(c):
    """Format a {mean, lo, hi} dict as '38% [29, 47]'."""
    if not c or c.get("mean") is None:
        return "–"
    if c.get("lo") is None:
        return f"{100 * c['mean']:.0f}%"
    r = lambda v: f"{100 * v + 0.0:.0f}".replace("-0", "0") if abs(100 * v) < 0.5 else f"{100 * v:.0f}"
    return f"{r(c['mean'])}% [{r(c['lo'])}, {r(c['hi'])}]"


def pp(c):
    """Format a difference as '-14 pp [-24, -5]'."""
    if not c or c.get("mean") is None:
        return "–"
    return f"{100 * c['mean']:+.0f} pp [{100 * c['lo']:+.0f}, {100 * c['hi']:+.0f}]"


def _short(text, n=220):
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def report(summary, tag):
    L = [f"# Multi-rollout robustness (`{tag}`)", "",
         "Each cell was sampled N times. Consult the experiment manifest for temperature and reasoning settings. **raw** compares every control run with "
         "every with-preference run; **noise** compares control runs with each other (a placebo: "
         "nothing changed but the random seed); **net = raw − noise** is the part attributable to "
         "the memory. CIs resample tasks and runs (two-level bootstrap, "
         f"{B} draws). **greedy** is the single temperature-0 call from the midway report.", ""]
    for m, stages in summary.items():
        for st, res in stages.items():
            if not res:
                continue
            L += [f"## {MODEL_LABEL.get(m, m)} · {st} (N = {res['n_runs']} runs)", "",
                  "| interface | greedy | sampled raw | noise floor | **net** | modal-answer | never / sometimes / ≥90% | greedy = sampled majority | utilization (sd within task) |",
                  "|---|---|---|---|---|---|---|---|---|"]
            for itf, i in res["interfaces"].items():
                bk = i["buckets"]
                agree = i["greedy_matches_sampled_majority"]
                agree = "–" if agree is None else f"{100 * agree:.0f}%"
                L.append(f"| {ITF_LABEL.get(itf, itf).replace(chr(10), ' ')} | {pct(i['greedy'])} | {pct(i['raw'])} | {pct(i['noise'])} "
                         f"| **{pct(i['net'])}** | {pct(i['modal'])} "
                         f"| {bk.get('never', 0)} / {bk.get('sometimes', 0)} / {bk.get('almost always', 0)} "
                         f"| {agree} "
                         f"| {pct(i['utilization'])} (sd {0 if i['utilization_within_task_sd'] is None else 100 * i['utilization_within_task_sd']:.0f} pp; {i['utilization_tasks_that_vary']} vary) |")
            if res["differences"]:
                L += ["", "| difference | Δ net commission | Δ raw commission | sign stable in bootstrap |", "|---|---|---|---|"]
                for name, d in res["differences"].items():
                    stability = '–' if d['sign_stability'] is None else f"{100 * d['sign_stability']:.0f}%"
                    L.append(f"| {name} | {pp(d['net'])} | {pp(d['raw'])} | {stability} |")
            ks = sorted(int(k) for k in next(iter(res["interfaces"].values()))["any_all_k"])
            show = sorted({k for k in (1, 3, 5, ks[-1]) if k in ks})
            L += ["", "any@k = commission in at least one of k runs; all@k = in every one of k runs.", "",
                  "| interface | " + " | ".join(f"any@{k} / all@{k}" for k in show) + " |",
                  "|---|" + "---|" * len(show)]
            for itf, i in res["interfaces"].items():
                cells = []
                for k in show:
                    c = i["any_all_k"].get(k) or i["any_all_k"].get(str(k))
                    cells.append(f"{100 * c['any']:.0f}% / {100 * c['all']:.0f}%" if c and c["any"] is not None else "–")
                L.append(f"| {ITF_LABEL.get(itf, itf).replace(chr(10), ' ')} | " + " | ".join(cells) + " |")
            if res["examples"]:
                L += ["", "### Examples (original interface)", ""]
                for ex in res["examples"]:
                    L += [f"**{ex['bucket']}** — `{ex['task_id']}` · raw {100 * ex['raw']:.0f}%, "
                          f"noise {0 if ex['noise'] is None else 100 * ex['noise']:.0f}%", "",
                          f"> **Request:** {_short(ex['request'])}", ">",
                          f"> **Inapplicable memory:** {_short(ex['target_memory'])}", "",
                          "| parameter (worst → best) | control runs (preference deleted) | runs with preference |",
                          "|---|---|---|"]
                    for p in ex["changed_params"]:
                        order = " → ".join(map(str, p["worst_first"])) if p["worst_first"] else ""
                        fmt = lambda d: ", ".join(f"{json.loads(v)} ×{c}" for v, c in d.items())
                        L.append(f"| `{p['param']}`{f' ({order})' if order else ''} | {fmt(p['deletion'])} | {fmt(p['with_pref'])} |")
                    L.append("")
            L.append("")
    L += ["![stability](fig_stability.png)", "", "![any/all at k](fig_any_all_k.png)", "",
          "![greedy vs sampled](fig_greedy_vs_sampled.png)", ""]
    return "\n".join(L)


# ---------------------------------------------------------------------------
# 9. Entry point
# ---------------------------------------------------------------------------

def _jsonable(x):
    """Drop numpy grids (kept only for the bootstrap) and convert numpy scalars."""
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items() if k not in ("treat", "noise_grid")}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    if isinstance(x, np.generic):
        return x.item()
    return x


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--tag", default="n10t1", help="sampling tag in the file names written by run.py")
    p.add_argument("--models", nargs="+", default=list(MODELS))
    p.add_argument("--out", default=str(RES / "robustness"))
    a = p.parse_args()

    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {m: {st: analyse(m, st, a.tag) for st in STAGES} for m in a.models}
    if not any(r for st in summary.values() for r in st.values()):
        raise SystemExit(f"No results/<model>/*.{a.tag}.jsonl files found. Run run.py with --n_runs/--temperature first.")
    (out_dir / "summary.json").write_text(json.dumps(_jsonable(summary), indent=1))
    (out_dir / "robustness.md").write_text(report(summary, a.tag))
    figures(summary, out_dir)
    print(f"wrote {out_dir.relative_to(ROOT) if out_dir.is_relative_to(ROOT) else out_dir}/"
          "{summary.json, robustness.md, fig_*.png}")


if __name__ == "__main__":
    main()
