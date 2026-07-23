"""Application settings."""

import os


def database_url() -> str:
    value = os.environ.get("DATABASE_URL")
    if not value:
        raise RuntimeError("required environment variable DATABASE_URL is missing")
    return value
