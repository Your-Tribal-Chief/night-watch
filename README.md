# Night Watch

A real-time rule engine for BYTE CITY Mission 01 (RUET CSE Fest 2K27). The grader streams the events of simulated
banking nights to `POST /decide`. For each event the service puts it in order, updates the night's ledger, compiles
the live fraud rules from spoken English, evaluates them and returns one JSON decision.

Deployed base URL: https://night-watch-productionio.up.railway.app

Repository: https://github.com/Your-Tribal-Chief/night-watch

## Deploy

Railway builds the `Dockerfile` from GitHub `main` as configured in `railway.json`: one replica, health check `/health`, no custom start command. The container runs as
uid 1000, listens on `$PORT` (7860 if unset), and keeps the rule cache in `RULE_CACHE_PATH`, or in memory when that
path is not writable. Set `GROQ_API_KEYS` (comma-separated, or one key in `GROQ_API_KEY`) and `GEMINI_API_KEY`; see `.env.example`. At startup the log lists each provider with its key
count and models, never the keys.

## Endpoints

- `GET /health` returns `{"status":"ok"}`.
- `POST /decide` takes one event and returns the decision, or `{"error": CODE}` with 400, 409 or 422.

## Run it

```
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env            # add GROQ_API_KEY
set -a; . ./.env; set +a
.venv/bin/uvicorn app.main:app --port 8000 --workers 1
```

Tests:

```
.venv/bin/python -m pytest -q tests                       # mechanics, features, evaluator, post-checks
.venv/bin/python tests/replay.py http://127.0.0.1:8000    # Night 0, diffed field by field
.venv/bin/python tests/burst.py http://127.0.0.1:8000     # 3 nights x 30 concurrent cash-outs
.venv/bin/python tests/test_compiler.py qwen/qwen3.8-27b  # live LLM accuracy on 26 rule texts
```

`tests/stub_server.py` runs the app with a fixed rule table instead of the LLM, for testing the plumbing offline.

## Architecture

```
app/main.py        raw body parsing, validation order, night registry
app/validate.py    400 checks
app/night.py       per-night seq ordering, gap timeout, duplicates, the decision pipeline
app/ledger.py      balances, hold reservations, freezes
app/features.py    built-in facts and every f.* feature
app/engine.py      strict condition evaluation, rule order, combine_outcomes, facts output
app/compiler/      keyword table as data, Groq client, prompt, post-checks, cache
```

**Ordering.** Each night keeps `next_seq`, the pending events and the stored responses. One drain task per night
processes events strictly in seq order, so a rush on one account cannot race. When an event waits behind a missing
seq, the missing slot is given up `gap_timeout_ms` after that event arrived. A late copy of a given-up seq gets
409 STALE_SEQ. A duplicate gets the stored response bytes. A different payload under a used seq gets 409
PAYLOAD_MISMATCH. A 400 leaves no trace.

**Ledger.** Available balance is opening balance plus credits, minus approved debits and open holds. The pipeline
runs money in, frozen, funds, rules, hold capacity per Dhaka clock hour, freeze, then apply and store.

**Features.** The keyword table lives in `app/compiler/keywords.py` as data: event types, key, window, whether the
current event counts, and the value when nothing counts. `features.py` implements the six kinds (count, distinct,
sum, max, last, minutes since) once. The prompt is generated from the same table.

**Rule compiler.** An LLM turns rule texts into the JSON rule language. All uncached rules of a ruleset go out in one
call to save tokens. Deterministic checks then verify each rule: the grammar and enums, that every quoted string and
every number in the text appears in the rule, that the outcome words match, and that every fact name is a real
keyword. A rule that fails a check is sent back once with the problems listed. Results are cached by exact text in
memory and on disk, and concurrent nights share one in-flight call per text. The client tries providers in order (Groq, then Gemini, each only if its key is set) and every key and model within them. A candidate that answers 429 goes on a short cooldown and the next one is tried at once. The request asks only for the output tokens a batch needs, because Groq counts the requested maximum against its per-minute limit. If nothing usable comes back within the budget, the event gets 422 COMPILATION_FAILED. Only rule texts go to the LLM. Event data such as memos and names never leave the service.

## Assumptions

The spec does not settle these. Each lives in one function.

1. Several matched rules (`engine.combine_outcomes`): the most severe decision wins (DECLINE over HOLD over
   APPROVE). Reason codes are the matched rules' reasons in evaluation order without repeats. NONE is dropped
   when a fraud reason is present.
2. Duplicate detection (`night.fingerprint`) ignores `received_at`. No rule or pipeline step reads it, and a
   network re-delivery may carry a new value.
3. Validation order: JSON, envelope, type, fields, session, accounts. Each invalid test event has one problem.
4. A run of missing seqs costs one gap timeout, not one per slot. This keeps every request inside 8 s.
5. A HOLD from the default ruleset outcome also uses hold capacity.
6. Disabled rules are not compiled.

`docs/NOTES.md` lists every MUST we found with its section reference.

## Rule compiler measurements

26 hand-written rule texts covering every convention of Rule Language §1.7, compiled in 5-rule batches:

| Model | Correct | 5-rule batch p50 | Worst batch |
|---|---|---|---|
| qwen/qwen3.8-27b | 26/26 | 1.73 s | 2.13 s |
| openai/gpt-oss-120b | 24/26 | 2.09 s | 3.19 s |
| openai/gpt-oss-20b | 16/26 | 1.54 s | 2.65 s |
| gemini-2.5-flash | 25/26 | 3.17 s | 3.42 s |

On 10 more texts that separate near-identical features (windows, keys, whether the current event counts),
qwen scored 10/10, gemini-2.5-flash 9/10 and gpt-oss-120b 7/10. On 8 texts with unusual phrasing, qwen scored 7/8.
The newer Gemini flash models answered 503 (high demand) during testing, so we left them out.

The service tries qwen, then gpt-oss-120b on Groq, then gemini-2.5-flash. The system prompt is about 3,000 tokens.

Load test on two Groq keys and one Gemini key: 8 and then 20 nights started at once, each with a different uncached
3-rule ruleset. Every SESSION_START answered 200 within 7 s, and all 28 rulesets finished compiling within 25 s,
inside the 45 s background budget. With one Groq key alone, 14 of 20 had fallen back to their default outcome.
`LLM_CONCURRENCY` 3 and 4 gave the same result, so the service uses 3.

Against the deployed service: Night 0 matched 7/7 deliveries. The burst test (90 requests) had p50 808 ms and
p95 1707 ms. Five nights started at once with uncached rulesets gave no 422 and no fallback.

## Tech stack

Python 3.12, FastAPI, uvicorn (one worker), httpx, asyncio. State lives in memory, one object per night.

## AI tools used

- Development: Claude Code with Claude Opus 5.5.
- Runtime rule compiler: Groq API (`qwen/qwen3.8-27b`, then `openai/gpt-oss-120b`), with Google Gemini API
  (`gemini-2.5-flash`) as the fallback.

## Credits

FastAPI, Starlette, Pydantic, uvicorn, httpx, pytest and python-dotenv, all under their open-source licenses.
