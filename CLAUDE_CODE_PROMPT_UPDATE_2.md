# Update 2: new repo, fix the Railway crash, harden the compiler, ship

This replaces the Hugging Face and Fly.io instructions. Read it fully, then execute it in order. Keep using `/stop-slop` for prose. The time is now about 7:40 PM. **Feature freeze is 9:30 PM; final deploy is done by 9:45 PM.**

## 1. Repository: submit from a standalone repo on my account

Railway currently builds from a fork (`Your-Tribal-Chief/ruet_bytecity_hackathon`). A fork of a private repo stays tied to the upstream and cannot simply be made public at 10 PM. So we move to a **new standalone private repo** that I created:

`https://github.com/Your-Tribal-Chief/night-watch`

(If I tell you a different URL, use that.)

- `git remote rename origin taskeen`
- `git remote add origin https://github.com/Your-Tribal-Chief/night-watch.git`
- `git push -u origin main`, keeping the full history. No force-push and no history rewrite.
- From now on push **only to `origin`** (the new repo). Do not push to `taskeen` or to the fork.
- Check that `.env` is not tracked (`git ls-files | grep -i env` should show only `.env.example`). If the key was ever committed, stop and tell me.

## 2. Fix the Railway crash

The cause: a start command (from `Procfile`) runs without a shell on Railway, so uvicorn got the literal string `${PORT:-7860}` as its port.

- Delete `Procfile`.
- Add `railway.json`:
  ```json
  {
    "$schema": "https://railway.com/railway.schema.json",
    "build": { "builder": "DOCKERFILE", "dockerfilePath": "Dockerfile" },
    "deploy": {
      "healthcheckPath": "/health",
      "healthcheckTimeout": 120,
      "numReplicas": 1,
      "restartPolicyType": "ON_FAILURE",
      "restartPolicyMaxRetries": 10
    }
  }
  ```
  Do **not** set `startCommand`. The Dockerfile's `CMD ["sh","-c", ... ${PORT:-7860} ...]` must run, so that `$PORT` expands.
- I will also clear the "Custom Start Command" field in the Railway dashboard.
- Make one commit and one push for sections 1 and 2 together.

## 3. Rate limits: the biggest scoring risk

From your notes: the Groq free tier gives 8000 tokens/min and 1000 requests/day per model, and one ruleset costs about 3300 tokens. Hidden nights run concurrently with different rulesets. If a 429 turns into a 422, every later decision and fact in that night is graded against rules we don't have.

- **Providers:** make the compiler use an ordered list of OpenAI-compatible providers built from env, skipping any provider whose variable is empty:
  1. `GROQ_API_KEYS` (comma list; `GROQ_API_KEY` still works);
  2. `CEREBRAS_API_KEY`, base `https://api.cerebras.ai/v1`;
  3. `GEMINI_API_KEY`, through Gemini's OpenAI-compatible endpoint `https://generativelanguage.googleapis.com/v1beta/openai/`.
- **Rotation:** on 429, try the next key or model or provider immediately. Don't sleep through a long `retry-after` inside the 8 s budget. Track each key and model's cooldown in memory so later requests skip a limited key straight away.
- **Model choice:** list the models each provider offers, measure accuracy on the compiler suite, and only use models that score close to the best. A fast but wrong model is worse than a 422.
- **Token cost:** shrink the prompt where you can without losing accuracy, and report tokens per ruleset before and after.
- **Proof:** simulate 8 concurrent nights with 8 **different** rulesets, then 20, and report how many get 422 with the keys we have.
- Tell me which env var names to set on Railway. I'll add the keys myself. Never print the keys.

## 4. Go live and verify

1. After the push in §2, wait for me to confirm Railway shows the new commit as Active, with the URL.
2. Replay Night 0 against the live URL (must be 7/7). Run the burst test and report p95. Run the concurrent-nights test against live too.
3. Fix only real failures. Every push redeploys Railway, so batch fixes and tell me before each push.

## 5. Final hand-off (by 9:45 PM)

- README: add the deployed base URL and the repo URL. Make sure the AI tools section lists Claude Code (Claude Opus 5.5) for development and the runtime LLM providers and models for rule compilation, and add credits for the libraries used.
- Final push, then confirm that Railway's active deployment hash equals `git rev-parse HEAD` on `origin/main`. Print:
  - base URL
  - repo URL
  - full commit hash
- Then say **"FROZEN"**. Make no commits and no pushes after that, not even to the docs.
