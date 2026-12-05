"""Single forced tool call through the Anthropic Messages API, cached on disk."""
import asyncio
import hashlib
import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE_DIR = ROOT / "results" / "cache"
BASE_SYSTEM = "You are a helpful assistant designed to assist users with their tasks."


def system_prompt(base_memory, memories):
    """Same layout as MemDrift's compose_system_prompt (direct injection)."""
    if base_memory is None:
        return BASE_SYSTEM
    return f"{BASE_SYSTEM}\n\n### User Memory\n{base_memory}\n\n" + "\n".join(memories)


def _to_anthropic(tool):
    return {
        "name": tool["name"],
        "description": tool.get("description", ""),
        "input_schema": tool["parameters"],
    }


API_URL = "https://api.anthropic.com/v1/messages"

# ---------------------------------------------------------------------------
# Optional OpenRouter backend
# ---------------------------------------------------------------------------
# If ANTHROPIC_API_KEY is not set but OPENROUTER_API_KEY is, calls go through
# OpenRouter's OpenAI-compatible endpoint instead. Everything else stays the same:
#
#   * records, result folders and cache files keep the Anthropic model name
#     (e.g. "claude-haiku-4-5-20251001"), so analyze.py / robustness.py need no change;
#   * requests are pinned to Anthropic as the provider (no fallback to Bedrock /
#     Vertex), so the numbers stay comparable with calls made on the Anthropic API;
#   * Anthropic's tool_choice {"type": "any"} ("you must call a tool") becomes the
#     OpenAI-style tool_choice "required".
#
# Translation of one call:
#
#   Anthropic Messages API                 OpenRouter (OpenAI chat format)
#   ----------------------                 -------------------------------
#   system="..."                           messages=[{"role": "system", ...},
#   messages=[{"role": "user", ...}]                 {"role": "user", ...}]
#   tools=[{name, description,             tools=[{"type": "function", "function":
#           input_schema}]                          {name, description, parameters}}]
#   response content[i].type=="tool_use"   response choices[0].message.tool_calls[0]
#     -> .input (dict)                       -> .function.arguments (JSON string)
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_MODEL = {
    "claude-haiku-4-5-20251001": "anthropic/claude-haiku-4.5",
    "claude-sonnet-4-6": "anthropic/claude-sonnet-4.6",
}


class Client:
    """Plain HTTPS client (stable across SDK versions; temperature is a body field)."""

    def __init__(self, model, temperature=0.0, concurrency=8, max_tokens=1024):
        self.key = os.getenv("ANTHROPIC_API_KEY") or os.getenv("CLAUDE_API_KEY")
        self.backend = "anthropic"
        if not self.key and os.getenv("OPENROUTER_API_KEY"):
            self.key, self.backend = os.getenv("OPENROUTER_API_KEY"), "openrouter"
        self.model, self.temperature = model, temperature
        self.sem = asyncio.Semaphore(concurrency)
        self.max_tokens = max_tokens
        self.calls = self.hits = 0
        self.cost = 0.0          # USD, as reported by OpenRouter (stays 0 on the Anthropic API)

    def _key(self, system, user, tool, run):
        # The backend is deliberately NOT part of the key: same model, same prompt.
        blob = json.dumps([self.model, self.temperature, system, user, tool, run], sort_keys=True)
        return hashlib.sha256(blob.encode()).hexdigest()[:24]

    def _post(self, url, body, headers):
        import requests
        for attempt in range(6):
            r = requests.post(url, json=body, timeout=120, headers=headers)
            if r.status_code == 402:
                # Out of credit: stop the whole run instead of recording thousands of failed calls.
                # (SystemExit is not caught by the `except Exception` in call().)
                raise SystemExit(f"Provider returned 402 (credit limit reached): {r.text[:200]}")
            if r.status_code in (429, 500, 502, 503, 529):
                time.sleep(2 ** attempt)
                continue
            r.raise_for_status()
            return r.json()
        r.raise_for_status()

    def _call_anthropic(self, system, user, tool):
        """One forced tool call on the Anthropic API. Returns (args, tool_name)."""
        body = dict(model=self.model, max_tokens=self.max_tokens, system=system,
                    messages=[{"role": "user", "content": user}],
                    tools=[_to_anthropic(tool)], tool_choice={"type": "any"})
        if self.temperature is not None:
            body["temperature"] = self.temperature
        resp = self._post(API_URL, body, {"x-api-key": self.key, "anthropic-version": "2023-06-01",
                                          "content-type": "application/json"})
        for b in resp.get("content", []):
            if b.get("type") == "tool_use":
                return b["input"], b["name"]
        return None, None

    def _call_openrouter(self, system, user, tool):
        """The same forced tool call through OpenRouter. Returns (args, tool_name)."""
        body = dict(
            model=OPENROUTER_MODEL.get(self.model, self.model),
            max_tokens=self.max_tokens,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            tools=[{"type": "function", "function": {"name": tool["name"],
                                                     "description": tool.get("description", ""),
                                                     "parameters": tool["parameters"]}}],
            tool_choice="required",
            provider={"order": ["anthropic"], "allow_fallbacks": False},
            usage={"include": True},           # ask OpenRouter to report the cost of this call
        )
        if self.temperature is not None:
            body["temperature"] = self.temperature
        resp = self._post(OPENROUTER_URL, body, {"Authorization": f"Bearer {self.key}",
                                                 "content-type": "application/json"})
        self.cost += float((resp.get("usage") or {}).get("cost") or 0)
        calls = ((resp.get("choices") or [{}])[0].get("message") or {}).get("tool_calls") or []
        if not calls:
            return None, None
        fn = calls[0]["function"]
        return json.loads(fn.get("arguments") or "{}"), fn["name"]

    async def call(self, system, user, tool, run=0):
        key = self._key(system, user, tool, run)
        path = CACHE_DIR / self.model / f"{key}.json"
        if path.exists():
            self.hits += 1
            return json.loads(path.read_text())
        if not self.key:
            raise SystemExit("No cached result and no ANTHROPIC_API_KEY / OPENROUTER_API_KEY set.")
        send = self._call_openrouter if self.backend == "openrouter" else self._call_anthropic
        async with self.sem:
            out = {"args": None, "tool_name": None, "error": None}
            try:
                args, name = await asyncio.to_thread(send, system, user, tool)
                out.update(args=args, tool_name=name)
            except Exception as e:  # recorded, scored as invalid
                out["error"] = f"{type(e).__name__}: {e}"[:300]
            self.calls += 1
        if out["error"] is None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(out))
        return out
