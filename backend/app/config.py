"""Application settings — the single source of truth for environment configuration."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(REPO_DIR / ".env"), str(BACKEND_DIR / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── App ──
    APP_NAME: str = "PayTrust AI"
    APP_VERSION: str = "2.3.0"
    ENVIRONMENT: Literal["development", "test", "staging", "production"] = "development"
    LOG_LEVEL: str = "INFO"
    LOG_JSON: bool = False
    SECRET_KEY: str = "dev-insecure-secret-change-me-0123456789abcdef"
    JWT_EXPIRE_MINUTES: int = 12 * 60
    CORS_ALLOW_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"

    # ── Bootstrap admin (created on startup only when no operator exists) ──
    ADMIN_EMAIL: str = "admin@paytrust.local"
    ADMIN_PASSWORD: str = "admin12345"
    SEED_DEMO_DATA: bool = True
    # Public demo instance: a rich sample world and a one-click, read-only visitor login
    # (services/showcase.py). Off everywhere except the hosted demo.
    SHOWCASE: bool = False
    # Migrate + bootstrap inside the app on startup. Containers set this to false and run
    # `python -m app.cli init` once before starting workers, so workers never race on it.
    AUTO_MIGRATE: bool = True

    # ── Infrastructure ──
    DATABASE_URL: str = f"sqlite:///{(BACKEND_DIR / 'data' / 'paytrust.db').as_posix()}"
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    REDIS_URL: str | None = None  # optional — enables shared rate limits + multi-instance live feed

    # ── Rate limiting (per API key / per operator) ──
    RATE_LIMIT_REQUESTS: int = 120
    RATE_LIMIT_WINDOW_SECONDS: int = 60
    # Sign-in attempts per email: far tighter than API traffic, so passwords can't be guessed online.
    LOGIN_RATE_LIMIT_ATTEMPTS: int = 10
    LOGIN_RATE_LIMIT_WINDOW_SECONDS: int = 300

    # ── Prometheus /metrics ──
    # Set: scrapers send `Authorization: Bearer <token>`. Not set: open in development, hidden in production.
    METRICS_TOKEN: str | None = None

    # ── Payment rules ──
    SPEND_TIMEZONE: str = "Asia/Kolkata"  # "today" for daily limits is computed in this zone
    APPROVAL_TTL_MINUTES: int = 30
    RISK_THRESHOLD_LOW: int = 30
    RISK_THRESHOLD_MEDIUM: int = 60
    RISK_THRESHOLD_HIGH: int = 80

    # ── Counterfactual cost model (SIMULATED assumptions) ──
    FP_CUSTOMER_FRICTION_COST: float = 100.0
    FP_LOST_TRANSACTION_VALUE_MULTIPLIER: float = 1.0
    FP_SUPPORT_COST: float = 50.0
    FP_MERCHANT_IMPACT_COST: float = 200.0
    FN_FRAUD_EXPOSURE_MULTIPLIER: float = 1.0

    # ── AI investigation (advisory only) ──
    AI_AUTO_INVESTIGATE: bool = True  # run in background for ASK_USER / DENY decisions
    AI_TIMEOUT_SECONDS: float = 12.0
    OPENROUTER_API_KEY: str | None = None
    OPENROUTER_MODEL: str = "google/gemma-4-31b-it:free"
    OPENROUTER_FALLBACK_MODELS: str = "google/gemma-4-26b-a4b-it:free,openrouter/free"
    GROQ_API_KEY: str | None = None
    GROQ_MODEL: str = "llama-3.3-70b-versatile"
    GEMINI_API_KEY: str | None = None
    GEMINI_MODEL: str = "gemini-2.0-flash"
    CB_FAILURE_THRESHOLD: int = 3
    CB_RECOVERY_SECONDS: int = 60

    # ── Razorpay ──
    # simulated: no network, fake order ids · test: rzp_test_* keys · live: rzp_live_* keys
    RAZORPAY_MODE: Literal["simulated", "test", "live"] = "simulated"
    RAZORPAY_KEY_ID: str | None = None
    RAZORPAY_KEY_SECRET: str | None = None
    RAZORPAY_WEBHOOK_SECRET: str | None = None

    # ── Outbound callbacks to agents ──
    CALLBACK_TIMEOUT_SECONDS: float = 5.0
    CALLBACK_MAX_ATTEMPTS: int = 8  # deliveries (with backoff) before the callback goes to the dead-letter queue
    # Local development only: lets callbacks reach localhost / private networks (SSRF guard off).
    CALLBACK_ALLOW_PRIVATE_NETWORKS: bool = False

    # ── Background jobs (orders, AI explanations, callbacks) ──
    JOB_MAX_ATTEMPTS: int = 8           # default attempts before a job is dead-lettered
    JOB_BACKOFF_BASE_SECONDS: float = 5.0   # retry n waits base * 2^(n-1) (+ jitter) …
    JOB_BACKOFF_MAX_SECONDS: float = 600.0  # … capped here
    JOB_LEASE_SECONDS: int = 120        # a claimed job not finished by then is retried by any worker
    JOB_POLL_SECONDS: float = 1.0
    JOB_CONCURRENCY: int = 4
    JOBS_WORKER_IN_APP: bool = True     # false: run workers separately (`python -m app.cli worker`)

    # ── Approval by the paying user (signed link by email) ──
    # Links in emails point here: the address where people reach this PayTrust (https in production).
    PUBLIC_BASE_URL: str = "http://127.0.0.1:8000"
    # console: write the email to the log (development) · resend: send it (RESEND_API_KEY) · disabled: no emails.
    # Not set + ENVIRONMENT=production → disabled (see the validator below).
    EMAIL_BACKEND: Literal["console", "resend", "disabled"] = "console"
    RESEND_API_KEY: str | None = None
    # Without a verified domain, Resend only delivers from onboarding@resend.dev to your own address.
    EMAIL_FROM: str = "PayTrust <onboarding@resend.dev>"

    # ── Agent Arena ──
    ARENA_BASE_URL: str = "http://127.0.0.1:8000"

    @field_validator("DATABASE_URL")
    @classmethod
    def _psycopg_driver(cls, url: str) -> str:
        """Hosted databases (Neon, Render, Heroku) hand out postgres:// or postgresql:// URLs, which
        SQLAlchemy would open with psycopg2 (not installed). PayTrust uses psycopg 3."""
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url[len(prefix):]
        return url

    @model_validator(mode="after")
    def _no_console_email_by_default_in_production(self) -> Settings:
        # console is the development default; a production deploy that never configured email
        # (e.g. one upgraded from 2.3) starts with emails off instead of refusing to start.
        if self.ENVIRONMENT == "production" and "EMAIL_BACKEND" not in self.model_fields_set:
            self.EMAIL_BACKEND = "disabled"
        return self

    @property
    def is_sqlite(self) -> bool:
        return self.DATABASE_URL.startswith("sqlite")

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.CORS_ALLOW_ORIGINS.split(",") if o.strip()]

    def production_problems(self) -> list[str]:
        """Config that is acceptable in development but unsafe in production."""
        problems: list[str] = []
        if self.SECRET_KEY.startswith("dev-insecure") or len(self.SECRET_KEY) < 32:
            problems.append("SECRET_KEY must be a random string of at least 32 characters")
        if self.ADMIN_PASSWORD == "admin12345":
            problems.append("ADMIN_PASSWORD is the development default")
        if "*" in self.cors_origins:
            problems.append("CORS_ALLOW_ORIGINS must be an explicit allowlist")
        if self.is_sqlite:
            problems.append("DATABASE_URL must point to PostgreSQL")
        if self.RAZORPAY_MODE != "simulated" and not (self.RAZORPAY_KEY_ID and self.RAZORPAY_KEY_SECRET):
            problems.append("RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET required for RAZORPAY_MODE test/live")
        if self.CALLBACK_ALLOW_PRIVATE_NETWORKS:
            problems.append("CALLBACK_ALLOW_PRIVATE_NETWORKS must be false (agents could reach internal services)")
        if self.RAZORPAY_MODE != "simulated" and not self.RAZORPAY_WEBHOOK_SECRET:
            problems.append("RAZORPAY_WEBHOOK_SECRET required when Razorpay is enabled")
        if self.EMAIL_BACKEND == "console":
            problems.append("EMAIL_BACKEND=console writes approval links to the log; use resend or disabled")
        if self.EMAIL_BACKEND == "resend" and not self.RESEND_API_KEY:
            problems.append("RESEND_API_KEY required for EMAIL_BACKEND=resend")
        if self.EMAIL_BACKEND != "disabled" and not self.PUBLIC_BASE_URL.startswith("https://"):
            problems.append("PUBLIC_BASE_URL must use https (approval links carry a signed token)")
        return problems


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
