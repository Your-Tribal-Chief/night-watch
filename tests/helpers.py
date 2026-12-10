"""Shared helpers: in-process client with a stub compiler, and event builders."""
import asyncio
import json
import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx  # noqa: E402

from app.compiler import compile as compiler  # noqa: E402
from app import main  # noqa: E402

STUB = {}


async def _stub(texts, deadline):
    return {t: STUB.get(t) for t in texts}


compiler.compile_many = _stub


def leaf(fact, op, value=None):
    return {"fact": fact, "op": op, "value": value}


def rule(text, when, decision, reason, freeze=False, stop=False, rid=None, priority=10, enabled=True):
    """Register a compiled rule under `text` and return the JSON rule entry."""
    STUB[text] = {"when": when, "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": stop}
    return {"id": rid or text[:12], "priority": priority, "enabled": enabled, "text": text}


def ruleset(rules, default=("APPROVE", "NONE"), version="V"):
    return {"version": version, "default": {"decision": default[0], "reason": default[1]}, "rules": rules}


CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 1000,
        "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Rajshahi"}


def ts(minute, hour=22):
    h = hour + minute // 60
    m = minute % 60
    return f"2026-12-10T{h:02d}:{m:02d}:00+06:00"


class Night:
    def __init__(self, accounts=None, rules=None, capacity=5, gap_ms=1500):
        self.sid = "S-" + uuid.uuid4().hex[:8]
        self.seq = 0
        self.accounts = accounts or [{"account_id": "A-1", "customer_id": "C-1", "balance": 100000}]
        self.rules = rules or ruleset([])
        self.capacity = capacity
        self.gap_ms = gap_ms

    def ev(self, typ, minute, seq=None, **fields):
        if seq is None:
            self.seq += 1
            seq = self.seq
        e = {"session_id": self.sid, "seq": seq, "type": typ, "ts": ts(minute), "received_at": ts(minute)}
        e.update(fields)
        return e

    def start(self):
        return self.ev("SESSION_START", 0, config={
            "night_start": ts(0), "night_end": ts(0, 23), "hold_capacity_per_hour": self.capacity,
            "gap_timeout_ms": self.gap_ms, "accounts": self.accounts, "rules": self.rules})

    def transfer(self, minute, amount, cp="X-9", first_seen=None, rail="NPSB", acct="A-1", cust=None,
                 device="D-1", geo="Dhaka", memo=None, seq=None):
        f = {"customer": cust or CUST, "account_id": acct, "amount": amount, "rail": rail, "device_id": device,
             "geo": geo, "counterparty": {"account_id": cp, "bank": "B", "name": "N", "first_seen": first_seen}}
        if memo is not None:
            f["memo"] = memo
        return self.ev("TRANSFER", minute, seq=seq, **f)

    def cashout(self, minute, amount, agent="AG-1", acct="A-1", cust=None, seq=None):
        return self.ev("MFS_CASHOUT", minute, seq=seq, customer=cust or CUST, account_id=acct, amount=amount,
                       agent_id=agent, geo="Dhaka")

    def card(self, minute, amount, card="K-1", acct="A-1", seq=None):
        return self.ev("CARD_TXN", minute, seq=seq, customer=CUST, account_id=acct, amount=amount, card_id=card,
                       merchant={"id": "M", "category": "GROCERY", "country": "BD"}, entry_mode="POS")

    def salary(self, minute, amount, acct="A-1", seq=None):
        return self.ev("SALARY_CREDIT", minute, seq=seq, customer=CUST, account_id=acct, amount=amount,
                       source="ACME")

    def login(self, minute, success, device="D-1", seq=None):
        return self.ev("LOGIN", minute, seq=seq, customer=CUST, device_id=device, geo="Dhaka", success=success)

    def verdict(self, minute, ref, verdict, seq=None):
        return self.ev("ANALYST_VERDICT", minute, seq=seq, ref_seq=ref, verdict=verdict)


def client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://t", timeout=10)


async def post(c, ev, raw=None):
    body = raw if raw is not None else json.dumps(ev, ensure_ascii=False).encode()
    r = await c.post("/decide", content=body, headers={"content-type": "application/json"})
    return r.status_code, r.json(), r.content


def run(coro):
    return asyncio.run(coro)
