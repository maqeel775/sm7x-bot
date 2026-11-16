"""App settings, read from backend/.env (see .env.example)."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, env_file_encoding="utf-8", extra="ignore")

    app_name: str = "SM7X API"
    debug: bool = False
    database_url: str = "postgresql+psycopg://sm7x:sm7x_dev_password@localhost:5432/sm7x"
    cors_origins: str = "http://localhost:5173"

    # Login sessions
    session_days: int = 7
    # Must be true in production (HTTPS). False lets the cookie work on http://localhost.
    session_cookie_secure: bool = False

    # Exchanges
    # Encrypts saved exchange API keys (see app/crypto.py). Required to connect an exchange.
    exchange_encryption_key: str = ""
    # Bybit main site. Use https://api-testnet.bybit.com for testnet keys,
    # or https://api-demo.bybit.com for demo trading keys.
    bybit_base_url: str = "https://api.bybit.com"

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
