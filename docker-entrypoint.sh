#!/bin/sh
# Start the API. Railway injects PORT; headful Chromium is the default because
# Cloudflare trusts it more, and Xvfb gives it a display.
set -e

PORT="${PORT:-8787}"
HOST="${UMBRA_HOST:-0.0.0.0}"

if [ "${UMBRA_HEADLESS:-0}" = "1" ]; then
    exec uvicorn umbra.api:app --host "$HOST" --port "$PORT" --log-level "${UMBRA_LOG_LEVEL:-info}"
fi

exec xvfb-run -a -s "-screen 0 1366x768x24" \
    uvicorn umbra.api:app --host "$HOST" --port "$PORT" --log-level "${UMBRA_LOG_LEVEL:-info}"
