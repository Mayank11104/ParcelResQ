"""Cryptographic password verification and signed HMAC-SHA256 operator token helpers."""

import base64
import hashlib
import hmac
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
import threading
from uuid import uuid4

_MIN_SECRET_LENGTH = 32
_SHA256_HEX_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_CLOCK_SKEW_LEEWAY_SECONDS = 60


class AuthConfigurationError(Exception):
    """Raised when server-side operator authentication config is missing or unsafe."""


class AuthTokenError(Exception):
    """Raised when an operator bearer token is malformed, expired, or invalid."""


class AuthTenantBindingError(Exception):
    """Raised when an authenticated token fails tenant binding verification."""


@dataclass(frozen=True)
class VerifiedOperatorClaims:
    """Verified claims extracted from a signed operator session token."""

    operator_id: str
    username: str
    display_name: str
    tms_key_hash: str
    issued_at: datetime
    expires_at: datetime
    token_id: str


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    if not segment or not isinstance(segment, str):
        raise ValueError("Empty base64url segment")
    padded = segment + ("=" * (-len(segment) % 4))
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def is_valid_tenant_hash(value: str | None) -> bool:
    """Verify strict 64-character lowercase SHA-256 hex digest formatting."""
    return isinstance(value, str) and bool(_SHA256_HEX_PATTERN.fullmatch(value))


def hash_operator_password(
    password: str,
    *,
    salt: bytes | None = None,
    n: int = 16384,
    r: int = 8,
    p: int = 1,
) -> str:
    """Hash an operator password using salted scrypt (never plaintext)."""
    if not password:
        raise ValueError("Password cannot be empty")
    effective_salt = salt if salt is not None else os.urandom(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=effective_salt,
        n=n,
        r=r,
        p=p,
        dklen=32,
    )
    return f"scrypt${n}${r}${p}${_b64url_encode(effective_salt)}${_b64url_encode(digest)}"


def verify_operator_password(password: str, encoded_hash: str) -> bool:
    """Verify plaintext password against stored scrypt or pbkdf2_sha256 digest."""
    if not password or not encoded_hash or "$" not in encoded_hash:
        return False

    parts = encoded_hash.strip().split("$")
    scheme = parts[0]

    try:
        if scheme == "scrypt" and len(parts) == 6:
            n = int(parts[1])
            r = int(parts[2])
            p = int(parts[3])
            if n < 1024 or r < 1 or p < 1:
                return False
            salt = _b64url_decode(parts[4])
            expected_digest = _b64url_decode(parts[5])
            if len(salt) < 8 or not expected_digest:
                return False
            computed = hashlib.scrypt(
                password.encode("utf-8"),
                salt=salt,
                n=n,
                r=r,
                p=p,
                dklen=len(expected_digest),
            )
            return hmac.compare_digest(computed, expected_digest)

        if scheme == "pbkdf2_sha256" and len(parts) == 4:
            iterations = int(parts[1])
            if iterations < 100_000:
                return False
            salt = _b64url_decode(parts[2])
            expected_digest = _b64url_decode(parts[3])
            if len(salt) < 8 or not expected_digest:
                return False
            computed = hashlib.pbkdf2_hmac(
                "sha256",
                password.encode("utf-8"),
                salt,
                iterations,
                dklen=len(expected_digest),
            )
            return hmac.compare_digest(computed, expected_digest)
    except Exception:
        return False

    return False


def validate_signing_secret(secret: str | None) -> str:
    """Ensure server-side HMAC signing secret is configured and >= 32 characters."""
    cleaned = secret.strip() if isinstance(secret, str) else ""
    if len(cleaned) < _MIN_SECRET_LENGTH:
        raise AuthConfigurationError(
            "Operator auth signing secret is missing or below minimum length"
        )
    return cleaned


def create_operator_access_token(
    *,
    operator_id: str,
    username: str,
    display_name: str,
    tms_key_hash: str,
    signing_secret: str,
    issuer: str,
    audience: str,
    ttl_seconds: int,
    now_fn=None,
) -> tuple[str, datetime, datetime]:
    """Create a signed, expiring HS256 JWT bound to operator identity and tenant hash."""
    secret = validate_signing_secret(signing_secret)
    if not is_valid_tenant_hash(tms_key_hash):
        raise AuthConfigurationError("Operator tenant binding hash is invalid")
    if ttl_seconds < 60:
        raise AuthConfigurationError("Token TTL must be >= 60 seconds")
    if not operator_id.strip() or not username.strip() or not display_name.strip():
        raise AuthConfigurationError("Operator profile claims cannot be empty")

    now_dt = (now_fn() if now_fn else datetime.now(timezone.utc)).astimezone(
        timezone.utc
    )
    iat = int(now_dt.timestamp())
    exp = iat + ttl_seconds
    expires_at = datetime.fromtimestamp(exp, tz=timezone.utc)
    issued_at = datetime.fromtimestamp(iat, tz=timezone.utc)

    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": operator_id.strip(),
        "username": username.strip(),
        "name": display_name.strip(),
        "tid": tms_key_hash,
        "scope": "operator",
        "iss": issuer,
        "aud": audience,
        "iat": iat,
        "exp": exp,
        "jti": uuid4().hex,
    }

    header_b64 = _b64url_encode(
        json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    payload_b64 = _b64url_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    token = f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}"
    return token, issued_at, expires_at


def verify_operator_access_token(
    token: str,
    *,
    signing_secret: str,
    expected_issuer: str,
    expected_audience: str,
    now_fn=None,
) -> VerifiedOperatorClaims:
    """Verify HS256 operator JWT signature, expiry, issuer, audience, and identity claims."""
    secret = validate_signing_secret(signing_secret)
    if not token or not isinstance(token, str):
        raise AuthTokenError("Invalid operator token")

    parts = token.split(".")
    if len(parts) != 3 or any(not p for p in parts):
        raise AuthTokenError("Malformed operator token structure")

    header_b64, payload_b64, sig_b64 = parts
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = hmac.new(
        secret.encode("utf-8"), signing_input, hashlib.sha256
    ).digest()

    try:
        actual_sig = _b64url_decode(sig_b64)
    except Exception as exc:
        raise AuthTokenError("Malformed operator token signature") from exc

    if not hmac.compare_digest(actual_sig, expected_sig):
        raise AuthTokenError("Invalid operator token signature")

    try:
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception as exc:
        raise AuthTokenError("Malformed operator token encoding") from exc

    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise AuthTokenError("Invalid operator token payload")

    if header.get("alg") != "HS256" or header.get("typ") != "JWT":
        raise AuthTokenError("Unsupported operator token algorithm")

    if payload.get("iss") != expected_issuer or payload.get("aud") != expected_audience:
        raise AuthTokenError("Operator token issuer or audience mismatch")

    if payload.get("scope") != "operator":
        raise AuthTokenError("Operator token lacks required scope")

    iat_raw = payload.get("iat")
    exp_raw = payload.get("exp")
    if (
        not isinstance(iat_raw, int)
        or isinstance(iat_raw, bool)
        or not isinstance(exp_raw, int)
        or isinstance(exp_raw, bool)
    ):
        raise AuthTokenError("Malformed operator token timestamps")

    now_ts = int(
        (now_fn() if now_fn else datetime.now(timezone.utc))
        .astimezone(timezone.utc)
        .timestamp()
    )
    if now_ts >= exp_raw:
        raise AuthTokenError("Operator token has expired")
    if iat_raw > now_ts + _CLOCK_SKEW_LEEWAY_SECONDS:
        raise AuthTokenError("Operator token issued in the future")

    sub = payload.get("sub")
    username = payload.get("username")
    name = payload.get("name")
    tid = payload.get("tid")
    jti = payload.get("jti")
    if (
        not isinstance(sub, str)
        or not sub.strip()
        or not isinstance(username, str)
        or not username.strip()
        or not isinstance(name, str)
        or not name.strip()
        or not isinstance(jti, str)
        or not jti.strip()
    ):
        raise AuthTokenError("Missing required operator identity claims")

    if not is_valid_tenant_hash(tid):
        raise AuthTenantBindingError("Operator token has invalid tenant binding claim")

    return VerifiedOperatorClaims(
        operator_id=sub.strip(),
        username=username.strip(),
        display_name=name.strip(),
        tms_key_hash=tid,
        issued_at=datetime.fromtimestamp(iat_raw, tz=timezone.utc),
        expires_at=datetime.fromtimestamp(exp_raw, tz=timezone.utc),
        token_id=jti.strip(),
    )


class OperatorTokenRevocationStore:
    """In-memory single-process JTI revocation denylist with automatic expiry pruning.

    Single-process limitation: resets on backend restart and does not share state
    across multiple workers/instances (ParcelResQ targets `--workers 1`; multi-worker
    deployments must replace this with Redis or a PostgreSQL revocation table).
    """

    def __init__(self, *, max_entries: int = 50_000) -> None:
        self._lock = threading.Lock()
        self._revoked: dict[str, datetime] = {}
        self._max_entries = max_entries

    def revoke(self, token_id: str, expires_at: datetime) -> None:
        if not token_id:
            return
        exp = expires_at if expires_at.tzinfo is not None else expires_at.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        with self._lock:
            expired = [k for k, v in self._revoked.items() if v <= now]
            for k in expired:
                self._revoked.pop(k, None)
            if len(self._revoked) >= self._max_entries and token_id not in self._revoked:
                # Evict earliest-expiring entry cleanly
                earliest = min(self._revoked.items(), key=lambda item: item[1])[0]
                self._revoked.pop(earliest, None)
            if exp > now:
                self._revoked[token_id] = exp

    def is_revoked(self, token_id: str, *, now: datetime | None = None) -> bool:
        if not token_id:
            return False
        effective_now = now or datetime.now(timezone.utc)
        with self._lock:
            exp = self._revoked.get(token_id)
            if exp is None:
                return False
            if exp <= effective_now:
                self._revoked.pop(token_id, None)
                return False
            return True

    def reset(self) -> None:
        with self._lock:
            self._revoked.clear()


_OPERATOR_REVOCATION_STORE = OperatorTokenRevocationStore()


def get_operator_revocation_store() -> OperatorTokenRevocationStore:
    """Return the process-wide operator JWT revocation denylist."""
    return _OPERATOR_REVOCATION_STORE
