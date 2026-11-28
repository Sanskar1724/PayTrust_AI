# Contributing to PayTrust

## Set up

Python 3.12+ and Node 20+.

```bash
python -m venv .venv
.venv/Scripts/activate                      # macOS/Linux: source .venv/bin/activate
pip install -r backend/requirements-dev.txt
pip install -e "sdk/python[mcp,test]"       # only if you work on the SDK / MCP server
cd frontend && npm install
```

Run the API with `cd backend && uvicorn app.main:app --reload` and the console with `cd frontend && npm run dev`. Or start everything with sample data: `python demo/run_demo.py --open`.

## Before you open a pull request

```bash
cd backend && ruff check app tests && pytest
cd sdk/python && ruff check src tests && pytest          # if you touched the SDK
cd frontend && npm run build                             # type-check + build
python demo/story.py --auto                              # with the demo running: 30 end-to-end checks
```

CI runs the same checks, on SQLite **and** PostgreSQL, plus a migration check and a Docker smoke test.

## How changes are made

- **One change per commit**, each with a test. A bug fix comes with a test that fails without the fix.
- **Branches:** work on a branch, merge to `main` only when tests, lint and the console build pass.
- **Database changes** need a migration: `cd backend && alembic revision -m "describe it"`, written by hand or with `--autogenerate` and reviewed. Keep `alembic upgrade head && alembic check && alembic downgrade base` passing.
- **Decisions stay deterministic.** Policy and risk logic lives in `backend/app/domain/` as pure functions; anything with I/O goes in `backend/app/services/`. The AI never decides.
- **Every new rule explains itself:** a violation code, a reason a person can read, and a risk factor where it matters.
- **No secrets in the repository.** Configuration goes in `.env` (see `.env.example`).
- Update [CHANGELOG.md](CHANGELOG.md) and the docs in `docs/` when behaviour changes.

## Security issues

Please report them privately; see [SECURITY.md](SECURITY.md).
