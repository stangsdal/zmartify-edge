from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient


ADMIN_HEADERS = {"Authorization": "Bearer emergency-token"}
PASSWORD = "VeryStrongPass123!"


def _client(monkeypatch, tmp_path: Path) -> TestClient:
    monkeypatch.setenv("ZMART_EDGE_DB_PATH", str(tmp_path / "device-claim-links.sqlite"))
    monkeypatch.setenv("ZMART_EDGE_APPLY_MQTT_COMMANDS", "0")
    monkeypatch.setenv("ZMART_EDGE_DRY_RUN_ACL_WRITE", "1")
    monkeypatch.setenv("ZMART_EDGE_ENABLE_EMERGENCY_TOKEN", "1")
    monkeypatch.setenv("ADMIN_API_TOKEN", "emergency-token")

    from app.auth import ensure_bootstrap_owner
    from app.db import initialize_database

    initialize_database()
    ensure_bootstrap_owner()

    from main import app

    return TestClient(app)


def _add_member(site_id: int, username: str, role: str) -> None:
    from app.auth import hash_password
    from app.db import get_connection

    with get_connection() as conn:
        user_id = conn.execute(
            "INSERT INTO users(uuid, username, display_name, password_hash, enabled) VALUES (?, ?, ?, ?, 1)",
            (str(uuid.uuid4()), username, username, hash_password(PASSWORD)),
        ).lastrowid
        conn.execute(
            "INSERT INTO site_memberships(uuid, user_id, site_id, role) VALUES (?, ?, ?, ?)",
            (str(uuid.uuid4()), user_id, site_id, role),
        )
        conn.commit()


def _site_with_user(role: str, username: str) -> int:
    from app.registry import create_domain, create_site

    domain = create_domain(slug=f"{username}-domain", name="Claim domain")
    site = create_site(domain_id=int(domain["id"]), slug=f"{username}-site", name="Claim site")
    site_id = int(site["id"])
    _add_member(site_id, username, role)
    return site_id


def _login(client: TestClient, username: str) -> dict:
    response = client.post("/auth/login", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _capture_emails(monkeypatch) -> list[dict]:
    sent: list[dict] = []

    def fake_send(**kwargs):
        sent.append(kwargs)

    monkeypatch.setattr("app.router_device_claim_links.send_device_claim_link", fake_send)
    return sent


def _extract_token(sent_email: dict) -> str:
    return sent_email["claim_url"].split("device_claim_token=", 1)[1]


def test_claim_links_are_limited_by_site_quota(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    site_id = _site_with_user("owner", "quota-owner")
    owner_headers = _login(client, "quota-owner")
    sent = _capture_emails(monkeypatch)

    no_quota = client.post(
        f"/api/v2/sites/{site_id}/device-claim-links",
        headers=owner_headers,
        json={"recipient_email": "owner@example.com"},
    )
    assert no_quota.status_code == 403

    quota = client.put(f"/api/v2/sites/{site_id}/device-quota", headers=ADMIN_HEADERS, json={"max_devices": 2})
    assert quota.status_code == 200
    assert quota.json()["available_slots"] == 2

    first = client.post(
        f"/api/v2/sites/{site_id}/device-claim-links",
        headers=owner_headers,
        json={"recipient_email": "owner@example.com", "max_devices": 2},
    )
    assert first.status_code == 201
    assert len(sent) == 1

    second = client.post(
        f"/api/v2/sites/{site_id}/device-claim-links",
        headers=owner_headers,
        json={"recipient_email": "owner@example.com"},
    )
    assert second.status_code == 403
    assert "quota exceeded" in second.json()["detail"]


def test_prepare_and_confirm_register_controller_once_and_reject_expired_links(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    site_id = _site_with_user("owner", "redeem-owner")
    owner_headers = _login(client, "redeem-owner")
    sent = _capture_emails(monkeypatch)
    client.put(f"/api/v2/sites/{site_id}/device-quota", headers=ADMIN_HEADERS, json={"max_devices": 3})
    client.post(f"/api/v2/sites/{site_id}/device-claim-links", headers=owner_headers, json={"recipient_email": "owner@example.com"})
    token = _extract_token(sent[0])

    device_id = "zmartify-hvac-ahc9000-aabbccddeeff"
    body = {
        "token": token,
        "device_id": device_id,
        "base_url": "http://192.168.1.50",
        "mac": "AA:BB:CC:DD:EE:FF",
        "firmware_version": "0.3.59",
        "product_type": "hvac",
        "claim_token": "123456",
    }
    prepared = client.post("/api/v2/device-claim-links/prepare", headers=owner_headers, json=body)
    assert prepared.status_code == 201
    assert prepared.json()["device"]["site_id"] == site_id
    assert prepared.json()["push_payload"]["claim_token"] == "123456"

    confirmed = client.post("/api/v2/device-claim-links/confirm", headers=owner_headers, json={"token": token, "device_id": device_id})
    assert confirmed.status_code == 200

    reused = client.post("/api/v2/device-claim-links/prepare", headers=owner_headers, json=body)
    assert reused.status_code == 400

    from app.db import get_connection

    client.post(f"/api/v2/sites/{site_id}/device-claim-links", headers=owner_headers, json={"recipient_email": "owner@example.com"})
    expired_token = _extract_token(sent[1])
    with get_connection() as conn:
        conn.execute(
            "UPDATE device_claim_links SET expires_at = ? WHERE claimed_devices = 0",
            ((datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),),
        )
        conn.commit()
    expired = client.post(
        "/api/v2/device-claim-links/prepare",
        headers=owner_headers,
        json={**body, "token": expired_token, "device_id": "zmartify-hvac-ahc9000-112233445566"},
    )
    assert expired.status_code == 400
    assert "expired" in expired.json()["detail"]



def test_redeem_requires_site_owner(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    site_id = _site_with_user("owner", "link-owner")
    owner_headers = _login(client, "link-owner")
    _add_member(site_id, "link-viewer", "viewer")
    viewer_headers = _login(client, "link-viewer")
    sent = _capture_emails(monkeypatch)
    client.put(f"/api/v2/sites/{site_id}/device-quota", headers=ADMIN_HEADERS, json={"max_devices": 1})
    client.post(f"/api/v2/sites/{site_id}/device-claim-links", headers=owner_headers, json={"recipient_email": "owner@example.com"})

    response = client.post(
        "/api/v2/device-claim-links/prepare",
        headers=viewer_headers,
        json={
            "token": _extract_token(sent[0]),
            "device_id": "zmartify-hvac-ahc9000-aabbccddeeff",
            "base_url": "http://192.168.1.50",
            "claim_token": "123456",
        },
    )
    assert response.status_code == 403
