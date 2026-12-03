"""Settings that hosting platforms hand out in their own formats."""
from __future__ import annotations

import pytest

from app.config import Settings


@pytest.mark.parametrize("given", [
    "postgresql://user:pw@ep-cool-name.aws.neon.tech/paytrust?sslmode=require",  # Neon
    "postgres://user:pw@ep-cool-name.aws.neon.tech/paytrust?sslmode=require",    # Heroku-style
])
def test_hosted_postgres_urls_use_the_installed_psycopg_driver(given):
    url = Settings(DATABASE_URL=given).DATABASE_URL
    assert url == "postgresql+psycopg://user:pw@ep-cool-name.aws.neon.tech/paytrust?sslmode=require"


@pytest.mark.parametrize("given", [
    "postgresql+psycopg://user:pw@host:5432/db",
    "sqlite:///data/paytrust.db",
])
def test_other_database_urls_are_kept_as_they_are(given):
    assert Settings(DATABASE_URL=given).DATABASE_URL == given
