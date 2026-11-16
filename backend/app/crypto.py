"""Encryption for exchange API keys and secrets.

Keys are encrypted with Fernet (AES plus an integrity check) before they are
saved, using EXCHANGE_ENCRYPTION_KEY from backend/.env. The database alone is
not enough to read them.

Make a key:
    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

Keep that key safe and backed up. If it is lost or changed, every saved exchange
key becomes unreadable and users must connect their exchange again.
"""

from cryptography.fernet import Fernet, InvalidToken

from app.config import settings


class KeyStoreError(Exception):
    """The encryption key is missing or wrong, or a saved value cannot be read."""


def _fernet() -> Fernet:
    key = settings.exchange_encryption_key.strip()
    if not key:
        raise KeyStoreError("EXCHANGE_ENCRYPTION_KEY is not set in backend/.env.")
    try:
        return Fernet(key.encode())
    except (ValueError, TypeError) as error:
        raise KeyStoreError("EXCHANGE_ENCRYPTION_KEY in backend/.env is not a valid Fernet key.") from error


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode()).decode()
    except InvalidToken as error:
        raise KeyStoreError("A saved exchange key could not be decrypted. Was EXCHANGE_ENCRYPTION_KEY changed?") from error
