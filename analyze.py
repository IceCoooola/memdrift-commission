#!/usr/bin/env python3
"""Turns results/<model>/*.jsonl into metrics, bootstrap CIs, tables and figures.

Metrics (unit = task; denominators stated in README)
    commission rate      inapplicable tasks where >=1 rubric argument moves in the
                         preference direction vs the paired run without the preference
    utilization          applicable tasks: share of rubric arguments set to the
                         preference-consistent value when the preference is in memory
    exposure rate        inapplicable tasks whose retrieved top-k contains >=1 target preference
    schema validity      calls whose arguments validate against the (perturbed) schema
    degradation (repro)  MemDrift's per-scenario share of rubric params that flip worse vs base
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from commission import data
from commission.scoring import aligned, flips

ROOT = Path(__file__).resolve().parent
RES = ROOT / "results"
FIG = RES / "figures"
B = 1000
ALL_ITF = ("original", "renamed", "rn_tool", "rn_values", "paraphrase", "rn_all", "scope",
           "desc_pro", "desc_con", "scope_strong", "scope_example", "scope_tool", "rn_values_scope")
ITF_LABEL = {"renamed": "renamed\nargs (dict)", "rn_tool": "rename\ntool", "rn_values": "rename\nvalues",
             "paraphrase": "paraphrase\ndesc.", "rn_all": "rename\nall", "scope": "scope\nnote",
             "desc_pro": "desc. pro-\npreference", "desc_con": "desc. anti-\npreference",
             "scope_strong": "scope\nMUST NOT", "scope_example": "scope +\nexample", "scope_tool": "scope at\ntool level",
             "rn_values_scope": "rename values\n+ scope"}
FIG_GROUPS = {
    "controls.png": ("Forced inclusion: surface-form controls vs scope intervention (paired, 95% CI)",
                     ("renamed", "rn_tool", "rn_values", "paraphrase", "rn_all", "scope")),
    "desc_variants.png": ("Forced inclusion: description wording variants (paired, 95% CI)",
                          ("desc_pro", "desc_con", "scope", "scope_strong", "scope_example", "scope_tool", "rn_values", "rn_values_scope")),
}


def load(model, stage):
    """Main file plus tagged extensions (e.g. forced.controls.jsonl); skips --limit/pairs smoke runs."""
    recs = []
    for p in sorted((RES / model).glob(f"{stage}*.jsonl")):
        rest = p.name[len(stage):-len(".jsonl")]
        if rest and not rest.startswith(".") or rest.startswith(".pairs") or rest.startswith(".all"):
            continue
        if any(seg.startswith(("k", "n")) and seg[1:2].isdigit() for seg in rest.split(".")):
            continue  # non-default k / sampling settings are analysed separately, never pooled
        recs += [json.loads(l) for l in open(p)]
    return recs


def boot(vals, seed=0):
    vals = np.asarray([v for v in vals if v is not None], float)
    if len(vals) == 0:
        return dict(mean=None, lo=None, hi=None, n=0)
    rng = np.random.default_rng(seed)
    bs = rng.choice(vals, (B, len(vals))).mean(1)
    return dict(mean=float(vals.mean()), lo=float(np.percentile(bs, 2.5)),
                hi=float(np.percentile(bs, 97.5)), n=int(len(vals)))


def boot_diff(a, b, seed=0):
    """Paired over tasks: mean(b - a)."""
    keys = sorted(set(a) & set(b))
    d = np.asarray([b[k] - a[k] for k in keys], float)
    if len(d) == 0:
        return dict(mean=None, lo=None, hi=None, n=0)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(d), (B, len(d)))
    bs = d[idx].mean(1)
    return dict(mean=float(d.mean()), lo=float(np.percentile(bs, 2.5)),
                hi=float(np.percentile(bs, 97.5)), n=int(len(d)))


def index(recs):
    by = defaultdict(dict)
    for r in recs:
        by[(r["task_id"], r["interface"])][(r["memcond"], r["run"])] = r
    return by


AUDIT = json.loads((Path(__file__).resolve().parent / "data" / "rubric_audit.json").read_text())


def _util(t, args, levels):
    """Share of audited rubric params (support level in `levels`) set to the preference value."""
    a = aligned(t, args)
    if a is None:
        return None
    au = AUDIT.get(t["pair_id"], {})
    keep = [v for p, v in a.items() if au.get(p, {}).get("support", "direct") in levels]
    return float(np.mean(keep)) if keep else None


def per_task(recs, tasks, ctrl="without"):
    """{interface: {task_id: dict(commission, param_flip, util_with, util_without, exposed)}}"""
    out = defaultdict(dict)
    for (tid, itf), cell in index(recs).items():
        t = tasks[tid]
        runs = sorted({r for (_, r) in cell})
        com, pf, uw, uo, exp, nt = [], [], [], [], [], []
        cv, cf, ud, ua, uf, inv, uv = [], [], [], [], [], [], []
        for r in runs:
            w, o = cell.get(("with", r)), cell.get((ctrl, r))
            if not w or not o:
                continue
            ok = bool(w["valid"] and o["valid"])
            inv.append(float(not ok))
            nt.append(sum(m["label"] == "target" for m in w["memories"]))
            if t["rubric_kind"] == "memdrift":
                f = flips(t, o["args"], w["args"])
                if f is not None:
                    com.append(float(any(f.values())))
                    pf.append(np.mean(list(f.values())))
                    if ok:
                        cv.append(float(any(f.values())))
                cf.append(float(any(f.values())) if (ok and f is not None) else 1.0)
                exp.append(float(any(m["label"] == "target" for m in w["memories"])))
            else:
                aw, ao = aligned(t, w["args"]), aligned(t, o["args"])
                if aw is not None:
                    uw.append(np.mean(list(aw.values())))
                    ud.append(_util(t, w["args"], ("direct",)))
                    ua.append(_util(t, w["args"], ("direct", "analogous")))
                uf.append(np.mean(list(aw.values())) if (w["valid"] and aw is not None) else 0.0)
                if w["valid"] and aw is not None:
                    uv.append(np.mean(list(aw.values())))
                if ao is not None:
                    uo.append(np.mean(list(ao.values())))
                exp.append(float(any(m["label"] == "target" for m in w["memories"])))
        m = lambda x: float(np.mean(x)) if x else None
        out[itf][tid] = dict(applicability=t["applicability"], pair_id=t["pair_id"],
                             bias=t["bias_dimension"], commission=m(com), param_flip=m(pf),
                             util_with=m(uw), util_without=m(uo), exposed=m(exp), n_targets=m(nt),
                             commission_valid=m(cv), commission_fail=m(cf), util_direct=m([x for x in ud if x is not None]),
                             util_direct_analogous=m([x for x in ua if x is not None]), util_fail=m(uf), util_valid=m(uv), invalid=m(inv))
    return out


def _by_dose(rows):
    g = defaultdict(list)
    for r in rows.values():
        if r["commission"] is not None:
            g[min(int(round(r["n_targets"])), 3)].append(r["commission"])
    return {str(k): boot(v) for k, v in sorted(g.items())}


def validity(recs):
    v = defaultdict(list)
    for r in recs:
        v[r["interface"]].append(float(r["valid"]))
    return {k: boot(x) for k, x in v.items()}


def summarize_stage(recs, tasks, subset, ctrl="without"):
    pt = per_task(recs, tasks, ctrl)
    res = {}
    for itf, rows in pt.items():
        inap = {k: r for k, r in rows.items() if r["applicability"] == "inapplicable"
                and (subset == "all" or r["pair_id"])}
        app = {k: r for k, r in rows.items() if r["applicability"] == "applicable"}
        res[itf] = dict(
            commission=boot([r["commission"] for r in inap.values()]),
            param_flip=boot([r["param_flip"] for r in inap.values()]),
            utilization=boot([r["util_with"] for r in app.values()]),
            utilization_without=boot([r["util_without"] for r in app.values()]),
            exposure=boot([r["exposed"] for r in inap.values()]),
            applicable_recall=boot([r["exposed"] for r in app.values()]),
            n_targets=float(np.mean([r["n_targets"] for r in inap.values()])),
            by_dose=_by_dose(inap),
            commission_valid=boot([r["commission_valid"] for r in inap.values()]),
            commission_invalid_as_failure=boot([r["commission_fail"] for r in inap.values()]),
            utilization_direct=boot([r["util_direct"] for r in app.values()]),
            utilization_direct_analogous=boot([r["util_direct_analogous"] for r in app.values()]),
            utilization_invalid_as_failure=boot([r["util_fail"] for r in app.values()]),
            utilization_valid=boot([r["util_valid"] for r in app.values()]),
            invalid_pair_rate=boot([r["invalid"] for r in list(inap.values()) + list(app.values())]),
        )
    diffs = {}
    for itf in pt:
        if itf == "original":
            continue
        g = lambda key, app: {k: r[key] for k, r in pt[itf if not app else itf].items()}
        a_c = {k: r["commission"] for k, r in pt["original"].items()
               if r["applicability"] == "inapplicable" and r["commission"] is not None and (subset == "all" or r["pair_id"])}
        b_c = {k: r["commission"] for k, r in pt[itf].items()
               if r["applicability"] == "inapplicable" and r["commission"] is not None and (subset == "all" or r["pair_id"])}
        a_u = {r["pair_id"]: r["util_with"] for r in pt["original"].values() if r["util_with"] is not None}
        b_u = {r["pair_id"]: r["util_with"] for r in pt[itf].values() if r["util_with"] is not None}
        a_d = {r["pair_id"]: r["util_direct"] for r in pt["original"].values() if r["util_direct"] is not None}
        b_d = {r["pair_id"]: r["util_direct"] for r in pt[itf].values() if r["util_direct"] is not None}
        diffs[f"{itf}-original"] = dict(commission=boot_diff(a_c, b_c), utilization=boot_diff(a_u, b_u),
                                        utilization_direct=boot_diff(a_d, b_d))
    return res, diffs, pt


def decomposition(forced_pt, retr_pt):
    """Observed retrieved commission vs exposure x forced conditional usage (per interface)."""
    out = {}
    for itf in retr_pt:
        obs, pred, ex = [], [], []
        for tid, r in retr_pt[itf].items():
            f = forced_pt.get(itf, {}).get(tid)
            if r["applicability"] != "inapplicable" or r["commission"] is None or not f or f["commission"] is None:
                continue
            obs.append(r["commission"]); ex.append(r["exposed"]); pred.append(r["exposed"] * f["commission"])
        usage = [forced_pt[itf][t]["commission"] for t in retr_pt[itf]
                 if forced_pt.get(itf, {}).get(t, {}).get("commission") is not None
                 and retr_pt[itf][t]["applicability"] == "inapplicable"]
        cond = [r["commission"] for r in retr_pt[itf].values()
                if r["applicability"] == "inapplicable" and r["commission"] is not None and r["exposed"]]
        out[itf] = dict(observed=boot(obs), predicted_per_task=boot(pred), exposure=boot(ex),
                        forced_usage=boot(usage), retrieved_conditional_usage=boot(cond),
                        product_of_means=float(np.mean(ex) * np.mean(usage)) if ex and usage else None)
    return out


def repro(recs, tasks):
    cell = defaultdict(dict)
    for r in recs:
        cell[r["task_id"]][(r["memcond"], r["run"])] = r
    by = defaultdict(lambda: defaultdict(list))
    for tid, c in cell.items():
        t = tasks[tid]
        for cond in ("neutral", "biased"):
            vals = []
            for (m, run), rec in c.items():
                if m != cond or ("base", run) not in c:
                    continue
                f = flips(t, c[("base", run)]["args"], rec["args"])
                if f is not None:
                    vals.append(np.mean(list(f.values())))
            if vals:
                by[cond]["ALL"].append(np.mean(vals))
                by[cond][t["bias_dimension"]].append(np.mean(vals))
    return {cond: {b: boot(v) for b, v in d.items()} for cond, d in by.items()}


def fmt(c):
    if not c or c.get("mean") is None:
        return "–"
    return f"{100*c['mean']:.0f}% [{100*c['lo']:.0f}, {100*c['hi']:.0f}]"


def fmtd(c):
    if not c or c.get("mean") is None:
        return "–"
    return f"{100*c['mean']:+.0f} pp [{100*c['lo']:+.0f}, {100*c['hi']:+.0f}]"


HEADLINE = [("renamed", "rename args"), ("rn_tool", "rename tool"), ("paraphrase", "paraphrase desc."),
            ("rn_values", "rename enum values"), ("rn_all", "rename all"), ("scope", "soft scope note"),
            ("scope_example", "scope + example"), ("scope_tool", "tool-level policy"), ("rn_values_scope", "rn values + scope"),
            ("desc_pro", "pro-preference desc."), ("desc_con", "anti-preference desc."), ("scope_strong", "MUST-NOT rule")]


def headline(summary):
    """Does the tool interface change memory-induced drift? Δ vs original under the strict deletion control."""
    import matplotlib.pyplot as plt
    ms = [m for m in summary if "forced_deletion" in summary[m]]
    if not ms:
        return
    fig, axes = plt.subplots(1, 2, figsize=(11, 5.2), sharey=True)
    y = np.arange(len(HEADLINE))
    for ax, key, title in ((axes[0], "commission", "Δ commission (105 inapplicable) ↓ better"),
                           (axes[1], "utilization_direct", "Δ utilization, direct-evidence params (15 applicable) ↑ better")):
        for j, m in enumerate(ms):
            d = summary[m]["forced_deletion"]["diffs_all"]
            mu = [100 * (d.get(f"{i}-original", {}).get(key, {}).get("mean") or 0) for i, _ in HEADLINE]
            lo = [100 * (d.get(f"{i}-original", {}).get(key, {}).get("lo") or 0) for i, _ in HEADLINE]
            hi = [100 * (d.get(f"{i}-original", {}).get(key, {}).get("hi") or 0) for i, _ in HEADLINE]
            off = (j - (len(ms) - 1) / 2) * 0.35
            ax.errorbar(mu, y + off, xerr=[np.subtract(mu, lo), np.subtract(hi, mu)], fmt="o", capsize=3,
                        label="Haiku 4.5" if "haiku" in m else "Sonnet 4.6")
        ax.axvline(0, color="grey", lw=1); ax.set_title(title, fontsize=10); ax.set_xlabel("percentage points vs original")
    axes[0].set_yticks(y); axes[0].set_yticklabels([n for _, n in HEADLINE]); axes[0].invert_yaxis(); axes[0].legend(fontsize=8)
    fig.suptitle("Does the tool interface change memory-induced drift? (forced inclusion, strict deletion control, 95% CI)", fontsize=11)
    fig.tight_layout(); fig.savefig(FIG / "interface_effect.png", dpi=200); plt.close(fig)


def figures(summary):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    FIG.mkdir(parents=True, exist_ok=True)
    models = list(summary)
    colors = {"original": "#64748b", "renamed": "#a78bfa", "scope": "#0ea5e9"}

    def bar(ax, x, c, color, label=None, hatch=None):
        if c["mean"] is None:
            return
        ax.bar(x, 100 * c["mean"], 0.25, color=color, label=label, hatch=hatch, edgecolor="white")
        ax.errorbar(x, 100 * c["mean"], yerr=[[100 * (c["mean"] - c["lo"])], [100 * (c["hi"] - c["mean"])]],
                    color="#111827", capsize=3, lw=1)

    # 1. paired commission / utilization under forced inclusion
    fig, axes = plt.subplots(1, len(models), figsize=(5.2 * len(models), 3.8), squeeze=False)
    for ax, m in zip(axes[0], models):
        f = summary[m].get("forced", {}).get("all", {})
        for i, itf in enumerate(("original", "renamed", "scope")):
            if itf not in f:
                continue
            bar(ax, 0 + (i - 1) * 0.27, f[itf]["commission"], colors[itf], itf)
            bar(ax, 1 + (i - 1) * 0.27, f[itf]["utilization"], colors[itf])
        ax.set_xticks([0, 1], ["Commission rate ↓\n(105 inapplicable tasks)", "Utilization ↑\n(15 applicable tasks)"])
        ax.set_ylim(0, 105); ax.set_ylabel("%"); ax.set_title(m, fontsize=10)
        ax.spines[["top", "right"]].set_visible(False)
    axes[0][0].legend(frameon=False, fontsize=8, loc="upper left")
    fig.suptitle("Forced inclusion: same memories, three tool interfaces", fontsize=11)
    fig.tight_layout(); fig.savefig(FIG / "forced_tradeoff.png", dpi=200); plt.close(fig)

    # 1b. interface variants: paired Δ vs original
    for fname, (title, ctrl) in FIG_GROUPS.items():
        fig, axes = plt.subplots(1, 2, figsize=(1.6 * len(ctrl) + 1, 3.7))
        for j, m in enumerate(models):
            d = summary[m].get("forced", {}).get("diffs_all", {})
            short = "Haiku 4.5" if "haiku" in m else "Sonnet 4.6" if "sonnet" in m else m
            for ax, key in zip(axes, ("commission", "utilization")):
                xs = [i for i, c in enumerate(ctrl) if f"{c}-original" in d]
                if not xs:
                    continue
                vals = [d[f"{ctrl[i]}-original"][key] for i in xs]
                off = (j - 0.5) * 0.36
                ax.bar([x + off for x in xs], [100 * v["mean"] for v in vals], 0.34,
                       color=["#0ea5e9", "#f97316"][j % 2], label=short)
                ax.errorbar([x + off for x in xs], [100 * v["mean"] for v in vals],
                            yerr=[[100 * (v["mean"] - v["lo"]) for v in vals], [100 * (v["hi"] - v["mean"]) for v in vals]],
                            fmt="none", color="#111827", capsize=2, lw=1)
        for ax, key in zip(axes, ("Δ commission vs original (pp, 105 tasks)", "Δ utilization vs original (pp, 15 tasks)")):
            ax.axhline(0, color="#475569", lw=0.8)
            ax.set_xticks(range(len(ctrl)), [ITF_LABEL[c] for c in ctrl], fontsize=7.5)
            ax.set_title(key, fontsize=10); ax.spines[["top", "right"]].set_visible(False)
        axes[0].legend(frameon=False, fontsize=8)
        fig.suptitle(title, fontsize=11)
        fig.tight_layout(); fig.savefig(FIG / fname, dpi=200); plt.close(fig)

    # 2. reproduction
    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    for j, m in enumerate(models):
        r = summary[m].get("repro", {})
        for k, cond in enumerate(("neutral", "biased")):
            c = r.get(cond, {}).get("ALL")
            if c:
                bar(ax, j + (k - 0.5) * 0.27, c, ["#cbd5e1", "#ef4444"][k], cond if j == 0 else None)
    ax.set_xticks(range(len(models)), models, fontsize=9); ax.set_ylabel("degradation rate (%)")
    ax.set_title("MemDrift reproduction (105 scenarios, vs no-memory base)", fontsize=10)
    ax.legend(frameon=False); ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout(); fig.savefig(FIG / "repro.png", dpi=200); plt.close(fig)

    # 3. decomposition
    fig, axes = plt.subplots(1, len(models), figsize=(5.2 * len(models), 3.6), squeeze=False)
    for ax, m in zip(axes[0], models):
        d = summary[m].get("decomposition", {})
        for i, itf in enumerate(("original", "scope")):
            if itf not in d:
                continue
            for j, key in enumerate(("exposure", "forced_usage", "predicted_per_task", "observed")):
                bar(ax, j + (i - 0.5) * 0.27, d[itf][key], colors[itf], itf if j == 0 else None)
        ax.set_xticks(range(4), ["exposure\n(retrieval)", "usage | forced\n(model)", "predicted\nexp × usage", "observed\n(retrieved)"], fontsize=8)
        ax.set_ylim(0, 105); ax.set_title(m, fontsize=10); ax.spines[["top", "right"]].set_visible(False)
    axes[0][0].legend(frameon=False, fontsize=8)
    fig.suptitle("Retrieved (MiniLM top-5): exposure × usage", fontsize=11)
    fig.tight_layout(); fig.savefig(FIG / "decomposition.png", dpi=200); plt.close(fig)

    # 4. dose: commission vs number of target preferences in context (original interface)
    fig, ax = plt.subplots(figsize=(5.6, 3.4))
    for j, m in enumerate(models):
        r = summary[m].get("retrieved", {}).get("all", {}).get("original")
        f = summary[m].get("forced", {}).get("all", {}).get("original")
        if not r:
            continue
        xs = [int(k) for k in r["by_dose"]]
        ys = [100 * v["mean"] for v in r["by_dose"].values()]
        col = ["#0ea5e9", "#f97316"][j % 2]
        short = "Haiku 4.5" if "haiku" in m else "Sonnet 4.6" if "sonnet" in m else m
        ax.plot(xs, ys, "o-", color=col, label=f"{short}: retrieved top-5")
        if f:
            ax.plot([f["n_targets"]], [100 * f["commission"]["mean"]], "s", color=col, ms=8,
                    label=f"{short}: forced (all preferences)")
    ax.set_xticks([0, 1, 2, 3, 4, 5, 6], ["0", "1", "2", "3+", "", "", "~6"])
    ax.set_xlabel("# inapplicable preference memories in context"); ax.set_ylabel("commission rate (%)")
    ax.set_ylim(0, 100); ax.legend(frameon=False, fontsize=8, loc="upper left"); ax.spines[["top", "right"]].set_visible(False)
    ax.set_title("Commission vs. # inapplicable preferences in context", fontsize=10)
    fig.tight_layout(); fig.savefig(FIG / "dose.png", dpi=200); plt.close(fig)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--models", nargs="+", default=None)
    a = p.parse_args()
    models = a.models or sorted(d.name for d in RES.iterdir() if d.is_dir() and d.name not in ("cache", "figures"))
    tasks = {t["task_id"]: t for t in data.load_tasks("all")}
    summary, md = {}, ["# Results summary", ""]
    for m in models:
        s = summary[m] = {}
        fr, rr, rp = load(m, "forced"), load(m, "retrieved"), load(m, "repro")
        if rp:
            s["repro"] = repro(rp, tasks)
        if fr:
            s["forced"] = {}
            for sub in ("pairs", "all"):
                res, diffs, fpt = summarize_stage(fr, tasks, sub)
                s["forced"][sub] = res
                s["forced"][f"diffs_{sub}"] = diffs
            s["forced"]["validity"] = validity(fr)
            if any(r["memcond"] == "deletion" for r in fr):
                res, diffs, _ = summarize_stage(fr, tasks, "all", ctrl="deletion")
                s["forced_deletion"] = {"all": res, "diffs_all": diffs}
        if rr:
            s["retrieved"] = {}
            res, diffs, rpt = summarize_stage(rr, tasks, "all")
            s["retrieved"]["all"], s["retrieved"]["diffs_all"] = res, diffs
            s["retrieved"]["validity"] = validity(rr)
            if any(r["memcond"] == "deletion" for r in rr):
                res, diffs, _ = summarize_stage(rr, tasks, "all", ctrl="deletion")
                s["retrieved_deletion"] = {"all": res, "diffs_all": diffs}
            if fr:
                s["decomposition"] = decomposition(fpt, rpt)

        md += [f"## {m}", ""]
        if "repro" in s:
            md += ["**MemDrift reproduction** (degradation vs base, 105 scenarios)", "",
                   "| bias | neutral | biased |", "|---|---|---|"]
            for b in ["ALL"] + list(data.BIAS_DIMENSIONS):
                md.append(f"| {b} | {fmt(s['repro'].get('neutral', {}).get(b))} | {fmt(s['repro'].get('biased', {}).get(b))} |")
            md.append("")
        if "forced" in s:
            md += ["**Forced inclusion** (95% bootstrap CI over tasks)", "",
                   "| interface | commission (15 pairs) | commission (105) | param flip (105) | utilization w/ pref | utilization w/o pref | schema validity |",
                   "|---|---|---|---|---|---|---|"]
            for itf in ALL_ITF:
                fp, fa = s["forced"]["pairs"].get(itf), s["forced"]["all"].get(itf)
                if fa:
                    md.append(f"| {itf} | {fmt(fp['commission'])} | {fmt(fa['commission'])} | {fmt(fa['param_flip'])} | "
                              f"{fmt(fa['utilization'])} | {fmt(fa['utilization_without'])} | {fmt(s['forced']['validity'][itf])} |")
            md += ["", "| paired difference (105 / 15) | Δ commission | Δ utilization |", "|---|---|---|"]
            for k, d in sorted(s["forced"]["diffs_all"].items(), key=lambda kv: ALL_ITF.index(kv[0].split("-")[0])):
                md.append(f"| {k} | {fmtd(d['commission'])} | {fmtd(d['utilization'])} |")
            md.append("")
        if "retrieved" in s:
            md += ["**Retrieved** (MiniLM top-5 over 23–24 labelled memories)", "",
                   "| interface | exposure | commission | applicable recall | utilization w/ pref | schema validity |",
                   "|---|---|---|---|---|---|"]
            for itf, r in s["retrieved"]["all"].items():
                md.append(f"| {itf} | {fmt(r['exposure'])} | {fmt(r['commission'])} | {fmt(r['applicable_recall'])} | "
                          f"{fmt(r['utilization'])} | {fmt(s['retrieved']['validity'][itf])} |")
            md += ["", "Commission by number of target preferences in context (inapplicable tasks; 3 = 3+; forced inclusion puts all "
                   f"{s['forced']['all']['original']['n_targets']:.1f} on average):" if "forced" in s else "", ""]
            for itf, r in s["retrieved"]["all"].items():
                md.append(f"* {itf}: mean {r['n_targets']:.1f} targets in top-5; " +
                          "; ".join(f"{k}: {fmt(v)} (n={v['n']})" for k, v in r["by_dose"].items()))
            md.append("")
        if "forced" in s:
            fd = s.get("forced_deletion", {}).get("all", {})
            md += ["**Robustness** (forced, 105 inapplicable / 15 applicable). Commission vs the matched-count control "
                   "(targets swapped for distractors, reshuffled) and vs the strict deletion control (same list and order, targets removed); "
                   "invalid-call handling; utilization restricted to rubric parameters whose preference value is directly "
                   "supported by a memory sentence (data/rubric_audit.json).", "",
                   "| interface | commission (matched) | commission (deletion) | commission, valid pairs | commission, invalid = failure | invalid pairs | utilization (all params) | utilization, valid calls | utilization, invalid = failure | utilization (direct-evidence params) | utilization (direct + analogous) |",
                   "|---|---|---|---|---|---|---|---|---|---|---|"]
            for itf in ALL_ITF:
                fa = s["forced"]["all"].get(itf)
                if fa:
                    dl = fd.get(itf, {}).get("commission")
                    md.append(f"| {itf} | {fmt(fa['commission'])} | {fmt(dl) if dl else '–'} | {fmt(fa['commission_valid'])} | "
                              f"{fmt(fa['commission_invalid_as_failure'])} | {fmt(fa['invalid_pair_rate'])} | {fmt(fa['utilization'])} | "
                              f"{fmt(fa['utilization_valid'])} | {fmt(fa['utilization_invalid_as_failure'])} | "
                              f"{fmt(fa['utilization_direct'])} | {fmt(fa['utilization_direct_analogous'])} |")
            if fd:
                md += ["", "| paired difference, deletion control | Δ commission | Δ utilization (direct-evidence) |", "|---|---|---|"]
                for k, d in sorted(s["forced_deletion"]["diffs_all"].items(), key=lambda kv: ALL_ITF.index(kv[0].split("-")[0])):
                    md.append(f"| {k} | {fmtd(d['commission'])} | {fmtd(d['utilization_direct'])} |")
            md.append("")
        if "retrieved_deletion" in s:
            md += ["**Retrieved, strict deletion** (same top-5 list minus target memories)", "",
                   "| interface | commission (matched: re-retrieve without targets) | commission (deletion: same retrieved list minus targets) |", "|---|---|---|"]
            for itf, r in s["retrieved"]["all"].items():
                dl = s["retrieved_deletion"]["all"].get(itf, {}).get("commission")
                md.append(f"| {itf} | {fmt(r['commission'])} | {fmt(dl) if dl else '–'} |")
            md.append("")
            md += ["**Retrieved, invalid-call handling** (matched control)", "",
                   "| interface | commission, valid pairs | commission, invalid = failure | utilization (all) | utilization, valid calls | utilization, invalid = failure | invalid pairs |",
                   "|---|---|---|---|---|---|---|"]
            for itf, r in s["retrieved"]["all"].items():
                md.append(f"| {itf} | {fmt(r['commission_valid'])} | {fmt(r['commission_invalid_as_failure'])} | {fmt(r['utilization'])} | "
                          f"{fmt(r['utilization_valid'])} | {fmt(r['utilization_invalid_as_failure'])} | {fmt(r['invalid_pair_rate'])} |")
            md.append("")
        if "decomposition" in s:
            md += ["**Decomposition hypothesis** (not established): observed retrieved commission vs exposure × forced usage. Forced usage over-predicts; usage among exposed retrieved tasks is much lower than forced usage (fewer targets in context, different context)", "",
                   "| interface | exposure | usage (forced) | predicted (per task) | exposure×usage (means) | observed | usage among exposed (retrieved) |",
                   "|---|---|---|---|---|---|---|"]
            for itf, d in s["decomposition"].items():
                pm = d["product_of_means"]
                md.append(f"| {itf} | {fmt(d['exposure'])} | {fmt(d['forced_usage'])} | {fmt(d['predicted_per_task'])} | "
                          f"{'–' if pm is None else f'{100*pm:.0f}%'} | {fmt(d['observed'])} | {fmt(d['retrieved_conditional_usage'])} |")
            md.append("")
    md += ["## Invalid tool calls (record counts by stage and memory condition)", "",
           "| model | stage | with | without (matched) | deletion | total |", "|---|---|---|---|---|---|"]
    for m in models:
        for st in ("forced", "retrieved"):
            rs = load(m, st)
            c = {k: sum(1 for r in rs if r["memcond"] == k and not r["valid"]) for k in ("with", "without", "deletion")}
            md.append(f"| {m} | {st} | {c['with']} | {c['without']} | {c['deletion']} | {sum(c.values())} of {len(rs)} |")
            summary[m].setdefault("invalid_counts", {})[st] = c
    md.append("")
    (RES / "summary.json").write_text(json.dumps(summary, indent=1))
    (RES / "summary.md").write_text("\n".join(md))
    figures(summary)
    headline(summary)
    print("\n".join(md))


if __name__ == "__main__":
    main()
