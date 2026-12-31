"""
RideFlow — Security Core & Cryptographic Utilities

Provides:
- Argon2id password hashing and verification with tuned parameters.
- JWT access token generation and decoding with strict claim validation.
- Cryptographically secure refresh token generation and hashing.
- Standard security exception hierarchy.
"""

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import secrets
from typing import Any
import uuid

import argon2
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken
import jwt
from jwt.exceptions import ExpiredSignatureError, InvalidIssuerError, PyJWTError

from app.core.config import settings

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Password Policy Constants
# ---------------------------------------------------------------------------
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128


def validate_password_policy(password: str) -> str:
    """
    Validate password against RideFlow policy:
    - Minimum 8 characters
    - Maximum 128 characters
    - Unicode and spaces allowed
    - No arbitrary composition rules
    - Never silently truncates or strips the password
    """
    if not isinstance(password, str):
        raise ValueError("Password must be a string.")
    if len(password) < PASSWORD_MIN_LENGTH:
        raise ValueError(f"Password must be at least {PASSWORD_MIN_LENGTH} characters long.")
    if len(password) > PASSWORD_MAX_LENGTH:
        raise ValueError(f"Password must not exceed {PASSWORD_MAX_LENGTH} characters.")
    return password


# ---------------------------------------------------------------------------
# Custom Security Exceptions
# ---------------------------------------------------------------------------
class SecurityError(Exception):
    """Base exception for all authentication and security errors."""
    pass


class TokenError(SecurityError):
    """Base exception for JWT processing errors."""
    pass


class TokenExpiredError(TokenError):
    """Raised when a JWT has expired."""
    pass


class InvalidTokenError(TokenError):
    """Raised when a JWT is malformed, has an invalid signature, wrong issuer, etc."""
    pass


class InvalidTokenTypeError(InvalidTokenError):
    """Raised when a token does not have the expected 'type' claim."""
    pass


# ---------------------------------------------------------------------------
# Argon2id Password Hasher Setup
# ---------------------------------------------------------------------------
# Parameters configured according to approved specifications:
# - memory_cost: 32768 KiB (32 MiB)
# - time_cost: 2 iterations
# - parallelism: 1 thread (web-worker friendly)
# - salt_len: 16 bytes
# - hash_len: 32 bytes
# - type: Argon2id (hybrid mode resistant to side-channel and GPU cracking)
password_hasher = PasswordHasher(
    time_cost=2,
    memory_cost=32768,
    parallelism=1,
    hash_len=32,
    salt_len=16,
    type=argon2.Type.ID,
)


def hash_password(password: str) -> str:
    """
    Hash a plaintext password using Argon2id with a cryptographically secure random salt.

    Supports full Unicode, spaces, and passphrases. Passwords and hashes are
    never logged.
    """
    if not isinstance(password, str):
        raise TypeError("Password must be a string")
    return password_hasher.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """
    Verify a plaintext password against an Argon2id hash in constant time.

    Handles malformed or corrupted hashes safely without crashing the API.
    Returns False on verification mismatch or invalid hash structure.
    """
    if not plain_password or not hashed_password:
        return False

    try:
        return password_hasher.verify(hashed_password, plain_password)
    except VerifyMismatchError:
        return False
    except (VerificationError, InvalidHashError) as exc:
        logger.warning("Password verification encountered an invalid hash structure: %s", exc.__class__.__name__)
        return False
    except Exception as exc:
        logger.error("Unexpected error during password verification: %s", exc.__class__.__name__)
        return False


# ---------------------------------------------------------------------------
# JWT Access Token Utilities
# ---------------------------------------------------------------------------
def create_access_token(
    user_id: uuid.UUID | str,
    role: str,
    expires_delta: timedelta | None = None,
    extra_claims: dict[str, Any] | None = None,
    token_version: int = 1,
) -> str:
    """
    Create a signed JWT access token.

    Claims:
    - sub: User UUID string
    - role: User role string
    - type: 'access' (prevents token type confusion)
    - tv: User token_version integer (enables immediate revocation)
    - jti: Unique token identifier (UUID v4)
    - iat: Issued at (UTC timestamp)
    - exp: Expiration (UTC timestamp)
    - iss: 'rideflow' (configurable issuer)
    """
    now = datetime.now(timezone.utc)
    if expires_delta:
        expire = now + expires_delta
    else:
        expire = now + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)

    payload: dict[str, Any] = {
        "sub": str(user_id),
        "role": str(role),
        "type": "access",
        "tv": int(token_version),
        "jti": str(uuid.uuid4()),
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
        "iss": settings.JWT_ISSUER,
    }

    if extra_claims:
        # Avoid overwriting reserved security claims
        reserved_keys = {"sub", "role", "type", "tv", "jti", "iat", "exp", "iss"}
        for k, v in extra_claims.items():
            if k not in reserved_keys:
                payload[k] = v

    return jwt.encode(
        payload,
        settings.SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )


def decode_access_token(token: str) -> dict[str, Any]:
    """
    Decode and strictly validate a JWT access token.

    Validates:
    - Signature using configured algorithm and secret key.
    - Expiration time ('exp').
    - Issuer ('iss').
    - Token type ('type' must be 'access').
    - Required standard claims ('sub', 'role', 'jti', 'iat').

    Raises:
    - TokenExpiredError: If token has expired.
    - InvalidTokenTypeError: If token 'type' is not 'access'.
    - InvalidTokenError: If signature is invalid, issuer is wrong, or token is malformed.
    """
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
            issuer=settings.JWT_ISSUER,
            options={
                "require": ["sub", "role", "type", "jti", "iat", "exp", "iss"],
                "verify_exp": True,
                "verify_iss": True,
            },
        )
    except ExpiredSignatureError:
        raise TokenExpiredError("Access token has expired")
    except InvalidIssuerError:
        raise InvalidTokenError("Invalid token issuer")
    except PyJWTError as exc:
        raise InvalidTokenError(f"Invalid access token: {exc.__class__.__name__}")
    except Exception as exc:
        raise InvalidTokenError(f"Token decoding failed: {exc.__class__.__name__}")

    # Enforce token type separation
    if payload.get("type") != "access":
        raise InvalidTokenTypeError("Invalid token type; access token expected")

    token_version = payload.get("tv")
    if (
        not isinstance(token_version, int)
        or isinstance(token_version, bool)
        or token_version < 1
    ):
        raise InvalidTokenError("Invalid or missing token version")

    return payload


# ---------------------------------------------------------------------------
# Refresh Token Generation & Hashing
# ---------------------------------------------------------------------------
def hash_token(raw_token: str) -> str:
    """
    Compute the SHA-256 hexadecimal digest of an opaque token string.

    Used to store and look up refresh tokens securely without persisting
    the raw secret in the database.
    """
    if not isinstance(raw_token, str):
        raise TypeError("Token must be a string")
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_refresh_token() -> tuple[str, str]:
    """
    Generate a cryptographically secure opaque refresh token and its SHA-256 hash.

    Returns:
    - raw_token: High-entropy URL-safe token (48 bytes / 384 bits entropy) returned to client.
    - token_hash: SHA-256 hex digest for persistent database storage.
    """
    # 48 bytes of entropy encoded as URL-safe base64 string (~64 chars)
    raw_token = secrets.token_urlsafe(48)
    token_hash = hash_token(raw_token)
    return raw_token, token_hash


# ---------------------------------------------------------------------------
# Ephemeral Auth Delivery Token Encryption (M19.3)
# ---------------------------------------------------------------------------
def _build_auth_delivery_fernet() -> Fernet:
    key_material = hashlib.sha256(
        f"rideflow-auth-email-delivery-v1:{settings.SECRET_KEY}".encode("utf-8")
    ).digest()
    return Fernet(base64.urlsafe_b64encode(key_material))


def encrypt_auth_delivery_token(raw_token: str) -> str:
    """Encrypt a raw auth action token for ephemeral worker email delivery."""
    if not isinstance(raw_token, str) or not raw_token:
        raise TypeError("Token must be a non-empty string")
    return _build_auth_delivery_fernet().encrypt(raw_token.encode("utf-8")).decode("ascii")


def decrypt_auth_delivery_token(ciphertext: str) -> str:
    """Decrypt an ephemeral auth action delivery token; raises InvalidToken if invalid."""
    if not isinstance(ciphertext, str) or not ciphertext:
        raise InvalidToken("Empty delivery token ciphertext")
    return _build_auth_delivery_fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
