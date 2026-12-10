"""End-to-end mechanics through the HTTP layer, with a stub compiler."""
import asyncio
import json
import time

from helpers import Night, client, leaf, post, rule, ruleset, run, CUST

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def test_duplicate_after_rules_update_and_mismatch():
    async def go():
        hold_big = rule("svc: hold big", leaf("event.amount", "gte", 1000), "HOLD", "MULE_ACTIVITY")
        n = Night(rules=ruleset([hold_big]))
        async with client() as c:
            assert (await post(c, n.start()))[1] == ACK
            t = n.transfer(5, 5000)
            s1, b1, raw1 = await post(c, t)
            assert b1["decision"] == "HOLD" and b1["balance_after"] == 95000
            upd = n.ev("RULES_UPDATE", 6, rules=ruleset([]))
            assert (await post(c, upd))[1] == ACK
            dup = dict(t, received_at="2026-12-10T23:59:00+06:00")
            s2, b2, raw2 = await post(c, dup)
            assert (s2, raw2) == (s1, raw1)
            changed = dict(t, amount=6000)
            assert (await post(c, changed))[:2] == (409, {"error": "PAYLOAD_MISMATCH"})
            # after the update nothing matches: default APPROVE
            s, b, _ = await post(c, n.transfer(7, 5000))
            assert b["decision"] == "APPROVE" and b["balance_after"] == 90000
    run(go())


def test_gap_timeout_then_stale():
    async def go():
        n = Night(gap_ms=300)
        async with client() as c:
            await post(c, n.start())
            lost = n.login(1, False)  # seq 2, never sent
            later = n.login(2, False)  # seq 3
            t0 = time.monotonic()
            s, b, _ = await post(c, later)
            assert s == 200 and b == ACK
            assert time.monotonic() - t0 >= 0.29
            assert (await post(c, lost))[:2] == (409, {"error": "STALE_SEQ"})
    run(go())


def test_out_of_order_wave():
    async def go():
        r = rule("svc: two fails", leaf("f.failed_logins_20m", "gte", 2), "DECLINE", "ACCOUNT_TAKEOVER")
        n = Night(rules=ruleset([r]))
        async with client() as c:
            await post(c, n.start())
            a, b, t = n.login(1, False), n.login(2, False), n.transfer(3, 100)

            async def late(ev, d):
                await asyncio.sleep(d)
                return await post(c, ev)
            res = await asyncio.gather(late(t, 0), late(b, 0.05), late(a, 0.1))
            assert res[0][1]["decision"] == "DECLINE"
            assert res[0][1]["facts"] == {"f.failed_logins_20m": 2}
    run(go())


def test_validation_errors():
    async def go():
        n = Night()
        async with client() as c:
            assert (await post(c, None, raw=b"{bad"))[:2] == (400, {"error": "MALFORMED_JSON"})
            assert (await post(c, None, raw=b"[1]"))[:2] == (400, {"error": "MALFORMED_JSON"})
            assert (await post(c, None, raw=b'{"a": NaN}'))[:2] == (400, {"error": "MALFORMED_JSON"})
            assert (await post(c, n.login(1, False)))[:2] == (400, {"error": "UNKNOWN_SESSION"})
            await post(c, n.start())
            t = n.transfer(1, 100)
            for mutate, code in [
                (lambda e: e.pop("amount"), "MISSING_FIELD"),
                (lambda e: e.__setitem__("amount", None), "MISSING_FIELD"),
                (lambda e: e.__setitem__("amount", 0), "INVALID_FIELD"),
                (lambda e: e.__setitem__("amount", True), "INVALID_FIELD"),
                (lambda e: e.__setitem__("amount", 100.0), "INVALID_FIELD"),
                (lambda e: e.__setitem__("rail", "SWIFT"), "INVALID_FIELD"),
                (lambda e: e.__setitem__("ts", "2026-12-10T22:01:00Z"), "INVALID_FIELD"),
                (lambda e: e.__setitem__("ts", "2026-02-30T22:01:00+06:00"), "INVALID_FIELD"),
                (lambda e: e.__setitem__("received_at", "2026-12-10T21:00:00+06:00"), "INVALID_FIELD"),
                (lambda e: e["counterparty"].pop("first_seen"), "MISSING_FIELD"),
                (lambda e: e["counterparty"].__setitem__("first_seen", "2026-13-01"), "INVALID_FIELD"),
                (lambda e: e.__setitem__("type", "WIRE"), "UNKNOWN_TYPE"),
                (lambda e: e.__setitem__("account_id", "A-404"), "UNKNOWN_ACCOUNT"),
                (lambda e: e.__setitem__("seq", 0), "INVALID_FIELD"),
                (lambda e: e["customer"].__setitem__("segment", "VIP"), "INVALID_FIELD"),
            ]:
                e = json.loads(json.dumps(t))
                mutate(e)
                assert (await post(c, e))[:2] == (400, {"error": code}), code
            internal = n.transfer(1, 100, cp="A-404", rail="INTERNAL", seq=t["seq"])
            assert (await post(c, internal))[:2] == (400, {"error": "UNKNOWN_ACCOUNT"})
            # the seq was never taken: the valid event still goes through
            ok = dict(t, memo=None)
            s, b, _ = await post(c, ok)
            assert s == 200 and b["decision"] == "APPROVE"
    run(go())


def test_freeze_and_frozen_account():
    async def go():
        r = rule("svc: freeze big", leaf("event.amount", "gte", 50000), "DECLINE", "ACCOUNT_TAKEOVER",
                 freeze=True, stop=True)
        n = Night(rules=ruleset([r]))
        async with client() as c:
            await post(c, n.start())
            b = (await post(c, n.transfer(1, 60000)))[1]
            assert b["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
            assert b["decision"] == "DECLINE" and b["balance_after"] == 100000
            b = (await post(c, n.cashout(2, 10)))[1]
            assert b["reason_codes"] == ["ACCOUNT_FROZEN"] and b["matched_rules"] == [] and b["actions"] == []
            b = (await post(c, n.salary(3, 500)))[1]
            assert b["decision"] == "APPROVE" and b["balance_after"] == 100500
    run(go())


def test_insufficient_funds():
    async def go():
        n = Night(accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 100}])
        async with client() as c:
            await post(c, n.start())
            b = (await post(c, n.transfer(1, 101)))[1]
            assert b["reason_codes"] == ["INSUFFICIENT_FUNDS"] and b["balance_after"] == 100
            b = (await post(c, n.transfer(2, 100)))[1]
            assert b["decision"] == "APPROVE" and b["balance_after"] == 0
    run(go())


def test_hold_capacity_and_hour_rollover():
    async def go():
        r = rule("svc: hold all", {"all": []}, "HOLD", "MULE_ACTIVITY")
        n = Night(rules=ruleset([r]), capacity=1)
        async with client() as c:
            await post(c, n.start())
            b1 = (await post(c, n.transfer(10, 100)))[1]
            b2 = (await post(c, n.transfer(20, 100)))[1]
            b3 = (await post(c, n.transfer(61, 100)))[1]  # 23:01, new hour
            assert b1["decision"] == "HOLD"
            assert b2["decision"] == "APPROVE" and b2["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
            assert b2["matched_rules"] == b1["matched_rules"]
            assert b3["decision"] == "HOLD"
            assert b3["balance_after"] == 100000 - 300
    run(go())


def test_internal_transfers_and_verdicts():
    async def go():
        r = rule("svc: hold 500", leaf("event.amount", "eq", 500), "HOLD", "MULE_ACTIVITY")
        accts = [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000},
                 {"account_id": "A-2", "customer_id": "C-2", "balance": 0}]
        n = Night(accounts=accts, rules=ruleset([r]))
        c2 = dict(CUST, id="C-2")
        async with client() as c:
            await post(c, n.start())
            b = (await post(c, n.transfer(1, 100, cp="A-2", rail="INTERNAL")))[1]
            assert b["decision"] == "APPROVE" and b["balance_after"] == 900
            held = n.transfer(2, 500, cp="A-2", rail="INTERNAL")
            assert (await post(c, held))[1]["balance_after"] == 400
            # A-2 got 100 so far; spend 100 from it to observe its balance
            b = (await post(c, n.transfer(3, 100, acct="A-2", cust=c2)))[1]
            assert b["balance_after"] == 0
            assert (await post(c, n.verdict(4, held["seq"], "LEGIT")))[1] == ACK
            b = (await post(c, n.transfer(5, 100, acct="A-2", cust=c2, cp="X-1")))[1]
            assert b["balance_after"] == 400  # 500 credited on LEGIT, minus 100
            # second verdict changes nothing; FRAUD on resolved hold has no money effect
            await post(c, n.verdict(6, held["seq"], "FRAUD"))
            b = (await post(c, n.transfer(7, 1, cp="X-1")))[1]
            assert b["balance_after"] == 399
    run(go())


def test_fraud_verdict_release_and_confirmed_fraud():
    async def go():
        hold = rule("svc: hold 700", leaf("event.amount", "eq", 700), "HOLD", "MULE_ACTIVITY")
        cf = rule("svc: confirmed", leaf("counterparty.confirmed_fraud", "eq", True), "DECLINE", "MULE_ACTIVITY")
        n = Night(rules=ruleset([hold, cf]))
        async with client() as c:
            await post(c, n.start())
            approved = n.transfer(1, 10, cp="X-BAD")
            b = (await post(c, approved))[1]
            assert b["facts"]["counterparty.confirmed_fraud"] is False
            held = n.transfer(2, 700, cp="X-OTHER")
            assert (await post(c, held))[1]["balance_after"] == 100000 - 710
            await post(c, n.verdict(3, held["seq"], "FRAUD"))
            await post(c, n.verdict(4, approved["seq"], "FRAUD"))
            await post(c, n.verdict(5, 999, "FRAUD"))  # future seq: nothing
            b = (await post(c, n.transfer(6, 10, cp="X-BAD")))[1]
            assert b["decision"] == "DECLINE" and b["balance_after"] == 100000 - 10
            b = (await post(c, n.transfer(7, 10, cp="X-OTHER")))[1]
            assert b["decision"] == "DECLINE"
    run(go())


def test_rush_on_one_account_matches_sequential():
    async def go():
        n = Night(accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}])
        async with client() as c:
            await post(c, n.start())
            evs = [n.cashout(1, 100) for _ in range(30)]
            res = await asyncio.gather(*(post(c, e) for e in reversed(evs)))
            res = list(reversed(res))
            decisions = [r[1]["decision"] for r in res]
            assert decisions == ["APPROVE"] * 10 + ["DECLINE"] * 20
            assert [r[1]["balance_after"] for r in res][9:] == [0] * 21
    run(go())


def test_two_nights_isolated():
    async def go():
        n1, n2 = Night(), Night()
        async with client() as c:
            await asyncio.gather(post(c, n1.start()), post(c, n2.start()))
            r = await asyncio.gather(post(c, n1.transfer(1, 1000)), post(c, n2.transfer(1, 3000)))
            assert r[0][1]["balance_after"] == 99000 and r[1][1]["balance_after"] == 97000
    run(go())


def test_compilation_failed_422():
    async def go():
        n = Night(rules=ruleset([{"id": "R", "priority": 1, "enabled": True, "text": "not in stub"}],
                                default=("HOLD", "NONE")))
        async with client() as c:
            s, b, raw = await post(c, n.start())
            assert (s, b) == (422, {"error": "COMPILATION_FAILED"})
            assert (await post(c, n.start()))[2] == raw  # duplicate gets the same 422
            b = (await post(c, n.transfer(1, 10)))[1]
            assert b["decision"] == "HOLD" and b["reason_codes"] == ["NONE"]
            good = rule("svc: approve all", {"all": []}, "APPROVE", "NONE")
            assert (await post(c, n.ev("RULES_UPDATE", 2, rules=ruleset([good]))))[1] == ACK
            bad = n.ev("RULES_UPDATE", 3, rules=ruleset([{"id": "Q", "priority": 1, "enabled": True,
                                                            "text": "also not in stub"}]))
            assert (await post(c, bad))[0] == 422
            b = (await post(c, n.transfer(4, 10)))[1]
            assert b["matched_rules"] == ["svc: approve"]  # previous ruleset stays
    run(go())


def test_disabled_rule_and_stop_and_priority():
    async def go():
        a = rule("svc: a", {"all": []}, "HOLD", "MULE_ACTIVITY", rid="B", priority=5)
        b_ = rule("svc: b", {"all": []}, "DECLINE", "CARD_TESTING", rid="A", priority=5, stop=True)
        d = rule("svc: disabled", leaf("f.out_count_10m", "gte", 0), "DECLINE", "NONE", rid="Z", enabled=False)
        late = rule("svc: late", leaf("f.cashouts_10m", "gte", 0), "DECLINE", "NONE", rid="C", priority=9)
        n = Night(rules=ruleset([a, b_, d, late]))
        async with client() as c:
            await post(c, n.start())
            b = (await post(c, n.transfer(1, 10)))[1]
            assert b["matched_rules"] == ["A"] and b["decision"] == "DECLINE"
            assert b["facts"] == {"f.cashouts_10m": 0}  # read by an enabled rule, even unevaluated
    run(go())


def test_slow_compile_answers_ack_and_rules_apply_later():
    from app.compiler import compile as compiler

    async def go():
        r = rule("svc: slow decline", {"all": []}, "DECLINE", "MULE_ACTIVITY")
        fast = compiler.compile_many

        async def slow(texts, deadline):
            await asyncio.sleep(8.0)
            return await fast(texts, deadline)
        compiler.compile_many = slow
        try:
            n = Night(rules=ruleset([r]))
            async with client() as c:
                t0 = time.monotonic()
                s, b, _ = await post(c, n.start())
                assert (s, b) == (200, ACK) and 6.5 < time.monotonic() - t0 < 7.5
                s, b, _ = await post(c, n.transfer(1, 10))
                assert b["decision"] == "DECLINE" and b["matched_rules"] == ["svc: slow de"]
        finally:
            compiler.compile_many = fast
    run(go())
