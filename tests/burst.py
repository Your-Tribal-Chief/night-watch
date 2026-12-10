"""Latency under a burst: 30 money-out events for one account sent at once, plus 3 nights in parallel.

Usage: python tests/burst.py BASE_URL
"""
import asyncio
import json
import os
import sys
import time
import uuid

import httpx

# A private Hugging Face Space needs a token; the public one does not.
AUTH = {"Authorization": "Bearer " + os.environ["HF_TOKEN"]} if os.environ.get("HF_TOKEN") else {}

CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 1000,
        "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Rajshahi"}


def ts(m):
    return f"2026-12-10T22:{m:02d}:00+06:00"


async def night(c, base, lat):
    sid = "B-" + uuid.uuid4().hex[:8]
    start = {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": ts(0), "received_at": ts(0),
             "config": {"night_start": ts(0), "night_end": ts(59), "hold_capacity_per_hour": 5,
                        "gap_timeout_ms": 1500,
                        "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}],
                        "rules": {"version": "v", "default": {"decision": "APPROVE", "reason": "NONE"},
                                  "rules": []}}}
    r = await c.post(base + "/decide", json=start)
    assert r.status_code == 200, r.text
    evs = [{"session_id": sid, "seq": k + 2, "type": "MFS_CASHOUT", "ts": ts(1 + k), "received_at": ts(1 + k),
            "customer": CUST, "account_id": "A-1", "amount": 100, "agent_id": "G", "geo": "Dhaka"}
           for k in range(30)]

    async def send(e):
        t0 = time.monotonic()
        r = await c.post(base + "/decide", json=e)
        lat.append(time.monotonic() - t0)
        return r.json()
    res = await asyncio.gather(*(send(e) for e in evs))
    approved = sum(1 for b in res if b["decision"] == "APPROVE")
    assert approved == 10 and min(b["balance_after"] for b in res) == 0, res
    return approved


async def main():
    base = sys.argv[1].rstrip("/")
    lat = []
    async with httpx.AsyncClient(timeout=10, headers=AUTH) as c:
        await asyncio.gather(*(night(c, base, lat) for _ in range(3)))
    lat.sort()
    print(f"{len(lat)} requests, p50 {lat[len(lat) // 2] * 1000:.0f} ms, p95 {lat[int(len(lat) * .95)] * 1000:.0f} ms, "
          f"max {lat[-1] * 1000:.0f} ms")


asyncio.run(main())
