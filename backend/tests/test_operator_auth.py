"""Offline authentication and token security tests for Stage 4B.3A."""

import logging
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings, get_settings
from app.core.logging import RedactingFormatter
from app.features.auth.router import reset_login_rate_limiters
from app.features.auth.security import (
    create_operator_access_token,
    get_operator_revocation_store,
    hash_operator_password,
    verify_operator_password,
)
from app.main import create_app
from app.shared.security import hash_api_key

AUTH_SECRET = "stage4b3a-strong-operator-signing-secret-0001"
TEST_PASSWORD = "OpsDemoPassword!2026"
TEST_PASSWORD_HASH = hash_operator_password(TEST_PASSWORD, salt=b"test_salt_123456")
TENANT_A_TMS_KEY = "tms_auth_tenant_a_0001"
TENANT_B_TMS_KEY = "tms_auth_tenant_b_0002"
TENANT_A_HASH = hash_api_key(TENANT_A_TMS_KEY)
TENANT_B_HASH = hash_api_key(TENANT_B_TMS_KEY)
OPS_INTERNAL_KEY = "ops_internal_bff_key_0001"


def _make_auth_settings(**overrides) -> Settings:
    defaults = {
        "operator_auth_secret": SecretStr(AUTH_SECRET),
        "operator_token_ttl_seconds": 3600,
        "operator_token_issuer": "parcelresq-api",
        "operator_token_audience": "parcelresq-ops",
        "demo_operator_id": "op-demo-1",
        "demo_operator_username": "ops.lead",
        "demo_operator_display_name": "Operations Lead",
        "demo_operator_password_hash": SecretStr(TEST_PASSWORD_HASH),
        "demo_operator_tenant_key_hash": TENANT_A_HASH,
        "ops_api_key": SecretStr(OPS_INTERNAL_KEY),
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _mount_auth_app(settings_obj: Settings):
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings_obj
    return app


def test_password_hashing_and_verification_rejects_plaintext() -> None:
    encoded = hash_operator_password("StrongPass#123")
    assert encoded.startswith("scrypt$")
    assert "StrongPass#123" not in encoded
    assert verify_operator_password("StrongPass#123", encoded) is True
    assert verify_operator_password("WrongPass#123", encoded) is False
    # Never fall back to plaintext string comparison
    assert verify_operator_password("StrongPass#123", "StrongPass#123") is False


async def test_login_logout_me_and_credentials_isolation(caplog) -> None:
    caplog.set_level(logging.DEBUG)
    app = _mount_auth_app(_make_auth_settings())

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # Missing / invalid credentials fail cleanly
        bad_user = await client.post(
            "/api/auth/login", json={"username": "wrong", "password": TEST_PASSWORD}
        )
        assert bad_user.status_code == 401

        bad_pass = await client.post(
            "/api/auth/login", json={"username": "ops.lead", "password": "wrong-password"}
        )
        assert bad_pass.status_code == 401

        missing_fields = await client.post("/api/auth/login", json={"username": "ops.lead"})
        assert missing_fields.status_code == 422

        extra_forbid = await client.post(
            "/api/auth/login",
            json={
                "username": "ops.lead",
                "password": TEST_PASSWORD,
                "tenant_id": TENANT_B_HASH,
            },
        )
        assert extra_forbid.status_code == 422

        query_cred = await client.post(
            "/api/auth/login?token=forged",
            json={"username": "ops.lead", "password": TEST_PASSWORD},
        )
        assert query_cred.status_code == 401

        # Valid login issues HS256 JWT bound strictly to server operator identity & tenant
        login_resp = await client.post(
            "/api/auth/login",
            headers={"X-TMS-API-Key": TENANT_B_TMS_KEY, "X-Operator-Id": "evil-admin"},
            json={"username": "ops.lead", "password": TEST_PASSWORD},
        )
        assert login_resp.status_code == 200
        body = login_resp.json()
        token = body["access_token"]
        assert body["token_type"] == "bearer"
        assert body["expires_in"] == 3600
        assert body["operator"]["operator_id"] == "op-demo-1"
        assert body["operator"]["username"] == "ops.lead"
        assert body["operator"]["display_name"] == "Operations Lead"
        assert TENANT_A_TMS_KEY not in login_resp.text
        assert AUTH_SECRET not in login_resp.text
        assert TEST_PASSWORD not in login_resp.text
        assert TEST_PASSWORD_HASH not in login_resp.text

        # /api/auth/me returns server-bound profile and ignores forged headers
        me_resp = await client.get(
            "/api/auth/me",
            headers={
                "Authorization": f"Bearer {token}",
                "X-TMS-API-Key": TENANT_B_TMS_KEY,
                "X-Operator-Id": "forged-op",
            },
        )
        assert me_resp.status_code == 200
        me_json = me_resp.json()
        assert me_json["operator_id"] == "op-demo-1"
        assert me_json["display_name"] == "Operations Lead"
        assert me_json["tenant_scope"].startswith(f"tenant:{TENANT_A_HASH[:8]}")

        # /api/auth/logout revokes JWT JTI immediately in single-process denylist
        logout_resp = await client.post(
            "/api/auth/logout", headers={"Authorization": f"Bearer {token}"}
        )
        assert logout_resp.status_code == 200
        logout_json = logout_resp.json()
        assert logout_json["logged_out"] is True
        assert logout_json["immediate_revocation"] is True
        assert logout_json["revocation_mode"] == "server_jti_denylist"

        # Revoked token is rejected immediately on /api/auth/me
        me_after_logout = await client.get(
            "/api/auth/me", headers={"Authorization": f"Bearer {token}"}
        )
        assert me_after_logout.status_code == 401

        # Confirm neither raw password, password hash, nor issued JWT appears in logs
        formatter = RedactingFormatter("%(levelname)s:%(message)s")
        for rec in caplog.records:
            rendered = formatter.format(rec)
            assert TEST_PASSWORD not in rendered
            assert TEST_PASSWORD_HASH not in rendered
            assert token not in rendered
            assert AUTH_SECRET not in rendered


async def test_token_validation_expiry_signature_binding_and_fail_closed_config() -> None:
    reset_login_rate_limiters()
    get_operator_revocation_store().reset()
    app = _mount_auth_app(_make_auth_settings())

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # Missing auth -> 401
        assert (await client.get("/api/auth/me")).status_code == 401

        # Shared X-Ops-API-Key or X-TMS-API-Key is NOT operator authentication
        ops_only = await client.get(
            "/api/auth/me",
            headers={
                "X-Ops-API-Key": OPS_INTERNAL_KEY,
                "X-TMS-API-Key": TENANT_A_TMS_KEY,
            },
        )
        assert ops_only.status_code == 401

        # Expired token -> 401
        expired_tok, _, _ = create_operator_access_token(
            operator_id="op-demo-1",
            username="ops.lead",
            display_name="Operations Lead",
            tms_key_hash=TENANT_A_HASH,
            signing_secret=AUTH_SECRET,
            issuer="parcelresq-api",
            audience="parcelresq-ops",
            ttl_seconds=60,
            now_fn=lambda: datetime.now(timezone.utc) - timedelta(hours=2),
        )
        assert (
            await client.get(
                "/api/auth/me", headers={"Authorization": f"Bearer {expired_tok}"}
            )
        ).status_code == 401

        # Invalid signature -> 401
        wrong_sig_tok, _, _ = create_operator_access_token(
            operator_id="op-demo-1",
            username="ops.lead",
            display_name="Operations Lead",
            tms_key_hash=TENANT_A_HASH,
            signing_secret="different-signing-secret-at-least-32-chars!!",
            issuer="parcelresq-api",
            audience="parcelresq-ops",
            ttl_seconds=300,
        )
        assert (
            await client.get(
                "/api/auth/me", headers={"Authorization": f"Bearer {wrong_sig_tok}"}
            )
        ).status_code == 401

        # Issuer/audience mismatch -> 401
        wrong_aud_tok, _, _ = create_operator_access_token(
            operator_id="op-demo-1",
            username="ops.lead",
            display_name="Operations Lead",
            tms_key_hash=TENANT_A_HASH,
            signing_secret=AUTH_SECRET,
            issuer="parcelresq-api",
            audience="other-audience",
            ttl_seconds=300,
        )
        assert (
            await client.get(
                "/api/auth/me", headers={"Authorization": f"Bearer {wrong_aud_tok}"}
            )
        ).status_code == 401

        # Token bound to Tenant B rejected cleanly against Tenant A app -> 403
        cross_tenant_tok, _, _ = create_operator_access_token(
            operator_id="op-demo-2",
            username="ops.b",
            display_name="Tenant B Op",
            tms_key_hash=TENANT_B_HASH,
            signing_secret=AUTH_SECRET,
            issuer="parcelresq-api",
            audience="parcelresq-ops",
            ttl_seconds=300,
        )
        cross_resp = await client.get(
            "/api/auth/me", headers={"Authorization": f"Bearer {cross_tenant_tok}"}
        )
        assert cross_resp.status_code == 403

    # Server fails closed with 503 when auth secret, password hash, or tenant binding is missing/invalid
    misconfigured_variants = [
        _make_auth_settings(operator_auth_secret=None),
        _make_auth_settings(operator_auth_secret=SecretStr("too-short")),
        _make_auth_settings(demo_operator_password_hash=None),
        _make_auth_settings(demo_operator_password_hash=SecretStr("plaintext-not-allowed")),
        _make_auth_settings(
            demo_operator_tenant_key_hash=None,
            demo_operator_tms_api_key=None,
            dellivery_tms_api_key=None,
        ),
        _make_auth_settings(demo_operator_tenant_key_hash="not-a-sha256-hex"),
    ]
    for bad_settings in misconfigured_variants:
        reset_login_rate_limiters()
        bad_app = _mount_auth_app(bad_settings)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=bad_app), base_url="http://testserver"
        ) as bad_client:
            resp = await bad_client.post(
                "/api/auth/login",
                json={"username": "ops.lead", "password": TEST_PASSWORD},
            )
            assert resp.status_code == 503
