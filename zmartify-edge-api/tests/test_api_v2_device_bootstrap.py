from __future__ import annotations

import base64
import csv
import hashlib
import io
import uuid
from pathlib import Path

from fastapi.testclient import TestClient


def _client(monkeypatch, tmp_path: Path) -> TestClient:
    db_path = tmp_path / "api-v2-device-bootstrap.sqlite"
    monkeypatch.setenv("ZMART_EDGE_DB_PATH", str(db_path))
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


def test_factory_label_export_only_includes_never_connected_devices(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ZMART_EDGE_FACTORY_PAIRING_KEY", "test-factory-pairing-key-with-at-least-32-bytes")
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    from app.domain_model import upsert_device_state
    from app.registry import create_device

    pending_id = "zmartify-hvac-ahc9000-aabbccddeeff"
    connected_id = "zmartify-hvac-ahc9000-112233445566"
    create_device(
        device_id=pending_id,
        display_name="Pending Controller",
        mac="AA:BB:CC:DD:EE:FF",
        firmware_version="0.3.55",
    )
    create_device(
        device_id=connected_id,
        display_name="Connected Controller",
        mac="11:22:33:44:55:66",
        firmware_version="0.3.55",
    )
    upsert_device_state(connected_id, online=True, mqtt_connected=True, source="test")
    upsert_device_state(connected_id, online=False, mqtt_connected=False, source="test")

    response = client.get("/api/v2/devices/bootstrap/labels.csv", headers=headers)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert len(rows) == 1
    assert rows[0]["device_id"] == pending_id
    assert rows[0]["mac"] == "AA:BB:CC:DD:EE:FF"
    assert rows[0]["pairing_code"].count("-") == 3
    assert rows[0]["pairing_code"] in rows[0]["qr_url"]
    assert pending_id in rows[0]["qr_url"]
    assert "test-factory-pairing-key" not in response.text

    repeated = client.get("/api/v2/devices/bootstrap/labels.csv", headers=headers)
    assert repeated.text == response.text


def test_factory_nvs_export_returns_partition_image_for_device(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ZMART_EDGE_FACTORY_PAIRING_KEY", "test-factory-pairing-key-with-at-least-32-bytes")
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    from app.registry import create_device
    from app.router_v2_device_bootstrap import _factory_pairing_code

    device_id = "zmartify-hvac-ahc9000-aabbccddeeff"
    create_device(device_id=device_id, display_name="Pending Controller", mac="AA:BB:CC:DD:EE:FF", firmware_version="0.3.57")

    response = client.get(f"/api/v2/devices/{device_id}/bootstrap/factory-nvs", headers=headers)

    assert response.status_code == 200
    body = response.json()
    image = base64.b64decode(body["nvs_base64"])
    assert len(image) == 0x10000
    assert body["size"] == 0x10000
    assert body["sha256"] == hashlib.sha256(image).hexdigest()
    assert body["mac"] == "AA:BB:CC:DD:EE:FF"
    assert _factory_pairing_code(device_id, "AA:BB:CC:DD:EE:FF").encode("ascii") in image

    missing = client.get("/api/v2/devices/zmartify-hvac-ahc9000-000000000000/bootstrap/factory-nvs", headers=headers)
    assert missing.status_code == 404


def test_factory_label_export_returns_qr_url_matching_labels_csv(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ZMART_EDGE_FACTORY_PAIRING_KEY", "test-factory-pairing-key-with-at-least-32-bytes")
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    from app.registry import create_device
    from app.router_v2_device_bootstrap import _factory_pairing_code

    device_id = "zmartify-hvac-ahc9000-aabbccddeeff"
    create_device(device_id=device_id, display_name="Pending Controller", mac="AA:BB:CC:DD:EE:FF", firmware_version="0.3.57")

    response = client.get(f"/api/v2/devices/{device_id}/bootstrap/label", headers=headers)

    assert response.status_code == 200
    body = response.json()
    assert body["pairing_code"] == _factory_pairing_code(device_id, "AA:BB:CC:DD:EE:FF")
    assert body["qr_url"].endswith(f"device_id={device_id}&pairing_code={body['pairing_code']}")
    assert body["qr_url"].startswith("https://app.zmartify.dk/app/onboarding/ble?")
    assert client.get(f"/api/v2/devices/{device_id}/bootstrap/label").status_code == 401


def test_factory_label_installed_records_matching_image_and_reports_status(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ZMART_EDGE_FACTORY_PAIRING_KEY", "test-factory-pairing-key-with-at-least-32-bytes")
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    from app.registry import create_device

    device_id = "zmartify-hvac-ahc9000-aabbccddeeff"
    create_device(device_id=device_id, display_name="Pending Controller", mac="AA:BB:CC:DD:EE:FF", firmware_version="0.3.59")
    nvs_sha256 = client.get(f"/api/v2/devices/{device_id}/bootstrap/factory-nvs", headers=headers).json()["sha256"]

    before = client.get(f"/api/v2/devices/{device_id}/bootstrap/factory-label-status", headers=headers)
    assert before.status_code == 200
    assert before.json() == {"device_id": device_id, "installed": False, "installed_at": None}

    marked = client.post(
        f"/api/v2/devices/{device_id}/bootstrap/factory-label-installed",
        headers=headers,
        json={"nvs_sha256": nvs_sha256},
    )
    assert marked.status_code == 200
    assert marked.json()["installed"] is True

    after = client.get(f"/api/v2/devices/{device_id}/bootstrap/factory-label-status", headers=headers).json()
    assert after["installed"] is True
    assert after["installed_at"] == marked.json()["installed_at"]


def test_factory_label_installed_unassigns_controller_from_site(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ZMART_EDGE_FACTORY_PAIRING_KEY", "test-factory-pairing-key-with-at-least-32-bytes")
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    from app.registry import assign_device_site, create_device, create_domain, create_site, get_device

    device_id = "zmartify-hvac-ahc9000-aabbccddeeff"
    domain = create_domain("house-usb", "USB House")
    site = create_site(domain["id"], "usb-site", "USB Site")
    create_device(device_id=device_id, display_name="Onboarded Controller", mac="AA:BB:CC:DD:EE:FF", firmware_version="0.3.59")
    assign_device_site(device_id, site["id"])
    nvs_sha256 = client.get(f"/api/v2/devices/{device_id}/bootstrap/factory-nvs", headers=headers).json()["sha256"]

    marked = client.post(
        f"/api/v2/devices/{device_id}/bootstrap/factory-label-installed",
        headers=headers,
        json={"nvs_sha256": nvs_sha256},
    )

    assert marked.status_code == 200
    assert get_device(device_id)["site_id"] is None


def test_factory_label_installed_records_flashed_firmware_version(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ZMART_EDGE_FACTORY_PAIRING_KEY", "test-factory-pairing-key-with-at-least-32-bytes")
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    from app.registry import create_device, get_device

    device_id = "zmartify-hvac-ahc9000-aabbccddeeff"
    create_device(device_id=device_id, display_name="Pending Controller", mac="AA:BB:CC:DD:EE:FF", firmware_version="0.3.59")
    nvs_sha256 = client.get(f"/api/v2/devices/{device_id}/bootstrap/factory-nvs", headers=headers).json()["sha256"]

    marked = client.post(
        f"/api/v2/devices/{device_id}/bootstrap/factory-label-installed",
        headers=headers,
        json={"nvs_sha256": nvs_sha256, "firmware_version": "0.3.61"},
    )

    assert marked.status_code == 200
    assert get_device(device_id)["firmware_version"] == "0.3.61"


def test_factory_label_installed_rejects_image_that_does_not_match_device(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ZMART_EDGE_FACTORY_PAIRING_KEY", "test-factory-pairing-key-with-at-least-32-bytes")
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    from app.registry import create_device

    device_id = "zmartify-hvac-ahc9000-aabbccddeeff"
    create_device(device_id=device_id, display_name="Pending Controller", mac="AA:BB:CC:DD:EE:FF", firmware_version="0.3.59")

    response = client.post(
        f"/api/v2/devices/{device_id}/bootstrap/factory-label-installed",
        headers=headers,
        json={"nvs_sha256": "0" * 64},
    )

    assert response.status_code == 409
    status_response = client.get(f"/api/v2/devices/{device_id}/bootstrap/factory-label-status", headers=headers)
    assert status_response.json()["installed"] is False


def test_api_v2_device_bootstrap_stage_requires_site_owner(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    administrator_headers = {"Authorization": "Bearer emergency-token"}

    domain = client.post("/domains", headers=administrator_headers, json={"slug": "bootstrap-domain", "name": "Bootstrap Domain"})
    assert domain.status_code == 201
    site = client.post(
        f"/domains/{domain.json()['id']}/sites",
        headers=administrator_headers,
        json={"slug": "bootstrap-site", "name": "Bootstrap Site"},
    )
    assert site.status_code == 201

    from app.auth import hash_password
    from app.db import get_connection

    with get_connection() as conn:
        user_id = conn.execute(
            "INSERT INTO users(uuid, username, display_name, password_hash, enabled) VALUES (?, ?, ?, ?, 1)",
            (str(uuid.uuid4()), "bootstrap-viewer", "Bootstrap Viewer", hash_password("VeryStrongPass123!")),
        ).lastrowid
        membership_id = conn.execute(
            "INSERT INTO site_memberships(uuid, user_id, site_id, role) VALUES (?, ?, ?, 'viewer')",
            (str(uuid.uuid4()), user_id, site.json()["id"]),
        ).lastrowid
        conn.execute(
            "INSERT INTO site_membership_product_access(membership_id, product_type) VALUES (?, 'hvac')",
            (membership_id,),
        )
        conn.commit()

    login = client.post("/auth/login", json={"username": "bootstrap-viewer", "password": "VeryStrongPass123!"})
    assert login.status_code == 200
    viewer_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    staged = client.post(
        "/api/v2/devices/bootstrap/stage",
        headers=viewer_headers,
        json={
            "device_id": "hvac-bootstrap-authorization01",
            "claim_token": "123456",
            "domain_id": domain.json()["id"],
            "site_id": site.json()["id"],
            "display_name": "Bootstrap Authorization",
            "product_type": "hvac",
        },
    )
    assert staged.status_code == 403

    with get_connection() as conn:
        conn.execute("UPDATE site_memberships SET role = 'owner' WHERE id = ?", (membership_id,))
        conn.commit()

    access_context = client.get("/api/v2/me/context", headers=viewer_headers)
    assert access_context.status_code == 200
    assert access_context.json()["sites"] == [
        {
            "id": site.json()["id"],
            "uuid": site.json()["uuid"],
            "name": "Bootstrap Site",
            "domain_id": domain.json()["id"],
            "domain_name": "Bootstrap Domain",
            "role": "owner",
            "products": [],
        }
    ]

    staged = client.post(
        "/api/v2/devices/bootstrap/stage",
        headers=viewer_headers,
        json={
            "device_id": "hvac-bootstrap-authorization01",
            "claim_token": "123456",
            "domain_id": domain.json()["id"],
            "site_id": site.json()["id"],
            "display_name": "Bootstrap Authorization",
            "product_type": "hvac",
        },
    )
def test_site_owner_can_stage_unassigned_existing_controller_but_not_one_owned_elsewhere(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    administrator_headers = {"Authorization": "Bearer emergency-token"}

    domain = client.post("/domains", headers=administrator_headers, json={"slug": "onboard-domain", "name": "Onboard Domain"})
    assert domain.status_code == 201
    site = client.post(f"/domains/{domain.json()['id']}/sites", headers=administrator_headers, json={"slug": "onboard-site", "name": "Onboard Site"})
    other_site = client.post(f"/domains/{domain.json()['id']}/sites", headers=administrator_headers, json={"slug": "other-site", "name": "Other Site"})
    assert site.status_code == 201
    assert other_site.status_code == 201

    from app.auth import hash_password
    from app.db import get_connection
    from app.registry import assign_device_site, create_device

    with get_connection() as conn:
        user_id = conn.execute(
            "INSERT INTO users(uuid, username, display_name, password_hash, enabled) VALUES (?, ?, ?, ?, 1)",
            (str(uuid.uuid4()), "onboard-owner", "Onboard Owner", hash_password("VeryStrongPass123!")),
        ).lastrowid
        membership_id = conn.execute(
            "INSERT INTO site_memberships(uuid, user_id, site_id, role) VALUES (?, ?, ?, 'owner')",
            (str(uuid.uuid4()), user_id, site.json()["id"]),
        ).lastrowid
        conn.execute(
            "INSERT INTO site_membership_product_access(membership_id, product_type) VALUES (?, 'hvac')",
            (membership_id,),
        )
        conn.commit()

    login = client.post("/auth/login", json={"username": "onboard-owner", "password": "VeryStrongPass123!"})
    assert login.status_code == 200
    owner_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    unassigned_id = "zmartify-hvac-ahc9000-288485550c64"
    create_device(device_id=unassigned_id, display_name="Unassigned", mac="28:84:85:55:0C:64", firmware_version="0.3.59")
    staged = client.post(
        "/api/v2/devices/bootstrap/stage",
        headers=owner_headers,
        json={
            "device_id": unassigned_id,
            "claim_token": "755693",
            "domain_id": domain.json()["id"],
            "site_id": site.json()["id"],
            "display_name": "Unassigned",
            "product_type": "hvac",
        },
    )
    assert staged.status_code == 201
    assert staged.json()["device"]["site_id"] == site.json()["id"]

    elsewhere_id = "zmartify-hvac-ahc9000-112233445566"
    create_device(device_id=elsewhere_id, display_name="Elsewhere", mac="11:22:33:44:55:66", firmware_version="0.3.59")
    assign_device_site(elsewhere_id, other_site.json()["id"])
    blocked = client.post(
        "/api/v2/devices/bootstrap/stage",
        headers=owner_headers,
        json={
            "device_id": elsewhere_id,
            "claim_token": "755693",
            "domain_id": domain.json()["id"],
            "site_id": site.json()["id"],
            "display_name": "Elsewhere",
            "product_type": "hvac",
        },
    )
    assert blocked.status_code == 403


def test_provision_by_mac_creates_mac_suffix_device_idempotently(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ZMART_EDGE_FACTORY_PAIRING_KEY", "test-factory-pairing-key-with-at-least-32-bytes")
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}
    device_id = "zmartify-hvac-ahc9000-2884855505e8"

    first = client.post("/api/v2/devices/bootstrap/provision", headers=headers, json={"mac": "28:84:85:55:05:e8"})
    assert first.status_code == 200
    body = first.json()
    assert body["created"] is True
    assert body["device_id"] == device_id
    assert body["mac"] == "28:84:85:55:05:E8"

    second = client.post("/api/v2/devices/bootstrap/provision", headers=headers, json={"mac": "2884855505E8"})
    assert second.status_code == 200
    assert second.json()["created"] is False
    assert second.json()["nvs_base64"] == body["nvs_base64"]

    registered = client.get(f"/api/v2/devices/{device_id}/bootstrap/factory-nvs", headers=headers).json()
    assert registered["nvs_base64"] == body["nvs_base64"]

    invalid = client.post("/api/v2/devices/bootstrap/provision", headers=headers, json={"mac": "28:84:85:55:05"})
    assert invalid.status_code == 400


def test_provision_nilan_uses_last_three_mac_bytes_like_firmware(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ZMART_EDGE_FACTORY_PAIRING_KEY", "test-factory-pairing-key-with-at-least-32-bytes")
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    response = client.post(
        "/api/v2/devices/bootstrap/provision",
        headers=headers,
        json={"mac": "28:84:85:55:05:e8", "device_family": "nilan"},
    )
    assert response.status_code == 200
    assert response.json()["device_id"] == "zmartify-hvac-nilan-5505e8"
