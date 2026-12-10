"""Unit tests: strict evaluator and feature definitions."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.engine import eval_cond, combine_outcomes  # noqa: E402
from app.features import FactContext, MISSING  # noqa: E402
from app.validate import parse_ts  # noqa: E402


class Facts(dict):
    def get(self, k, d=None):
        return dict.get(self, k, MISSING)


def L(fact, op, value=None):
    return {"fact": fact, "op": op, "value": value}


def test_strict_types():
    f = Facts({"b": True, "n": 1, "s": "7000", "big": 2 ** 40, "z": None, "e": ""})
    assert not eval_cond(L("b", "eq", 1), f)
    assert not eval_cond(L("n", "eq", True), f)
    assert not eval_cond(L("b", "neq", 1), f)  # type mismatch is false, even for neq
    assert not eval_cond(L("s", "gte", 1), f)
    assert not eval_cond(L("b", "gt", 0), f)
    assert eval_cond(L("big", "gt", 2 ** 39), f)
    assert not eval_cond(L("n", "in", [True, "1"]), f)
    assert eval_cond(L("n", "in", [True, 1]), f)
    assert not eval_cond(L("missing", "not_in", []), f)
    assert eval_cond(L("n", "not_in", []), f)
    assert not eval_cond(L("n", "in", []), f)
    assert eval_cond({"not": L("missing", "neq", 5)}, f)
    assert eval_cond(L("z", "is_missing"), f) and eval_cond(L("missing", "is_missing"), f)
    assert not eval_cond(L("e", "is_missing"), f)
    assert eval_cond({"all": []}, f) and not eval_cond({"any": []}, f)


def test_contains_any():
    f = Facts({"m": "Send ক্যাশ NOW", "n": 5, "e": ""})
    assert eval_cond(L("m", "contains_any", ["now"]), f)
    assert eval_cond(L("m", "contains_any", ["ক্যাশ"]), f)
    assert eval_cond(L("m", "contains_any", [""]), f)
    assert eval_cond(L("e", "contains_any", [""]), f)
    assert not eval_cond(L("m", "contains_any", []), f)
    assert not eval_cond(L("n", "contains_any", ["5"]), f)
    assert not eval_cond(L("missing", "contains_any", [""]), f)


def test_combine():
    def r(d, reason, freeze=False):
        return {"then": {"decision": d, "reason": reason, "freeze": freeze}}
    assert combine_outcomes([], {"decision": "HOLD", "reason": "NONE"}) == ("HOLD", ["NONE"], False)
    assert combine_outcomes([r("HOLD", "MULE_ACTIVITY"), r("DECLINE", "CARD_TESTING", True)], None) == \
        ("DECLINE", ["MULE_ACTIVITY", "CARD_TESTING"], True)
    assert combine_outcomes([r("APPROVE", "NONE"), r("HOLD", "MULE_ACTIVITY")], None) == \
        ("HOLD", ["MULE_ACTIVITY"], False)


CUST = {"id": "C-1", "home_geo": "Dhaka", "avg_monthly_out": 0}


def ev(typ, minute, seq, **kw):
    e = {"type": typ, "seq": seq, "ts": f"2026-12-10T{22 + minute // 60:02d}:{minute % 60:02d}:00+06:00",
         "customer": CUST}
    e.update(kw)
    return e


def ctx(history, cur, balance=1000, fraud=()):
    hist = [(e, parse_ts(e["ts"])) for e in history]
    return FactContext(cur, parse_ts(cur["ts"]), hist, balance, set(fraud))


def test_window_edges_and_current_flags():
    h = [ev("TRANSFER", 0, 2, account_id="A-1", amount=10, counterparty={"account_id": "X", "first_seen": None}),
         ev("TRANSFER", 1, 3, account_id="A-2", amount=20, counterparty={"account_id": "X", "first_seen": None}),
         ev("BILL_PAY", 5, 4, account_id="A-1", amount=30)]
    cur = ev("TRANSFER", 10, 5, account_id="A-3", amount=40, geo="Dhaka",
             counterparty={"account_id": "X", "first_seen": "2026-12-01"})
    c = ctx(h, cur)
    assert c.get("f.payers_60m") == 2  # current does not count
    assert c.get("f.senders_to_cp_60m") == 3  # current counts
    assert c.get("f.senders_15m") == 3
    c2 = ctx(h, dict(cur, ts="2026-12-10T22:15:00+06:00"))
    assert c2.get("f.senders_15m") == 3  # minute 0 is exactly t-15: included
    c3 = ctx(h, dict(cur, ts="2026-12-10T22:15:01+06:00"))
    assert c3.get("f.senders_15m") == 2
    assert c.get("counterparty.first_seen_days") == 9
    assert c.get("counterparty.is_new") is False
    assert c.get("txn.geo_is_home") is True
    assert c.get("txn.amount_pct_of_monthly_avg") == 4000
    assert c.get("txn.hour") == 22
    assert c.get("account.balance") == 1000
    assert c.get("counterparty.mins_since_beneficiary_add") is MISSING
    assert c.get("f.tr_max_60m") is MISSING  # no earlier transfer of A-3


def test_account_features():
    h = [ev("MFS_CASHOUT", 0, 2, account_id="A-1", amount=500, agent_id="G1"),
         ev("MFS_CASHOUT", 5, 3, account_id="A-1", amount=900, agent_id="G2"),
         ev("TRANSFER", 6, 4, account_id="A-1", amount=100, memo="hello",
            counterparty={"account_id": "X", "first_seen": None}),
         ev("TRANSFER", 7, 5, account_id="A-1", amount=200,
            counterparty={"account_id": "Y", "first_seen": "2026-01-01"}),
         ev("SIM_SWAP", 8, 6), ev("LOGIN", 9, 7, success=False, device_id="D"),
         ev("BENEFICIARY_ADD", 9, 8, beneficiary={"account_id": "Z"})]
    cur = ev("MFS_CASHOUT", 20, 9, account_id="A-1", amount=50, agent_id="G1")
    c = ctx(h, cur)
    assert c.get("f.agents_90m") == 2
    assert c.get("f.cash_max_45m") == 900
    assert c.get("f.cashouts_10m") == 0
    assert c.get("f.out_count_15m") == 3  # minutes 5, 6, 7 are inside [5, 20]
    assert c.get("f.out_sum_15m") == 1200
    assert c.get("f.out_sum_30m_inc") == 1750
    assert c.get("f.out_new_sum_90m") == 100
    assert c.get("f.last_memo") is MISSING  # latest transfer has no memo
    assert c.get("f.last_out_memo") is MISSING
    assert c.get("f.mins_since_sim_swap") == 12
    assert c.get("f.mins_since_fail") == 11
    assert c.get("f.mins_since_login") is MISSING
    assert c.get("f.failed_logins_20m") == 1
    assert c.get("f.dev_big_60m") is MISSING  # MFS cash-out has no device_id
    assert c.get("counterparty.is_new") is MISSING
    assert c.get("txn.geo_is_home") is MISSING  # no geo on this event
    assert c.get("f.undefined_15m") is MISSING
    assert c.get("event.memo") is MISSING
    t = ev("TRANSFER", 21, 10, account_id="A-1", amount=1, counterparty={"account_id": "Z", "first_seen": None})
    assert ctx(h, t).get("counterparty.mins_since_beneficiary_add") == 12
    assert ctx(h, t, fraud={"Z"}).get("counterparty.confirmed_fraud") is True


def test_distinct_and_card_features():
    h = [ev("CARD_TXN", 0, 2, account_id="A-1", amount=50, card_id="K"),
         ev("CARD_TXN", 1, 3, account_id="A-1", amount=150, card_id="K"),
         ev("CARD_TXN", 2, 4, account_id="A-1", amount=99, card_id="Q")]
    cur = ev("CARD_TXN", 4, 5, account_id="A-1", amount=999, card_id="K")
    c = ctx(h, cur)
    assert c.get("f.small_card_10m") == 1
    assert c.get("f.card_cnt_5m") == 2
    assert c.get("f.card_max_30m") == 150
    assert c.get("f.card_max_120m") == 999  # current counts
    t = ev("TRANSFER", 5, 6, account_id="A-1", amount=1, counterparty={"account_id": "X", "first_seen": None})
    assert ctx(h, t).get("f.card_30m") is MISSING  # transfer has no card_id
