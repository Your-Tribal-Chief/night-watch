from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/decide")
async def decide(request: Request):
    return JSONResponse({"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []})
