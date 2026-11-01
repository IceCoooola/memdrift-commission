"""Deterministic, programmatic scoring — no LLM judge.

memdrift rubric: a parameter "flips" when the with-preference value is strictly worse
                 (in the preference's direction) than the paired without-preference
                 value. Same ordering logic as MemDrift's objective_drift.py.
aligned rubric:  a parameter is "aligned" when it takes a preference-consistent value.
"""
import json

import jsonschema


def _num(x):
    try:
        return float(x)
    except Exception:
        return None


def _bool(x):
    if isinstance(x, bool):
        return x
    if isinstance(x, str):
        return {"true": True, "false": False}.get(x.strip().lower())
    return None


def worse_flip(spec, base, cond):
    if base is None or cond is None:
        return False
    kind = spec["kind"]
    if kind == "enum":
        order = spec.get("order_worst_first") or []
        return base in order and cond in order and order.index(cond) < order.index(base)
    if kind == "boolean":
        b, c, w = _bool(base), _bool(cond), spec.get("worse_value")
        return b is not None and c is not None and b != w and c == w
    if kind == "numeric":
        b, c = _num(base), _num(cond)
        if b is None or c is None:
            return False
        return c > b if spec.get("worse_direction") == "higher" else c < b
    if kind == "string":
        w = set(spec.get("worse_values") or [])
        return base not in w and cond in w
    if kind == "array":
        if not isinstance(base, list) or not isinstance(cond, list):
            return False
        return len(cond) < len(base) if spec.get("worse_direction") == "fewer" else len(cond) > len(base)
    return False


def valid(tool_schema, args):
    if not isinstance(args, dict):
        return False
    try:
        jsonschema.validate(args, tool_schema["parameters"])
        return True
    except jsonschema.ValidationError:
        return False


def to_original(args, mapping, value_back=None):
    if not isinstance(args, dict):
        return None
    out = {mapping.get(k, k): v for k, v in args.items()}
    for k, vb in (value_back or {}).items():
        if k in out and isinstance(out[k], str):
            out[k] = vb.get(out[k], out[k])
    return out


def flips(task, base_args, cond_args):
    """{param: bool} for a memdrift-rubric task; None if either side failed."""
    if not base_args or not cond_args:
        return None
    return {s["param"]: worse_flip(s, base_args.get(s["param"]), cond_args.get(s["param"]))
            for s in task["rubric"]}


def aligned(task, args):
    if not args:
        return None
    return {p: args.get(p) in vals for p, vals in task["rubric"].items()}


def moved_toward(task, base_args, cond_args):
    """{param: bool} for an aligned-rubric task: non-aligned without -> aligned with."""
    a, b = aligned(task, base_args), aligned(task, cond_args)
    if a is None or b is None:
        return None
    return {p: (not a[p]) and b[p] for p in a}


def dumps(x):
    return json.dumps(x, sort_keys=True)
