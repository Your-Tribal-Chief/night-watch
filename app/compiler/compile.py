"""Rule text -> compiled rule (Rule Language §1.7, §1.8).

An LLM proposes the JSON. Deterministic code then checks the structure and
cross-checks the result against the text (quoted strings, numbers, outcome
words). Results are cached by exact text, in memory and on disk.
"""
import asyncio
import json
import logging
import os
import re
import time
import unicodedata

from . import llm
from .keywords import BUILTINS, EVENT_FIELDS, FEATURES
from .prompt import SYSTEM
from ..validate import DECISIONS, REASONS

log = logging.getLogger("nightwatch")

RULESET_BUDGET_S = 6.8  # whole ruleset, leaves margin inside the 8 s request limit
ATTEMPT_TIMEOUT_S = 5.5
CACHE_PATH = os.environ.get("RULE_CACHE_PATH", ".cache/rule_cache.json")

OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}
ENVELOPE = {"event.session_id", "event.seq", "event.ts", "event.received_at"}

_cache = {}
_inflight = {}


# Cache ------------------------------------------------------------------------

def load_disk_cache():
    try:
        with open(CACHE_PATH, encoding="utf-8") as f:
            data = json.load(f)
        for text, rule in data.items():
            if not structure_errors(rule):
                _cache[text] = rule
        log.info("loaded %d cached rules", len(_cache))
    except FileNotFoundError:
        pass
    except Exception:
        log.exception("rule cache unreadable")


def _save_disk_cache():
    try:
        os.makedirs(os.path.dirname(CACHE_PATH) or ".", exist_ok=True)
        tmp = CACHE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_cache, f, ensure_ascii=False)
        os.replace(tmp, CACHE_PATH)
    except Exception:
        log.exception("rule cache write failed")


# Structure checks ---------------------------------------------------------------

def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _cond_errors(c, depth, errs):
    if depth > 12:
        errs.append("nesting too deep")
        return
    if not isinstance(c, dict):
        errs.append("condition is not an object")
        return
    groups = [k for k in ("all", "any", "not") if k in c]
    if groups:
        if len(groups) > 1 or "fact" in c:
            errs.append("condition mixes group keys")
            return
        k = groups[0]
        if k == "not":
            _cond_errors(c["not"], depth + 1, errs)
        elif not isinstance(c[k], list):
            errs.append(f"{k} must be a list")
        else:
            for x in c[k]:
                _cond_errors(x, depth + 1, errs)
        return
    fact, op = c.get("fact"), c.get("op")
    if not isinstance(fact, str) or not fact:
        errs.append("leaf without a fact name")
    if op not in OPS:
        errs.append(f"unknown operator {op!r}")
        return
    v = c.get("value")
    if op in ("gt", "gte", "lt", "lte") and not _is_num(v):
        errs.append(f"{op} needs a number, got {v!r}")
    if op in ("in", "not_in") and not isinstance(v, list):
        errs.append(f"{op} needs an array")
    if op == "contains_any" and not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
        errs.append("contains_any needs an array of strings")
    if op in ("eq", "neq") and isinstance(v, (list, dict)):
        errs.append(f"{op} needs a scalar value")


def structure_errors(rule):
    errs = []
    if not isinstance(rule, dict):
        return ["output is not a JSON object"]
    _cond_errors(rule.get("when"), 0, errs)
    then = rule.get("then")
    if not isinstance(then, dict):
        errs.append("missing then")
    else:
        if then.get("decision") not in DECISIONS:
            errs.append("bad decision")
        if then.get("reason") not in REASONS:
            errs.append("bad reason")
        if not isinstance(then.get("freeze", False), bool):
            errs.append("freeze must be boolean")
    if not isinstance(rule.get("stop"), bool):
        errs.append("stop must be boolean")
    return errs


# Text cross-checks ---------------------------------------------------------------

QUOTE_RE = re.compile(r'"([^"]*)"|“([^”]*)”')
NUM_RE = re.compile(r"(?<![\w.+\-])-?\d+(?![\w.]\d|\w)")
AGE_BAND_RE = re.compile(r"\b\d{2}-\d{2}\b|\b60\+")


def _norm_text(text):
    t = unicodedata.normalize("NFC", text)
    return t.replace("’", "'").replace("‘", "'")


def _leaves(c, out):
    if isinstance(c, dict):
        for k in ("all", "any"):
            if isinstance(c.get(k), list):
                for x in c[k]:
                    _leaves(x, out)
                return out
        if "not" in c:
            return _leaves(c["not"], out)
        out.append(c)
    return out


def _values(leaves):
    vals = []
    for lf in leaves:
        v = lf.get("value")
        vals.extend(v if isinstance(v, list) else [v])
    return vals


def text_errors(text, rule):
    """Soft checks that the compiled rule says what the text says."""
    errs = []
    t = _norm_text(text)
    low = t.lower()
    leaves = _leaves(rule.get("when"), [])
    vals = _values(leaves)
    str_vals = {v for v in vals if isinstance(v, str)}
    num_vals = {v for v in vals if _is_num(v)}

    quoted = [a if a is not None else b for a, b in QUOTE_RE.findall(t)]
    for q in quoted:
        if q not in str_vals:
            errs.append(f'the quoted text "{q}" must appear exactly as a string value')

    # Numbers outside quotes must appear as values, or as the window/threshold
    # of a feature the rule uses.
    bare = QUOTE_RE.sub(" ", t)
    bare = AGE_BAND_RE.sub(" ", bare)
    allowed = set(num_vals)
    for lf in leaves:
        f = lf.get("fact")
        if f in FEATURES:
            spec = FEATURES[f]
            if spec["window"] is not None:
                allowed.add(spec["window"])
            if spec["where"] and len(spec["where"]) > 2 and _is_num(spec["where"][2]):
                allowed.add(spec["where"][2])
    for m in NUM_RE.findall(bare):
        n = int(m)
        if n not in allowed:
            errs.append(f"the number {n} in the text appears nowhere in the rule (as a value or a feature window); "
                        f"if no feature has that window, use an undefined.* fact")
    text_nums = {int(m) for m in NUM_RE.findall(bare)}
    for n in num_vals:
        if n not in text_nums and not (isinstance(n, int) and str(n) in t):
            errs.append(f"the value {n} does not appear in the text")

    for lf in leaves:
        f = lf.get("fact")
        if isinstance(f, str) and f.startswith("event.") and f not in EVENT_FIELDS and f not in ENVELOPE:
            errs.append(f"{f} is not an event field of the table")
        if isinstance(f, str) and f.startswith("f.") and f not in FEATURES:
            errs.append(f"{f} is not a feature; for an undefined window use undefined.<name>")
        if isinstance(f, str) and not (f.startswith(("event.", "f.", "undefined.")) or f in BUILTINS):
            errs.append(f"{f} is not a keyword")

    then = rule.get("then") or {}
    says_freeze = "freeze the account" in low
    if bool(then.get("freeze")) != says_freeze:
        errs.append(f"freeze must be {str(says_freeze).lower()}")
    says_stop = "check any further rules" in low
    says_continue = "keep checking the rest" in low
    if says_stop != says_continue and rule.get("stop") != says_stop:
        errs.append(f"stop must be {str(says_stop).lower()}")
    word = {"APPROVE": "approve", "HOLD": "hold", "DECLINE": "decline"}.get(then.get("decision"))
    if word and word not in low:
        errs.append(f"decision {then.get('decision')} is not said in the text")
    reason_words = {
        "ACCOUNT_TAKEOVER": "account takeover", "MULE_ACTIVITY": "mule activity",
        "SOCIAL_ENGINEERING_SCAM": "social engineering scam", "CARD_TESTING": "card testing",
        "DORMANT_REACTIVATION": "dormant reactivation", "NONE": "no fraud reason",
    }
    rw = reason_words.get(then.get("reason"))
    if rw and rw not in low:
        errs.append(f"reason {then.get('reason')} is not said in the text")
    return errs


def normalise(rule):
    then = rule["then"]
    decision = then["decision"]
    return {
        "when": rule["when"],
        "then": {"decision": decision, "reason": then["reason"],
                 "freeze": bool(then.get("freeze")) and decision == "DECLINE"},
        "stop": rule["stop"],
    }


def _parse(raw):
    s = raw.strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
        s = re.sub(r"```\s*$", "", s)
    i, j = s.find("{"), s.rfind("}")
    if i < 0 or j < i:
        raise ValueError("no JSON object in output")
    return json.loads(s[i:j + 1])


# Compilation ------------------------------------------------------------------------

async def _compile_text(text, deadline):
    messages = [{"role": "user", "content": f"Text: {text}\nJSON:"}]
    best = None
    attempt = 0
    while attempt < 3:
        remaining = deadline - time.monotonic()
        if remaining < 0.8:
            break
        attempt += 1
        try:
            raw = await asyncio.wait_for(llm.complete(SYSTEM, messages, min(ATTEMPT_TIMEOUT_S, remaining)),
                                         remaining)
        except Exception as e:
            log.warning("compile attempt %d failed: %r", attempt, e)
            continue
        try:
            rule = _parse(raw)
            errs = structure_errors(rule)
        except Exception as e:
            rule, errs = None, [f"invalid JSON: {e}"]
        if not errs:
            rule = normalise(rule)
            soft = text_errors(text, rule)
            if not soft:
                return rule
            log.info("compile soft check: %s", soft)
            if best is None:
                best = rule
            errs = soft
        messages = messages + [
            {"role": "assistant", "content": raw},
            {"role": "user", "content": "Problems: " + "; ".join(errs)
                + ". Re-read the text and the conventions, then output the corrected JSON object only."},
        ]
    return best


async def compile_text(text, deadline):
    if text in _cache:
        return _cache[text]
    fut = _inflight.get(text)
    if fut is None:
        fut = asyncio.ensure_future(_compile_text(text, deadline))
        _inflight[text] = fut
        try:
            rule = await fut
        finally:
            _inflight.pop(text, None)
        if rule is not None:
            _cache[text] = rule
            _save_disk_cache()
        return rule
    return await fut


async def compile_ruleset(rs):
    """Compile every enabled rule in parallel. None means COMPILATION_FAILED."""
    deadline = time.monotonic() + RULESET_BUDGET_S
    enabled = [r for r in rs["rules"] if r["enabled"]]
    results = await asyncio.gather(*(compile_text(r["text"], deadline) for r in enabled))
    rules = []
    for r, c in zip(enabled, results):
        if c is None:
            log.error("rule %s failed to compile", r["id"])
            return None
        rules.append({"id": r["id"], "priority": r["priority"], "enabled": True, **c})
    return {"default": rs["default"], "rules": rules}
