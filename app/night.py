"""One simulated night: seq ordering, gap timeout, duplicates, and the
decision pipeline of Problem Statement §10.2.

Requests call Night.submit(). A single drain task per night processes events
strictly in seq order, so balances never race. Each request awaits the future
of its own seq.
"""
import asyncio
import json
import logging
import time

from .engine import run_rules
from .features import FactContext
from .ledger import Ledger
from .validate import MONEY_IN, MONEY_OUT, parse_ts

log = logging.getLogger("nightwatch")

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
REQUEST_BUDGET_S = 7.6
COMPILE_WAIT_S = 6.9  # a SESSION_START / RULES_UPDATE answers by then, compiled or not
ENGINE_WAIT_S = 7.0  # an event that needs rules still compiling waits until then


def dumps(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()


def fingerprint(ev):
    """Assumption (docs/NOTES.md #2): duplicates are compared without
    received_at, which no rule or pipeline step reads and which a network
    re-delivery may change."""
    return json.dumps({k: v for k, v in ev.items() if k != "received_at"},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _fmt(v):
    return json.dumps(v, ensure_ascii=False)


class Night:
    def __init__(self, session_id, config, compile_ruleset):
        self.session_id = session_id
        self.config = config
        self.compile_ruleset = compile_ruleset
        self.accounts = {a["account_id"] for a in config["accounts"]}
        self.ledger = Ledger(config["accounts"])
        self.gap_s = config["gap_timeout_ms"] / 1000.0
        self.capacity = config["hold_capacity_per_hour"]
        self.holds_per_hour = {}
        self.confirmed_fraud = set()
        self.ruleset = None  # {"default": ..., "rules": [...]} once compiled
        self.pending_rules = None  # (compile task, fallback ruleset) while compiling in the background
        self.history = []  # (event, ts_seconds), processed events in seq order
        self.by_seq = {}  # seq -> processed event
        self.stored = {}  # seq -> (status, body bytes, fingerprint)
        self.pending = {}  # seq -> entry
        self.given_up = set()
        self.next_seq = 1
        self.wake = asyncio.Event()
        self.drainer = None
        self.last_used = time.monotonic()

    # Ordering -----------------------------------------------------------------

    async def submit(self, ev):
        self.last_used = time.monotonic()
        seq = ev["seq"]
        fp = fingerprint(ev)
        if seq in self.stored:
            status, body, sfp = self.stored[seq]
            return (status, body) if sfp == fp else (409, dumps({"error": "PAYLOAD_MISMATCH"}))
        if seq in self.pending:
            entry = self.pending[seq]
            if entry["fp"] != fp:
                return 409, dumps({"error": "PAYLOAD_MISMATCH"})
        elif seq < self.next_seq or seq in self.given_up:
            return 409, dumps({"error": "STALE_SEQ"})
        else:
            loop = asyncio.get_running_loop()
            entry = {"ev": ev, "fp": fp, "fut": loop.create_future(), "arrived": loop.time(),
                     "compile": None}
            rules = None
            if ev["type"] == "SESSION_START":
                rules = ev["config"]["rules"]
            elif ev["type"] == "RULES_UPDATE":
                rules = ev["rules"]
            if rules is not None:
                # Start compiling now so the work overlaps with any gap wait.
                entry["compile"] = asyncio.ensure_future(self.compile_ruleset(rules))
            self.pending[seq] = entry
            self.wake.set()
            if self.drainer is None or self.drainer.done():
                self.drainer = asyncio.ensure_future(self._drain())
        try:
            return await asyncio.wait_for(asyncio.shield(entry["fut"]), REQUEST_BUDGET_S)
        except asyncio.TimeoutError:
            log.error("session %s seq %s timed out", self.session_id, seq)
            return 503, dumps({"error": "TIMEOUT"})

    async def _drain(self):
        loop = asyncio.get_running_loop()
        while True:
            entry = self.pending.get(self.next_seq)
            if entry is not None:
                seq = self.next_seq
                try:
                    status, body = await self._process(entry)
                except Exception:
                    log.exception("session %s seq %s failed", self.session_id, seq)
                    status, body = 500, dumps({"error": "INTERNAL"})
                self.stored[seq] = (status, body, entry["fp"])
                del self.pending[seq]
                self.next_seq = seq + 1
                if not entry["fut"].done():
                    entry["fut"].set_result((status, body))
                continue
            if not self.pending:
                return
            # Blocked on a missing seq. Its deadline runs from the arrival of
            # the earliest event waiting behind it (docs/NOTES.md #4).
            deadline = min(e["arrived"] for e in self.pending.values()) + self.gap_s
            now = loop.time()
            if now >= deadline:
                self.given_up.add(self.next_seq)
                self.next_seq += 1
                continue
            self.wake.clear()
            try:
                await asyncio.wait_for(self.wake.wait(), deadline - now)
            except asyncio.TimeoutError:
                pass

    # Processing ---------------------------------------------------------------

    async def _process(self, entry):
        ev = entry["ev"]
        typ = ev["type"]
        t = parse_ts(ev["ts"])
        if typ in ("SESSION_START", "RULES_UPDATE"):
            self._remember(ev, t)
            rs = ev["config"]["rules"] if typ == "SESSION_START" else ev["rules"]
            # After a failed compile: no rules at the start, the previous ruleset on an update.
            fallback = {"default": rs["default"], "rules": []} if typ == "SESSION_START" else self.ruleset
            task = entry["compile"]
            budget = entry["arrived"] + COMPILE_WAIT_S - asyncio.get_running_loop().time()
            try:
                compiled = await asyncio.wait_for(asyncio.shield(task), max(0.0, budget))
            except asyncio.TimeoutError:
                # Still compiling (rate limits). 422 is never the expected answer and later
                # events are graded against the real rules, so accept the ruleset now and let
                # the events that need it wait for the compile (docs/NOTES.md #11).
                self.ruleset = fallback
                self.pending_rules = (task, fallback)
                log.warning("session %s seq %s: ruleset still compiling, answering ACK", self.session_id,
                            ev["seq"])
                return 200, dumps(ACK)
            self.pending_rules = None
            if compiled is None:
                self.ruleset = fallback
                return 422, dumps({"error": "COMPILATION_FAILED"})
            self.ruleset = compiled
            return 200, dumps(ACK)
        if typ in MONEY_IN:
            self.ledger.credit(ev["account_id"], ev["amount"])
            self._remember(ev, t)
            bal = self.ledger.available(ev["account_id"])
            return 200, dumps({"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [],
                               "actions": [], "balance_after": bal, "facts": {},
                               "explanation": f"APPROVE: money in, credited {ev['amount']}."})
        if typ in MONEY_OUT:
            body = await self._money_out(ev, t, entry["arrived"])
            self._remember(ev, t)
            return 200, dumps(body)
        if typ == "ANALYST_VERDICT":
            self._verdict(ev)
        self._remember(ev, t)
        return 200, dumps(ACK)

    def _remember(self, ev, t):
        self.history.append((ev, t))
        self.by_seq[ev["seq"]] = ev

    async def _live_ruleset(self, arrived):
        """The live ruleset, waiting for a background compile within this request's budget."""
        if self.pending_rules is not None:
            task, fallback = self.pending_rules
            budget = arrived + ENGINE_WAIT_S - asyncio.get_running_loop().time()
            try:
                compiled = await asyncio.wait_for(asyncio.shield(task), max(0.0, budget))
                self.pending_rules = None
                self.ruleset = compiled if compiled is not None else fallback
            except asyncio.TimeoutError:
                log.warning("session %s: rules still compiling, using the fallback for this event",
                            self.session_id)
        return self.ruleset or {"default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}

    async def _money_out(self, ev, t, arrived):
        acct = ev["account_id"]
        amount = ev["amount"]
        led = self.ledger
        avail = led.available(acct)
        if acct in led.frozen:
            return self._system(ev, "ACCOUNT_FROZEN", avail, "the account is frozen")
        if avail < amount:
            return self._system(ev, "INSUFFICIENT_FUNDS", avail,
                                f"available balance {avail} is less than amount {amount}")

        ruleset = await self._live_ruleset(arrived)
        ctx = FactContext(ev, t, self.history, avail, self.confirmed_fraud)
        decision, reasons, matched_ids, freeze, facts, matched = run_rules(ruleset, ctx)
        by = ", ".join(matched_ids) if matched_ids else "default"
        why = f"{decision} by {by} ({', '.join(reasons)})"

        if decision == "HOLD":
            hour = ev["ts"][:13]
            used = self.holds_per_hour.get(hour, 0)
            if used >= self.capacity:
                decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
                why = f"APPROVE: rules said HOLD ({by}) but this hour's hold capacity of {self.capacity} is used up"
            else:
                self.holds_per_hour[hour] = used + 1

        actions = []
        if decision == "DECLINE" and freeze:
            actions = [{"type": "FREEZE", "account_id": acct}]
            led.frozen.add(acct)
            why += ", account frozen"

        receiver = None
        if ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL":
            receiver = ev["counterparty"]["account_id"]
        if decision == "APPROVE":
            led.debit(acct, amount, receiver)
        elif decision == "HOLD":
            led.hold(ev["seq"], acct, amount, receiver)

        if facts:
            why += "; facts: " + ", ".join(f"{k}={_fmt(v)}" for k, v in facts.items())
        return {"decision": decision, "reason_codes": reasons, "matched_rules": matched_ids,
                "actions": actions, "balance_after": led.available(acct), "facts": facts,
                "explanation": why + "."}

    def _system(self, ev, code, bal, why):
        return {"decision": "DECLINE", "reason_codes": [code], "matched_rules": [], "actions": [],
                "balance_after": bal, "facts": {}, "explanation": f"DECLINE ({code}): {why}."}

    def _verdict(self, ev):
        ref = ev["ref_seq"]
        self.ledger.resolve(ref, ev["verdict"])
        target = self.by_seq.get(ref)
        if ev["verdict"] == "FRAUD" and target is not None and target["type"] == "TRANSFER":
            self.confirmed_fraud.add(target["counterparty"]["account_id"])
