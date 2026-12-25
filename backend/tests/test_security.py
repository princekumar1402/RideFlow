"""
RideFlow — Security & Cryptographic Core Unit Tests (Milestone 4, Phase 1)

Tests:
1. Argon2id password hashing and verification
2. JWT access token generation, claim structure, and validation
3. Refresh token generation, entropy, and SHA-256 hashing
"""

from datetime import datetime, timedelta, timezone
import hashlib
import uuid
import pytest

from app.core.config import settings
from app.core.security import (
    InvalidTokenError,
    InvalidTokenTypeError,
    PASSWORD_MAX_LENGTH,
    PASSWORD_MIN_LENGTH,
    TokenExpiredError,
    create_access_token,
    decode_access_token,
    generate_refresh_token,
    hash_password,
    hash_token,
    validate_password_policy,
    verify_password,
)


# ---------------------------------------------------------------------------
# Password Security Tests (Argon2id)
# ---------------------------------------------------------------------------
class TestPasswordSecurity:
    def test_correct_password_verifies_successfully(self):
        """A password verified against its Argon2id hash must return True."""
        password = "secure-rideflow-passphrase-2026"
        hashed = hash_password(password)
        assert verify_password(password, hashed) is True

    def test_incorrect_password_fails_verification(self):
        """An incorrect password verified against a hash must return False."""
        hashed = hash_password("correct-horse-battery-staple")
        assert verify_password("wrong-password-attempt", hashed) is False

    def test_different_salts_produce_distinct_hashes(self):
        """Identical passwords must produce distinct hashes due to random salting."""
        password = "consistent-password-test"
        hash_1 = hash_password(password)
        hash_2 = hash_password(password)
        assert hash_1 != hash_2
        assert verify_password(password, hash_1) is True
        assert verify_password(password, hash_2) is True

    def test_argon2id_format_and_parameters(self):
        """Hashes should adhere to Argon2id specification with approved parameters."""
        hashed = hash_password("test-parameters")
        assert hashed.startswith("$argon2id$")
        assert "m=32768,t=2,p=1" in hashed

    def test_unicode_spaces_and_emoji_support(self):
        """Password hashing must support full Unicode, spaces, and emojis without corruption."""
        unicode_pass = "RideFlow 🚕 安全なパスワード 12345 ✨"
        hashed = hash_password(unicode_pass)
        assert verify_password(unicode_pass, hashed) is True
        assert verify_password("RideFlow 🚕 安全なパスワード 12345", hashed) is False

    def test_long_passphrase_support(self):
        """Passphrases up to the 128-character maximum should be accepted and verified."""
        max_pass = "A" * 120 + " ride 12"
        assert len(max_pass) == PASSWORD_MAX_LENGTH
        assert validate_password_policy(max_pass) == max_pass
        hashed = hash_password(max_pass)
        assert verify_password(max_pass, hashed) is True

    def test_password_policy_bounds_and_no_truncation(self):
        """Policy enforces 8-128 characters, allows spaces/Unicode, and never truncates."""
        # Minimum 8 chars allowed (no composition requirements)
        assert validate_password_policy("simple88") == "simple88"
        assert validate_password_policy("        ") == "        "
        assert validate_password_policy("🚕✨ride88") == "🚕✨ride88"

        # Below minimum rejected
        with pytest.raises(ValueError, match="at least 8 characters"):
            validate_password_policy("1234567")

        # Maximum 128 chars allowed, 129 rejected (never truncated)
        exact_max = "x" * PASSWORD_MAX_LENGTH
        assert validate_password_policy(exact_max) == exact_max
        with pytest.raises(ValueError, match="must not exceed 128 characters"):
            validate_password_policy("x" * (PASSWORD_MAX_LENGTH + 1))

    def test_malformed_hashes_handled_gracefully(self):
        """Corrupted, malformed, or arbitrary strings must safely return False without crashing."""
        assert verify_password("test", "not-a-valid-argon2-hash") is False
        assert verify_password("test", "$argon2id$v=19$m=1,t=1,p=1$invalid$hash") is False
        assert verify_password("test", "") is False
        assert verify_password("", "some-hash") is False


# ---------------------------------------------------------------------------
# JWT Access Token Tests
# ---------------------------------------------------------------------------
class TestJWTAccessTokens:
    def test_create_and_decode_valid_access_token(self):
        """Valid access token should decode and contain all mandatory claims."""
        user_id = uuid.uuid4()
        role = "passenger"

        token = create_access_token(user_id=user_id, role=role)
        payload = decode_access_token(token)

        assert payload["sub"] == str(user_id)
        assert payload["role"] == role
        assert payload["type"] == "access"
        assert payload["iss"] == settings.JWT_ISSUER
        assert "jti" in payload
        assert "iat" in payload
        assert "exp" in payload
        assert payload["exp"] > payload["iat"]

    def test_access_token_custom_expiration(self):
        """Tokens created with a custom expiration delta should respect the specified duration."""
        user_id = uuid.uuid4()
        delta = timedelta(minutes=5)

        token = create_access_token(user_id=user_id, role="driver", expires_delta=delta)
        payload = decode_access_token(token)

        expected_exp = payload["iat"] + int(delta.total_seconds())
        assert abs(payload["exp"] - expected_exp) <= 2

    def test_expired_token_raises_token_expired_error(self):
        """Tokens past their expiration time must raise TokenExpiredError."""
        user_id = uuid.uuid4()
        expired_delta = timedelta(seconds=-10)

        token = create_access_token(user_id=user_id, role="passenger", expires_delta=expired_delta)
        with pytest.raises(TokenExpiredError, match="Access token has expired"):
            decode_access_token(token)

    def test_invalid_signature_raises_invalid_token_error(self):
        """Tokens signed with a different key must be rejected."""
        import jwt as pyjwt
        user_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)

        fake_token = pyjwt.encode(
            {
                "sub": user_id,
                "role": "passenger",
                "type": "access",
                "jti": str(uuid.uuid4()),
                "iat": int(now.timestamp()),
                "exp": int((now + timedelta(minutes=15)).timestamp()),
                "iss": settings.JWT_ISSUER,
            },
            key="wrong-secret-key-123",
            algorithm=settings.JWT_ALGORITHM,
        )

        with pytest.raises(InvalidTokenError, match="Invalid access token"):
            decode_access_token(fake_token)

    def test_wrong_issuer_rejected(self):
        """Tokens with an unauthorized issuer claim must be rejected."""
        import jwt as pyjwt
        user_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)

        foreign_token = pyjwt.encode(
            {
                "sub": user_id,
                "role": "passenger",
                "type": "access",
                "jti": str(uuid.uuid4()),
                "iat": int(now.timestamp()),
                "exp": int((now + timedelta(minutes=15)).timestamp()),
                "iss": "unauthorized-external-issuer",
            },
            key=settings.SECRET_KEY,
            algorithm=settings.JWT_ALGORITHM,
        )

        with pytest.raises(InvalidTokenError, match="Invalid token issuer"):
            decode_access_token(foreign_token)

    def test_wrong_token_type_rejected(self):
        """Tokens with type != 'access' (e.g. refresh tokens) must be rejected."""
        import jwt as pyjwt
        user_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)

        refresh_jwt = pyjwt.encode(
            {
                "sub": user_id,
                "role": "passenger",
                "type": "refresh",
                "jti": str(uuid.uuid4()),
                "iat": int(now.timestamp()),
                "exp": int((now + timedelta(minutes=15)).timestamp()),
                "iss": settings.JWT_ISSUER,
            },
            key=settings.SECRET_KEY,
            algorithm=settings.JWT_ALGORITHM,
        )

        with pytest.raises(InvalidTokenTypeError, match="Invalid token type"):
            decode_access_token(refresh_jwt)

    def test_malformed_jwt_rejected(self):
        """Garbage or malformed token strings must raise InvalidTokenError."""
        with pytest.raises(InvalidTokenError):
            decode_access_token("not-a-valid-jwt-token-string")
        with pytest.raises(InvalidTokenError):
            decode_access_token("header.payload")


# ---------------------------------------------------------------------------
# Refresh Token Generation Tests
# ---------------------------------------------------------------------------
class TestRefreshTokenUtilities:
    def test_generate_refresh_token_entropy_and_uniqueness(self):
        """Generated refresh tokens must be unique, high-entropy strings."""
        token_1, hash_1 = generate_refresh_token()
        token_2, hash_2 = generate_refresh_token()

        assert token_1 != token_2
        assert hash_1 != hash_2
        # 48 bytes base64 urlsafe encoded gives at least 64 characters
        assert len(token_1) >= 64
        assert len(token_2) >= 64

    def test_raw_token_and_hash_are_different(self):
        """The client-facing raw token must differ completely from the stored SHA-256 hash."""
        raw_token, token_hash = generate_refresh_token()
        assert raw_token != token_hash
        assert len(token_hash) == 64  # SHA-256 hex string is exactly 64 chars

    def test_hash_independently_verifiable(self):
        """The SHA-256 hash must be independently reproducible from the raw token."""
        raw_token, token_hash = generate_refresh_token()
        computed_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        assert token_hash == computed_hash
        assert hash_token(raw_token) == computed_hash
