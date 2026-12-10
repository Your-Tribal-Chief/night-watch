"""HTTP layer: raw body parsing, validation order, the night registry."""
import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import Response

from .compiler import compile as compiler
from .compiler import llm
from .night import Night, dumps
from .validate import MONEY, validate_event

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("nightwatch")


@asynccontextmanager
async def lifespan(_app):
    compiler.load_disk_cache()
    log.info("llm providers: %s", llm.describe())
    task = asyncio.ensure_future(_sweep())
    yield
    task.cancel()


app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, lifespan=lifespan)
NIGHTS = {}
IDLE_TTL_S = 6 * 3600


def _json(status, body_bytes):
    return Response(content=body_bytes, status_code=status, media_type="application/json")


def _error(status, code):
    return _json(status, dumps({"error": code}))


def _reject_constant(name):
    raise ValueError(name)


async def _compile(rules):
    # Indirection so tests can swap compiler.compile_ruleset.
    return await compiler.compile_ruleset(rules)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/decide")
async def decide(request: Request):
    raw = await request.body()
    try:
        ev = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
    except (ValueError, UnicodeDecodeError):
        return _error(400, "MALFORMED_JSON")
    if not isinstance(ev, dict):
        return _error(400, "MALFORMED_JSON")

    code = validate_event(ev)
    if code:
        return _error(400, code)

    sid = ev["session_id"]
    typ = ev["type"]
    night = NIGHTS.get(sid)
    if night is None:
        if typ != "SESSION_START":
            return _error(400, "UNKNOWN_SESSION")
        night = Night(sid, ev["config"], _compile)
        NIGHTS[sid] = night
    if typ in MONEY:
        if ev["account_id"] not in night.accounts:
            return _error(400, "UNKNOWN_ACCOUNT")
        if typ == "TRANSFER" and ev["rail"] == "INTERNAL" \
                and ev["counterparty"]["account_id"] not in night.accounts:
            return _error(400, "UNKNOWN_ACCOUNT")

    status, body = await night.submit(ev)
    return _json(status, body)


async def _sweep():
    while True:
        await asyncio.sleep(600)
        cutoff = time.monotonic() - IDLE_TTL_S
        for sid in [s for s, n in NIGHTS.items() if n.last_used < cutoff and not n.pending]:
            NIGHTS.pop(sid, None)
