#!/bin/sh
# Migrate once, then start the workers. Fails fast if the database is unreachable.
set -e

export ARENA_BASE_URL="${ARENA_BASE_URL:-http://127.0.0.1:${PORT}}"
# On Render, the service's public https address is known only at runtime; use it unless set explicitly.
if [ -n "${RENDER_EXTERNAL_URL:-}" ]; then
    export PUBLIC_BASE_URL="${PUBLIC_BASE_URL:-$RENDER_EXTERNAL_URL}"
    export CORS_ALLOW_ORIGINS="${CORS_ALLOW_ORIGINS:-$RENDER_EXTERNAL_URL}"
fi

python -m app.cli init
# A public demo (SHOWCASE=true) shows the last 24 hours of agent traffic: fill what's missing before
# serving. A failure here must not keep the service down.
python -m app.cli showcase || echo "showcase history skipped: the fill failed (see above)"

exec uvicorn app.main:app \
    --host 0.0.0.0 \
    --port "${PORT}" \
    --workers "${WEB_CONCURRENCY}" \
    --proxy-headers \
    --forwarded-allow-ips "*" \
    --timeout-keep-alive 30
