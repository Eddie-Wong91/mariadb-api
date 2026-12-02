from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


PROJECT_DIR = Path(__file__).resolve().parent
ENV_PATH = PROJECT_DIR / ".env"
MIGRATIONS_DIR = PROJECT_DIR / "migrations"


class ConfigurationError(RuntimeError):
    """Raised when required local configuration is missing or invalid."""


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    database: str
    user: str
    password: str
    charset: str
    connect_timeout: int
    mariadb_time_zone: str
    app_timezone: str
    run_stale_minutes: int


def get_settings() -> Settings:
    load_dotenv(ENV_PATH, override=False)

    values = {
        "host": os.getenv("MARIADB_HOST", "").strip(),
        "database": os.getenv("MARIADB_DATABASE", "").strip(),
        "user": os.getenv("MARIADB_USER", "").strip(),
        "password": os.getenv("MARIADB_PASSWORD", ""),
    }
    missing = [name for name, value in values.items() if not value]
    if missing:
        env_names = ", ".join(f"MARIADB_{name.upper()}" for name in missing)
        raise ConfigurationError(f"Missing required .env values: {env_names}")

    try:
        port = int(os.getenv("MARIADB_PORT", "3306"))
        connect_timeout = int(os.getenv("MARIADB_CONNECT_TIMEOUT", "10"))
        run_stale_minutes = int(os.getenv("RUN_STALE_MINUTES", "180"))
    except ValueError as exc:
        raise ConfigurationError("Port and timeout settings must be integers") from exc

    if not 1 <= port <= 65535:
        raise ConfigurationError("MARIADB_PORT must be between 1 and 65535")
    if connect_timeout < 1 or run_stale_minutes < 1:
        raise ConfigurationError("Timeout settings must be positive integers")

    return Settings(
        host=values["host"],
        port=port,
        database=values["database"],
        user=values["user"],
        password=values["password"],
        charset=os.getenv("MARIADB_CHARSET", "utf8mb4").strip() or "utf8mb4",
        connect_timeout=connect_timeout,
        mariadb_time_zone=os.getenv("MARIADB_TIME_ZONE", "+08:00").strip() or "+08:00",
        app_timezone=os.getenv("APP_TIMEZONE", "Asia/Shanghai").strip() or "Asia/Shanghai",
        run_stale_minutes=run_stale_minutes,
    )
