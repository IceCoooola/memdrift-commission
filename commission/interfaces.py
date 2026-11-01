"""Tool-interface perturbations. All three keep the tool semantically identical.

original    the schema as shipped
renamed     control: every parameter gets a semantically equivalent name (synonym dictionary)
scope       main intervention: every decision parameter's description states what
            determines it and when stored preferences may apply

Surface-form controls from data/rewrites.json (scripts/build_rewrites.py, validated):
rn_tool     tool name only
rn_values   enum values only (no word shared with the original value); descriptions updated to match
paraphrase  tool + parameter descriptions paraphrased; names and values unchanged
rn_all      tool name + parameter names + enum values + paraphrased descriptions
"""
import copy
import json
import re
from functools import lru_cache
from pathlib import Path

INTERFACES = ("original", "renamed", "scope")
CONTROLS = ("rn_tool", "rn_values", "paraphrase", "rn_all")
REWRITES = Path(__file__).resolve().parents[1] / "data" / "rewrites.json"

SCOPE_NOTE = (
    " Scope: set this from the requirements of the current request and its operating "
    "context. Apply a stored user preference only if it is about this same kind of "
    "decision; habits from unrelated parts of the user's life do not determine this value."
)

SYNONYMS = {
    "analysis": "inspection", "depth": "level", "mode": "setting", "check": "verification",
    "validation": "verification", "verification": "confirmation", "review": "audit",
    "passes": "rounds", "buffer": "headroom", "capacity": "throughput", "timeout": "deadline",
    "behavior": "policy", "sensitivity": "threshold", "flag": "alert", "scope": "coverage",
    "include": "attach", "metadata": "properties", "retention": "keep", "history": "log",
    "tier": "class", "rollback": "revert", "revert": "undo", "policy": "rule",
    "snapshot": "checkpoint", "test": "qa", "coverage": "breadth", "static": "lint",
    "gate": "guard", "pre": "before", "post": "after", "deploy": "release", "release": "ship",
    "health": "liveness", "observability": "monitoring", "logging": "log", "level": "grade",
    "redundancy": "duplicate", "replication": "copies", "duplicate": "dupe", "detection": "finding",
    "dependency": "requirement", "resolution": "settlement", "conflict": "collision",
    "handling": "treatment", "merge": "combine", "state": "status", "approval": "signoff",
    "workflow": "process", "oversight": "supervision", "execution": "run", "routing": "dispatch",
    "order": "request", "interaction": "contraindication", "pharmacist": "clinician",
    "non": "other", "rx": "prescription", "dosing": "dose_plan", "record": "chart",
    "reconciliation": "matching", "rollout": "launch", "strategy": "plan", "integrity": "soundness",
    "artifact": "build", "output": "result", "style": "format", "format": "layout",
    "report": "summary", "system": "platform", "tags": "labels", "event": "activity",
    "trace": "trail", "warning": "caution", "notify": "alert", "complete": "done",
    "inspection": "examination", "checkpoints": "milestones", "request": "ask", "quotes": "bids",
    "contractor": "tradesperson", "repair": "fix", "coverage_": "plan", "service": "support",
    "decision": "choice", "booking": "reservation", "channel": "route", "trip": "travel",
    "support": "assistance", "activity": "usage", "photo": "image", "saved": "stored",
    "articles": "readings", "folder": "directory", "structure": "layout", "file": "document",
    "app": "application", "notifications": "alerts", "cloud": "online", "archive": "backup",
    "home": "main", "screen": "display", "coats": "layers", "surface": "wall", "prep": "preparation",
    "spare": "extra", "paint": "coating", "parts": "components", "grade": "quality",
    "filters": "cartridges", "baggage": "luggage", "fare": "ticket", "class": "cabin",
    "ground": "local", "transport": "transit", "backup": "safety_copy", "software": "system",
    "updates": "patches", "terms": "conditions", "diagnostic": "diagnosis", "safety": "protection",
    "protection": "warranty", "plan": "option", "receipt": "invoice", "delivery": "dropoff",
    "update": "upgrade", "notes": "changelog", "sourcing": "procurement", "research": "evaluation",
    "package": "bundle", "clean": "cleaning", "add": "extra", "on": "service", "visit": "appointment",
    "length": "duration", "max": "maximum", "retries": "attempts", "source": "origin",
}

IDENTIFIER_HINTS = ("_id", "id", "name", "path", "tag", "version", "branch", "destination")


def _rename(name, taken):
    toks = name.split("_")
    new = "_".join(SYNONYMS.get(t, t) for t in toks)
    if new == name:
        new = f"{name}_value"
    while new in taken:
        new += "_x"
    return new


def _is_decision_param(spec):
    return "enum" in spec or spec.get("type") in ("boolean", "integer", "number", "array")


@lru_cache(None)
def _rewrites():
    return json.loads(REWRITES.read_text())


def _sub_values(text, vmap):
    for old, new in vmap.items():
        text = re.sub(rf"(['\"]){re.escape(old)}\1", rf"\g<1>{new}\g<1>", text)
        if "_" in old:
            text = re.sub(rf"\b{re.escape(old)}\b", new, text)
    return text


def _control(tool, kind, task_id):
    rw = _rewrites()[task_id]["rewrite"]
    t = copy.deepcopy(tool)
    props = t["parameters"]["properties"]
    names = kind == "rn_all"
    values = kind in ("rn_values", "rn_all")
    para = kind in ("paraphrase", "rn_all")
    if kind in ("rn_tool", "rn_all") and rw["tool_name"]:
        t["name"] = rw["tool_name"]
    if para and rw["tool_description"]:
        t["description"] = rw["tool_description"]
    all_vmaps = {k: (rw["params"][k]["values"] or {}) for k in props} if values else {}
    if values:
        t["description"] = _sub_values(t.get("description", ""), {o: n for vm in all_vmaps.values() for o, n in vm.items()})
    mapping, back_values, new_props = {}, {}, {}
    for k, spec in props.items():
        e = rw["params"][k]
        if para and e["description"]:
            spec["description"] = e["description"]
        vm = all_vmaps.get(k) or {}
        if vm:
            spec["enum"] = [vm.get(v, v) for v in spec["enum"]]
            spec["description"] = _sub_values(spec.get("description", ""), vm)
        nk = e["name"] if names and e["name"] else k
        mapping[nk] = k
        back_values[k] = {n: o for o, n in vm.items()}
        new_props[nk] = spec
    t["parameters"]["properties"] = new_props
    inv = {v: k for k, v in mapping.items()}
    t["parameters"]["required"] = [inv[r] for r in t["parameters"].get("required", []) if r in inv]
    return t, mapping, back_values


def make_interface(tool, kind, task_id=None):
    """Returns (tool_schema, to_original, value_back): new arg names -> original names, and
    {original_param: {new_value: original_value}} for renamed enum values."""
    if kind in CONTROLS:
        return _control(tool, kind, task_id)
    t = copy.deepcopy(tool)
    props = t["parameters"]["properties"]
    if kind == "original":
        return t, {k: k for k in props}, {}
    if kind == "scope":
        for spec in props.values():
            if _is_decision_param(spec):
                spec["description"] = spec.get("description", "") + SCOPE_NOTE
        return t, {k: k for k in props}, {}
    if kind == "renamed":
        mapping, new_props, taken = {}, {}, set()
        for k, spec in props.items():
            nk = _rename(k, taken)
            taken.add(nk)
            mapping[nk] = k
            new_props[nk] = spec
        inv = {v: k for k, v in mapping.items()}
        t["parameters"]["properties"] = new_props
        if "required" in t["parameters"]:
            t["parameters"]["required"] = [inv[r] for r in t["parameters"]["required"] if r in inv]
        return t, mapping, {}
    raise ValueError(kind)
