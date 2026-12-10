"""Condition evaluation and rule ordering (Rule Language §1.2 to §1.4)."""
import unicodedata

from .compiler.keywords import GRADED_FACTS
from .features import MISSING

SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _json_type(v):
    if isinstance(v, bool):
        return "bool"
    if _is_num(v):
        return "num"
    if isinstance(v, str):
        return "str"
    if v is None:
        return "null"
    if isinstance(v, list):
        return "list"
    return "obj"


def strict_eq(a, b):
    return _json_type(a) == _json_type(b) and a == b


def _norm(s):
    return unicodedata.normalize("NFC", s).lower()


def eval_leaf(leaf, facts):
    op = leaf.get("op")
    v = facts.get(leaf.get("fact"))
    if op == "is_missing":
        return v is MISSING or v is None
    if v is MISSING or v is None:
        return False
    value = leaf.get("value")
    if op == "eq":
        return strict_eq(v, value)
    if op == "neq":
        return _json_type(v) == _json_type(value) and v != value
    if op in ("gt", "gte", "lt", "lte"):
        if not _is_num(v) or not _is_num(value):
            return False
        return {"gt": v > value, "gte": v >= value, "lt": v < value, "lte": v <= value}[op]
    if op in ("in", "not_in"):
        if not isinstance(value, list):
            return False
        if isinstance(v, (list, dict)):
            return False
        found = any(strict_eq(v, x) for x in value)
        return found if op == "in" else not found
    if op == "contains_any":
        if not isinstance(v, str) or not isinstance(value, list):
            return False
        hay = _norm(v)
        return any(isinstance(x, str) and _norm(x) in hay for x in value)
    return False


def eval_cond(c, facts):
    if not isinstance(c, dict):
        return False
    if "all" in c:
        return all(eval_cond(x, facts) for x in c["all"])
    if "any" in c:
        return any(eval_cond(x, facts) for x in c["any"])
    if "not" in c:
        return not eval_cond(c["not"], facts)
    return eval_leaf(c, facts)


def cond_facts(c, out):
    """Collect every fact name a condition reads, in reading order."""
    if not isinstance(c, dict):
        return out
    if "all" in c or "any" in c:
        for x in c.get("all", c.get("any", [])):
            cond_facts(x, out)
    elif "not" in c:
        cond_facts(c["not"], out)
    elif isinstance(c.get("fact"), str) and c["fact"] not in out:
        out.append(c["fact"])
    return out


def ordered_rules(rules):
    """Enabled rules by priority, then id in code-point order."""
    return sorted((r for r in rules if r["enabled"]), key=lambda r: (r["priority"], r["id"]))


def combine_outcomes(matched, default):
    """Assumption (docs/NOTES.md #1): the spec does not say how several matched
    rules combine. The most severe decision wins; reason codes are the matched
    rules' reasons in evaluation order without repeats, NONE dropped when a
    fraud reason is present; freeze when the final decision is DECLINE and a
    matched DECLINE rule asks for it.
    """
    if not matched:
        return default["decision"], [default["reason"]], False
    decision = max((r["then"]["decision"] for r in matched), key=lambda d: SEVERITY[d])
    reasons = []
    for r in matched:
        reason = r["then"]["reason"]
        if reason not in reasons:
            reasons.append(reason)
    if len(reasons) > 1 and "NONE" in reasons:
        reasons.remove("NONE")
    freeze = decision == "DECLINE" and any(
        r["then"]["decision"] == "DECLINE" and r["then"].get("freeze") for r in matched)
    return decision, reasons, freeze


def run_rules(ruleset, ctx):
    """ruleset: {"default": {...}, "rules": [compiled rule with id/priority/enabled]}.

    Returns (decision, reason_codes, matched_ids, freeze, facts_out).
    """
    rules = ordered_rules(ruleset["rules"])
    matched = []
    for r in rules:
        if eval_cond(r["when"], ctx):
            matched.append(r)
            if r["stop"]:
                break
    decision, reasons, freeze = combine_outcomes(matched, ruleset["default"])
    names = []
    for r in rules:
        cond_facts(r["when"], names)
    facts_out = {}
    for n in names:
        if n in GRADED_FACTS:
            v = ctx.get(n)
            facts_out[n] = None if v is MISSING else v
    return decision, reasons, [r["id"] for r in matched], freeze, facts_out, matched
