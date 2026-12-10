# Night Watch: working notes

PS = Problem Statement, RL = Rule Language.

## MUSTs

API
- `GET /health` -> 200 `{"status":"ok"}` (PS §5).
- `POST /decide`, one event per call, answer within 8 s including gap waits and compiling (PS §5.1, §12, RL §1.8).
- Valid event -> 200 + body (PS §8.1). Errors -> `{"error": CODE}` with 400/409/422 (PS §8.4).
- Non-money event body is exactly `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}` (PS §8.2).
- Money events carry `balance_after` and `explanation` (PS §8.2). Engine events carry `facts` (PS §8.2).

Validation (PS §7, §8.4)
- Not JSON / not object -> MALFORMED_JSON. Missing or null required field -> MISSING_FIELD. Only `memo` is optional.
  `counterparty.first_seen` key is required, value may be null.
- Wrong type or impossible value -> INVALID_FIELD. Unknown type -> UNKNOWN_TYPE.
- No SESSION_START for session -> UNKNOWN_SESSION. Money `account_id` or INTERNAL `counterparty.account_id`
  not in config.accounts -> UNKNOWN_ACCOUNT.
- 400 changes nothing, is not stored, does not take the seq's turn. Extra fields are ignored.
- Timestamps: `YYYY-MM-DDTHH:MM:SS+06:00`. `received_at` is never earlier than `ts` (PS §7.2).

Ordering (PS §6, §6.2, §8.4)
- Per session isolation. seq 1 = SESSION_START, sent alone. Process in seq order.
- Gap timeout `config.gap_timeout_ms` (1500). Then give the slot up. Late copy -> 409 STALE_SEQ.
- Duplicate (same seq, same payload) -> the first response again, even after rule changes.
- Same seq, different payload -> 409 PAYLOAD_MISMATCH.
- 422 takes the turn and is stored; its duplicate gets 422 (RL §1.8).

Money (PS §10)
- In: SALARY_CREDIT, REMITTANCE_IN. Out: TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY.
- Available = opening + credits - approved debits - open holds.
- Pipeline: 1 money in (credit, APPROVE NONE, even if frozen); 2 frozen -> DECLINE ACCOUNT_FROZEN;
  3 available < amount -> DECLINE INSUFFICIENT_FUNDS; 4 rules; 5 HOLD over hourly capacity -> APPROVE
  HOLD_CAPACITY_EXCEEDED, matched_rules kept; 6 DECLINE + matched DECLINE rule with freeze -> FREEZE action;
  7 apply, balance_after, store.
- Capacity per Dhaka clock hour of the event's ts. Only final HOLDs use it; resolution never refunds it.
- APPROVE debits, HOLD reserves, DECLINE nothing. Approved INTERNAL credits receiver now; held one on LEGIT.
- Verdict on an open HOLD: FRAUD releases, LEGIT captures (+ credits INTERNAL receiver). Otherwise no money effect.
  FRAUD on a processed TRANSFER marks its payee confirmed fraud, whatever we decided.

Rules (RL §1)
- Live ruleset = SESSION_START's or latest processed RULES_UPDATE's. Enabled rules, priority asc, id code-point asc.
- Matched rule appended; matched stop rule ends evaluation. Nothing matched -> default decision + [default.reason].
- all [] = true, any [] = false. Every op but is_missing is false on missing/null/wrong type, incl. neq, not_in.
- Strict types: bool is not a number. in/not_in type-strict. contains_any: NFC + lower, substring, "" matches any
  string, [] false, non-string fact false. Ints may exceed 32 bits.
- Undefined names read as missing. Never compute them.
- facts: every built-in/feature read by any enabled rule of the live ruleset, null if missing. No event.*.
- Failed SESSION_START compile: night exists, no rules, default applies. Failed RULES_UPDATE: old ruleset stays.

Features (RL §1.6, §2)
- History = valid, non-duplicate processed events of the night in seq order, any decision.
- Key match: current event lacks key -> missing; past event lacking key never counts.
- Window [t-W, t] inclusive. "Since" = floor minutes. Distinct = by (type, value).
- Per row: current event counts or not; "0 if none" or "Missing if none".

## Ambiguities and decisions

1. Several matched rules (non-stop). `engine.combine_outcomes`: decision = most severe (DECLINE > HOLD > APPROVE).
   reason_codes = matched rules' reasons in evaluation order, de-duplicated, NONE dropped unless it is all there is.
   Freeze when final is DECLINE and a matched DECLINE rule has freeze (PS §10.2 step 6).
2. Duplicate comparison ignores `received_at` (PS §7.2: no rule or pipeline step uses it; re-deliveries may differ).
   `night.fingerprint`.
3. Validation order: JSON, envelope, type, fields, session, accounts. Each test event has one problem (PS §8.4).
4. Gap timing: when an event arrives past a hole, every missing slot below it gets a deadline of now + gap_timeout.
   The slots are given up in order as their deadlines pass, so a run of lost events costs one timeout, not one each.
   Keeps us inside 8 s.
5. A HOLD from the default (no rule matched) goes through capacity too.
6. balance_after on steps 2/3 = available balance, unchanged.
7. Disabled rules are not compiled (they are skipped completely, RL §1.2).
8. 422 only when an enabled rule gets no structurally valid compile before the budget runs out (Groq rate
   limits, timeouts). If a rule still fails a text cross-check after the retry, we keep the structurally valid
   output, because 422 is never the expected answer.
9. Verdict whose ref_seq was given up, invalid or not yet processed: no effect, no payee mark.
10. Credits from INTERNAL transfers are ledger effects, not history events of the receiver.
11. A ruleset still compiling when its request must answer (rate limits) gets ACK, and compiling continues in the
    background for up to 45 s. 422 is never the expected answer and the grader judges later events against the
    real rules (RL §1.8). An event that needs the rules waits for them inside its own 8 s; if they are still not
    ready it uses the fallback (default-only after SESSION_START, the previous ruleset after RULES_UPDATE). 422
    remains for a compile that returns nothing usable.

## Test checklist
- Night 0 replay, 100%, local and deployed.
- Duplicate incl. after RULES_UPDATE; PAYLOAD_MISMATCH; dropped seq -> gap -> late copy STALE_SEQ.
- Capacity rollover across an hour; FREEZE then money out; money in to frozen account.
- INTERNAL approve / hold+LEGIT / hold+FRAUD; verdict on non-HOLD / resolved; confirmed_fraud.
- INSUFFICIENT_FUNDS; 30 concurrent money-outs on one account = sequential result; two nights interleaved.
- Every 400 code; 422 path with a mocked compiler.
- Compiler suite (~25 texts); evaluator strict types; feature windows edges and current-event flags.

## Rule compiler notes
- Groq free tier: 8000 tokens/min and 1000 requests/day per model. One ruleset compile costs about 3300 tokens.
- Groq counts the requested max_tokens against the per-minute output limit; we ask for 400 + 300 per rule.
- Mitigations: one batched call per ruleset, exact-text cache (memory + disk), single flight across nights,
  at most 3 LLM calls in flight, per-candidate cooldowns from retry-after, providers Groq then
  Gemini when their keys are set.
- Load test, one Groq key: 8 nights with different rulesets at once: 8 ACK, 7 compiled in the background
  within 43 s. 20 at once: 20 ACK, 14 fell back to defaults.
- Load test, one Groq key plus one Gemini key (gemini-2.5-flash): 8 at once, 8/8 rulesets compiled; 20 at once,
  20/20 compiled within the 45 s background budget. Calls split 22 Groq, 10 Gemini.
- Load test, two Groq keys plus Gemini: 8/8 and 20/20 compiled, the last at 25 s. LLM_CONCURRENCY 4 gave
  20/20 with the last at 27 s, so we keep 3.
