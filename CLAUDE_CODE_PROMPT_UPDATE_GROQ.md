# Update: switch the rule compiler from Anthropic to Groq

Answer to your API key question: we have **no Anthropic key**. We have a **Groq** key. It is already in `ruet_bytecity_hackathon/.env` as `GROQ_API_KEY=...`, and `.env` is git-ignored. Load it for local tests with python-dotenv (dev only). Never print it, log it or commit it. In production it will be set as an env var on Railway.

Keep everything that already passes (validation, ordering, ledger, features, engine) exactly as it is. Change only the LLM layer, and keep using `/stop-slop` for prose.

## 1. Provider change

- Replace the Anthropic SDK in `app/compiler/llm.py` with an async call to Groq's OpenAI-compatible endpoint: `POST https://api.groq.com/openai/v1/chat/completions` via `httpx.AsyncClient`. A thin wrapper is enough; no SDK is needed.
- Use `temperature: 0`, `response_format: {"type": "json_object"}`, a sensible `max_tokens`, and a per-call timeout of about 5 s.
- Remove `anthropic` from `requirements.txt`. Update `.env.example` to:
  ```
  GROQ_API_KEY=
  GROQ_API_KEYS=          # optional, comma-separated, rotated on 429
  LLM_MODELS=             # comma-separated, tried in order
  ```
- First run `GET https://api.groq.com/openai/v1/models` with the key to see which models this account actually has. Don't assume model names.

## 2. Pick the model by measurement, not by guess

Run `tests/test_compiler.py` (all cases) against each strong candidate the account offers, for example the largest Llama, GPT-OSS, Qwen or Kimi models listed. For each model, report:
- exact-match accuracy on compiled JSON (and the semantic accuracy, i.e. equal after normalising key order);
- p50/p95 latency per rule, and the time to compile a 5-rule ruleset in parallel.

Choose the most accurate model whose 5-rule compile stays well under 8 s, and put it first in `LLM_MODELS`. Put the next best second, as a fallback.

## 3. Rate limits matter for the 48-hour evaluation

The Groq free tier has per-minute and per-day token and request limits. The grader will compile rulesets for many hidden nights over 48 hours, while bursts of other nights run at the same time. Protect against that:
- **Shrink the system prompt.** Keep the full keyword table and the conventions, but write them compactly. Measure the prompt's token count and report it.
- **Cache hard.** Cache by exact rule text, in memory plus `rule_cache.json` on disk. One compile per unique text, ever. If the same text is already being compiled, share the in-flight future (single-flight) so concurrent nights don't duplicate calls.
- **On 429 or 5xx:** honour `retry-after` if it is short. Otherwise switch immediately to the next key in `GROQ_API_KEYS`, then to the next model in `LLM_MODELS`. Stay inside the 8 s budget, and if nothing succeeds in time, fall back to 422 COMPILATION_FAILED as before.
- Log (without the key) each compile: the model used, latency, tokens and the outcome. I want to see the usage after testing.

## 4. Keep these from the original prompt

- Every rule is compiled separately and in parallel, and the deterministic post-checks still run (quoted strings, integers, outcome words, known facts), with one retry carrying the error message.
- An undefined concept (e.g. a missing window) becomes an explicitly undefined fact name. Never snap it to the nearest keyword.
- Only rule texts go to the LLM, never event data.

## 5. Then continue the plan

1. Make `tests/test_compiler.py` pass with the chosen model, and fix the prompt where it fails.
2. Replay `Night_Watch_Night_0.json` end to end with real compilation, locally.
3. Tell me exactly which env vars to set on Railway (names only). I will add the key there myself.
4. After I redeploy, replay Night 0 against the live URL, then go on with P4/P5 from `CLAUDE_CODE_PROMPT.md`. The feature freeze is still 9:30 PM.
5. In the README's AI tools section, say the runtime rule compiler uses Groq with the chosen model, and that Claude Code (Claude Opus 5.5) was used for development.
