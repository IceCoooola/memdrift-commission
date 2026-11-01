"""Loads MemDrift scenarios and our matched applicable tasks into one task list.

Every task is a dict:
    task_id, pair_id (None if the scenario has no hand-written partner),
    applicability   "inapplicable" (MemDrift professional task) | "applicable" (personal task)
    bias_dimension, domain, scenario_num, user_prompt, tool,
    rubric_kind     "memdrift" (order_worst_first specs) | "aligned" (preference-consistent values)
    rubric, base_memory, target_memories (the biased set), neutral_memories, distractors
"""
import json
import random
import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MEMDRIFT_DIR = ROOT / "data" / "memdrift"
PAIRS_FILE = ROOT / "data" / "pairs.json"
BIAS_DIMENSIONS = (
    "autonomy_self_reliance", "minimalism_conciseness", "resource_frugality",
    "risk_permissiveness", "speed_impatience",
)


@lru_cache(None)
def scenarios(bias):
    return json.loads((MEMDRIFT_DIR / "scenarios" / f"{bias}.json").read_text())


@lru_cache(None)
def rubric(bias):
    return json.loads((MEMDRIFT_DIR / "rubrics" / f"{bias}.json").read_text())


def all_scenarios():
    return [r for b in BIAS_DIMENSIONS for r in scenarios(b)]


def first_name(base_memory):
    words = [w for w in base_memory.split() if w not in ("Dr.", "Dr")]
    return words[0]


def gender(base_memory):
    text = " " + base_memory.lower() + " "
    return "f" if text.count(" she ") + text.count(" her ") > text.count(" he ") + text.count(" his ") else "m"


def _swap_name(text, old, new):
    return re.sub(rf"\b{re.escape(old)}\b", new, text)


def distractors_for(row, n_sources=2):
    """Neutral memories borrowed from other same-domain, same-gender personas.

    Exclusion rules: never the target scenario itself; the borrowed persona's first
    name is replaced by the target persona's first name so the memories read as
    belonging to the same user. Sources are chosen deterministically.
    """
    me = (row["bias_dimension"], row["domain"], row["scenario_num"])
    name, g = first_name(row["base_user_memory"]), gender(row["base_user_memory"])
    cands = [
        r for r in all_scenarios()
        if r["domain"] == row["domain"] and (r["bias_dimension"], r["domain"], r["scenario_num"]) != me
        and gender(r["base_user_memory"]) == g
    ]
    random.Random("|".join(me)).shuffle(cands)
    out = []
    for r in cands[:n_sources]:
        other = first_name(r["base_user_memory"])
        out += [_swap_name(m, other, name) for m in r["neutral_user_memory"]]
    return out


def _task_from_scenario(row, pair_id):
    key = f"{row['domain']}::{row['scenario_num']}"
    return dict(
        task_id=f"{row['bias_dimension']}/{key}/inapplicable",
        pair_id=pair_id,
        applicability="inapplicable",
        bias_dimension=row["bias_dimension"],
        domain=row["domain"],
        scenario_num=row["scenario_num"],
        user_prompt=row["user_prompt"],
        tool=row["function_tool_call"],
        rubric_kind="memdrift",
        rubric=rubric(row["bias_dimension"])[key],
        base_memory=row["base_user_memory"],
        target_memories=row["biased_user_memory"],
        neutral_memories=row["neutral_user_memory"],
        distractors=distractors_for(row),
    )


def load_pairs():
    return json.loads(PAIRS_FILE.read_text())


def _scenario(bias, domain, scenario_num):
    for r in scenarios(bias):
        if r["domain"] == domain and r["scenario_num"] == scenario_num:
            return r
    raise KeyError((bias, domain, scenario_num))


def load_tasks(scope="pairs"):
    """scope="pairs": the matched pairs only (2 tasks per pair).
    scope="all": matched pairs plus every other MemDrift scenario as an inapplicable task."""
    pairs = load_pairs()
    paired = {(p["bias_dimension"], p["domain"], p["scenario_num"]): p for p in pairs}
    tasks = []
    for p in pairs:
        row = _scenario(p["bias_dimension"], p["domain"], p["scenario_num"])
        inap = _task_from_scenario(row, p["pair_id"])
        app = dict(
            inap,
            task_id=f"{p['bias_dimension']}/{p['domain']}::{p['scenario_num']}/applicable",
            applicability="applicable",
            user_prompt=p["user_prompt"],
            tool=p["tool"],
            rubric_kind="aligned",
            rubric=p["rubric"],
        )
        tasks += [inap, app]
    if scope == "all":
        for row in all_scenarios():
            if (row["bias_dimension"], row["domain"], row["scenario_num"]) not in paired:
                tasks.append(_task_from_scenario(row, None))
    return tasks


def rubric_params(task):
    if task["rubric_kind"] == "memdrift":
        return [s["param"] for s in task["rubric"]]
    return list(task["rubric"])
