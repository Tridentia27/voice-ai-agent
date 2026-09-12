#!/usr/bin/env bash
# Runs the voice agent worker, the appointment-reminder poller, and the FastAPI server (+ console)
# in one container, sharing one filesystem — so they share one SQLite file. See README.md for why
# this is bundled rather than deployed as separate services.
set -e

(cd agent && python agent.py start) &
AGENT_PID=$!

(cd agent && python send_reminders.py) &
REMINDERS_PID=$!

trap 'kill $AGENT_PID $REMINDERS_PID 2>/dev/null || true' EXIT

cd server
exec uvicorn main:app --host 0.0.0.0 --port "${PORT:-8000}"
