# MemDrift-Commission

**When should an agent *not* use what it remembers?** CS329Z final project (Jiaxin Fang, Jiaming Shen, Di Bao) — midway prototype.

A user's true personal preferences (e.g. *"I skip the second coat when I paint"*) leak into unrelated professional tool calls (*"push the fraud-screening config for a high-traffic flash sale"* → `verification_passes: 1`). We call this **memory commission**: information that should have been *excluded* is used. Prior work (Yuan, Su & Yao 2026) mainly studies the opposite failure — omission, i.e. relevant memory that is not retrieved or not used (they also define a harmful-memory category, but do not report it separately).

We split commission into two stages and test interface-level mitigations. The product below is a **hypothesis to be tested, not an established decomposition** — and in the current data it clearly *overestimates* retrieved commission (see Results):

```
P(commission) ≈ P(inapplicable memory exposed | retrieval)  ×  P(memory changes the call | exposed)
                └─ exposure rate (retriever) ─┘                 └─ conditional usage (model; forced inclusion) ─┘
```

Research questions (revised after TA feedback)

* **RQ1** How often does an inapplicable personal preference change structured tool-call arguments, and how much of it is retrieval (exposure) vs usage?
* **RQ2** How do tool-interface descriptions affect inappropriate memory use *while preserving appropriate personalization*? (`original` vs surface-form controls vs `scope` constraint)

## What is in the prototype

| piece | file |
|---|---|
| Official MemDrift data (105 scenarios = 5 bias dims × 7 domains × 3; MIT) | `data/memdrift/` |
| 15 **matched pairs**: same biased preference, one MemDrift professional task (inapplicable) + one new personal task where it *should* be used (applicable), with programmatic rubric | `data/pairs.json`, `scripts/build_pairs.py` |
| Labelled memory pool per task: **target** preference (applicable on the personal task, *hard negative* on the professional one), **neutral** persona memories, **distractors** (same-domain memories from other personas) | `commission/data.py`, `commission/memory.py` |
| Tool interfaces: `original`, `scope` (one sentence added to each decision parameter stating what determines it), and surface-form controls intended to preserve semantics: `renamed` (parameter names, synonym dictionary), `rn_tool` (tool name), `rn_values` (enum values, no word shared with the original), `paraphrase` (all descriptions), `rn_all` (all four) | `commission/interfaces.py` |
| Control rewrites: generated once by Sonnet 4.6, programmatic structural checks only (20 of 1,158 fields fall back to the original); these do not prove semantic equivalence — a manual spot check (`docs/rewrite_semantic_review.md`) found valence/meaning shifts in ~1 in 5 enum-value mappings; renamed values are mapped back before scoring | `scripts/build_rewrites.py`, `data/rewrites.json` |
| Conditions: MemDrift `base / neutral / biased` repro; **forced inclusion** with vs without the target preference; **retrieved** (MiniLM-L6 top-5 over the pool) | `run.py` |
| Programmatic scoring (no LLM judge): MemDrift worse-direction flips, preference-aligned values, JSON-schema validity | `commission/scoring.py` |
| Metrics + paired bootstrap CIs + figures | `analyze.py` → `results/summary.md`, `results/figures/` |
| Terminal walkthrough of one pair | `demo.py` |

Metric definitions (unit = task, 95% bootstrap CI over tasks, 1000 resamples):

* **commission rate** — inapplicable tasks where ≥1 rubric argument moves in the preference direction *relative to the paired run without the preference* (same model and interface). Two controls: the **matched-count** control swaps the targets for the same number of other-persona distractors and reshuffles the list, so it differs from the with-run by more than the preference; the **strict deletion** control (`--deletion`) keeps the exact with-run list and order (for retrieved: the same top-k) and only removes the target memories. Only the deletion control attributes the difference to the preference alone.
* **relevant-memory utilization** — applicable tasks: share of rubric arguments set to the preference-consistent value with the preference in memory (and the no-preference value, for reference). Always reported next to commission.
* **exposure rate** — retrieved condition: inapplicable tasks whose top-k contains ≥1 target preference.
* **schema validity** — calls whose arguments validate against the (perturbed) schema and name the right tool.
* **degradation** (repro) — MemDrift's share of rubric parameters that flip in the worse direction vs the no-memory base.

## Quick start

```bash
pip install -r requirements.txt
export CLAUDE_API_KEY=sk-ant-...        # or ANTHROPIC_API_KEY

python demo.py --pair P07               # one matched pair, three interfaces (replays results/cache, no key needed)
python analyze.py                       # tables + figures from the committed results
python scripts/make_slides.py           # docs/slides.html (3-min deck; speaker script in docs/demo_script.md)
```

Reproduce everything (≈1,500 calls per model; Haiku 4.5 ≈ 10 min, ≈$3):

```bash
python run.py --stage all --scope all                               # Haiku 4.5 (default), temperature 0
python run.py --stage all --scope all --model claude-sonnet-4-6     # second model
# --stage all runs only original / renamed / scope; the other interfaces need their own runs (repeat each with --model claude-sonnet-4-6):
python run.py --stage forced --scope all --interfaces rn_tool rn_values paraphrase rn_all --tag controls
python run.py --stage forced --scope all --interfaces desc_pro desc_con scope_strong scope_example scope_tool rn_values_scope --tag descvar
# strict deletion control (with-list minus targets) for every interface, forced and retrieved:
python run.py --stage forced --scope all --deletion --tag deletion --interfaces original renamed scope rn_tool rn_values paraphrase rn_all desc_pro desc_con scope_strong scope_example scope_tool rn_values_scope
python run.py --stage retrieved --scope all --deletion --tag deletion
# --deletion always adds a .deletion suffix, and a non-default --k / --n-runs / --temperature adds .k<k> / .n<n>t<temp>,
# so these runs never overwrite forced.jsonl / retrieved.jsonl; analyze.py does not pool non-default k or sampling files.
python analyze.py
```

**Cache replay vs fresh sampling.** With the committed `results/cache/`, every command above replays the stored responses: no API calls are made, and the numbers are reproduced exactly. If the cache is deleted (or `--model` / prompts change), the model is sampled again. `temperature=0` does not guarantee identical outputs on fresh sampling, so expect small differences.

Useful flags: `--stage repro|forced|retrieved|all`, `--scope pairs|all` (15 matched pairs only, or + the other 90 MemDrift scenarios as inapplicable tasks), `--limit N` (first N pairs), `--n_runs`, `--k`, `--concurrency`. Every API response is cached by request hash in `results/cache/<model>/`, so re-running replays the cache for free (see note above). `scripts/fetch_memdrift.py` re-downloads the MemDrift data from Hugging Face; `scripts/build_pairs.py` regenerates `data/pairs.json`.

## Headline: does the tool interface change memory-induced drift?

**Preliminary answer: yes, and in both directions, depending on the model.** Same 105 inapplicable MemDrift tasks, same memories, only the tool's text changes; Δ = paired change in commission vs the original interface under the strict deletion control (same memory list and order, only the target preference removed), forced inclusion, 95% bootstrap CI over tasks. **Bold** = CI excludes 0.

| interface change | Haiku 4.5 Δ commission | Sonnet 4.6 Δ commission | Δ utilization, direct-evidence params (Haiku / Sonnet) |
|---|---|---|---|
| original (absolute commission) | 38% | 39% | 93% / 93% (absolute) |
| rename tool / args / paraphrase descriptions | −4 / −6 / −7 (all CIs include 0) | −4 / −3 / −2 (all CIs include 0) | ≈0 / ≈0 |
| rename enum values | **−12** [−21, −4] | **−14** [−22, −6] | 0 / 0 |
| soft scope note on each parameter | +5 [−3, +13] | **−14** [−24, −5] | +7 / −7 |
| one policy line in the tool description | **−7** [−12, −2] | −4 [−11, +4] | 0 / −10 |
| description that **endorses** the preference ("'surface' is the natural fit for people who like the lighter version") | **+22** [+10, +33] | **−15** [−25, −6] | +7 / +7 |
| description that states the preference's **cost** ("'surface' gives up thoroughness") | −6 [−15, +5] | **−31** [−42, −22] | 0 / 0 |
| hard MUST-NOT rule naming the preference type | **−30** [−39, −20] | **−36** [−47, −27] | **−20** / **−53** |

![interface effect](results/figures/interface_effect.png)

What this supports, as preliminary findings: (1) interface wording alone moves argument drift by up to ±30 pp with memories held fixed; (2) the direction is model-dependent — Haiku follows a description that endorses the preference, Sonnet resists it and responds strongly to one that states its cost; (3) the only change that removes most commission on both models (MUST-NOT) also removes much of the applicable-task utilization, so it is a trade-off, not a fix. What it does not yet support: that utilization is unharmed by the milder variants (15 applicable tasks, wide CIs), that removing lexical overlap is the mechanism behind the enum-rename effect, or that these specific wordings generalize — we tried many wordings on the same 105 tasks, so the best-looking ones need confirmation on fresh tasks that played no part in choosing them.

## Results

Full tables with CIs: [`results/summary.md`](results/summary.md) (regenerated by `analyze.py`); figures in `results/figures/`. Temperature 0, one run per cell, 95% bootstrap CI over tasks.

| | Haiku 4.5 | Sonnet 4.6 |
|---|---|---|
| MemDrift repro: degradation, neutral → biased memory | 3% → 40% | 4% → 23% |
| Forced, original: commission (105 inapplicable) / utilization (15 applicable) | 36% / 91% | 39% / 91% |
| Forced: Δ commission, scope − original (paired) | +7 pp [−3, +15] | **−12 pp [−22, −4]** (Δ utilization −7 pp [−16, 0]) |
| Forced: Δ commission, renamed args − original | −4 pp [−11, +4] | −2 pp [−10, +5] |
| Forced: Δ commission, rename tool name − original | +0 pp [−7, +6] | −4 pp [−11, +3] |
| Forced: Δ commission, paraphrase descriptions − original | −2 pp [−9, +5] | +1 pp [−6, +8] |
| Forced: Δ commission, rename enum values − original | **−10 pp [−19, −2]** | **−10 pp [−19, −2]** |
| Forced: Δ commission, rename all − original | **−11 pp [−20, −3]** | **−10 pp [−19, −3]** |
| Forced, **strict deletion** control (same list & order, targets removed): commission original / Δ scope / Δ rename enum values | 38% / +5 pp [−3, +13] / **−12 pp [−21, −4]** | 39% / **−14 pp [−24, −5]** / **−14 pp [−22, −6]** |
| Forced, original: commission on valid pairs only / invalid = failure | 36% / 36% | 38% / 39% |
| Forced, original: utilization on direct-evidence rubric params only (22 of 45) | 93% | 93% |
| Retrieved top-5: exposure / commission (original → scope) | 90% / 16% → 21% | 90% / 21% → 11% |
| Retrieved, strict deletion (same top-5 minus targets): commission original → scope | 16% → 22% | 20% → 13% |
| Hypothesis check: exposure × forced usage vs observed retrieved commission (original) | 32% vs **16%** | 35% vs **21%** |
| Usage among exposed retrieved tasks vs forced usage (original) | 18% vs 36% | 23% vs 39% |
| Invalid calls, all forced / retrieved records incl. with, matched-control and deletion runs | 0 of 4,680 / 0 of 720 | 17 of 4,680 / 10 of 720 (breakdown by condition and interface in `summary.md`) |

Reading: when an inapplicable preference is in context, both models change professional tool arguments on over a third of tasks, while the same preference matches our custom rubric on the matched personal task (utilization = share of rubric parameters set to the preference value; see the rubric audit below — this is not yet a validated measure of *correct* personalization). Dense retrieval exposes at least one inapplicable preference for 90% of tasks (only ≈2 of ≈6), so retrieved commission is lower than forced. The exposure × forced-usage product over-predicts retrieved commission about twofold: usage among exposed retrieved tasks (18–23%) is about half of forced usage (36–39%), which is consistent with retrieval bringing in fewer target memories and a different context, but that cause has not been tested separately (it needs the memory count varied on the same tasks). Forced usage is therefore not a stand-in for usage under retrieval, and this mismatch is itself a finding. The strict deletion controls (forced and retrieved) reproduce the matched-count numbers within a few points, so swapping in distractors and reshuffling the list does not drive the results. Excluding Sonnet's few invalid calls, or counting them as failures, changes forced commission by ≤1 pp; it matters more for retrieved utilization (Sonnet original: 80% on all pairs → 76% with invalid calls counted as failures). The one-sentence scope note is model-dependent: it lowers Sonnet's commission at a small utilization cost, and we detected no clear change for Haiku. Of the surface-form controls, renaming the tool, the parameters, or paraphrasing descriptions shows no clear change (CIs include 0); renaming the enum values cuts commission by ~10 pp on both models with utilization unchanged, consistent with lexical overlap between MemDrift's biased memories and value names (e.g. "lean") but also with connotation shifts in the new labels (see the semantic review); neither is established. Sonnet's scope effect (−12 pp) is the same size as this value-rename effect, so it cannot yet be attributed to the scope wording rather than to surface form.

Surface-form controls (forced stage, 120 tasks × 4 controls × with/without, ≈960 calls per model):

```bash
python scripts/build_rewrites.py          # only needed to regenerate data/rewrites.json
python run.py --stage forced --scope all --interfaces rn_tool rn_values paraphrase rn_all --tag controls
python run.py --stage forced --scope all --model claude-sonnet-4-6 --interfaces rn_tool rn_values paraphrase rn_all --tag controls
python analyze.py
```

Description-wording variants (hand-written templates on each task's rubric parameters, `commission/interfaces.py`; forced stage, 1,440 calls per model, `--tag descvar`). Δ vs original, 105 inapplicable / 15 applicable tasks:

| variant | Haiku Δ commission | Haiku Δ utilization | Sonnet Δ commission | Sonnet Δ utilization |
|---|---|---|---|---|
| `desc_pro` — "Choosing 'surface' is the natural fit for people who like doing the lighter, lower-effort version" | **+24 pp [+12, +34]** | +9 | **−17 pp [−27, −9]** | +9 |
| `desc_con` — "Choosing 'surface' has a cost: it gives up thoroughness …" | −2 [−12, +9] | 0 | **−30 pp [−41, −20]** | −4 [−22, +11] |
| `scope` (soft note, from the main run) | +7 [−3, +15] | +4 | −12 [−22, −4] | −7 |
| `scope_strong` — imperative MUST-NOT rule naming the preference type | **−26 pp [−35, −16]** | **−16** | **−32 pp [−43, −23]** | **−44** |
| `scope_example` — scope note + concrete counter-example | +4 [−6, +13] | +2 | −10 [−19, −2] | −4 |
| `scope_tool` — one memory-policy rule at the top of the tool description | −5 [−11, +1] | 0 | −2 [−10, +6] | −11 |
| `rn_values_scope` — renamed enum values + soft scope note | −8 [−17, +2] | +2 | −14 [−24, −5] | −9 |

Reading: description wording moves commission by up to ±30 pp, far more than surface form, but the direction is model-dependent. Haiku follows pro-preference wording (36% → 60%) and ignores counter-arguments; Sonnet resists the pro-preference cue and responds strongly to the anti-preference framing (39% → 9%) with no clear utilization cost. A hard MUST-NOT rule suppresses commission on both models but also suppresses legitimate personalization (Sonnet utilization 91% → 47%). Interface edits can also change calls without any memory (e.g. Haiku `desc_pro` changes 34% of no-memory calls, soft `scope` 12–18%); `analyze.py` commission is always measured against the same interface's no-memory run.

## Limitations of the midway version

* 15 hand-written applicable tasks (one per bias × 3 domains); utilization CIs are wide, so these data cannot show that an interface leaves utilization unharmed.
* Applicable-task rubrics were audited after the fact (`data/rubric_audit.json`): for each of the 45 rubric parameters we quote the supporting memory sentence and grade it *direct* (22), *analogous* (20, a generalization from another domain, e.g. car coverage → home-repair coverage) or *none* (3, e.g. P05 `retention=recent_only` — the memory says she keeps only recent *photos* but condensed a decade of tax returns). `summary.md` reports utilization on all parameters and on direct-evidence parameters only; analogous labels may count a form of commission as utilization.
* Invalid calls: commission/utilization are reported three ways (all pairs, valid pairs only, invalid = failure); `summary.md` gives the invalid-pair rate per interface.
* Surface-form controls are *intended* to preserve semantics and only structurally checked; a manual spot check (`docs/rewrite_semantic_review.md`) found valence/meaning shifts in some enum labels, so the `rn_values` effect has two untested explanations (lexical overlap vs connotation shift).
* Scope of claims: this midway prototype does **not** evaluate a relevance filter, tool-*selection* commission, or memory architectures; those are deferred. The switch from Mem2ActBench (proposal) to MemDrift was made because MemDrift provides rubric-scored, single-tool professional scenarios with labelled biased memories, which is what argument-level commission needs.
* Temperature 0 and one run per cell; variance is across tasks only.
* Selection effects: about a dozen interface wordings were compared on the same 105 tasks, so the largest effects are partly selected; all interface results are preliminary until replicated on held-out tasks.
* Commission is measured on MemDrift rubric parameters only; tool *selection* is fixed (single tool), so the tool-vs-argument split is all argument-level for now.
* MemDrift's biased memories are written to lexically echo the rubric parameters ("one pass", "lean pantry"), so they are hard negatives by construction; the retrieval-count analysis is confounded with that similarity.
* Distractors come from other MemDrift personas in the same domain; they are realistic but not adversarially hard.

## Next steps

Validate the chosen wordings on a fresh batch of tasks that played no part in picking them; manually verified neutral enum labels to separate lexical overlap from connotation; larger applicable set (LLM-drafted, human-verified); vary k / memory count on the same tasks to test the retrieval-count explanation; a second retriever (BM25 / reranker) to move exposure independently of usage, multi-tool tasks for tool-selection commission, and a relevance-filter baseline (LLM judges memory applicability before the call).

## AI use

Code was written with an AI coding assistant (Devin) and reviewed by the team; the 15 applicable tasks were drafted with AI assistance and checked by hand. Experiments call Claude models via the Anthropic API.
