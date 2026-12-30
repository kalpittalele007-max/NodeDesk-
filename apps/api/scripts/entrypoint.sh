#!/bin/sh
# Container entrypoint.
#
# RUN_MIGRATIONS=1 applies pending migrations BEFORE uvicorn starts — the
# deployment path on hosts without a pre-deploy command (Render Free). A failed
# migration stops the container (set -e), it never starts half-ready.
set -e

if [ "${RUN_MIGRATIONS:-0}" = "1" ]; then
  echo "applying database migrations…"
  python scripts/migrate.py
  # applied: the app's startup hook now only verifies readiness
  export RUN_MIGRATIONS=0
fi

exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
