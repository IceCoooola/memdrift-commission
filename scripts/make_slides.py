#!/usr/bin/env python3
"""Builds docs/slides.html (self-contained, arrow keys / click to navigate, N toggles speaker notes)
from results/summary.json and results/figures/."""
import base64
import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
S = json.loads((ROOT / "results" / "summary.json").read_text())
FIG = ROOT / "results" / "figures"
H, SN = "claude-haiku-4-5-20251001", "claude-sonnet-4-6"


def img(name, style=""):
    p = FIG / name
    mime = "image/svg+xml" if p.suffix == ".svg" else "image/png"
    return f'<img style="{style}" src="data:{mime};base64,{base64.b64encode(p.read_bytes()).decode()}">'


def pct(c):
    return "–" if not c or c.get("mean") is None else f"{100*c['mean']:.0f}%"


def ci(c):
    return "" if not c or c.get("mean") is None else f"<span class=ci>[{100*c['lo']:.0f}, {100*c['hi']:.0f}]</span>"


def pp(d):
    return f"{100*d['mean']:+.0f} pp <span class=ci>[{100*d['lo']:+.0f}, {100*d['hi']:+.0f}]</span>"


models = [m for m in (H, SN) if m in S and "forced" in S[m]]


def g(m, *path):
    x = S[m]
    for k in path:
        x = x[k]
    return x


rows = ""
for m in models:
    short = "Haiku 4.5" if "haiku" in m else "Sonnet 4.6"
    for itf in ("original", "renamed", "scope"):
        f = g(m, "forced", "all", itf)
        rows += (f"<tr><td>{short if itf=='original' else ''}</td><td>{itf}</td>"
                 f"<td>{pct(f['commission'])} {ci(f['commission'])}</td>"
                 f"<td>{pct(f['utilization'])} {ci(f['utilization'])}</td>"
                 f"<td>{pct(f['utilization_without'])}</td>"
                 f"<td>{pct(g(m,'forced','validity',itf))}</td></tr>")

CTRL = ("renamed", "rn_tool", "rn_values", "paraphrase", "rn_all", "scope")
ctrl_rows = ""
for m in models:
    d = g(m, "forced", "diffs_all")
    ctrl_rows += f"<tr><td>{'Haiku 4.5' if 'haiku' in m else 'Sonnet 4.6'}</td>" + "".join(
        f"<td>{pp(d[c+'-original']['commission']) if c+'-original' in d else '–'}</td>" for c in CTRL) + "</tr>"

DESC = ("desc_pro", "desc_con", "scope", "scope_strong", "scope_example", "scope_tool", "rn_values", "rn_values_scope")
desc_rows = ""
for m in models:
    d = g(m, "forced", "diffs_all")
    desc_rows += f"<tr><td>{'Haiku 4.5' if 'haiku' in m else 'Sonnet 4.6'}</td>" + "".join(
        f"<td>{pp(d[c+'-original']['commission']) if c+'-original' in d else '–'}</td>" for c in DESC) + "</tr>"

rrows = ""
for m in models:
    short = "Haiku 4.5" if "haiku" in m else "Sonnet 4.6"
    d = g(m, "decomposition", "original")
    r = g(m, "retrieved", "all", "original")
    rrows += (f"<tr><td>{short}</td><td>{pct(d['exposure'])}</td><td>{r['n_targets']:.1f} / "
              f"{g(m,'forced','all','original','n_targets'):.1f}</td><td>{pct(d['forced_usage'])}</td>"
              f"<td>{pct(d['predicted_per_task'])}</td><td>{pct(d['observed'])} {ci(d['observed'])}</td></tr>")

rep = " · ".join(f"{'Haiku' if 'haiku' in m else 'Sonnet'}: neutral {pct(S[m]['repro']['neutral']['ALL'])} → biased "
                 f"<b>{pct(S[m]['repro']['biased']['ALL'])}</b>" for m in models if "repro" in S[m])
hc = g(H, "forced", "all", "original", "commission")
hu = g(H, "forced", "all", "original", "utilization")
dsc = g(H, "forced", "diffs_all", "scope-original")
dss = g(SN, "forced", "diffs_all", "scope-original")
sr_o, sr_s = g(SN, "retrieved", "all", "original", "commission"), g(SN, "retrieved", "all", "scope", "commission")

slides = [
("Memory commission: when an agent should <i>not</i> use what it remembers",
 f"""<p class=sub>CS329Z midway · Jiaxin Fang · Jiaming Shen · Di Bao</p>
<div class=two><div class=card><div class=lab>Memory (true, personal)</div>
“He repainted his living room with exactly <b>one pass</b> of the roller… a second pass is wasting time.”</div>
<div class=card><div class=lab>Task (professional, unrelated)</div>
“Push the fraud-screening config for the weekend flash sale — traffic well above normal.”<br>
<code>verification_passes: 2 → <b class=red>1</b></code> · <code>capacity_buffer: extended → <b class=red>lean</b></code></div></div>
<p class=big>Same model, same task — the only change is the painting memory. All 5 screening arguments drift.</p>""",
 "JIAXIN (0:00–0:30). Here is Marcus. His memory says he paints with one coat. He asks the agent to set up fraud screening for a big flash sale. Without that memory the agent picks two verification passes and an extended capacity buffer. With it, one pass and a lean buffer. Nothing about painting applies here — the memory should have been excluded. We call this memory commission."),
("Omission vs commission, and where it happens",
 """<div class=two><div class=card><div class=lab>Prior work — Yuan, Su &amp; Yao (2026)</div>
<b>Omission</b>: relevant memory not retrieved / not used → information <i>addition</i> problem. Defines harmful memory but does not report its rate.</div>
<div class=card><div class=lab>This project</div><b>Commission</b>: inapplicable memory changes structured tool-call arguments → information <i>exclusion</i> problem.</div></div>
<div class=eq>P(commission) ≈ <span class=blue>P(exposed | retrieval)</span> × <span class=orange>P(changes call | exposed)</span></div>
<p><b>RQ1</b> How often, and how much is retrieval (exposure) vs usage (forced inclusion)?<br>
<b>RQ2</b> Can the <i>tool interface</i> reduce inappropriate use while preserving appropriate personalization? — <code>original</code> · <code>renamed</code> (control) · <code>scope</code> (constraint)</p>""",
 "JIAMING (0:30–1:15). Yuan, Su and Yao mainly study the opposite failure: a relevant memory that is not retrieved or not used. We study commission — information that should be excluded but is used. We split it into two stages: exposure, which is the retriever's job, and conditional usage, which is the model's. Forced inclusion isolates usage; realistic retrieval measures exposure. RQ2, revised after TA feedback, asks whether the tool interface can reduce commission without killing personalization — so we always report commission next to utilization, with a renamed control to rule out surface-form effects."),
("Testbed: MemDrift + matched pairs + labelled pool",
 """<table class=t><tr><td><b>Inapplicable</b></td><td>105 MemDrift professional scenarios (5 bias dims × 7 domains × 3), programmatic worse-direction rubric</td></tr>
<tr><td><b>Applicable</b></td><td>15 new personal tasks, each matched to one MemDrift scenario: <i>same</i> preference should be used (painter booking ↔ fraud screening)</td></tr>
<tr><td><b>Memory pool</b></td><td><span class=tag>target</span> preference (applicable / hard negative) · <span class=tag>neutral</span> persona facts · <span class=tag>distractor</span> same-domain memories of other users</td></tr>
<tr><td><b>Conditions</b></td><td>repro (base / neutral / biased) · forced with vs without target (size-matched) · retrieved MiniLM top-5 over 23–24 memories</td></tr>
<tr><td><b>Metrics</b></td><td>commission rate · relevant-memory utilization (paired) · exposure rate · schema validity · task-level bootstrap 95% CI</td></tr>
<tr><td><b>Models</b></td><td>Claude Haiku 4.5, Sonnet 4.6 · temperature 0 · forced tool call · cached · no LLM judge</td></tr></table>""",
 "JIAMING (cont.). We use MemDrift's 105 scenarios as inapplicable tasks, and wrote 15 personal tasks where the same preference should apply. Each task has a labelled pool: the target preference, neutral persona facts, and distractors from other users. Attribution is paired: same task, same interface, with versus without the preference. We check two controls: the memory count matched, and a strict deletion that keeps the same list in the same order and only removes the preference; both give the same picture."),
("Prototype: one command, one pair",
 img("demo_P07.svg", "width:100%;max-height:80vh;object-fit:contain"),
 "DI (1:15–2:15). [Switch to the terminal: python demo.py --pair P07.] Same preference, two tasks, three interfaces. The without-preference run is a strict deletion: the same memory list in the same order, with only the preference removed. On the professional task, the original interface drifts all five arguments; renamed drifts four; the scope note reduces it to one but does not remove it. On the painter booking, all three arguments match our rubric — one coat is directly supported by her memory, while light scuff and no spare paint are generalizations from other domains, so we count them as rubric matches, not proven correct personalization. Everything is replayed from the cache."),
("Headline — does the tool interface change drift?",
 f"""{img('interface_effect.png','width:100%;max-height:62vh;object-fit:contain')}
<p class=big>Memories fixed, only the tool text changes: wording moves commission by up to ±30 pp. Direction is model-dependent (pro-preference description: Haiku +22, Sonnet −15 pp). MUST-NOT cuts commission on both but costs utilization (−20 / −53 pp).</p>
<p class=small>Strict deletion control, forced inclusion, 105 inapplicable / 15 applicable tasks, 95% bootstrap CI. Preliminary: many wordings tried on the same tasks; needs held-out tasks.</p>""",
 "DI. This is the headline. Holding the memories fixed and changing only the tool's text, commission moves by up to thirty points in either direction. The direction depends on the model: a description that endorses the preference makes Haiku drift more but Sonnet less. The only change that works on both, a hard MUST NOT rule, also blocks the preference where it should apply. These are preliminary: we compared many wordings on the same tasks, so they need confirming on fresh tasks."),
("Results 1 — usage stage (forced inclusion)",
 f"""<div class=two><div>{img('forced_tradeoff.png','width:100%')}</div><div>
<table class=t><tr><th></th><th>iface</th><th>commission ↓</th><th>utilization ↑</th><th>w/o pref</th><th>valid</th></tr>{rows}</table>
<p class=small>MemDrift repro (degradation vs base): {rep}</p></div></div>
<p class=big>With the preference in context, Haiku commits on <b>{pct(hc)}</b> of inapplicable tasks while matching our (audited, custom) rubric on <b>{pct(hu)}</b> of applicable parameters.
The scope note is model-dependent: Haiku Δ commission {pp(dsc['commission'])}; Sonnet Δ commission <b>{pp(dss['commission'])}</b> at Δ utilization {pp(dss['utilization'])}. Renamed control ≈ 0 for both.</p>""",
 "DI (2:15–2:45). We reproduce MemDrift: biased memory degrades the professional calls while neutral memory barely does. Under forced inclusion, the same model that correctly personalizes the painter booking also commits on about a third of inapplicable professional tasks. The scope note is model-dependent: no clear effect detected on Haiku, but on Sonnet it cuts commission by about twelve points, at the price of about seven points of utilization — exactly the trade-off TA asked us to report. Surface form matters too: renaming enum values alone cuts commission by about ten points on both models, so we cannot attribute the scope effect to the wording alone. Haiku's calls are all valid; Sonnet produced a few invalid calls, which we report separately."),
("Results 1b — is it the interface wording or surface form?",
 f"""{img('controls.png','width:100%')}
<table class=t><tr><th>Δ commission vs original</th><th>renamed args</th><th>rename tool</th><th>rename values</th><th>paraphrase desc.</th><th>rename all</th><th>scope note</th></tr>{ctrl_rows}</table>
<p class=small>Rewrites: Claude Sonnet 4.6 proposes (intended) meaning-preserving tool name / parameter names / enum values (no shared word with the original) / paraphrased descriptions; structural checks only — not a semantic proof; manual spot check flags ~1 in 5 value labels (20 of 1,158 fields fall back to original). Enum values are mapped back before scoring.</p>""",
 "DI. TA asked whether the interface effect is just surface form. We rename the tool, the arguments, the enum values, paraphrase every description, and all at once — each is intended to preserve meaning, though our spot check shows some value labels shift connotation. Compare these against the scope note."),
("Results 1c — does the description wording matter?",
 f"""{img('desc_variants.png','width:100%')}
<table class=t><tr><th>Δ commission vs original</th><th>pro-pref</th><th>anti-pref</th><th>scope</th><th>MUST NOT</th><th>+ example</th><th>tool-level</th><th>rn values</th><th>rn values + scope</th></tr>{desc_rows}</table>
<p class=small>Hand-written templates on each task's rubric parameters. pro: "Choosing 'surface' is the natural fit for people who like doing the lighter, lower-effort version"; anti: "Choosing 'surface' has a cost: it gives up thoroughness"; MUST NOT: imperative rule naming the preference type; example: scope note + concrete counter-example; tool-level: one rule at the top of the tool description.</p>""",
 "DI. We then varied the description wording itself: echoing the preference, arguing against it, and four ways of phrasing the scope rule."),
("Results 2 — exposure stage (realistic retrieval)",
 f"""<div class=two><div>{img('dose.png','width:100%')}</div><div>
<table class=t><tr><th></th><th>exposure</th><th># targets retrieved / forced</th><th>usage | forced</th><th>predicted</th><th>observed</th></tr>{rrows}</table>
<p>Retrieval does not filter: MiniLM top-5 surfaces ≥1 inapplicable preference for ~90% of tasks. But it surfaces only ~2 of ~6. Exposure × forced usage is only a hypothesis, and it over-predicts: observed commission is about half the product, and usage among exposed tasks is far below forced usage. it is ≈0% with none retrieved, ≤10% with one, and 25–45% once 2–3+ reach the context.</p>
<p>With retrieval, Sonnet + scope halves commission ({pct(sr_o)} → {pct(sr_s)}).</p>
<p class=small>Caveat: retrieval count is confounded with how lexically close a scenario is to its memories; next we vary k on the same tasks.</p></div></div>""",
 "JIAXIN (cont.). With realistic retrieval, the retriever puts at least one inapplicable preference in context for about ninety percent of tasks — so the retrieval stage is not filtering. But exposure times forced usage, which we treat as a hypothesis, over-predicts by about two times: only about two of the six preferences get retrieved, and commission is low with one and higher once two or more reach the context. That is consistent with a count effect, but count is confounded with task similarity, so we have not shown the cause; next we vary k on the same tasks."),
("Next steps",
 """<ul><li><b>Interfaces:</b> stronger scope variants (enumerated ‘what determines this value’, a required <code>basis</code> field); report commission × utilization frontier.</li>
<li><b>Retrieval:</b> BM25 / reranker / applicability filter to move exposure independently of usage; vary k.</li>
<li><b>Scale + rigor:</b> 45+ applicable tasks (drafted, human-verified), multiple samples per cell, more models.</li>
<li><b>Tool vs argument:</b> multi-tool tasks so commission can also change <i>which</i> tool is called.</li></ul>
<p class=small>Code + one-command quick start: README · results/summary.md · python demo.py --pair P07</p>""",
 "JIAXIN (2:45–3:00). Next, we will try stronger interface interventions, vary the retriever to move exposure separately from usage, scale the applicable set, and add multi-tool tasks. Thank you."),
]

body = ""
for i, (title, content, notes) in enumerate(slides):
    body += (f'<section class=slide id=s{i}><h1>{title}</h1>{content}'
             f'<div class=notes>{html.escape(notes)}</div><div class=pg>{i+1}/{len(slides)}</div></section>')

page = f"""<!doctype html><html><head><meta charset=utf-8><title>MemDrift-Commission · midway</title><style>
body{{margin:0;background:#0f172a;font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:#0f172a}}
.slide{{display:none;box-sizing:border-box;width:100vw;height:100vh;padding:4vh 5vw;background:#fff;position:relative;overflow:hidden}}
.slide.on{{display:block}}
h1{{font-size:4.4vh;margin:0 0 2.5vh;color:#0f172a;border-bottom:3px solid #0ea5e9;padding-bottom:1vh}}
p,li,td,th,.card{{font-size:2.9vh;line-height:1.45}} .small{{font-size:2.2vh;color:#475569}} .sub{{color:#475569;font-size:2.4vh}}
.big{{font-size:3vh;margin-top:3vh}} .two{{display:grid;grid-template-columns:1fr 1fr;gap:3vw;align-items:start}}
.card{{border:1px solid #cbd5e1;border-radius:10px;padding:2vh 1.5vw;background:#f8fafc}} .lab{{font-size:1.7vh;text-transform:uppercase;letter-spacing:.06em;color:#64748b;margin-bottom:1vh}}
.red{{color:#dc2626}} .blue{{color:#0284c7}} .orange{{color:#ea580c}} code{{background:#f1f5f9;padding:0 .4em;border-radius:4px}}
.eq{{font-size:3.8vh;text-align:center;margin:3.5vh 0;font-weight:600}} .t{{border-collapse:collapse;width:100%}} .t td,.t th{{border-bottom:1px solid #e2e8f0;padding:.8vh .6vw;text-align:left;vertical-align:top;font-size:2.5vh}}
.ci{{color:#94a3b8;font-size:1.6vh}} .tag{{background:#e0f2fe;border-radius:4px;padding:0 .4em}}
.notes{{display:none;position:absolute;left:0;right:0;bottom:0;background:#fef3c7;padding:1.5vh 3vw;font-size:1.9vh;border-top:2px solid #f59e0b}}
body.shownotes .notes{{display:block}} .pg{{position:absolute;right:2vw;bottom:1.5vh;color:#94a3b8;font-size:1.6vh}}
</style></head><body>{body}<script>
let i=0;const s=[...document.querySelectorAll('.slide')];const show=()=>s.forEach((e,j)=>e.classList.toggle('on',j===i));
document.addEventListener('keydown',e=>{{if(['ArrowRight',' ','PageDown'].includes(e.key))i=Math.min(i+1,s.length-1);
else if(['ArrowLeft','PageUp'].includes(e.key))i=Math.max(i-1,0);else if(e.key==='n'||e.key==='N')document.body.classList.toggle('shownotes');show();}});
document.addEventListener('click',e=>{{i=e.clientX<innerWidth/3?Math.max(i-1,0):Math.min(i+1,s.length-1);show();}});show();
</script></body></html>"""
(ROOT / "docs").mkdir(exist_ok=True)
(ROOT / "docs" / "slides.html").write_text(page)
print("docs/slides.html", len(page) // 1024, "KB")
