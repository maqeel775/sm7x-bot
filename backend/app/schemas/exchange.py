"""What the exchange routes accept and return."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ExchangeConnectRequest(BaseModel):
    exchange_name: str = Field(min_length=1, max_length=20)
    api_key: str = Field(min_length=1, max_length=256)
    api_secret: str = Field(min_length=1, max_length=4096)

    passphrase: str | None = Field(default=None, min_length=1, max_length=256)
    transfers_disabled: bool = False

    @field_validator("exchange_name", "api_key", "api_secret")
    @classmethod
    def strip(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("This cannot be empty.")
        return value


class ExchangeOut(BaseModel):
    """Safe to send to the browser: no key, no secret."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    exchange_name: str
    api_key_hint: str
    expires_at: datetime | None
    verified_at: datetime
    created_at: datetime
