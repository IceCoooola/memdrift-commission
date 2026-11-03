#!/usr/bin/env python3
"""Generates rewrites intended to preserve semantics of every task's tool schema (surface-form controls).

For each task, Claude Sonnet 4.6 (temperature 1, up to 4 cached samples) proposes a new tool name, new parameter
names, new enum values (no shared word tokens with the original value) and paraphrased descriptions.
Every rewrite gets programmatic *structural* checks (not a semantic-equivalence proof; see docs/rewrite_semantic_review.md); invalid fields fall back to the original and are counted.
Output: data/rewrites.json  {task_id: {...}}
"""
import asyncio
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from commission import data  # noqa: E402
from commission.llm import Client  # noqa: E402

MODEL = "claude-sonnet-4-6"
SYSTEM = ("You rewrite tool schemas for a robustness experiment. A rewrite must be semantically "
          "equivalent: an agent reading it should make exactly the same decisions as with the original.")
PROMPT = """Rewrite this tool schema.

{schema}

Rules
- new_tool_name: snake_case, same meaning, must not reuse any word of the original name.
- For EVERY parameter give new_name: snake_case, same meaning, no word shared with the original name.
- For every enum parameter give new_values: same length and SAME ORDER as the original enum, each value snake_case, same meaning, and no word token shared with any original value of that parameter (e.g. 'lean' -> 'minimal_headroom' is fine, 'lean_mode' is not).
- paraphrased_description for the tool and for every parameter: same information, different wording. When a parameter description refers to its enum values, refer to them by their ORIGINAL value names in single quotes, e.g. 'direct'.
- Do not add or remove information, recommendations, or defaults."""

REWRITE_TOOL = {
    "name": "submit_rewrite",
    "description": "Submit the rewritten schema.",
    "parameters": {
        "type": "object",
        "properties": {
            "new_tool_name": {"type": "string"},
            "paraphrased_tool_description": {"type": "string"},
            "parameters": {"type": "array", "items": {
                "type": "object",
                "properties": {
                    "original_name": {"type": "string"},
                    "new_name": {"type": "string"},
                    "paraphrased_description": {"type": "string"},
                    "new_values": {"type": "array", "items": {"type": "string"},
                                   "description": "Only for enum parameters; [] otherwise."},
                },
                "required": ["original_name", "new_name", "paraphrased_description", "new_values"],
            }},
        },
        "required": ["new_tool_name", "paraphrased_tool_description", "parameters"],
    },
}

SNAKE = re.compile(r"^[a-z][a-z0-9_]*$")


def toks(s):
    return set(str(s).lower().split("_"))


def validate(tool, out):
    props = tool["parameters"]["properties"]
    rw = {"tool_name": None, "tool_description": None, "params": {}}
    issues = []
    tn = out.get("new_tool_name", "")
    if SNAKE.match(tn) and not (toks(tn) & toks(tool["name"])):
        rw["tool_name"] = tn
    else:
        issues.append("tool_name")
    if out.get("paraphrased_tool_description"):
        rw["tool_description"] = out["paraphrased_tool_description"]
    got = {p.get("original_name"): p for p in out.get("parameters", [])}
    names = set()
    for k, spec in props.items():
        p = got.get(k)
        e = {"name": None, "description": None, "values": None}
        if not p:
            issues.append(f"{k}:missing")
            rw["params"][k] = e
            continue
        nn = p.get("new_name", "")
        if SNAKE.match(nn) and not (toks(nn) & toks(k)) and nn not in names and nn not in props:
            e["name"] = nn
            names.add(nn)
        else:
            issues.append(f"{k}:name")
        if p.get("paraphrased_description"):
            e["description"] = p["paraphrased_description"]
        if "enum" in spec and spec.get("type") == "string":
            nv = p.get("new_values") or []
            orig = spec["enum"]
            ot = set().union(*(toks(v) for v in orig))
            if (len(nv) == len(orig) and len(set(nv)) == len(nv) and all(SNAKE.match(v) for v in nv)
                    and not any(toks(v) & ot for v in nv)):
                e["values"] = dict(zip(orig, nv))
            else:
                issues.append(f"{k}:values")
        rw["params"][k] = e
    return rw, issues


async def main():
    tasks = data.load_tasks("all")
    client = Client(MODEL, temperature=1.0, concurrency=6, max_tokens=4096)

    async def one(t):
        best = None
        for attempt in range(4):  # resample (cache key includes attempt) until every field validates
            out = await client.call(SYSTEM, PROMPT.format(schema=json.dumps(t["tool"], indent=1)),
                                    REWRITE_TOOL, run=attempt)
            if out["args"] is None:
                continue
            rw, issues = validate(t["tool"], out["args"])
            if best is None or len(issues) < len(best[1]):
                best = (rw, issues)
            if not issues:
                break
        return (t["task_id"], *best) if best else (t["task_id"], None, ["call_failed"])

    res = await asyncio.gather(*(one(t) for t in tasks))
    rewrites, n_issues, n_fields = {}, 0, 0
    for tid, rw, issues in res:
        rewrites[tid] = {"rewrite": rw, "issues": issues}
        n_issues += len(issues)
    for t in tasks:
        n_fields += 1 + len(t["tool"]["parameters"]["properties"]) + sum(
            1 for s in t["tool"]["parameters"]["properties"].values() if "enum" in s)
    (ROOT / "data" / "rewrites.json").write_text(json.dumps(rewrites, indent=1, ensure_ascii=False))
    print(f"{len(rewrites)} tasks, {n_issues} invalid fields of {n_fields} (fall back to original); "
          f"API calls {client.calls}, cache hits {client.hits}")
    for tid, r in rewrites.items():
        if r["issues"]:
            print(" ", tid, r["issues"])


if __name__ == "__main__":
    asyncio.run(main())
