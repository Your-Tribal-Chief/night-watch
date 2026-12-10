"""Replay a night file (Night_Watch_Night_0.json format) against a base URL and diff.

Usage: python tests/replay.py BASE_URL [NIGHT_FILE ...]

seq waves go one at a time. An ooo block is sent concurrently in the wave's
order with a 50 ms stagger. The session_id is rewritten so reruns don't collide.
"""
import asyncio
import json
import sys
import os
import uuid

import httpx

# A private Hugging Face Space needs a token; the public one does not.
AUTH = {"Authorization": "Bearer " + os.environ["HF_TOKEN"]} if os.environ.get("HF_TOKEN") else {}

GRADED = ("decision", "reason_codes", "matched_rules", "actions", "balance_after")


def diff(expected_status, expected, status, got):
    out = []
    if status != expected_status:
        return [f"status {status} != {expected_status} body={got}"]
    if "error" in expected:
        if got.get("error") != expected["error"]:
            out.append(f"error {got.get('error')} != {expected['error']}")
        return out
    for k in GRADED:
        if k == "balance_after" and expected.get(k) is None and got.get(k) is None:
            continue
        if got.get(k) != expected.get(k):
            out.append(f"{k}: got {got.get(k)!r} want {expected.get(k)!r}")
    ef, gf = expected.get("facts") or {}, got.get("facts") or {}
    for k, v in ef.items():
        if k not in gf or gf[k] != v or type(gf[k]) is not type(v):
            out.append(f"facts[{k}]: got {gf.get(k, '<absent>')!r} want {v!r}")
    return out


async def post(client, base, ev):
    r = await client.post(base + "/decide", content=json.dumps(ev, ensure_ascii=False).encode(),
                          headers={"content-type": "application/json"})
    try:
        body = r.json()
    except Exception:
        body = {"_raw": r.text}
    return r.status_code, body


async def replay(base, path):
    night = json.load(open(path, encoding="utf-8"))
    sid = f"T-{uuid.uuid4().hex[:8]}"
    deliveries = night["deliveries"]
    for d in deliveries:
        if "session_id" in d["event"]:
            d["event"]["session_id"] = sid
    fails = 0
    checks = 0
    async with httpx.AsyncClient(timeout=10, headers=AUTH) as client:
        i = 0
        while i < len(deliveries):
            d = deliveries[i]
            if d.get("wave") == "ooo":
                block = d.get("block", 0)
                group = []
                while i < len(deliveries) and deliveries[i].get("wave") == "ooo" \
                        and deliveries[i].get("block", 0) == block:
                    group.append(deliveries[i])
                    i += 1
                order = night["waves"][block]["order"] if block < len(night.get("waves", [])) else None
                if order:
                    by_seq = {}
                    for g in group:
                        by_seq.setdefault(g["event"].get("seq"), []).append(g)
                    ordered = []
                    for s in order:
                        if by_seq.get(s):
                            ordered.append(by_seq[s].pop(0))
                    ordered += [g for lst in by_seq.values() for g in lst]
                    group = ordered

                async def fire(g, delay):
                    await asyncio.sleep(delay)
                    return g, await post(client, base, g["event"])

                results = await asyncio.gather(*(fire(g, k * 0.05) for k, g in enumerate(group)))
            else:
                results = [(d, await post(client, base, d["event"]))]
                i += 1
            for g, (status, body) in results:
                checks += 1
                errs = diff(g["status"], g.get("body") or {}, status, body)
                tag = f"seq {g['event'].get('seq')} {g['event'].get('type')}"
                if errs:
                    fails += 1
                    print(f"FAIL {tag}: " + "; ".join(errs))
                else:
                    print(f"ok   {tag}")
    print(f"{path}: {checks - fails}/{checks} deliveries match")
    return fails


async def main():
    base = sys.argv[1].rstrip("/")
    files = sys.argv[2:] or ["Night_Watch_Night_0.json"]
    total = 0
    for f in files:
        total += await replay(base, f)
    sys.exit(1 if total else 0)


if __name__ == "__main__":
    asyncio.run(main())
