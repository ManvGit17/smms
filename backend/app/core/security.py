"""Passwords and signed tokens.

Pure functions with no web or database imports, so they are easy to test.

Passwords: Argon2id is used for new hashes. Old bcrypt hashes are still accepted and are
re-hashed as Argon2id the next time their owner logs in (`verify_and_upgrade`).

Tokens: every signed token is a JWT (HS256) with a `typ` claim naming its single purpose
("access", "reset", "verify", "invite"), so a token made for one purpose is refused for
another even though they share the secret key.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import secrets
import uuid
from typing import Any

import jwt
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher
from pwdlib.hashers.bcrypt import BcryptHasher

# ---------------------------------------------------------------- password policy
# NIST SP 800-63B-4: at least 15 characters when the password is the only factor, allow
# at least 64, and no composition rules (no "must contain a digit").
PASSWORD_MIN_CHARS = 15
PASSWORD_MAX_CHARS = 128  # Argon2 has no 72-byte limit like bcrypt, so this can be generous

PASSWORD_RULE_TEXT = (
    f"Use {PASSWORD_MIN_CHARS} to {PASSWORD_MAX_CHARS} characters. "
    "A few random words work well; no special characters are required."
)


def password_problem(password: object) -> str | None:
    """Why the password is not acceptable, or None if it is."""
    if not isinstance(password, str) or not password:
        return "Please enter a password."
    if len(password) < PASSWORD_MIN_CHARS:
        return f"Password must be at least {PASSWORD_MIN_CHARS} characters long."
    if len(password) > PASSWORD_MAX_CHARS:
        return f"Password must be at most {PASSWORD_MAX_CHARS} characters long."
    return None


# ---------------------------------------------------------------- password hashing
# The first hasher creates new hashes; the others only verify old ones.
_hasher = PasswordHash((Argon2Hasher(), BcryptHasher()))


def hash_password(password: str) -> bytes:
    return _hasher.hash(password).encode("ascii")


# A real hash of a throwaway value. Checking a password against it when the email is
# unknown makes "no such user" cost the same as "wrong password", so response time does
# not reveal which emails are registered.
DUMMY_HASH = hash_password("smms-timing-equaliser")


def verify_and_upgrade(password: str, stored: bytes | None) -> tuple[bool, bytes | None]:
    """Check a password. Returns (ok, new_hash); `new_hash` is set when the stored hash
    was an older algorithm (bcrypt) or older parameters and should be replaced."""
    if not stored:
        return False, None
    try:
        ok, updated = _hasher.verify_and_update(password, bytes(stored).decode("ascii"))
    except Exception:  # malformed stored hash: treat as a failed login, never an error
        return False, None
    return ok, updated.encode("ascii") if ok and updated else None


# ---------------------------------------------------------------- signed tokens
def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def encode_token(
    secret: str, typ: str, lifetime: dt.timedelta, claims: dict[str, Any] | None = None
) -> str:
    now = _now()
    payload: dict[str, Any] = {
        "typ": typ,
        "iat": now,
        "exp": now + lifetime,
        "jti": uuid.uuid4().hex,
        **(claims or {}),
    }
    return jwt.encode(payload, secret, algorithm="HS256")


def decode_token(secret: str, token: str, typ: str) -> dict[str, Any] | None:
    """The claims of a valid, unexpired token of this purpose, else None."""
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],  # never trust the algorithm named inside the token
            options={"require": ["exp", "iat", "typ"]},
        )
    except jwt.PyJWTError:
        return None
    return claims if claims.get("typ") == typ else None


def csrf_token_for(secret: str, access_jti: str) -> str:
    """The CSRF token bound to one access token. A page on another site can make the
    browser send our cookies but cannot read this value, so it cannot send it back."""
    return hmac.new(secret.encode(), f"csrf:{access_jti}".encode(), hashlib.sha256).hexdigest()


# ---------------------------------------------------------------- reset-link fingerprint
def password_fingerprint(password_hash: bytes) -> str:
    """Short digest of the stored hash. It changes whenever the password changes, which
    is what makes a reset link single-use without a table of used links."""
    return hashlib.sha256(bytes(password_hash)).hexdigest()[:32]


def fingerprint_matches(expected: str, password_hash: bytes | None) -> bool:
    if password_hash is None:
        return False
    return hmac.compare_digest(expected, password_fingerprint(password_hash))


# ---------------------------------------------------------------- opaque tokens
def new_opaque_token() -> str:
    """A random 256-bit token (refresh tokens). Only its hash is stored."""
    return secrets.token_urlsafe(32)


def hash_opaque_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
