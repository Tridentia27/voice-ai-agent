#!/usr/bin/env bash
# Runs the voice agent worker and the FastAPI server (+ console) in one container, sharing one
# filesystem — so they share one SQLite file. See README.md for why this is bundled rather than
# deployed as two separate services.
set -e

(cd agent && python agent.py start) &
AGENT_PID=$!

trap 'kill $AGENT_PID 2>/dev/null || true' EXIT

cd server
exec uvicorn main:app --host 0.0.0.0 --port "${PORT:-8000}"
