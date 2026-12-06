# Security policy

PayTrust decides whether AI agents may move people's money, so security reports are taken seriously.

## Reporting a vulnerability

Please **do not open a public issue**. Report it privately through GitHub: **Security → Report a vulnerability** on this repository (private vulnerability reporting).

Include what you found, how to reproduce it, and the impact you expect. You will get an acknowledgement, and a fix or a plan, as soon as possible. Please give a reasonable time to fix the issue before disclosing it.

## Supported versions

Security fixes go to the latest release on `main`.

## Scope

In scope: the backend API (`backend/`), the operator console (`frontend/`), the Python SDK and MCP server (`sdk/python/`), and the Docker image.

Out of scope: the demo environment (`demo/`), which runs locally with demo-only credentials and the development callback switch on by design; denial of service by sheer volume; findings that need an already compromised admin account or host.

## How PayTrust protects payments

A summary; details are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

- Decisions are deterministic policy and risk rules. The AI only writes explanations; it can never approve money movement. Any failure returns an error, never an ALLOW.
- Agent API keys are stored only as SHA-256 hashes, shown once, revocable, and bound to one agent. Operator passwords use bcrypt; sessions are short-lived JWTs with roles (viewer, reviewer, admin).
- Merchant checks use the registry, not the agent's claims. Approval re-checks the mandate when money would move.
- Callback URLs are restricted to public addresses and pinned to a vetted IP. Outbound callbacks are signed with HMAC-SHA256; inbound Razorpay webhooks are verified over the raw body and deduplicated.
- Rate limits per key and operator, and a much tighter one on sign-in (10 attempts per email per 5 minutes); secrets are redacted from logs; production refuses to start with unsafe settings.
- Browser protection: the console allows only its own scripts (Content-Security-Policy), production sends HSTS, and pages cannot be framed. A retried `request_id` returns the stored payment only to the agent that made it. `/metrics` is hidden in production unless a scraper token is set.
- Every decision, review and configuration change is written to an append-only audit log in the same transaction.
