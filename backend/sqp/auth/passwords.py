"""Local password handling: Argon2id hashes only; never stored or logged in plaintext."""

from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()  # argon2id with library-recommended parameters

MIN_LENGTH = 12
# A small built-in list blocks the most common choices; organizations should use SSO (gate P1).
_COMMON = frozenset(
    {
        "password1234",
        "123456789012",
        "qwertyuiop12",
        "letmein12345",
        "passwordpassword",
        "administrator",
        "welcome12345",
        "changeme1234",
        "iloveyou1234",
        "abc123456789",
        "000000000000",
        "111111111111",
        "password123!",
        "qwerty123456",
        "admin1234567",
    }
)


class PasswordPolicyError(ValueError):
    pass


def check_policy(password: str, *, email: str | None = None) -> None:
    if len(password) < MIN_LENGTH:
        raise PasswordPolicyError(f"Use at least {MIN_LENGTH} characters.")
    if len(password) > 256:
        raise PasswordPolicyError("Use at most 256 characters.")
    lowered = password.lower()
    if lowered in _COMMON or len(set(password)) < 4:
        raise PasswordPolicyError("This password is too common or too simple.")
    if email and email.split("@")[0].lower() in lowered and len(email.split("@")[0]) >= 4:
        raise PasswordPolicyError("Don't include your email name in the password.")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


# Used to equalize timing when the account does not exist.
DUMMY_HASH = _hasher.hash("timing-equalizer-not-a-real-password")
