"""Async client for OpenAI-compatible chat completion providers.

Providers come from env, in order: Groq, then Gemini. A provider without a
key is skipped. Each (provider, key, model) is a candidate. On 429 or 5xx the
candidate goes on a cooldown and the next one is tried at once, so later
requests skip a limited key without waiting. Keys are never logged.

Only rule texts are ever sent. Event data never reaches this module.
"""
import asyncio
import logging
import os
import re
import time

import httpx

log = logging.getLogger("nightwatch")

PROVIDERS = [
    # name, base URL, key env vars, models env var, default models (measured, best first)
    ("groq", "https://api.groq.com/openai/v1", ("GROQ_API_KEYS", "GROQ_API_KEY"), "GROQ_MODELS",
     "qwen/qwen3.8-27b,openai/gpt-oss-120b"),
    ("gemini", "https://generativelanguage.googleapis.com/v1beta/openai", ("GEMINI_API_KEYS", "GEMINI_API_KEY"),
     "GEMINI_MODELS", "gemini-2.5-flash"),
]

_client = None
_cooldown = {}  # (provider, key index, model) -> monotonic time when usable again
USAGE = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "errors": 0}


class LLMError(Exception):
    pass


def _split(v):
    return [x.strip() for x in (v or "").split(",") if x.strip()]


def candidates():
    """Ordered (provider, key index, key, model, base) tuples from env."""
    out = []
    for name, base, key_vars, models_var, default_models in PROVIDERS:
        keys = []
        for var in key_vars:
            for k in _split(os.environ.get(var)):
                if k not in keys:
                    keys.append(k)
        if not keys:
            continue
        models = _split(os.environ.get(models_var))
        if not models and name == "groq":
            models = _split(os.environ.get("LLM_MODELS"))  # older name
        models = models or _split(default_models)
        for model in models:
            for i, k in enumerate(keys):
                out.append((name, i, k, model, base))
    return out


def describe():
    """Provider names, key counts and models for the startup log. Never the keys."""
    out = {}
    for name, _ki, _key, model, _base in candidates():
        d = out.setdefault(name, {"keys": set(), "models": []})
        d["keys"].add(_ki)
        if model not in d["models"]:
            d["models"].append(model)
    return {n: f"{len(d['keys'])} key(s), models {','.join(d['models'])}" for n, d in out.items()} or "none: no LLM API key set"


def _cd_key(c):
    return (c[0], c[1], c[3])


def _http():
    global _client
    if _client is None:
        _client = httpx.AsyncClient(limits=httpx.Limits(max_connections=50, max_keepalive_connections=20))
    return _client


def _extra(provider, model):
    """Keep reasoning short so compiles stay fast."""
    if "gpt-oss" in model:
        return {"reasoning_effort": os.environ.get("LLM_REASONING_EFFORT", "low")}
    if provider == "groq" and model.startswith("qwen/"):
        return {"reasoning_effort": "none"}
    if provider == "gemini":
        return {"reasoning_effort": "low"}
    return {}


def _max_tokens(model, n_rules):
    """Groq counts the requested max_tokens against the per-minute output limit, so ask
    for what a batch needs (measured: about 110 tokens per rule, plus reasoning)."""
    n = 400 + 300 * max(1, n_rules)
    if "gpt-oss" in model:
        n += 700  # reasoning tokens
    return min(n, 4000)


def _retry_after(r):
    try:
        return float(r.headers.get("retry-after") or "")
    except ValueError:
        pass
    m = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", r.text)
    if m:
        return int(m.group(1) or 0) * 60 + float(m.group(2))
    return None


_gate = None


def _get_gate():
    """At most LLM_CONCURRENCY calls in flight, so a burst of nights queues here
    instead of hammering the provider (429s still count against daily request limits)."""
    global _gate
    if _gate is None:
        _gate = asyncio.Semaphore(int(os.environ.get("LLM_CONCURRENCY", "3")))
    return _gate


async def complete(system, messages, deadline, n_rules=5):
    """Return (text, "provider/model"). Raises LLMError when nothing answered in time."""
    if not candidates():
        raise LLMError("no LLM API key set")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise LLMError("out of time")
    await asyncio.wait_for(_get_gate().acquire(), remaining)
    try:
        return await _complete(system, messages, deadline, n_rules)
    finally:
        _get_gate().release()


async def _complete(system, messages, deadline, n_rules):
    cands = candidates()
    last = "no attempt"
    while True:
        now = time.monotonic()
        for c in [c for c in cands if _cooldown.get(_cd_key(c), 0) <= now]:
            name, ki, key, model, base = c
            remaining = deadline - time.monotonic()
            if remaining < 0.7:
                raise LLMError(f"out of time ({last})")
            tag = f"{name}/{model}"
            body = {"model": model, "messages": [{"role": "system", "content": system}] + messages,
                    "temperature": 0, "max_tokens": _max_tokens(model, n_rules),
                    "response_format": {"type": "json_object"},
                    **_extra(name, model)}
            t0 = time.monotonic()
            try:
                r = await _http().post(f"{base}/chat/completions", json=body,
                                       headers={"Authorization": f"Bearer {key}"}, timeout=min(4.0, remaining))
            except (httpx.TimeoutException, httpx.TransportError) as e:
                USAGE["errors"] += 1
                last = f"{tag}: {type(e).__name__}"
                log.warning("llm %s key#%d transport error after %.2fs: %s", tag, ki, time.monotonic() - t0,
                            type(e).__name__)
                _cooldown[_cd_key(c)] = time.monotonic() + 5
                continue
            dt = time.monotonic() - t0
            if r.status_code == 200:
                data = r.json()
                usage = data.get("usage") or {}
                USAGE["calls"] += 1
                USAGE["prompt_tokens"] += usage.get("prompt_tokens") or 0
                USAGE["completion_tokens"] += usage.get("completion_tokens") or 0
                log.info("llm ok %s key#%d latency=%.2fs prompt_tokens=%s completion_tokens=%s totals=%s",
                         tag, ki, dt, usage.get("prompt_tokens"), usage.get("completion_tokens"), USAGE)
                return data["choices"][0]["message"].get("content") or "", tag
            USAGE["errors"] += 1
            last = f"{tag}: HTTP {r.status_code}"
            log.warning("llm %s key#%d HTTP %s after %.2fs: %s", tag, ki, r.status_code, dt, r.text[:160])
            if r.status_code == 429 or r.status_code >= 500:
                wait = _retry_after(r)
                _cooldown[_cd_key(c)] = time.monotonic() + max(1.0, min(wait or 5.0, 60.0))
            elif "json_validate_failed" in r.text:
                pass  # the model wrote bad JSON this time; try the next candidate
            elif r.status_code in (401, 403):
                _cooldown[_cd_key(c)] = time.monotonic() + 3600  # bad key
            else:
                # Unknown model or parameter: bench this candidate for a while.
                _cooldown[_cd_key(c)] = time.monotonic() + 300
        # Every candidate is cooling down. Wait for the first one while the budget
        # leaves room for a call.
        now = time.monotonic()
        soonest = min(_cooldown.get(_cd_key(c), 0) for c in cands)
        wait = max(0.05, soonest - now)
        if deadline - now < wait + 2.0:
            break
        log.info("llm all candidates cooling down, waiting %.1fs", wait)
        await asyncio.sleep(wait)
    raise LLMError(last)
