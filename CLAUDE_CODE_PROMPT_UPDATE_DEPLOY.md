# Update: deploy target is Hugging Face Spaces (Docker), not Railway

Railway and Render are out. We will host on a **Hugging Face Docker Space** (free CPU basic; it only sleeps after 48 h without traffic). I create the Space and add the secret. You make the repo deploy cleanly there and keep hardening. Keep using `/stop-slop` for prose.

## 1. Make the repo Space-ready (keep it working on any Docker host)

1. **Port:** the Space routes traffic to `app_port` (default 7860). Change the Dockerfile default to `--port ${PORT:-7860}` and add `EXPOSE 7860`.
2. **README front matter:** Spaces read a YAML block at the very top of `README.md`. Add this, leaving the rest of the README unchanged below it:
   ```
   ---
   title: Night Watch
   sdk: docker
   app_port: 7860
   pinned: false
   ---
   ```
3. **Non-root user:** Spaces run the container as uid 1000. Create that user in the Dockerfile and make sure every path the app writes to (e.g. `rule_cache.json`, logs) is writable by it. Best option: put the cache path behind an env var, default it to a writable directory, and if writing fails, keep the cache in memory only without crashing.
4. **Secrets:** the app reads `GROQ_API_KEY` (and optional `GROQ_API_KEYS`, `LLM_MODELS`) from env only. Spaces inject secrets as env vars. Nothing changes in code, and no key goes in the repo.
5. **Startup:** `/health` must return 200 quickly. Do no network calls or compiles at import time.
6. Build and run the image locally with `docker build`/`docker run -p 7860:7860 --env-file .env` if Docker is available, and replay Night 0 against it.
7. Commit and push to GitHub `main`.

## 2. Deploy flow (I run the auth steps)

The Space is its own git repo. Add it as a second remote and push the same commit there:
```
git remote add space https://huggingface.co/spaces/<HF_USERNAME>/night-watch
git push space main
```
(If the Space's initial commit causes a conflict, `git push space main --force` is fine, but only to the Space remote.)

I'll paste my HF username when ready. Ask me then, and give me the exact commands. The push asks for a password; I'll use an HF access token with write scope.

## 3. Testing while the Space is private

Until about 9:55 PM the Space stays **private**, so our solution is not public during the round. A private Space's URL needs an auth header. Make `tests/replay.py` (and the burst test) accept an optional `HF_TOKEN` env var and send `Authorization: Bearer $HF_TOKEN` when it is set. Replay Night 0 against `https://<user>-night-watch.hf.space` and run the burst test there. Report the results and p95 latency.

At about 9:55 PM I switch the Space to **public**. You then hit `/health` and replay Night 0 **without** a token, to prove the grader can reach it.

## 4. Final hand-off (before 10:00 PM)

- The GitHub `main` HEAD and the Space's deployed commit must be the same hash. Print that hash for the submission form.
- After the final push: no more commits, to either remote. Tell me clearly "frozen".
