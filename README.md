<p align="center">
  <img src="assets/logo.svg" alt="PayTrust AI logo" width="96" />
</p>

<h1 align="center">PayTrust AI</h1>

<p align="center"><strong>Payment authorization for AI agents.</strong><br />
Before an agent spends a user's money, PayTrust decides <b>ALLOW</b>, <b>ASK_USER</b> or <b>DENY</b> in milliseconds, with the evidence for every decision.</p>

<p align="center"><a href="https://paytrust-rssd.onrender.com"><b>▶ Live: paytrust-rssd.onrender.com</b></a> · <a href="https://paytrust-rssd.onrender.com/docs">API docs</a><br />
<sub>One click on <b>Explore the live demo</b>: read-only, no sign-up. Sample agents shop around the clock and every decision comes from the real engines. Free hosting (Render + Neon, Razorpay test mode), so the first visit after a quiet spell takes a minute or two to wake up.</sub></p>

<p align="center">
  <img src="https://img.shields.io/github/actions/workflow/status/Sanskar1724/PayTrust_AI/ci.yml?branch=main" alt="CI" />
  <img src="https://img.shields.io/badge/License-MIT-green" alt="MIT" />
  <img src="https://img.shields.io/badge/FastAPI-Python%203.12-teal" alt="FastAPI" />
  <img src="https://img.shields.io/badge/React-TypeScript-blue" alt="React" />
  <img src="https://img.shields.io/badge/PostgreSQL-Redis-336791" alt="PostgreSQL + Redis" />
</p>

<p align="center">
  <a href="https://paytrust-rssd.onrender.com"><img src="assets/screenshot-overview.png" width="100%" alt="PayTrust console: every agent payment decision in the last 24 hours" /></a>
</p>

<table>
<tr>
<td width="50%"><img src="assets/screenshot-attack.png" alt="A payment to a gambling site disguised as electronics, denied with its evidence" /></td>
<td width="50%"><img src="assets/screenshot-payments.png" alt="Payments arriving live, and a retry loop stopped as its risk climbs" /></td>
</tr>
<tr>
<td><sub>An agent tries to pay a gambling site while claiming "electronics". Denied in 4 ms, with every reason scored.</sub></td>
<td><sub>Payments arriving live, and an agent stuck in a retry loop: allowed, then asked, then denied as its risk climbs.</sub></td>
</tr>
</table>

---

## Why

AI agents can now buy things for people. A confused, buggy or manipulated agent can drain a budget, pay a gambling site, or repeat the same purchase in a loop. PayTrust sits between the agent's intent and the payment rail:

```mermaid
flowchart LR
    A[AI agent] -- POST /v1/payments --> B[Policy engine]
    B --> C[Risk engine]
    C --> D{Decision}
    D -- ALLOW --> E[Razorpay order]
    D -- ASK_USER --> F[Approvals inbox] -- approve --> E
    D -- DENY --> G[Blocked + evidence]
    D -. advisory .-> H[AI explanation]
```

* **Deterministic.** Policy and risk rules decide. The LLM only explains and can never approve money movement.
* **Evidence for everything.** Each decision stores its violations, scored risk factors, counterfactual costs and an audit trail.
* **Safe under load.** A payer's payments are serialized in one transaction, so parallel requests can't jointly exceed a limit. Retries are idempotent.
* **Nothing is lost.** Orders, AI notes and agent callbacks are durable jobs, written with the decision and retried until they succeed (or land in a dead-letter queue).

## What's inside

| | |
|---|---|
| **Agent API** | `POST /v1/payments` with a per-agent API key. Returns the decision, reasons, risk factors and simulated counterfactuals. |
| **Python SDK + MCP server** | `pip install paytrust`: `pt.authorize(...)` with safe retries, waiting for approval and callback verification. `paytrust-mcp` lets any MCP-capable agent ask PayTrust before paying. See [sdk/python](sdk/python/README.md). |
| **Policies** | Per agent and user: daily / weekly / monthly limits, max per payment, approval threshold, allowed and blocked categories and merchants, per-category and per-merchant daily limits, time windows (hours and weekdays). An optional overall budget per user caps all of their agents. Every change is a numbered version, and each payment records the version that decided it. |
| **Approvals** | ASK_USER payments wait (reserving their budget) until someone decides or they expire. The paying user gets an email with a signed one-payment link to approve or reject; reviewers can also decide in the console. The agent is notified through a signed callback. |
| **Operator console** | React app: live dashboard, payments with full evidence, approvals, playground, policy editor, agents & keys, audit log, team roles. |
| **Agent Arena** | Simulated honest and malicious agents (runaway loop, budget drain, prompt injection, stolen key) send real traffic through the API. A scorecard shows attacks caught, honest payments blocked, and latency. |
| **ML model** | Advisory fraud model trained on IEEE-CIS (590k real transactions), with a threshold tool showing precision, recall and simulated cost. |
| **Money flow** | Signed Razorpay webhooks report what happened after ALLOW: `PAID`, `FAILED` or `REFUNDED`. Refunds give budget back; a failed attempt keeps it reserved, because the order can still be paid. Late, repeated and out-of-order webhooks are handled. |
| **Background jobs** | Transactional outbox for Razorpay orders, AI explanations and agent callbacks: retries with backoff, leases, a dead-letter queue and a console page to retry failed jobs. |
| **Operations** | PostgreSQL + Alembic, Redis rate limits and live feed, Prometheus `/metrics`, `/health` and `/ready`, structured logs with request ids, one Docker image. |
| **Demo environment** | One command starts PayTrust with 40 dummy users, AI agents shopping live, a stand-in payment gateway and a 10-scene guided story. See [demo](demo/README.md). |

## Status

Version **2.3.0**. Full plan and details: [docs/PROGRESS.md](docs/PROGRESS.md).

| Area | Status |
|---|---|
| Security hardening (merchant spoofing, callback SSRF, approval re-checks, live-feed tickets) | ✅ done |
| Reliability (durable background jobs, dead-letter queue) | ✅ done |
| Richer policies (per-agent limits, user budgets, weekly/monthly, category/merchant limits, time windows, policy history) | ✅ done |
| Python SDK + MCP server | ✅ done |
| Approval by the paying user (signed link + email) | ✅ done, verified live with Resend |
| Real money flow with Razorpay test mode (PAID / FAILED / REFUNDED via webhooks) | ✅ done, verified live with Razorpay test mode |
| Free public deployment | ✅ live at [paytrust-rssd.onrender.com](https://paytrust-rssd.onrender.com) (Render + Neon, Singapore) |
| Multi-tenant workspaces, ML trained on reviewer decisions | 🗓️ planned |

### Verified live (Dec 2026)

Run end to end against the real services, in test mode, through a Cloudflare tunnel:

| Flow | What happened |
|---|---|
| **Paid** | An agent asked to pay ₹499 → **ALLOW** → PayTrust created a real Razorpay test order → paid with Razorpay test netbanking → Razorpay's signed `payment.captured` webhook → **PAID**. The `order.paid` webhook for the same capture didn't record it twice. |
| **Approved by the user** | An agent asked to pay ₹35,000 → **ASK_USER** → a real email reached the user through Resend → opened on a phone → **Approve** → **APPROVED** by the user, and a real Razorpay test order was created. |

## Run it locally

**Option A — no Docker (SQLite, fastest).** Needs Python 3.12+ and Node 20+.

```bash
# API → http://localhost:8000  (docs at /docs)
cd backend
python -m venv .venv && .venv/Scripts/activate        # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload

# Console → http://localhost:5173  (second terminal)
cd frontend
npm install
npm run dev
```

Sign in with `admin@paytrust.local` / `admin12345` (development defaults; change them via `.env`).

**Option B — production-like (PostgreSQL + Redis).**

```bash
cp .env.example .env          # set SECRET_KEY and ADMIN_PASSWORD
docker compose up --build     # → http://localhost:8000 (console + API on one port)
```

### Try it

1. **Playground** → *Large purchase* → ASK USER → approve it in **Approvals**.
2. **Playground** → *Mislabelled*: the agent says "electronics", but the merchant is a registered gambling site → DENY.
3. **Agent Arena** → *Mixed traffic* → watch the live scorecard.
4. Or run the full demo: `.venv\Scripts\python demo\run_demo.py --open`, then `demo\story.py` in a second terminal.
5. Call the API as an agent: create a key in **Agents & keys**, then

```bash
curl -X POST http://localhost:8000/v1/payments \
  -H "X-API-Key: pt_xxxxxxxx_..." -H "Content-Type: application/json" \
  -d '{"request_id":"order_1001","user_id":1,"merchant_id":1,"merchant_name":"TechMart Electronics","amount":25000,"category":"electronics"}'
```

## Test

```bash
cd backend && pytest                                 # engines, API, concurrency, approvals, jobs, SDK integration
TEST_DATABASE_URL=postgresql+psycopg://... pytest   # the same suite against PostgreSQL
cd sdk/python && pytest                              # SDK + MCP server
cd frontend && npm run build                         # type-check + production build
python demo/story.py --auto                          # 30 end-to-end checks against a running demo
```

CI runs the backend suite on SQLite and PostgreSQL, checks that migrations match the models, tests the SDK and MCP server, builds the frontend, and smoke-tests the Docker image.

## Project layout

```
backend/              FastAPI service
  app/domain/         pure decision engines: policy, risk, decision, counterfactuals
  app/services/       evaluation pipeline, approvals, background jobs, AI, Razorpay, events, rate limits
  app/api/routes/     HTTP endpoints
  app/arena/          Agent Arena personas + runner
  alembic/            database migrations
  tests/
frontend/             React + TypeScript + Tailwind operator console
sdk/python/           Python SDK + MCP server for agents (paytrust, paytrust-mcp)
demo/                 self-contained demo environment (runs the product, never changes it)
ml/                   offline IEEE-CIS training and evaluation scripts
docker/               container entrypoint (Dockerfile and docker-compose.yml are at the root)
docs/                 architecture, agent API guide, deployment, progress
.github/workflows/    CI
```

## Docs

* [Architecture & decision rules](docs/ARCHITECTURE.md)
* [Agent integration guide](docs/API.md) and the [Python SDK + MCP server](sdk/python/README.md)
* [Deployment](docs/DEPLOYMENT.md)
* [Demo environment](demo/README.md)
* [Progress and plan](docs/PROGRESS.md) · [Changelog](CHANGELOG.md)
* [Contributing](CONTRIBUTING.md) · [Security policy](SECURITY.md)

## Author

**Sanskar** ([@Sanskar1724](https://github.com/Sanskar1724)). Started at the Razorpay Buildathon (Track 02: AI Risk Manager); now being built into a product.

## License

[MIT](LICENSE)
