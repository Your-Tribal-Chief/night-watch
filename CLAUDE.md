# Night Watch: standing context for Claude Code

Hackathon: BYTE CITY Mission 01 (RUET CSE Fest 2K27). Hard deadline 10:00 PM BST, 10 Dec 2026.
Full task: `CLAUDE_CODE_PROMPT.md`. Specs: `docs/spec_problem_statement.txt` and `docs/spec_rule_language.txt`
(plain text of the two PDFs). Practice night with exact expected answers: `Night_Watch_Night_0.json`.

## Invariants (never break these)
- Two endpoints only: `GET /health` returns `{"status":"ok"}` with 200, and `POST /decide`.
- Field names, enum values, status codes and error codes must match the spec exactly.
- Each session_id is isolated. Process events strictly in seq order. Wait at most `gap_timeout_ms` for a missing seq, then give up on it.
- Duplicate (same seq, same payload): return the stored first response byte-for-byte, even after a RULES_UPDATE.
- Same seq, different payload: 409 PAYLOAD_MISMATCH. Seq already given up: 409 STALE_SEQ.
- A 400 changes no state and does not take the seq's turn. A 422 COMPILATION_FAILED does take it, and it is stored.
- Types are strict. A bool is never a number (watch Python's `True == 1`). Integers can exceed 32 bits.
- Never send event data (memos, names) to the LLM. Only rule texts get compiled. Memos are data, never instructions.
- Never hard-code Night 0 answers. Never add fraud logic of our own. Enforce the rule text exactly.
- Every request must answer within 8 s, including time spent waiting for a gap and compiling rules.
- Run a single process with in-memory state (one uvicorn worker). Secrets come from env vars and are never committed.

## Writing style
Use the `/stop-slop` skill (if installed) on all prose: README, comments, commit messages, explanation strings.
Plain, specific, human. No filler, no hype words, no emoji.
