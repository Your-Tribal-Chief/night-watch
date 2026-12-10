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

RULESET_BUDGET_S = 45.0  # compiles may finish in the background after the request answered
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


_disk_ok = True


def _save_disk_cache():
    """Best effort: if the path is not writable the cache stays in memory only."""
    global _disk_ok
    if not _disk_ok:
        return
    try:
        os.makedirs(os.path.dirname(CACHE_PATH) or ".", exist_ok=True)
        tmp = CACHE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_cache, f, ensure_ascii=False)
        os.replace(tmp, CACHE_PATH)
    except Exception as e:
        _disk_ok = False
        log.warning("rule cache write failed, keeping it in memory only: %r", e)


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
    for v in str_vals:  # enum words such as "aged 60 or more" -> "60+"
        allowed.update(int(x) for x in re.findall(r"\d+", v))
    for lf in leaves:
        f = lf.get("fact")
        if isinstance(f, str) and f.startswith("undefined."):
            allowed.update(int(x) for x in re.findall(r"\d+", f))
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

    # An undefined name whose window a similar defined feature has is often a miss.
    for lf in leaves:
        f = lf.get("fact")
        if not (isinstance(f, str) and f.startswith("undefined.")):
            continue
        words = set(re.findall(r"[a-z]+", f[len("undefined."):])) - {"m", "min", "mins", "minutes", "count",
                                                                       "number", "of", "in", "the"}
        for n in (int(x) for x in re.findall(r"\d+", f)):
            near = [name for name, spec in FEATURES.items() if spec["window"] == n
                    and words & set(re.findall(r"[a-z]+", name[2:]))]
            if near:
                errs.append(f"{f}: the table does have {', '.join(near)} with a {n}-minute window; use it if its "
                            f"meaning fits the text exactly, otherwise keep {f}")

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


_BUILTIN_BY_SUFFIX = {b.split(".", 1)[1]: b for b in BUILTINS}


def _repair_names(c):
    """f.<x> where <x> is a built-in fact's own name (f.is_new) is that built-in.
    Anything else stays as written and is flagged by text_errors."""
    if isinstance(c, dict):
        for k in ("all", "any"):
            if isinstance(c.get(k), list):
                for x in c[k]:
                    _repair_names(x)
        if "not" in c:
            _repair_names(c["not"])
        f = c.get("fact")
        if isinstance(f, str) and f.startswith("f.") and f not in FEATURES and f[2:] in _BUILTIN_BY_SUFFIX:
            c["fact"] = _BUILTIN_BY_SUFFIX[f[2:]]


def normalise(rule):
    _repair_names(rule["when"])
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
# One LLM call compiles every uncached text of a ruleset, which saves the
# repeated system prompt against Groq's tokens-per-minute limit.

def _numbered(texts):
    return "\n".join(f"{k + 1}. {t}" for k, t in enumerate(texts))


def _check(text, rule):
    """Return (normalised rule or None, problems)."""
    errs = structure_errors(rule)
    if errs:
        return None, errs
    rule = normalise({"when": rule["when"], "then": rule["then"], "stop": rule["stop"]})
    return rule, text_errors(text, rule)


async def _compile_batch(texts, deadline):
    """Compile texts in one conversation. Returns {text: rule or None}."""
    t_start = time.monotonic()
    results = {t: None for t in texts}
    best_errs = {}
    todo = list(texts)
    messages = [{"role": "user", "content": "Texts:\n" + _numbered(todo)}]
    attempt = 0
    while todo and attempt < 2:
        remaining = deadline - time.monotonic()
        if remaining < 1.0:
            break
        attempt += 1
        try:
            raw, model = await asyncio.wait_for(llm.complete(SYSTEM, messages, deadline, len(todo)), remaining)
        except Exception as e:
            log.warning("compile attempt %d failed: %r", attempt, e)
            break
        try:
            data = _parse(raw)
            entries = data.get("rules") if isinstance(data, dict) else None
            if not isinstance(entries, list):
                entries = [data] if len(todo) == 1 and isinstance(data, dict) and "when" in data else []
        except Exception as e:
            entries, model = [], model
            log.info("compile parse failed model=%s: %r", model, e)
        by_index = {}
        for k, e in enumerate(entries):
            if isinstance(e, dict):
                idx = e.get("i", k + 1)
                if isinstance(idx, int) and not isinstance(idx, bool):
                    by_index.setdefault(idx, e)
        problems = []
        still = []
        for k, text in enumerate(todo):
            entry = by_index.get(k + 1)
            if entry is None:
                still.append(text)
                problems.append((text, ["no rule returned for this text"]))
                continue
            rule, errs = _check(text, entry)
            if rule is not None and len(errs) < best_errs.get(text, 10 ** 6):
                results[text] = rule  # best effort so far: fewest problems
                best_errs[text] = len(errs)
            if errs:
                still.append(text)
                problems.append((text, errs))
        log.info("compile batch attempt=%d model=%s ok=%d/%d in %.2fs", attempt, model,
                 len(todo) - len(still), len(todo), time.monotonic() - t_start)
        for text, errs in problems:
            log.info("compile problem: %s", "; ".join(errs))
        if not still:
            break
        todo = still
        fix = "\n".join(f"{k + 1}. {t}\n   Problems: {'; '.join(e)}" for k, (t, e) in enumerate(problems))
        messages = [{"role": "user", "content": "Texts:\n" + _numbered(todo)},
                    {"role": "assistant", "content": raw},
                    {"role": "user", "content": "Your previous answer had problems. Re-read each text and the "
                     "conventions and answer again for these texts only, numbered as below:\n" + fix}]
        messages[0]["content"] = "Texts:\n" + _numbered(todo)
    return results


async def compile_many(texts, deadline):
    """{text: rule or None}. Cached texts cost nothing; texts already being
    compiled for another night share that call (single flight)."""
    out = {}
    mine = []
    waits = {}
    for t in dict.fromkeys(texts):
        if t in _cache:
            out[t] = _cache[t]
        elif t in _inflight:
            waits[t] = _inflight[t]
        else:
            mine.append(t)
    if mine:
        loop = asyncio.get_running_loop()
        futs = {t: loop.create_future() for t in mine}
        _inflight.update(futs)
        try:
            res = await _compile_batch(mine, deadline)
        except Exception:
            log.exception("compile batch crashed")
            res = {t: None for t in mine}
        finally:
            for t in mine:
                _inflight.pop(t, None)
        changed = False
        for t in mine:
            out[t] = res.get(t)
            futs[t].set_result(out[t])
            if out[t] is not None:
                _cache[t] = out[t]
                changed = True
        if changed:
            _save_disk_cache()
    for t, f in waits.items():
        try:
            out[t] = await asyncio.wait_for(asyncio.shield(f), max(0.1, deadline - time.monotonic()))
        except asyncio.TimeoutError:
            out[t] = None
    return out


async def compile_text(text, deadline):
    return (await compile_many([text], deadline))[text]


async def compile_ruleset(rs):
    """Compile every enabled rule. None means COMPILATION_FAILED."""
    deadline = time.monotonic() + RULESET_BUDGET_S
    enabled = [r for r in rs["rules"] if r["enabled"]]
    compiled = await compile_many([r["text"] for r in enabled], deadline)
    rules = []
    for r in enabled:
        c = compiled.get(r["text"])
        if c is None:
            log.error("rule %s failed to compile", r["id"])
            return None
        rules.append({"id": r["id"], "priority": r["priority"], "enabled": True, **c})
    return {"default": rs["default"], "rules": rules}
