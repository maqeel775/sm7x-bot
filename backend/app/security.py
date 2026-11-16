"""Password hashing, account IDs and session tokens."""

import hashlib
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

# Argon2id: passwords are stored only as a one-way hash, never as plain text.
_hasher = PasswordHasher()

# Letters and digits that are hard to confuse (no 0/O, 1/I/L).
_ACCOUNT_ID_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
_ACCOUNT_ID_LENGTH = 8
ACCOUNT_ID_PREFIX = "SM7X-"


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


# A real hash of a throwaway value. Checked when the email is unknown, so a wrong
# email takes about as long as a wrong password and reveals nothing.
DUMMY_PASSWORD_HASH = _hasher.hash(secrets.token_urlsafe(16))


def new_session_token() -> str:
    """The random secret kept in the browser cookie."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """What the database stores instead of the token itself."""
    return hashlib.sha256(token.encode()).hexdigest()


def new_account_id() -> str:
    """A random public ID such as SM7X-8F3K2QPW. The database enforces uniqueness."""
    code = "".join(secrets.choice(_ACCOUNT_ID_ALPHABET) for _ in range(_ACCOUNT_ID_LENGTH))
    return ACCOUNT_ID_PREFIX + code
