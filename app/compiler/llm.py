"""Async client for Groq's OpenAI-compatible chat completions endpoint.

Only rule texts are ever sent. Event data never reaches this module.
On 429 or 5xx the call moves to the next key, then the next model, inside the
caller's deadline. Keys are never logged.
"""
import asyncio
import logging
import os
import time

import httpx

log = logging.getLogger("nightwatch")

URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_MODELS = "qwen/qwen3.8-27b,openai/gpt-oss-120b,openai/gpt-oss-20b"

_client = None
_key_index = 0
# Usage totals since start, for the logs.
USAGE = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "errors": 0}


class LLMError(Exception):
    pass


def keys():
    raw = os.environ.get("GROQ_API_KEYS") or os.environ.get("GROQ_API_KEY") or ""
    return [k.strip() for k in raw.split(",") if k.strip()]


def models():
    raw = os.environ.get("LLM_MODELS") or DEFAULT_MODELS
    return [m.strip() for m in raw.split(",") if m.strip()]


def _http():
    global _client
    if _client is None:
        _client = httpx.AsyncClient(limits=httpx.Limits(max_connections=50, max_keepalive_connections=20))
    return _client


def _extra(model):
    """Model-specific request fields: keep reasoning short so compiles stay fast."""
    if model.startswith("openai/gpt-oss"):
        return {"reasoning_effort": os.environ.get("LLM_REASONING_EFFORT", "low")}
    if model.startswith("qwen/"):
        return {"reasoning_effort": "none"}
    return {}


async def _call(model, key, system, messages, timeout_s):
    body = {
        "model": model,
        "messages": [{"role": "system", "content": system}] + messages,
        "temperature": 0,
        "max_tokens": 4000,
        "response_format": {"type": "json_object"},
        **_extra(model),
    }
    return await _http().post(URL, json=body, headers={"Authorization": f"Bearer {key}"}, timeout=timeout_s)


async def complete(system, messages, deadline):
    """Return (text, model). Raises LLMError when nothing answered before the deadline."""
    global _key_index
    ks = keys()
    if not ks:
        raise LLMError("no GROQ_API_KEY set")
    last = "no attempt"
    while True:
        min_wait = None
        for model in models():
            tried_keys = 0
            while tried_keys < len(ks):
                remaining = deadline - time.monotonic()
                if remaining < 0.5:
                    raise LLMError(f"out of time ({last})")
                key = ks[_key_index % len(ks)]
                t0 = time.monotonic()
                try:
                    r = await _call(model, key, system, messages, min(4.0, remaining))
                except (httpx.TimeoutException, httpx.TransportError) as e:
                    USAGE["errors"] += 1
                    last = f"{model}: {type(e).__name__}"
                    log.warning("llm %s transport error after %.2fs: %s", model, time.monotonic() - t0,
                                type(e).__name__)
                    break  # a slow model: try the next one
                dt = time.monotonic() - t0
                if r.status_code == 200:
                    data = r.json()
                    usage = data.get("usage") or {}
                    USAGE["calls"] += 1
                    USAGE["prompt_tokens"] += usage.get("prompt_tokens", 0)
                    USAGE["completion_tokens"] += usage.get("completion_tokens", 0)
                    log.info("llm ok model=%s latency=%.2fs prompt_tokens=%s completion_tokens=%s totals=%s",
                             model, dt, usage.get("prompt_tokens"), usage.get("completion_tokens"), USAGE)
                    text = data["choices"][0]["message"].get("content") or ""
                    return text, model
                USAGE["errors"] += 1
                last = f"{model}: HTTP {r.status_code}"
                log.warning("llm %s HTTP %s after %.2fs: %s", model, r.status_code, dt, r.text[:160])
                if r.status_code == 429 or r.status_code >= 500:
                    try:
                        wait = float(r.headers.get("retry-after") or "")
                    except ValueError:
                        wait = None
                    if wait is not None:
                        min_wait = wait if min_wait is None else min(min_wait, wait)
                    if wait is not None and wait <= 1.0 and deadline - time.monotonic() > wait + 1.5:
                        await asyncio.sleep(wait)
                        continue
                    _key_index += 1
                    tried_keys += 1
                    continue
                break  # 4xx other than 429: this model will not work, try the next
        # Every model refused. Wait a little and go round again while the budget
        # still leaves time for one call (about 2 s).
        wait = min(min_wait if min_wait is not None else 1.0, 1.5)
        if deadline - time.monotonic() < wait + 2.0:
            break
        log.info("llm all models limited, waiting %.1fs", wait)
        await asyncio.sleep(wait)
    raise LLMError(last)
