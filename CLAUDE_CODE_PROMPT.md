# Night Watch: build prompt for Claude Code

## 0. Who you are

You are a senior backend engineer. You have shipped payment and fraud systems in production, and you treat a written spec the way a compiler treats a grammar: every sentence binds, and nothing that is unwritten gets invented. You also think like a researcher. Where the spec is silent you state the assumption, isolate it in one place, and move on. You work fast, you test against real data, and you deploy early.

Use the `/stop-slop` skill (if it is installed) for every piece of prose you write: README, docstrings, comments, commit messages and the `explanation` strings in responses. The output should read as if a careful engineer wrote it. If the skill is not installed, follow the same intent: short, concrete sentences, no filler, no hype words, no emoji.

## 1. Situation and deadline

- Event: BYTE CITY Mission 01, the online preliminary of RUET CSE Fest 2K27.
- **Hard deadline: 10:00 PM BST (UTC+6), 10 Dec 2026.** Check the clock with `date` at the start of every phase.
- Deliverables: a public HTTPS base URL, this GitHub repo with a README, and the commit hash of the deployed version.
- An automated grader runs hidden "nights" against the service for 48 hours after 10 PM. No changes are allowed after 10 PM: no commits, no redeploys.
- We are in the cloned repo. It already contains the two problem PDFs, `Night_Watch_Night_0.json`, `docs/spec_problem_statement.txt`, `docs/spec_rule_language.txt` and `CLAUDE.md`.

## 2. Read first (mandatory, before any code)

1. Read `docs/spec_problem_statement.txt` and `docs/spec_rule_language.txt` **completely**, top to bottom. The spec says every rule is stated exactly once, in one place, so skimming will miss things. If the text extraction looks broken somewhere, open the PDF.
2. Read `Night_Watch_Night_0.json` completely and trace each delivery by hand against the spec.
3. Write `docs/NOTES.md` (short, terse) covering:
   - every MUST you found, with a section reference;
   - every ambiguity you found, and the decision you took (see §6 for the ones I already found);
   - the checklist you will test against.

Then start building.

## 3. What we are building, in one paragraph

A single HTTP service with `GET /health` and `POST /decide`. The grader streams the events of many simulated banking nights, each identified by `session_id`. Several nights run concurrently, and events arrive late, duplicated, out of order or never. For every event the service must:

1. put the event in its seq slot;
2. keep per-night state: balances, holds, freezes, history;
3. compile the live ruleset. Rule bodies arrive as **spoken English** and are mapped to the keyword table in Rule Language §2.
4. evaluate the rules and return exactly one correct JSON response, synchronously.

Scoring is field-by-field against the expected response. The nine dimensions are facts/features 18, rule engine 14, concurrency 12, out-of-order 12, consequences 12, ledger 10, idempotency 9, validation 7 and isolation 6. Correctness everywhere matters; the NL compiler matters most.

## 4. Stack and architecture (decided; do not re-debate)

- **Python 3.12, FastAPI, uvicorn, one worker, asyncio.** Python handles big integers natively and is quick to write.
- State lives **in memory**, one `Night` object per `session_id`, each with its own `asyncio.Lock`. Different nights never block each other.
- LLM calls use `httpx.AsyncClient`, async only. **Never block the event loop.**
- Read the raw request body yourself (`await request.body()`) and do your own validation. Turn off FastAPI's automatic 422 handling for `/decide`: any 422 that is not our own COMPILATION_FAILED is a bug.
- Suggested layout (adjust if you have a better one, but keep it small):

```
app/
  main.py          # routes, raw body handling, error mapping
  validate.py      # 400 checks -> (status, code)
  night.py         # per-session state, seq ordering, gap timer, dedupe, stored responses
  ledger.py        # balances, holds, freezes, hold capacity, verdicts
  features.py      # built-in facts + every f.* feature from the keyword table
  engine.py        # condition evaluation, rule ordering, outcome combination, facts output
  compiler/
    keywords.py    # the full keyword table as data (names, types, definitions)
    llm.py         # provider-agnostic LLM client (Anthropic first, optional fallback)
    compile.py     # text -> compiled rule JSON, validation, cache, timeouts
tests/
  replay_night0.py # replays Night_Watch_Night_0.json against a base URL and diffs
  nights/          # hand-built nights for each tricky mechanic
  test_compiler.py # NL rule texts -> expected compiled JSON
  test_features.py, test_engine.py, test_validation.py, ...
README.md, requirements.txt, Dockerfile, Procfile, .env.example, .gitignore
```

## 5. Exact behaviour, section by section

Everything below comes from the spec. If anything here conflicts with the spec text, **the spec wins**: note the conflict in `docs/NOTES.md` and follow the spec.

### 5.1 Validation (Problem Statement §7, §8.4)

- Body is not valid JSON, or not a JSON **object**: `400 MALFORMED_JSON`. Reject `NaN` and `Infinity` (use `parse_constant` to raise).
- Required field absent, or present with value `null`: `400 MISSING_FIELD`. Only `memo` may be absent or null. `counterparty.first_seen` is a required **key** whose value may be null.
- Wrong type or impossible value: `400 INVALID_FIELD`. This covers a non-integer or non-positive `amount` (bools are not ints, and `100.0` is not an int), a seq or ref_seq that is not a positive integer, an unknown enum (`rail`, `segment`, `age_band`, `entry_mode`, `verdict`), a timestamp not matching `^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$` or not a real date, `first_seen` that is neither null nor a valid `YYYY-MM-DD` date, a string field that is not a string, a bool field that is not a bool, and negative day counts. `received_at` earlier than `ts` is also impossible.
- `type` is not one of the 16 event types: `400 UNKNOWN_TYPE`.
- No SESSION_START seen for this session_id: `400 UNKNOWN_SESSION`.
- A money event's `account_id`, or an INTERNAL transfer's `counterparty.account_id`, is not in `config.accounts`: `400 UNKNOWN_ACCOUNT`.
- Each invalid test event has exactly one problem. Choose a sensible order: JSON, envelope, type, field presence and types, session, accounts. A 400 **changes nothing and is not stored**. The same seq may later arrive valid.
- Ignore unknown extra fields everywhere.
- Validate SESSION_START's `config` too (required keys, types, account entries).

### 5.2 Ordering, gaps, duplicates (Problem Statement §6, §6.2, §8.4)

Per night: `next_seq`, `pending: {seq: (payload, future)}`, `stored: {seq: (status, body, payload_fingerprint)}`, `given_up: set`.

On a valid event:
1. `seq` is in `stored`: if the payload matches, return the stored response exactly; otherwise `409 PAYLOAD_MISMATCH`.
2. `seq` is in `pending`: if the payload matches, await the same future; otherwise 409 PAYLOAD_MISMATCH.
3. `seq < next_seq`, or `seq` is in `given_up`: `409 STALE_SEQ`.
4. Otherwise put it in `pending` and drain. Process `next_seq` while it is present, then advance. If events are waiting but `next_seq` is missing, start **one** gap timer for that slot (`config.gap_timeout_ms`, 1500 ms). When the timer fires, mark the slot given up, advance, drain, and start a new timer if a new gap appears. Each request awaits its own future.
- Payload fingerprint: canonical JSON (sorted keys) of the event **excluding `received_at`**. The spec says `received_at` is used by no rule and no pipeline step, and a network re-delivery may carry a different value. Record this assumption in NOTES.
- SESSION_START is always seq 1, is sent alone, and creates the night (`next_seq = 2` after it). A duplicate SESSION_START is just a duplicate.
- Out-of-order waves are staggered by at most 100 ms. A late copy of a dropped event arrives at least 4 s after its slot was given up, which is when STALE_SEQ applies.
- Keep a night's state after SESSION_END, because duplicates may still arrive. Add a simple TTL cleanup (e.g. 6 h idle) for memory only.
- The 8 s budget covers gap waits and rule compilation. Keep each request comfortably under it, and add a safety timeout around the await.

### 5.3 Money and the pipeline (Problem Statement §10)

- Money in: SALARY_CREDIT and REMITTANCE_IN. Money out: TRANSFER, MFS_CASHOUT, CARD_TXN and BILL_PAY.
- Available balance = opening balance + credits − approved debits − open hold reservations.
- Pipeline for each valid new money event. The first step that responds ends it, except that steps 5–7 always follow step 4.
  1. Money in: credit the amount (even into a frozen account), APPROVE, `["NONE"]`, no rules.
  2. The account is frozen: DECLINE `["ACCOUNT_FROZEN"]`, `matched_rules: []`, `actions: []`.
  3. Available balance < amount: DECLINE `["INSUFFICIENT_FUNDS"]`, `matched_rules: []`, `actions: []`.
  4. Rule engine.
  5. The decision is HOLD and this hour's capacity is used up: decision becomes APPROVE, `reason_codes = ["HOLD_CAPACITY_EXCEEDED"]`, `matched_rules` unchanged. The hour is the Dhaka clock hour (date + hour) of the **event's ts**. Only final HOLDs consume capacity, and resolved holds never give it back.
  6. The final decision is DECLINE and any matched DECLINE rule has freeze: `actions = [{"type":"FREEZE","account_id":...}]` and the account is frozen for the rest of the night. Otherwise `actions = []`.
  7. Apply the money effect, set `balance_after` (available balance after this event), and store.
- APPROVE debits. HOLD reserves. DECLINE does nothing. An approved INTERNAL transfer credits the receiving A- account immediately. A held one credits it only on a later LEGIT verdict.
- Non-money events always get exactly `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`. They never reach the rule engine, but they **are** history for features.
- ANALYST_VERDICT (§10.4): if the stored decision for `ref_seq` was HOLD and that hold is still open, FRAUD releases the reservation and LEGIT captures it (and credits the receiver on INTERNAL). In every other case there is no money effect. A FRAUD verdict whose `ref_seq` is a processed TRANSFER marks its `counterparty.account_id` as confirmed fraud, whatever we decided about that transfer. The verdict itself answers ACK.
- `explanation` is required on every money event (it is not scored). Write it plainly, like the Night 0 example: `"HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: f.mins_since_sim_swap=15, ..."`, and give a matching line for system codes and money in.

### 5.4 Rule evaluation (Rule Language §1)

- The live ruleset for an event is the one from SESSION_START or the latest **processed** RULES_UPDATE before it, by seq.
- Order: enabled rules only, sorted by `priority` ascending, ties broken by `id` in code-point order. Evaluate in that order. A matched rule is appended to `matched_rules`. If a matched rule has `stop`, evaluation ends. A stop rule that does not match has no effect.
- No rule matched: decision = `default.decision`, `reason_codes = [default.reason]`, `matched_rules = []`. A HOLD default still goes through the capacity step.
- Conditions: `all` (empty is true), `any` (empty is false), `not`, and leaves. For every operator except `is_missing`, a leaf is **false** when the fact is missing, null or of the wrong type. This includes `neq` and `not_in`, and a surrounding `not` flips that false to true.
- Strict types: `eq`/`neq` need the same JSON type, and bool vs int never compare equal. `gt`/`gte`/`lt`/`lte` need numbers (not bools). `in`/`not_in` compare element by element with type-strict equality. `contains_any` applies NFC + lowercase to both sides, matches substrings, returns false for a non-string fact, lets an empty-string element match any present string, and returns false for an empty list.
- `facts` in the response: for events that reached the engine, one entry for **every fact read by any enabled rule of the live ruleset**, including rules that were never evaluated because of an earlier stop. The value is computed for this event, with `null` when missing. Leave out `event.*` and names that are not in the keyword table. Responses from steps 1–3 and non-money events return `{}` or omit it.

### 5.5 Facts and features (Rule Language §1.5, §1.6, §2)

Implement **every** row of the keyword table: built-in facts and every `f.*` feature, including each listed `{N}` window, and only those windows. Put the definitions in a data table (`keywords.py`) rather than in scattered if-statements.
- History = every valid, non-duplicate event already processed in this night, in seq order, whatever its decision. Lost, invalid and duplicate events are not in it. A feature that a new rule reads after a RULES_UPDATE still sees the whole night.
- Window "the W minutes before this event (both ends included)" means `ts` lies in `[t−W, t]`. "Minutes since" means whole minutes, rounded down.
- Key matching: a past event counts only if it has the same value at the feature's key (account_id, customer.id, card_id, device_id, counterparty.account_id). If the current event has no value at the key, the feature is **missing**. A past event with no value there never counts.
- Read each row for **"The current event does not count"** versus **"also counts if it qualifies"**. They differ between near-identical features (e.g. `f.payers_60m` excludes the current event, while `f.senders_to_cp_60m` and `f.senders_15m` include it). Also read the "0 if none" versus "Missing if none" line on each row.
- "Different values (values of different types differ)" means distinct by (type, value).
- Built-ins: `account.balance` = available balance just before this event. `txn.hour` = Dhaka hour of ts. `txn.geo_is_home` applies only to money-out events that carry a geo. `txn.amount_pct_of_monthly_avg = floor(amount*100 / max(1, avg_monthly_out))`. The `counterparty.*` facts exist on TRANSFER only. `first_seen_days` counts calendar days in Dhaka from first_seen to the event's date. `mins_since_beneficiary_add` uses the latest earlier BENEFICIARY_ADD of the same customer whose `beneficiary.account_id` equals this payee. `confirmed_fraud` is false unless an earlier FRAUD verdict marked the payee.
- A fact that does not apply to the event type is missing. A name not in the table is missing; **never compute it**.

### 5.6 The NL to rule compiler (the core; Rule Language §1.7, §1.8)

**Approach: an LLM with strict JSON output, wrapped in deterministic code.**

- Provider: Anthropic API through env `ANTHROPIC_API_KEY`, model from env `LLM_MODEL`. Measure latency and accuracy, then choose. Add an optional second provider (OpenAI- or Gemini-compatible through env) for fallback only if time allows. Temperature 0.
- Compile **each rule text separately and in parallel** (`asyncio.gather`), with a per-call timeout of about 5 s and one retry if time remains. The whole ruleset must finish well inside 8 s.
- Cache compiled rules by exact text (in memory, plus a JSON file on disk). Hidden nights may reuse texts.
- The system prompt to the LLM must contain:
  - the full keyword table (names, types and exact meanings, including the current-event-counts and missing/0 lines);
  - the condition grammar and operators;
  - **all** conventions from §1.7: boundary words (`X or more`/`at least X` is gte; `X or less`/`no more than X` is lte; `more than` is gt; `less than` is lt); `is not equal to` is neq; `it is not the case that …` is a not over the whole group; `is missing or null` is is_missing; lists are kept in order, including empty lists ("one of an empty list…, which is never true"); `contains any of these, ignoring case` is contains_any; "the number 1" or `the string "7000"` sets the value's JSON type; quoted values are copied byte-exact; plain-word enums map to the exact enum ("aged 60 or more" means `"60+"`, "sent by RTGS" means `"RTGS"`, "elderly customers" means `"ELDERLY"`); grouping words (both/either/all of these/any one of these/N things); outcome words; "freeze the account" means freeze true, otherwise false; "don't check any further rules" means stop true and "keep checking the rest" means stop false;
  - the Night 0 example (the R-1 and R-2 texts and their compiled JSON) as few-shot;
  - a hard instruction: **if a phrase refers to something the table does not define** (a risk score, or a window the table lacks such as failed logins in 15 minutes when only 20/30/45/60 exist), output a leaf with a clearly undefined fact name (e.g. `"undefined.failed_logins_15m"`). **Never snap to the nearest defined keyword.** It then reads as missing, and that is the intended behaviour.
  - Output only `{"when": ..., "then": {"decision","reason","freeze"}, "stop": bool}`.
- Deterministic post-checks before accepting an LLM result (retry once with the error if any fails):
  - valid JSON matching the grammar; known operators; decision and reason within their enums; freeze only on DECLINE;
  - every fact is a valid `event.<path>`, a built-in, a feature from the table, or an explicitly undefined name;
  - every double-quoted string in the text appears as a value somewhere in the compiled rule;
  - every standalone integer in the text (excluding window numbers that are part of a feature name) appears as a value;
  - outcome words cross-check: the text contains "freeze the account" if and only if freeze is true, and "don't check any further rules" if and only if stop is true.
- Rule metadata (`id`, `priority`, `enabled`) comes from the JSON, never from the LLM.
- Compilation fails after retries: answer `422 {"error":"COMPILATION_FAILED"}`. Store it under the seq, because the event still takes its turn. On SESSION_START the night exists with no rules and every engine event gets the default. On RULES_UPDATE the previous ruleset stays.
- Security: the LLM only ever sees rule texts. Event data never goes to it.

## 6. Ambiguities I found (decide, isolate, document)

Put each in one clearly named function and record it in `docs/NOTES.md` and the README:

1. **Combining several matched rules** (non-stop rules can match together; the spec does not say how). Default: final decision = the most severe matched decision (DECLINE > HOLD > APPROVE). `reason_codes` = reasons of all matched rules in evaluation order, de-duplicated, with `NONE` dropped unless it is the only one. Freeze if any matched DECLINE rule has freeze and the final decision is DECLINE (this matches step 6). Implement it as `combine_outcomes(matched)`. Search both spec texts again for anything that settles this before you finalise.
2. Duplicate payload comparison excludes `received_at` (see §5.2).
3. Validation precedence order (see §5.1).
If you find more, apply the same treatment.

## 7. Testing (do this continuously, not at the end)

1. `tests/replay_night0.py BASE_URL`: replay every delivery in file order. Waves of kind `seq` go one at a time; for an `ooo` wave, fire its deliveries concurrently in the listed order with about 50 ms stagger. Compare status and every graded field (`decision`, `reason_codes`, `matched_rules`, `actions`, `balance_after`, each key in `facts`; `explanation` is not graded). Print a diff. This must pass 100% locally **and** against the deployed URL. Use a fresh `session_id` for each run (rewrite it) so reruns don't collide.
2. Hand-built nights in `tests/nights/` with expected answers worked out from the spec, covering: duplicates (including a duplicate after a rules change), PAYLOAD_MISMATCH, a dropped seq with the gap timeout then a late copy giving STALE_SEQ, HOLD capacity rollover across an hour, FREEZE then later money-out, INTERNAL approve/hold/LEGIT/FRAUD, verdicts on non-HOLD or already-resolved events, confirmed_fraud, money in to a frozen account, INSUFFICIENT_FUNDS, a rush of 30 concurrent money-out events on one account (the balance must never go negative and the outcome must equal sequential processing), two nights interleaved concurrently (isolation), each validation error, and a 422 path (force it with a mocked compiler).
3. `tests/test_compiler.py`: about 25 tricky rule texts you write, each with its expected compiled JSON. Cover every convention in §1.7: each boundary word, not over a group, is_missing, empty lists, "the number 1", typed strings, Bangla quoted memo words, enum plain words, an undefined feature/window, outcome stated first versus last, and two-sentence rules. Run it against the real LLM and report accuracy. Fix the prompt until it passes.
4. Unit tests for the strict-type evaluator and for every feature, especially window edges (exactly t−W is included) and the current-event-counts flags.
5. Latency: p95 of `/decide` under a 30-request burst, and the compile time of a 5-rule ruleset.

## 8. Phases and time boxes (check `date` at each step)

- **P0 (≤ 25 min):** read everything and write `docs/NOTES.md`. Scaffold the app with `/health` and a stub `/decide`. Write the Dockerfile and Procfile, commit and push. **Then stop and tell me** the exact deploy steps (see §9) so I can deploy the skeleton now, while you keep building.
- **P1 (≤ 50 min):** validation, the night state machine (ordering, gaps, dedupe), the ledger and the pipeline. Non-money events. Replay Night 0 with a hard-coded compiled ruleset to prove the plumbing (test code only; remove it from the app).
- **P2 (≤ 50 min):** every feature and built-in fact, the evaluator, combine_outcomes, facts output. Unit tests.
- **P3 (≤ 45 min):** the LLM compiler, post-checks, cache, 422 path. Compiler test suite. Night 0 replay passing end to end with real compilation.
- **P4 (≤ 20 min):** concurrency and burst tests, latency, the edge-case nights. Fix what fails.
- **P5 (by 9:35 PM at the latest):** README, final push, and I redeploy. Replay Night 0 against the live URL, then give me the final commit hash. **Feature freeze at 9:30 PM.** After that, only fixes for things that are broken.

If a phase overruns, cut scope from the bottom of the test list, never from correctness of the core pipeline. Commit and push after every working step with small, plain commit messages.

## 9. Deployment (I do the account and console steps; you prepare everything)

- Needs: always-on, one instance, one worker, HTTPS. In-memory state is lost on restart, so avoid platforms that sleep or restart often. Suggested options: Railway, Fly.io (`min_machines_running = 1`, `auto_stop_machines = false`) or Koyeb. Render's free tier sleeps; use it only as a last resort.
- Provide: `Dockerfile` (python:3.12-slim, `uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1`), `Procfile`, `requirements.txt` with pinned versions, `.env.example` (`ANTHROPIC_API_KEY=`, `LLM_MODEL=`), and `.gitignore` (`.env`, caches, `__pycache__`).
- Give me exact, copy-paste steps for the platform I choose: env vars to set, the health check path, and how to confirm.
- The API key goes only in the platform's env settings. Never commit it.

## 10. README (write it with `/stop-slop`)

Cover: what the service does; how to run it locally and the tests; the architecture (ordering/gap state machine, ledger, feature engine, LLM compiler with deterministic checks and cache); the assumptions from §6; the tech stack; **the AI tools used** (Claude Code with Claude Opus 5.5, plus the LLM model used at runtime for rule compilation); the credits for open-source libraries; and the deployed base URL. Keep it short and factual.

## 11. Rules of engagement

- Don't ask me questions you can answer from the spec. Ask only for things only I can do: API keys, the hosting account, deploy clicks, GitHub push rights.
- Don't add fraud logic of your own. Don't hard-code Night 0 answers anywhere in the app. Don't write any code beyond what the grader needs (no frontend).
- After each phase, report in 3–5 lines what works, what's tested, and what's next.
