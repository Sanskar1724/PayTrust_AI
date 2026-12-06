# Deployment

PayTrust ships as **one Docker image** (`Dockerfile`). On start it runs migrations and creates the first admin (`python -m app.cli init`), fills a public demo's sample traffic when `SHOWCASE=true` (`python -m app.cli showcase`), then serves the API and the console on `$PORT`.

## What production needs

| | Required | Notes |
|---|---|---|
| PostgreSQL 14+ | yes | `DATABASE_URL=postgresql+psycopg://user:pass@host:5432/db` |
| Redis 6+ | for more than one instance | `REDIS_URL=redis://…`. Shared rate limits and live feed. |
| HTTPS | yes | Terminate TLS at the platform or a reverse proxy. Keep proxy buffering off for `/v1/stream` (SSE). The stream is opened with a 60-second, stream-only ticket from `POST /v1/stream/ticket`, so a URL that lands in proxy logs never exposes a session token. |

### Environment

```bash
ENVIRONMENT=production
SECRET_KEY=<48+ random chars>
ADMIN_EMAIL=you@company.com
ADMIN_PASSWORD=<strong password>      # only used when no operator exists yet
CORS_ALLOW_ORIGINS=https://your-domain
DATABASE_URL=postgresql+psycopg://...
REDIS_URL=redis://...
SEED_DEMO_DATA=false                   # true for a demo instance
SHOWCASE=false                         # true only for a public demo: sample world and traffic + one-click read-only login
WEB_CONCURRENCY=2                      # workers per container
JOBS_WORKER_IN_APP=true                # run background jobs inside the web workers (default)
RAZORPAY_MODE=simulated | test | live  # test/live need RAZORPAY_KEY_ID, _KEY_SECRET, _WEBHOOK_SECRET
EMAIL_BACKEND=resend                   # approval links to paying users; not set in production = disabled
RESEND_API_KEY=re_...
EMAIL_FROM=PayTrust <payments@your-domain>   # a domain verified in Resend
PUBLIC_BASE_URL=https://your-domain    # approval links point here
```

With `ENVIRONMENT=production`, startup is refused if `SECRET_KEY` or `ADMIN_PASSWORD` is a default, if CORS is `*`, if the database is SQLite, or if emails are on with `EMAIL_BACKEND=console` (it writes approval links to the log), without `RESEND_API_KEY`, or with an `http://` `PUBLIC_BASE_URL`.

## Health and monitoring

* `GET /health`: the process is up (liveness).
* `GET /ready`: the database (and Redis) are reachable (readiness). Returns 503 if not.
* `GET /metrics`: Prometheus metrics (request counts and latency by route, decisions by type, background job outcomes `paytrust_jobs_total{kind,outcome}` with outcome `done` / `retry` / `dead`). Alert on a rising `dead` count. In production it answers only scrapers that send `Authorization: Bearer <METRICS_TOKEN>`; without a `METRICS_TOKEN` it is hidden (404).
* Logs are JSON lines with a `request_id`. Every response carries an `X-Request-ID` header.

## Operations

```bash
python -m app.cli init                                     # migrate + bootstrap (idempotent)
PAYTRUST_PASSWORD=... python -m app.cli create-operator ops@company.com "Ops" reviewer
python -m app.cli worker                                   # dedicated job worker (with JOBS_WORKER_IN_APP=false on web)
python -m app.cli drain                                    # run every due background job once, then exit
python -m app.cli showcase                                 # SHOWCASE=true: fill the last 24 hours of sample traffic
alembic revision --autogenerate -m "describe change"       # new migration after model changes
```

Back up PostgreSQL with your provider's automated backups and point-in-time recovery. Payments and the audit log are the system of record.

## Free: Render + Neon

A public demo instance for $0: [Render](https://render.com)'s free web service runs the image, and [Neon](https://neon.tech)'s free PostgreSQL holds the data. `render.yaml` describes the service.

1. **Neon:** create a project in **AWS Singapore**, the same region as the Render service (`region: singapore` in `render.yaml`; Render can't move a service later), and copy its direct connection string (pooling off, `postgresql://…?sslmode=require`). PayTrust accepts it as is.
2. **Render:** New → **Blueprint** → this repository. Render reads `render.yaml` and asks for the secret values: `DATABASE_URL` (from Neon), `ADMIN_EMAIL`, a strong `ADMIN_PASSWORD`, the Razorpay **test** keys and webhook secret, and `RESEND_API_KEY`. `SECRET_KEY` is generated.
3. Render builds the Docker image and starts it. `PUBLIC_BASE_URL` and `CORS_ALLOW_ORIGINS` default to the service's own `https://….onrender.com` address (`RENDER_EXTERNAL_URL`).
4. In Razorpay (test mode) add a webhook to `https://….onrender.com/v1/webhooks/razorpay` with the same secret and the events `payment.captured`, `payment.failed`, `order.paid`, `refund.processed`.

Free-plan limits: the service sleeps after 15 minutes without traffic, and the first request after that takes about a minute (Razorpay retries webhooks it couldn't deliver). With `SHOWCASE=true` each start first fills the hours the service slept with sample traffic (at most 24 hours) before serving, so the demo never opens empty. It has 512 MB of memory, so `WEB_CONCURRENCY=1`. Resend's free plan only delivers to the address you signed up with, so give a demo user that address to try approval emails.

## Hosting options

Any platform that runs a Docker image with a managed PostgreSQL works. For example:

* **Render / Railway / Fly.io**: deploy the image, attach managed Postgres and Redis.
* **A single VM**: `docker compose up -d` with the included `docker-compose.yml`, behind Caddy or nginx for TLS.

Choosing and configuring the hosting is the next step after local verification.
