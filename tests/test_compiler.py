"""Compiler tests.

Offline: the deterministic post-checks accept every correct compilation.
Live (python tests/test_compiler.py): compile every case with the real LLM and report accuracy and latency.
"""
import asyncio
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.compiler import compile as compiler  # noqa: E402
from compiler_cases import CASES, CASES2, CASES3  # noqa: E402
ALL = CASES + CASES2 + CASES3


def canon(c):
    """Order of all/any children does not change meaning; list values keep their order."""
    if isinstance(c, dict):
        if "all" in c or "any" in c:
            k = "all" if "all" in c else "any"
            return {k: sorted((canon(x) for x in c[k]), key=lambda x: json.dumps(x, sort_keys=True))}
        if "not" in c:
            return {"not": canon(c["not"])}
        return {"fact": c.get("fact"), "op": c.get("op"),
                "value": None if c.get("op") == "is_missing" else c.get("value")}
    return c


def same(a, b):
    def norm(r):
        when = canon(r["when"])
        # undefined.* names are free text; only "undefined" matters
        s = json.dumps(when, sort_keys=True, ensure_ascii=False)
        return s, r["then"], r["stop"]
    a2 = json.loads(json.dumps(a))
    b2 = json.loads(json.dumps(b))
    for r in (a2, b2):
        _undef(r["when"])
    return norm(a2) == norm(b2)


def _undef(c):
    if isinstance(c, dict):
        for k in ("all", "any"):
            for x in c.get(k, []):
                _undef(x)
        if "not" in c:
            _undef(c["not"])
        if isinstance(c.get("fact"), str) and c["fact"].startswith("undefined."):
            c["fact"] = "undefined.*"


def test_post_checks_accept_expected():
    for text, expected in ALL:
        assert compiler.structure_errors(expected) == [], text
        assert compiler.text_errors(text, compiler.normalise(expected)) == [], text


def _exact(a, b):
    return json.dumps(a, sort_keys=True, ensure_ascii=False) == json.dumps(b, sort_keys=True, ensure_ascii=False)


async def live(target, batch=5, cases=None):
    """Compile cases in 5-rule batches (like a ruleset), pausing when rate limited.
    target is "model" (Groq) or "provider:model"."""
    from app.compiler import llm
    cases = cases or CASES
    provider, _, model = target.rpartition(":")
    provider = provider or "groq"
    all_cands = llm.candidates

    def only():
        keys = {c[1]: c for c in all_cands() if c[0] == provider}  # one candidate per key
        return [(c[0], c[1], c[2], model, c[4]) for c in keys.values()]
    llm.candidates = only
    llm._cooldown.clear()
    compiler._cache.clear()
    got = {}
    times = []
    texts = [t for t, _ in cases]
    for k in range(0, len(texts), batch):
        chunk = texts[k:k + batch]
        for _ in range(4):
            t0 = time.monotonic()
            res = await compiler.compile_many([t for t in chunk if t not in got], time.monotonic() + 7)
            dt = time.monotonic() - t0
            for t, r in res.items():
                if r is not None:
                    got[t] = r
            if all(t in got for t in chunk):
                times.append(dt)
                break
            await asyncio.sleep(25)  # rate limited: wait for the minute window
    exact = sem_ok = 0
    for text, expected in cases:
        g = got.get(text)
        if g is not None and _exact(g, expected):
            exact += 1
        if g is not None and same(g, expected):
            sem_ok += 1
        else:
            print("MISS:", text)
            print("  want:", json.dumps(expected, ensure_ascii=False))
            print("  got: ", json.dumps(g, ensure_ascii=False))
    times.sort()
    print(f"{target}: exact {exact}/{len(cases)}, semantic {sem_ok}/{len(cases)}, "
          f"5-rule batch latency p50 {times[len(times) // 2] if times else -1:.2f}s max "
          f"{times[-1] if times else -1:.2f}s")
    print("usage:", __import__("app.compiler.llm", fromlist=["USAGE"]).USAGE)


if __name__ == "__main__":
    from dotenv import load_dotenv
    import logging
    load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))
    logging.basicConfig(level=logging.WARNING)
    compiler._save_disk_cache = lambda: None  # don't write the cache during the eval
    args = sys.argv[1:]
    which = CASES3 if "--odd" in args else CASES2 if "--hard" in args else ALL if "--all" in args else CASES
    for m in [a for a in args if not a.startswith("--")] or ["qwen/qwen3.8-27b"]:
        asyncio.run(live(m, cases=which))
