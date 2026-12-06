# PayTrust: progress and plan

A plain-language record of what has been changed in PayTrust, why, and what comes next. Updated at the end of every phase.

*Last updated: 2026-12-05 · ⑤ real emails and ⑥ real money flow verified live with Resend + Razorpay test mode; **live at https://paytrust-rssd.onrender.com** (Render + Neon, Singapore, free)*

---

## 1. What PayTrust is

AI agents can now spend money for people. A buggy, confused or manipulated agent can overspend, pay a gambling site, repeat a purchase in a loop, or be driven by a stolen key. PayTrust sits between "the agent wants to pay" and "the money moves": the agent asks first, and PayTrust answers **ALLOW**, **ASK_USER** (a human must confirm) or **DENY**, with the evidence for the decision.

It started as a Razorpay Buildathon entry (Track 02, AI Risk Manager). The Buildathon is over; the goal now is a **real product**.

**The bigger vision (later):** an agentic-commerce product where a user gives an AI agent a task ("book me a hotel in Goa, 12–14 Dec, under ₹6,000/night"), the agent does the work (search, compare, choose) and, at checkout, asks the user to pay, with PayTrust making that payment safe. **Decision: build PayTrust completely first**, then the agent app on top of it.

## 2. How the work is done

| Rule | Why |
|---|---|
| Each phase gets its own git branch (`v2.1-hardening`, `v2.2-reliability`, `v2.3-product` …) | `main` only gets finished, tested work |
| One commit per fix, each with a test that fails without the fix | every change can be reviewed, reverted or explained on its own |
| Before every commit: full test suite, lint, console build | nothing lands broken |
| Risky changes are also tried against a real running server | tests can miss what only shows up in a real run |
| CI on GitHub runs everything on SQLite **and** PostgreSQL, builds and starts the Docker image | proves it works on the production database too |
| Nothing is pushed or merged to `main` without your OK | you stay in control of what is published |
| The demo lives only in `demo/` and never changes the product | the product stays clean |

## 3. Status at a glance

| Phase | Item | Status | Where |
|---|---|---|---|
| **1. Security** | ① Merchant-name spoofing | ✅ done | `main` |
| | ② Callback URLs could reach the internal network (SSRF) | ✅ done | `main` |
| | ③ Approval re-checks the mandate | ✅ done | `main` |
| | ④ Live feed no longer puts the login token in URLs | ✅ done | `main` |
| | Full audit 2026-12-06: 8 fixes (sign-in limit, CSP, HSTS, hidden /metrics, cross-agent replay, router upgrade, package floors, CI token) | ✅ live since 2026-12-06, CI green | `main` |
| **CI** | PostgreSQL job was broken since Oct 28; a racing test | ✅ fixed, CI green | `main` |
| **Demo** | Full simulation for presenting (`demo/`) | ✅ done | `main` |
| **Repo** | Professional structure: README, CHANGELOG, CONTRIBUTING, SECURITY, `.editorconfig`; old v1 docs and a tracked build cache removed | ✅ done | `main` |
| **2. Reliability** | ⑪ Durable background jobs (outbox, retries, dead letters) | ✅ done | `main` |
| | Dead-letter page in the console | ✅ done | `main` |
| | ⑫ `httpx2` test warning | ✅ done | `main` |
| **3. Product** | ⑧ Richer policies: 8a per-agent limits + user budget | ✅ done | `main` |
| | ⑧ Richer policies: 8b weekly + monthly limits | ✅ done | `main` |
| | ⑧ Richer policies: 8c category + merchant limits | ✅ done | `main` |
| | ⑧ Richer policies: 8d time windows | ✅ done | `main` |
| | ⑧ Richer policies: 8e policy history | ✅ done | `main` |
| | ⑧ Richer policies: 8f console screens | ✅ done | `main` |
| | ⑦ MCP server + Python SDK | ✅ done | `main` |
| | ⑤ Approval by the real user (signed link + email) | ✅ built and tested; real sending waits on your Resend key | `main` |
| | ⑥ Real money flow (PAID / FAILED / REFUNDED) | ✅ built and tested with signed test webhooks; the live check waits on your Razorpay test keys + public URL | `main` |
| **4. Scale** | ⑨ Multi-tenant workspaces | ⬜ | |
| | ⑩ ML trained on reviewer decisions | ⬜ | |
| | Rewrite the v1-era business docs | ⬜ needs your pricing | |

**Done: 10 of 12 roadmap items (⑤ and ⑥ are built; real email delivery and the live Razorpay check wait on your keys), plus the demo and the CI fixes.**

## 4. What has been done, in plain words

### Phase 1: security (merged to `main`)

| # | Problem | What changed |
|---|---|---|
| ① | An agent could pay a **blocked** merchant by sending a fake, trusted-sounding merchant name; the console then showed the fake name | Policy checks use the merchant's **registered** name. A name that clearly doesn't match is flagged as high risk and never auto-allowed |
| ② | An agent could make PayTrust send requests to `localhost`, private networks or cloud metadata (`169.254.169.254`) through the callback URL | Callback URLs are checked when submitted and again just before sending. PayTrust connects only to a vetted public IP and never follows redirects |
| ③ | A reviewer could approve a payment after the agent was disabled, its key revoked (e.g. stolen) or the policy tightened | Approval re-runs every check against the current state. If anything no longer holds, the payment is rejected automatically and nothing is paid |
| ④ | The console's 12-hour login token was put in the live-feed URL, where logs record it | The live feed now opens with a 60-second, stream-only ticket |

### CI fix (merged to `main`)

CI's PostgreSQL job had failed on every push since the v2 rebuild: the `alembic` command could not import the app, so the "migrations match models" check never actually ran. One line in `backend/alembic.ini` fixed it. CI is fully green, the PostgreSQL comparison passes, and the Docker image job now runs too.

### Demo (branch `demo-simulation`)

A self-contained environment in `demo/` to show PayTrust to people: 40 dummy users, 4 AI agents, 15 merchants, 24 h of history, a stand-in payment gateway (DemoPay) that collects payments and sends signed webhooks, an inbox that receives the agents' callbacks, live agent traffic, and a 10-scene guided story with 30 automatic checks. One command starts it: `.venv\Scripts\python demo\run_demo.py --open`. Details: `demo/README.md`.

### Phase 2: reliability (merged to `main`)

| Problem | What changed |
|---|---|
| Creating the payment order, writing the AI note and calling the agent back ran in memory: a restart lost them, a failed order was never retried, callbacks gave up after 3 quick tries | This work is saved as **jobs** in the database, in the same step as the decision itself. A worker runs them, retries failures with growing waits (5 s, 10 s, 20 s … up to 10 min), and after 8 tries marks them **dead** with the reason. A job whose worker crashed is picked up again by another worker |
| No way to see or fix failed background work | A **Background jobs** page in the console (red count in the menu) shows dead jobs and their errors; admins can retry them |
| Approving a payment that had *just* expired never told the agent | Fixed: the agent gets its "expired" callback |
| Retrying a dead order did nothing | Fixed: a successful retry creates the order and tells the agent again |

### Findings that are not bugs in a single line

- **Daily limits** (fixed in 8a): each user+agent policy has its own daily limit, but "spent today" counted what **all** of that user's agents spent, so one flight booked by TripMate could use up the same user's grocery agent's limit. Now each policy counts only its own agent's spending, and a user can also have an optional overall budget (per day, week and month) that caps all their agents together.

## 5. Phase 3, item ⑧ (richer policies): complete

Built in this order, one commit each, with tests:

| Step | What it adds | Example |
|---|---|---|
| 8a ✅ | **Per-agent spending + optional user budget** (daily / weekly / monthly) | GroceryGenie's ₹5,000/day counts only GroceryGenie; Asha can also cap *all* her agents at ₹1,00,000/day |
| 8b ✅ | **Weekly and monthly limits** per policy | TripMate: ₹2,00,000 a month |
| 8c ✅ | **Per-category and per-merchant limits** (a category limit follows the merchant's registered category, so relabelling a purchase can't dodge it) | ShopBuddy: at most ₹5,000/day on fashion, ₹10,000/day at GadgetHub |
| 8d ✅ | **Time windows** (hours and weekdays, in the spend time zone; overnight windows work; approval checks the time the agent asked) | CommuteBot may pay only 06:00–22:00, Monday–Saturday |
| 8e ✅ | **Policy history** | every change saved as a numbered version; each payment records which version decided it |
| 8f ✅ | **Console**: edit all of the above, user budgets on the Users page, policy history, spend breakdown in payment evidence | |

Each new rule has its own violation code (for example `weekly_limit_exceeded`, `category_limit_exceeded`, `outside_allowed_hours`, `user_daily_budget_exceeded`), so every decision still explains exactly which rule stopped it. Approvals re-check all of them.

## 6. Next

1. ✅ **⑦ MCP server + Python SDK** (`sdk/python`). `pip install paytrust`: `pt.authorize(...)` returns a decision with `can_pay`; safe retries; `wait_for_resolution`; callback verification; clear error types. `paytrust-mcp` gives MCP-capable agents three tools (`authorize_payment`, `get_payment_status`, `wait_for_approval`) and tells them the rules. Tested on its own (23 tests) and against the real app (6 tests); CI has its own SDK job.
2. ✅ **⑤ Approval by the real user** (built 2026-12-02). When a payment needs an OK, the person whose money it is gets an email with a signed link to a page with Approve and Reject buttons. The link works for one payment only and dies when the approval expires (30 min). Its secret sits after `#` in the address, so it never reaches server logs. The email holds only facts PayTrust controls (amount, registered merchant, agent name), so a hijacked agent can't slip a fake link into it; the page shows the agent's own words as plain text. Only real agent requests send emails (not Playground tests or Arena simulations). Approving runs the same safety re-checks as a console approval. 24 new tests; tried end to end in a real browser; a code review found 4 issues, all fixed before commit. Without a key, emails are written to the log (`EMAIL_BACKEND=console`); with your Resend key (`EMAIL_BACKEND=resend`) they are really sent.
### The plan from here (agreed 2026-12-03)

| # | Step | Why | Needs from you | Status |
|---|---|---|---|---|
| 1 | **Real emails** for ⑤ | the approval link reaches a real inbox | a free Resend key in `.env` | ✅ verified live 2026-12-03: real email via Resend, opened on a phone through the tunnel, approved → APPROVED by `user:1` → real Razorpay test order |
| 2 | **⑥ Real money flow**: Razorpay webhooks move payments to PAID / FAILED / REFUNDED; limits count captured money | completes the story: decide → pay → paid | Razorpay **test** keys + `cloudflared`, only for the final live check | ✅ built (2026-12-03): 16 new tests, 220 in all; a code review found 1 important issue (a failed attempt freed budget an agent could reuse) and 3 smaller ones, all fixed. ✅ Verified live 2026-12-03: real test order → paid with Razorpay test netbanking → `payment.captured` webhook through cloudflared → PAID; the extra `order.paid` did not double-record |
| 3 | **Free live deploy** (Render + Neon) | a link on the resume that interviewers can click | you create the free accounts | ✅ live 2026-12-05 at https://paytrust-rssd.onrender.com (`render.yaml` blueprint, Render + Neon both in Singapore). Checked from outside: `/health` reports production, `/ready` reaches the Neon database, the console loads with no errors, CORS allows only the site itself, a webhook with a wrong signature gets 401. Razorpay test webhook points at the live URL |
| 4 | **Stop adding features** | ⑨ workspaces, ⑩ ML and the business docs stay optional, for later or only if a real need appears | — | — |

### Showcase: the live demo at product level (agreed 2026-12-05)

Building a product and *showing* it are different jobs. A visitor decides in seconds, and an empty dashboard behind a sign-in wall undersells the work. So the live site gets a showcase mode (`SHOWCASE=true`, only on Render). Every decision still comes from PayTrust's real engines, and sample data is labelled as such.

| Phase | What a visitor gets | Status |
|---|---|---|
| A | **Explore the live demo** button: one click, read-only, no sign-up. A rich world: 40 payers, 4 agents (Shopping Assistant, Travel Planner, Grocery Genie, Commute Bot), 15 merchants, 76 policies using every rule type, 13 user budgets | ✅ built and tested (5 new tests, 229 in all); checked in a browser on a local copy |
| B | **Always-full 24 hours**: when the site wakes up, it replays the hours it slept with realistic traffic (quiet nights, busy evenings), including reviewer approvals and real attacks (fake merchant names, loops, prompt injection, a stolen key) | ✅ built and tested (5 new tests, 234 in all). Locally: ~290 payments for a full day in 4 to 8 s, about 57% allowed / 14% asked / 29% denied; a restart adds nothing; sample orders never reach Razorpay; nobody is emailed. Also fixed: the Overview chart's hour labels were in UTC, now local time. **Live since 2026-12-05** (needed `SHOWCASE=true` set by hand in Render's Environment tab): first fill 257 payments in 43.8 s on Neon, so a wake-up after a day or more asleep takes about 45 s longer |
| C | **Live traffic while someone watches**, and dashboard screenshots in the README and profile | ✅ built and tested (5 new tests, 240 in all). Locally: with the console open, new payments arrived within a minute without a click (165 → 167 allowed in 90 s). Screenshots of the Overview, a blocked attack and the live payments list are in the README (the profile keeps a plain live-demo link instead). **Live since 2026-12-05** (main 7b7be2f): sample payments arrive at real time on the live site, about one every 1–2 minutes (07:12–07:20 UTC check). A restart within 5 minutes of the last fill writes no fill marker, by design |

Known, not fixed yet: when a browser tab with the live feed closes or reloads, the stream's clean-up logs an error (`aclose(): asynchronous generator is already running`, `insights.py`). Visitors don't see it; it only adds noise to the server log. Older than the showcase work.

Fixed 2026-12-05: the live audit log showed the admin's real email address to demo visitors (their own sign-ins). Read-only accounts on a showcase instance now see real addresses masked (`s***@gmail.com`) in every API response; admins still see everything.

### Full security audit (2026-12-06)

Checked: every route and its role, agent keys, passwords and sessions, approval links, Razorpay webhooks, outbound callbacks (SSRF), input limits, the AI's reach, the console (XSS), git history for leaked keys, Python and npm packages (`pip-audit`, `npm audit`), code patterns (`bandit`), CI, and the live site's headers.

Already solid (no change): hashed agent keys with timing-safe checks, bcrypt passwords, pinned JWT algorithm, one-payment approval links kept out of logs, signed and deduplicated webhooks, SSRF guard with DNS pinning, strict input limits, the AI can't change a decision, no raw HTML in the console, no secret ever committed, production refuses unsafe settings.

| # | Found | Fix | Proof |
|---|---|---|---|
| 1 | Sign-in allowed 120 guesses a minute per email | own limit: 10 per email per 5 minutes | test fails on the old code, passes now |
| 2 | No HSTS on the live site | sent in production | test |
| 3 | No Content-Security-Policy on the console (token lives in localStorage) | only the console's own scripts may run | test + browser check: every page, charts and live feed work, no CSP errors |
| 4 | `/metrics` public (decision counts, memory, restart time) | hidden in production unless `METRICS_TOKEN` is set | test |
| 5 | Another agent's key could get a payment back by replaying its full request | replay only for the agent that made it (409 otherwise) | test fails on the old code |
| 6 | `react-router` advisories (1 high); after sign-in the console followed any saved path | upgraded to 7.18.7 (`npm audit`: 0); only on-site paths | browser: `//evil.example` sign-in lands on the Overview |
| 7 | Render's build cache could keep vulnerable `dnspython` / `python-dotenv` | minimum versions in `requirements.txt` (a fresh build: `pip-audit` finds 0) | |
| 8 | CI's token not limited | `permissions: contents: read` | |

Status: all 246 backend tests and lint pass, console builds. **Live since 2026-12-06** (7 commits on `v2.7-security`, fast-forwarded into `main` = 69fd424; CI green on SQLite and PostgreSQL). Checked on the live site: CSP, HSTS and Permissions-Policy are sent, `/metrics` answers 404, and the demo console works with no blocked content. Not changed on purpose: `/docs` stays public (open API); `--forwarded-allow-ips "*"` is harmless today because nothing uses the client IP, so never build IP limits on it. Your laptop's `.venv` has old packages (python-jose, requests, pip) that the product never imports or ships.

## 7. What I need from you

| When | What |
|---|---|
| To send real ⑤ emails | A free Resend API key in `.env` (`RESEND_API_KEY=`, `EMAIL_BACKEND=resend`), and your own email on a test user (Resend's free tier only delivers to your sign-up address) |
| For ⑤ links on your phone, and for ⑥ | `cloudflared` (or ngrok) installed, for a public URL |
| Before ⑥ | Razorpay **test** Key ID, Key Secret, and a webhook secret you choose in the dashboard |
| Phase 4 | Your pricing for the business docs |

Put keys in `.env` yourself, never in chat.

## 8. Check it yourself

```powershell
cd "S:\builder\builder 2.0\PayTrust_AI\backend"
..\.venv\Scripts\python -m pytest -q            # all tests
cd ..\frontend; npm run build                  # console builds
cd ..; .venv\Scripts\python demo\run_demo.py --open   # the demo (on branch demo-simulation)
```

CI results: https://github.com/Sanskar1724/PayTrust_AI/actions
