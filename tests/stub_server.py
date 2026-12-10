"""Run the app with a stub compiler (test only): rule texts are looked up in
tests/fixtures/compiled.json. A text that is not there fails to compile.

Usage: python tests/stub_server.py [PORT]
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import uvicorn  # noqa: E402

from app.compiler import compile as compiler  # noqa: E402
from app.main import app  # noqa: E402

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "compiled.json")
TABLE = json.load(open(FIXTURE, encoding="utf-8"))


async def stub_compile_many(texts, deadline):
    return {t: TABLE.get(t) for t in texts}


compiler.compile_many = stub_compile_many
compiler.load_disk_cache = lambda: None

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 8001, workers=1)
