"""Thin async wrapper around the Anthropic Messages API.

Only rule texts are ever sent. Event data never reaches this module.
"""
import os

import anthropic

_client = None


def model():
    return os.environ.get("LLM_MODEL", "claude-sonnet-5-5")


def effort():
    return os.environ.get("LLM_EFFORT", "low")


def client():
    global _client
    if _client is None:
        _client = anthropic.AsyncAnthropic(max_retries=0)
    return _client


async def complete(system, messages, timeout_s):
    """Return the text of one completion. Raises on API errors and timeouts."""
    resp = await client().messages.create(
        model=model(),
        max_tokens=2000,
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        messages=messages,
        output_config={"effort": effort()},
        timeout=timeout_s,
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError("model refused")
    return "".join(b.text for b in resp.content if b.type == "text")
