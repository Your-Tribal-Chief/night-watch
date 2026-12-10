"""Request validation (Problem Statement §7, §8.4).

validate_event() checks everything that does not need night state and returns
None or an error code. Session and account checks live in main.py because
they need the night. Order: envelope, type, fields of the type.
"""
import re
from datetime import date, datetime

TS_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})\+06:00$")
DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")

MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY_OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
MONEY = MONEY_IN | MONEY_OUT

EVENT_TYPES = {
    "ANALYST_VERDICT", "BENEFICIARY_ADD", "BILL_PAY", "CARD_TXN", "DEVICE_CHANGE",
    "LOGIN", "MFS_CASHOUT", "PASSWORD_RESET", "REMITTANCE_IN", "RULES_UPDATE",
    "SALARY_CREDIT", "SESSION_END", "SESSION_START", "SIM_SWAP", "TRANSFER",
}

SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}
RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
ENTRY_MODES = {"ONLINE", "POS"}
VERDICTS = {"FRAUD", "LEGIT"}
DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
REASONS = {"ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING",
           "DORMANT_REACTIVATION", "NONE"}


class Invalid(Exception):
    def __init__(self, code):
        self.code = code


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def parse_ts(s):
    """Seconds since epoch for a valid timestamp string, else None."""
    if not isinstance(s, str):
        return None
    m = TS_RE.match(s)
    if not m:
        return None
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return int(dt.timestamp())


def parse_date(s):
    if not isinstance(s, str) or not DATE_RE.match(s):
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


# Field kinds -----------------------------------------------------------------

def _get(obj, key, optional=False, nullable=False):
    if key not in obj:
        if optional:
            return None, False
        raise Invalid("MISSING_FIELD")
    v = obj[key]
    if v is None:
        if optional or nullable:
            return None, True
        raise Invalid("MISSING_FIELD")
    return v, True


def _str(obj, key, optional=False):
    v, present = _get(obj, key, optional)
    if v is None:
        return
    if not isinstance(v, str):
        raise Invalid("INVALID_FIELD")


def _enum(obj, key, values):
    v, _ = _get(obj, key)
    if not isinstance(v, str) or v not in values:
        raise Invalid("INVALID_FIELD")


def _int(obj, key, minimum=None):
    v, _ = _get(obj, key)
    if not is_int(v) or (minimum is not None and v < minimum):
        raise Invalid("INVALID_FIELD")


def _bool(obj, key):
    v, _ = _get(obj, key)
    if not isinstance(v, bool):
        raise Invalid("INVALID_FIELD")


def _ts(obj, key):
    v, _ = _get(obj, key)
    if parse_ts(v) is None:
        raise Invalid("INVALID_FIELD")


def _obj(obj, key):
    v, _ = _get(obj, key)
    if not isinstance(v, dict):
        raise Invalid("INVALID_FIELD")
    return v


def _customer(ev):
    c = _obj(ev, "customer")
    _str(c, "id")
    _enum(c, "segment", SEGMENTS)
    _enum(c, "age_band", AGE_BANDS)
    _int(c, "account_age_days", 0)
    _int(c, "last_active_days", 0)
    _int(c, "avg_monthly_out", 0)
    _str(c, "home_geo")


def _money(ev):
    _customer(ev)
    _str(ev, "account_id")
    _int(ev, "amount", 1)


def _ruleset(rs):
    if not isinstance(rs, dict):
        raise Invalid("INVALID_FIELD")
    _str(rs, "version")
    d = _obj(rs, "default")
    _enum(d, "decision", DECISIONS)
    _enum(d, "reason", REASONS)
    rules, _ = _get(rs, "rules")
    if not isinstance(rules, list):
        raise Invalid("INVALID_FIELD")
    for r in rules:
        if not isinstance(r, dict):
            raise Invalid("INVALID_FIELD")
        _str(r, "id")
        _int(r, "priority")
        _bool(r, "enabled")
        _str(r, "text")


def _config(ev):
    cfg = _obj(ev, "config")
    _ts(cfg, "night_start")
    _ts(cfg, "night_end")
    _int(cfg, "hold_capacity_per_hour", 0)
    _int(cfg, "gap_timeout_ms", 0)
    accounts, _ = _get(cfg, "accounts")
    if not isinstance(accounts, list):
        raise Invalid("INVALID_FIELD")
    for a in accounts:
        if not isinstance(a, dict):
            raise Invalid("INVALID_FIELD")
        _str(a, "account_id")
        _str(a, "customer_id")
        _int(a, "balance", 0)
    rs, _ = _get(cfg, "rules")
    _ruleset(rs)


def _fields(ev, t):
    if t == "SESSION_START":
        _config(ev)
    elif t == "RULES_UPDATE":
        rs, _ = _get(ev, "rules")
        _ruleset(rs)
    elif t == "SESSION_END":
        pass
    elif t == "ANALYST_VERDICT":
        _int(ev, "ref_seq", 1)
        _enum(ev, "verdict", VERDICTS)
    elif t == "BENEFICIARY_ADD":
        _customer(ev)
        b = _obj(ev, "beneficiary")
        _str(b, "account_id")
        _str(b, "bank")
        _str(b, "name")
    elif t == "BILL_PAY":
        _money(ev)
        _str(ev, "biller_category")
    elif t == "CARD_TXN":
        _money(ev)
        _str(ev, "card_id")
        m = _obj(ev, "merchant")
        _str(m, "id")
        _str(m, "category")
        _str(m, "country")
        _enum(ev, "entry_mode", ENTRY_MODES)
    elif t == "DEVICE_CHANGE":
        _customer(ev)
        _str(ev, "old_device_id")
        _str(ev, "new_device_id")
    elif t == "LOGIN":
        _customer(ev)
        _str(ev, "device_id")
        _str(ev, "geo")
        _bool(ev, "success")
    elif t == "MFS_CASHOUT":
        _money(ev)
        _str(ev, "agent_id")
        _str(ev, "geo")
        _str(ev, "memo", optional=True)
    elif t == "PASSWORD_RESET":
        _customer(ev)
        _str(ev, "device_id")
        _str(ev, "method")
    elif t == "REMITTANCE_IN":
        _money(ev)
        _str(ev, "source_country")
    elif t == "SALARY_CREDIT":
        _money(ev)
        _str(ev, "source")
    elif t == "SIM_SWAP":
        _customer(ev)
    elif t == "TRANSFER":
        _money(ev)
        _enum(ev, "rail", RAILS)
        _str(ev, "device_id")
        _str(ev, "geo")
        cp = _obj(ev, "counterparty")
        _str(cp, "account_id")
        _str(cp, "bank")
        _str(cp, "name")
        fs, _ = _get(cp, "first_seen", nullable=True)
        if fs is not None and parse_date(fs) is None:
            raise Invalid("INVALID_FIELD")
        _str(ev, "memo", optional=True)


def validate_event(ev):
    """Return an error code, or None when the event is well-formed."""
    try:
        _str(ev, "session_id")
        _int(ev, "seq", 1)
        _get(ev, "type")
        _ts(ev, "ts")
        _ts(ev, "received_at")
        t = ev["type"]
        if not isinstance(t, str):
            return "INVALID_FIELD"
        if t not in EVENT_TYPES:
            return "UNKNOWN_TYPE"
        _fields(ev, t)
        if parse_ts(ev["received_at"]) < parse_ts(ev["ts"]):
            return "INVALID_FIELD"
    except Invalid as e:
        return e.code
    return None
