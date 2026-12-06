# Changelog

All notable changes to PayTrust. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [Semantic Versioning](https://semver.org/). The plain-language plan and status live in [docs/PROGRESS.md](docs/PROGRESS.md).

## [Unreleased]

### Added
- **Approval by the paying user.** When a payment needs a person's OK, the user gets an email with a signed link to a page where they approve or reject it. The link works for that one payment only, until its approval expires; the token never appears in a URL a server logs; approving runs the same mandate re-check as an operator review. New settings: `PUBLIC_BASE_URL`, `EMAIL_BACKEND` (`console` | `resend` | `disabled`), `RESEND_API_KEY`, `EMAIL_FROM`. New endpoints: `GET /approve`, `POST /v1/approval-links/inspect`, `POST /v1/approval-links/decide`.
- **What happened to the money.** Signed Razorpay webhooks now move an allowed payment to `PAID`, `FAILED` or `REFUNDED` (`money_status`, `refunded_amount`, `paid_at` on the payment and in the console). Spending limits stop counting what was refunded (a failed attempt keeps its amount reserved, because the order can still be paid). Late, repeated and out-of-order webhooks are handled, each refund is counted once, and the `X-Razorpay-Event-Id` header de-duplicates redeliveries; webhooks for orders PayTrust didn't create change nothing. Migration `0009`.
- **Showcase mode for a public demo** (`SHOWCASE=true`, off by default). Adds a rich fictional world on top of the demo seed (40 payers, 4 agents, 15 merchants, and policies using every rule: weekly and monthly limits, category and merchant caps, allowed hours and days, user budgets) and a one-click **Explore the live demo** button on the sign-in page. The button signs visitors in as a shared read-only viewer (`GET`/`POST /v1/auth/demo`) that has no usable password and can't see the team list; the console shows a "Live demo" banner for it. On a showcase instance, read-only accounts see real email addresses masked (`s***@gmail.com`) in every API response, so the team's own sign-ins and reviews in the audit log stay private; the fictional `@example.com` people stay readable.
- **Showcase history** (`python -m app.cli showcase`, run at start-up when `SHOWCASE=true`). The demo always shows the last 24 hours of agent traffic: each start fills the time since the last start with fictional payments, decided by the real pipeline. A fictional reviewer approves or rejects most of the approvals, and some agents misbehave (prompt injection, a stolen key, a spoofed merchant name, a retry loop). Sample payments use the source `sample`: they never email anyone, their orders are always simulated (even with `RAZORPAY_MODE=test`), and they are removed after 7 days.
- **Showcase live traffic.** While a `SHOWCASE` server is awake, sample agents keep paying at the everyday pace, and every 20 to 60 seconds while someone has the console's live feed open, so a visitor watches decisions arrive. The fictional reviewer answers approvals within about two minutes. A wake-up fill starts from the last sample, so time covered live is never filled twice.
- Product screenshots in the README.

### Fixed
- The Overview's "Decisions per hour" chart labelled its hours in UTC; it now uses the viewer's local time, like its tooltip.
- The test suite no longer reads a developer's local `.env`, so real keys or a changed admin password there can't break or leak into tests.

### Security
- Sign-in has its own, much tighter limit: 10 attempts per email per 5 minutes (`LOGIN_RATE_LIMIT_*`), instead of the 120 per minute API traffic gets.
- A retried `request_id` returns the stored payment only to the agent that made it; another agent's key gets `409`.
- The console sends a strict Content-Security-Policy (only its own scripts), production sends HSTS, and every response a Permissions-Policy.
- `/metrics` is hidden in production unless `METRICS_TOKEN` is set (scrapers then send it as a bearer token).
- After sign-in the console returns only to its own pages; `react-router-dom` upgraded to 7.18 (advisories GHSA-wrjc-x8rr-h8h6, GHSA-x8j4-g9rr-8j87 and others).
- Minimum versions for `dnspython` and `python-dotenv` (known vulnerabilities in older ones); CI's token is read-only.

## [2.3.0] - 2026-11-18

### Added
- **Richer policies.** Optional weekly and monthly limits per agent; per-category and per-merchant daily limits (a category limit follows the merchant's *registered* category, so relabelling a purchase can't dodge it); time windows (hours and weekdays in `SPEND_TIMEZONE`, overnight windows supported).
- **User budget.** An optional overall daily / weekly / monthly cap across all of a user's agents (`PATCH /v1/users/{id}`).
- **Policy history.** Every policy change is a numbered version; each payment records the version that decided it (`GET /v1/policies/{user_id}/{agent_id}/versions`).
- **Console** screens for all of the above: policy editor sections, version history with plain-language diffs, user budgets, and a spend breakdown in payment evidence.
- **Python SDK** (`sdk/python`, package `paytrust`): `authorize`, `get`, `wait_for_resolution`, callback verification, safe retries, typed errors.
- **MCP server** (`paytrust-mcp`): `authorize_payment`, `get_payment_status`, `wait_for_approval` for MCP-capable agents.
- **Demo environment** (`demo/`): one command starts PayTrust with dummy data, live agent traffic, a stand-in payment gateway and a 10-scene guided story with 30 automatic checks.
- `CONTRIBUTING.md`, `SECURITY.md`, `.editorconfig`, this changelog.

### Changed
- A policy's limits count only **that agent's** spending. Before, one agent's purchase could use up another agent's daily limit for the same user.
- Risk scoring counts the new limit and budget violations.

### Removed
- The v1-era business documents in `docs/business/` (outdated; to be rewritten).

## [2.2.0] - 2026-11-09

### Added
- **Durable background jobs.** Razorpay orders, AI explanations and agent callbacks are written to a `jobs` table in the same transaction as the decision, run by a worker with retries, backoff, leases and a dead-letter queue. `python -m app.cli worker` runs workers separately.
- **Background jobs** console page and `GET /v1/jobs`, `POST /v1/jobs/{id}/retry`.

### Fixed
- Approving a payment that had just expired never notified the agent.
- Retrying a dead order job did nothing; a successful retry now replaces the error and notifies the agent.
- CI's PostgreSQL job could not run the `alembic` command (`prepend_sys_path`); a racing worker test.

## [2.1.0] - 2026-11-04

### Security
- Merchant allow and block lists match the merchant's **registered** name; a mismatched name is a high-risk factor and is never auto-allowed.
- Callback URLs can no longer reach localhost, private networks or cloud metadata (checked on submit and before every delivery, with IP pinning; redirects not followed).
- Approval re-checks the agent, its API key, the user, the merchant and the current policy.
- The live feed opens with a 60-second, stream-only ticket instead of the session token.

## [2.0.0] - 2026-10-28

### Added
- Rebuild as a FastAPI service and React operator console: policy, risk and decision engines; approvals; per-agent API keys; operator roles; Agent Arena; PostgreSQL, Redis, Prometheus; one Docker image.

[2.3.0]: https://github.com/Sanskar1724/PayTrust_AI/compare/2b685e0...main
[2.2.0]: https://github.com/Sanskar1724/PayTrust_AI/compare/2b685e0...a43190b
[2.1.0]: https://github.com/Sanskar1724/PayTrust_AI/compare/25dc36d...2b685e0
[2.0.0]: https://github.com/Sanskar1724/PayTrust_AI/commit/25dc36d
