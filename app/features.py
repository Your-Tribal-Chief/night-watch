"""Built-in facts and f.* features (Rule Language §1.5, §1.6, §2).

Every lookup returns a value or MISSING. The feature definitions are data in
app/compiler/keywords.py; this module only knows the six kinds of feature.
"""
from datetime import datetime, timezone, timedelta

from .compiler.keywords import FEATURES, BUILTINS
from .validate import MONEY_OUT, parse_date

MISSING = object()
DHAKA = timezone(timedelta(hours=6))


def get_path(ev, path):
    """Value at a dotted path, or MISSING when absent or null."""
    cur = ev
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return MISSING
        cur = cur[part]
    return MISSING if cur is None else cur


def typed_key(v):
    """Distinct-value key: values of different types differ (True != 1)."""
    return (type(v).__name__, v)


def _where_ok(ev, where):
    if where is None:
        return True
    op, path, *rest = where
    v = get_path(ev, path)
    if op == "missing_or_null":
        return v is MISSING
    if v is MISSING:
        return False
    target = rest[0]
    if op == "eq":
        return type(v) is type(target) and v == target
    if isinstance(v, bool) or not isinstance(v, int):
        return False
    if op == "gte":
        return v >= target
    if op == "lte":
        return v <= target
    return False


def compute_feature(spec, ev, t, history):
    """history: list of (event, ts_seconds) in seq order, excluding the current event."""
    key_val = get_path(ev, spec["key"])
    if key_val is MISSING:
        return MISSING
    kt = typed_key(key_val)
    types = spec["types"]
    window = spec["window"]
    lo = t - window * 60 if window is not None else None

    def qualifies(pev, pt):
        if pev["type"] not in types:
            return False
        pk = get_path(pev, spec["key"])
        if pk is MISSING or typed_key(pk) != kt:
            return False
        if lo is not None and not (lo <= pt <= t):
            return False
        return _where_ok(pev, spec["where"])

    kind = spec["kind"]
    if kind in ("last", "since"):
        for pev, pt in reversed(history):
            if qualifies(pev, pt):
                if kind == "since":
                    return (t - pt) // 60
                return get_path(pev, spec["field"])
        return MISSING

    matches = [pev for pev, pt in history if qualifies(pev, pt)]
    if spec["include_current"] and qualifies(ev, t):
        matches.append(ev)

    if kind == "count":
        return len(matches)
    field = spec["field"]
    vals = [get_path(m, field) for m in matches]
    vals = [v for v in vals if v is not MISSING]
    if kind == "distinct":
        return len({typed_key(v) for v in vals})
    nums = [v for v in vals if isinstance(v, int) and not isinstance(v, bool)]
    if kind == "sum":
        return sum(nums)
    if kind == "max":
        return max(nums) if nums else MISSING
    raise ValueError(kind)


class FactContext:
    """Lazily computes facts for one event that reached the rule engine."""

    def __init__(self, ev, t, history, balance_before, confirmed_fraud):
        self.ev = ev
        self.t = t
        self.history = history
        self.balance_before = balance_before
        self.confirmed_fraud = confirmed_fraud
        self.cache = {}

    def get(self, name):
        if name not in self.cache:
            self.cache[name] = self._compute(name)
        return self.cache[name]

    def _compute(self, name):
        if not isinstance(name, str):
            return MISSING
        if name.startswith("event."):
            return get_path(self.ev, name[len("event."):])
        if name in FEATURES:
            return compute_feature(FEATURES[name], self.ev, self.t, self.history)
        if name in BUILTINS:
            return self._builtin(name)
        return MISSING

    def _builtin(self, name):
        ev = self.ev
        typ = ev.get("type")
        out = typ in MONEY_OUT
        if name == "account.balance":
            return self.balance_before if out else MISSING
        if name == "txn.hour":
            return datetime.fromtimestamp(self.t, DHAKA).hour if out else MISSING
        if name == "txn.geo_is_home":
            geo = get_path(ev, "geo")
            home = get_path(ev, "customer.home_geo")
            if not out or geo is MISSING or home is MISSING:
                return MISSING
            return geo == home
        if name == "txn.amount_pct_of_monthly_avg":
            amt = get_path(ev, "amount")
            avg = get_path(ev, "customer.avg_monthly_out")
            if not out or amt is MISSING or avg is MISSING:
                return MISSING
            return (amt * 100) // max(1, avg)
        if typ != "TRANSFER":
            return MISSING
        cp = ev.get("counterparty") or {}
        if name == "counterparty.is_new":
            return cp.get("first_seen") is None
        if name == "counterparty.first_seen_days":
            d = parse_date(cp.get("first_seen"))
            if d is None:
                return MISSING
            today = datetime.fromtimestamp(self.t, DHAKA).date()
            return (today - d).days
        if name == "counterparty.confirmed_fraud":
            return get_path(ev, "counterparty.account_id") in self.confirmed_fraud
        if name == "counterparty.mins_since_beneficiary_add":
            payee = get_path(ev, "counterparty.account_id")
            cust = get_path(ev, "customer.id")
            if payee is MISSING or cust is MISSING:
                return MISSING
            for pev, pt in reversed(self.history):
                if (pev["type"] == "BENEFICIARY_ADD"
                        and get_path(pev, "customer.id") == cust
                        and get_path(pev, "beneficiary.account_id") == payee):
                    return (self.t - pt) // 60
            return MISSING
        return MISSING
