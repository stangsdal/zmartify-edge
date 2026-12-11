from __future__ import annotations

import uuid
from pathlib import Path

from fastapi.testclient import TestClient
from app.db import get_connection
from app.geocoding import GeocodedLocation
from app.weather_telemetry import WeatherTelemetryCollector


def _client(monkeypatch, tmp_path: Path):
    db_path = tmp_path / "domain_model.sqlite"
    monkeypatch.setenv("ZMART_EDGE_DB_PATH", str(db_path))
    monkeypatch.setenv("ZMART_EDGE_APPLY_MQTT_COMMANDS", "0")
    monkeypatch.setenv("ZMART_EDGE_DRY_RUN_ACL_WRITE", "1")
    monkeypatch.setenv("ZMART_EDGE_ENABLE_EMERGENCY_TOKEN", "1")
    monkeypatch.setenv("ADMIN_API_TOKEN", "emergency-token")

    from app.db import initialize_database
    from app.auth import ensure_bootstrap_owner

    initialize_database()
    ensure_bootstrap_owner()

    from main import app

    return TestClient(app)


def _grant_site_membership(user_id: int, site_id: int, role: str) -> None:
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO site_memberships(uuid, user_id, site_id, role) VALUES (?, ?, ?, ?)",
            (str(uuid.uuid4()), user_id, site_id, role),
        )
        conn.commit()


def _seed_domain_site_device(client: TestClient, headers: dict[str, str], device_id: str) -> str:
    domain = client.post("/domains", headers=headers, json={"slug": f"domain-{device_id[-4:]}", "name": "House"})
    assert domain.status_code == 201
    domain_id = domain.json()["id"]

    site = client.post(f"/domains/{domain_id}/sites", headers=headers, json={"slug": f"site-{device_id[-4:]}", "name": "Main"})
    assert site.status_code == 201
    site_id = site.json()["id"]

    create = client.post(
        "/devices",
        headers=headers,
        json={
            "device_id": device_id,
            "display_name": "Gateway",
            "mac": "AA:BB:CC:DD:EE:FF",
            "firmware_version": "0.1.2",
        },
    )
    assert create.status_code == 201

    assign = client.post(f"/devices/{device_id}/assign-site", headers=headers, json={"site_id": site_id})
    assert assign.status_code == 200
    return device_id


def test_site_address_lookup_and_coordinates(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}
    monkeypatch.setattr(
        "app.router_domains_sites.geocode_address",
        lambda address: GeocodedLocation("Radhuspladsen 1, 1550 Copenhagen", 55.6759, 12.5683),
    )

    lookup = client.post("/sites/geocode", headers=headers, json={"address": "Radhuspladsen 1"})

    assert lookup.status_code == 200
    assert lookup.json() == {
        "address": "Radhuspladsen 1, 1550 Copenhagen",
        "latitude": 55.6759,
        "longitude": 12.5683,
    }

    domain = client.post("/domains", headers=headers, json={"slug": "weather", "name": "Weather"})
    site = client.post(
        f"/domains/{domain.json()['id']}/sites",
        headers=headers,
        json={"slug": "home", "name": "Home", **lookup.json()},
    )
    assert site.status_code == 201
    assert site.json()["latitude"] == 55.6759
    assert site.json()["longitude"] == 12.5683

    mobile_site = client.get(f"/mobile/sites/{site.json()['uuid']}", headers=headers)
    assert mobile_site.status_code == 200
    assert mobile_site.json()["latitude"] == 55.6759
    assert mobile_site.json()["longitude"] == 12.5683

    partial_coordinates = client.put(
        f"/sites/{site.json()['id']}",
        headers=headers,
        json={"name": "Home", "address": "Radhuspladsen 1", "latitude": 55.6759},
    )
    assert partial_coordinates.status_code == 422

    collector = WeatherTelemetryCollector(
        weather_fetcher=lambda latitude, longitude: {
            "current": {"time": "2026-09-26T12:00", "temperature_2m": 12.5},
            "hourly": {"time": []},
        },
    )
    assert collector.collect_weather_once() == 1

    weather = client.get(f"/mobile/sites/{site.json()['uuid']}/weather", headers=headers)
    assert weather.status_code == 200
    assert weather.json()["current"]["temperature_c"] == 12.5


def test_zone_metadata_and_mobile_shape(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    domain = client.post("/domains", headers=headers, json={"slug": "house", "name": "House"})
    assert domain.status_code == 201
    domain_id = domain.json()["id"]

    site = client.post(f"/domains/{domain_id}/sites", headers=headers, json={"slug": "main", "name": "Main", "address": "1 Main Street"})
    assert site.status_code == 201
    site_id = site.json()["id"]
    assert site.json()["address"] == "1 Main Street"

    update_site = client.put(f"/sites/{site_id}", headers=headers, json={"name": "Garden", "address": "2 Garden Lane"})
    assert update_site.status_code == 200
    assert update_site.json()["name"] == "Garden"
    assert update_site.json()["address"] == "2 Garden Lane"

    device = client.post(
        "/devices",
        headers=headers,
        json={
            "device_id": "hvac-gateway-aabbcc",
            "display_name": "Gateway",
            "mac": "AA:BB:CC:DD:EE:FF",
            "firmware_version": "0.1.2",
        },
    )
    assert device.status_code == 201

    assign = client.post("/devices/hvac-gateway-aabbcc/assign-site", headers=headers, json={"site_id": site_id})
    assert assign.status_code == 200

    mobile_site = client.get(f"/mobile/sites/{update_site.json()['uuid']}", headers=headers)
    assert mobile_site.status_code == 200
    assert mobile_site.json()["site_address"] == "2 Garden Lane"

    zones = client.get("/devices/hvac-gateway-aabbcc/zones", headers=headers)
    assert zones.status_code == 200
    assert len(zones.json()) >= 3

    rename = client.post(
        "/devices/hvac-gateway-aabbcc/zones/1/rename",
        headers=headers,
        json={"name": "Living Room"},
    )
    assert rename.status_code == 200
    assert rename.json()["name"] == "Living Room"

    meta = client.post(
        "/devices/hvac-gateway-aabbcc/zones/1/metadata",
        headers=headers,
        json={"icon": "sofa", "floor": "Ground Floor", "area_m2": 28.5},
    )
    assert meta.status_code == 200
    assert meta.json()["icon"] == "sofa"

    mobile_device = client.get("/mobile/devices/hvac-gateway-aabbcc", headers=headers)
    assert mobile_device.status_code == 200
    assert mobile_device.json()["zones"][0]["name"] == "Living Room"
    assert mobile_device.json()["zones"][0]["zone_key"] == "zone-1"


def test_mobile_site_zones_excludes_non_hvac_devices(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    device_id = _seed_domain_site_device(client, headers, "hvac-gateway-zones01")
    with get_connection() as conn:
        site_id = conn.execute("SELECT site_id FROM devices WHERE device_id = ?", (device_id,)).fetchone()["site_id"]
        conn.execute(
            """
            INSERT INTO devices(uuid, device_id, display_name, device_type, integration_mode, site_id)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("irrigation-device-uuid", "zmartify-irrigation-zones01", "Irrigation", "irrigation_controller", "mqtt", site_id),
        )
        conn.commit()
        site = conn.execute("SELECT uuid FROM sites WHERE id = ?", (site_id,)).fetchone()

    response = client.get(f"/mobile/sites/{site['uuid']}/zones", headers=headers)

    assert response.status_code == 200
    assert [device["device_id"] for device in response.json()["devices"]] == [device_id]


def test_mobile_site_zones_excludes_uninitialized_hvac_devices(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    active_device_id = _seed_domain_site_device(client, headers, "hvac-gateway-active01")
    with get_connection() as conn:
        site_id = conn.execute("SELECT site_id FROM devices WHERE device_id = ?", (active_device_id,)).fetchone()["site_id"]
        active_pk = conn.execute("SELECT id FROM devices WHERE device_id = ?", (active_device_id,)).fetchone()["id"]
        conn.execute(
            "INSERT INTO zone_state(device_id, zone_id, current_temperature, target_temperature) VALUES (?, ?, ?, ?)",
            (active_pk, 1, 21.5, 22.0),
        )
        conn.commit()

    historical = client.post(
        "/devices",
        headers=headers,
        json={
            "device_id": "hvac-gateway-historical01",
            "display_name": "Historical gateway",
            "mac": "11:22:33:44:55:66",
            "firmware_version": "0.1.0",
        },
    )
    assert historical.status_code == 201
    assert client.post(
        "/devices/hvac-gateway-historical01/assign-site",
        headers=headers,
        json={"site_id": site_id},
    ).status_code == 200

    site = conn.execute("SELECT uuid FROM sites WHERE id = ?", (site_id,)).fetchone()
    response = client.get(f"/mobile/sites/{site['uuid']}/zones", headers=headers)

    assert response.status_code == 200
    assert [device["device_id"] for device in response.json()["devices"]] == [active_device_id]


def test_mobile_site_zones_excludes_nilan_but_site_detail_keeps_device(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    active_device_id = _seed_domain_site_device(client, headers, "hvac-gateway-ahc01")
    with get_connection() as conn:
        site_id = conn.execute("SELECT site_id FROM devices WHERE device_id = ?", (active_device_id,)).fetchone()["site_id"]

    nilan = client.post(
        "/devices",
        headers=headers,
        json={
            "device_id": "zmartify-hvac-nilan-test01",
            "display_name": "Nilan Comfort 302",
            "mac": "22:33:44:55:66:77",
            "firmware_version": "0.1.0",
        },
    )
    assert nilan.status_code == 201
    assert client.post(
        "/devices/zmartify-hvac-nilan-test01/assign-site",
        headers=headers,
        json={"site_id": site_id},
    ).status_code == 200

    with get_connection() as conn:
        site = conn.execute("SELECT uuid FROM sites WHERE id = ?", (site_id,)).fetchone()

    zones = client.get(f"/mobile/sites/{site['uuid']}/zones", headers=headers)
    assert zones.status_code == 200
    assert [device["device_id"] for device in zones.json()["devices"]] == [active_device_id]

    detail = client.get(f"/mobile/sites/{site['uuid']}", headers=headers)
    assert detail.status_code == 200
    assert {device["device_id"] for device in detail.json()["devices"]} == {
        active_device_id,
        "zmartify-hvac-nilan-test01",
    }


def test_mobile_setpoint_updates_twin_and_events(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    domain = client.post("/domains", headers=headers, json={"slug": "house", "name": "House"})
    domain_id = domain.json()["id"]
    site = client.post(f"/domains/{domain_id}/sites", headers=headers, json={"slug": "main", "name": "Main"})
    site_id = site.json()["id"]

    client.post(
        "/devices",
        headers=headers,
        json={
            "device_id": "hvac-gateway-ddaacc",
            "display_name": "Gateway 2",
            "mac": "DD:AA:CC:00:11:22",
            "firmware_version": "0.1.2",
        },
    )
    client.post("/devices/hvac-gateway-ddaacc/assign-site", headers=headers, json={"site_id": site_id})

    zones = client.get("/devices/hvac-gateway-ddaacc/zones", headers=headers).json()
    zone_ref = zones[0]["zone_uuid"]

    setpoint = client.post(
        f"/mobile/zones/{zone_ref}/setpoint",
        headers=headers,
        json={"target_temperature_c": 22.5},
    )
    assert setpoint.status_code == 200
    assert setpoint.json()["zone"]["target_temperature_c"] == 22.5

    events = client.get("/events/recent", headers=headers)
    assert events.status_code == 200
    assert any(evt["event_type"] == "zone_setpoint_changed" for evt in events.json())

    notifs = client.get("/mobile/notifications", headers=headers)
    assert notifs.status_code == 200
    assert isinstance(notifs.json(), list)


def test_mobile_setpoint_forwarded_stays_pending_until_feedback(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ZMART_EDGE_FORWARD_SETPOINT_TO_MQTT", "1")
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    device_id = _seed_domain_site_device(client, headers, "hvac-gateway-pend01")
    zone_ref = client.get(f"/devices/{device_id}/zones", headers=headers).json()[0]["zone_uuid"]

    # Seed the controller's currently applied target.
    ingest = client.post(
        f"/devices/{device_id}/ingest/twin",
        headers=headers,
        json={
            "source": "firmware_periodic",
            "online": True,
            "mqtt_connected": True,
            "zones": [{"zone_id": 1, "current_temperature_c": 20.0, "target_temperature_c": 21.0}],
        },
    )
    assert ingest.status_code == 200

    import main

    monkeypatch.setattr(main, "publish_setpoint_command", lambda *_args, **_kwargs: None)

    setpoint = client.post(
        f"/mobile/zones/{zone_ref}/setpoint",
        headers=headers,
        json={"target_temperature_c": 22.5},
    )
    assert setpoint.status_code == 200
    assert setpoint.json()["command_state"] == "pending_device_feedback"
    assert setpoint.json()["pending"] is True
    assert isinstance(setpoint.json()["command_id"], str)
    assert setpoint.json()["command_id"].startswith("sp-")
    assert setpoint.json()["target_temperature_c"] == 22.5
    assert setpoint.json()["zone"]["target_temperature_c"] == 22.5
    command_id = setpoint.json()["command_id"]

    feedback_ingest = client.post(
        f"/devices/{device_id}/ingest/twin",
        headers=headers,
        json={
            "source": "firmware_periodic",
            "online": True,
            "mqtt_connected": True,
            "zones": [{"zone_id": 1, "current_temperature_c": 20.2, "target_temperature_c": 22.5}],
        },
    )
    assert feedback_ingest.status_code == 200
    assert feedback_ingest.json()["setpoint_feedback_events"] >= 1

    current_zone = client.get(f"/mobile/devices/{device_id}", headers=headers).json()["zones"][0]
    assert current_zone["target_temperature_c"] == 22.5

    events = client.get("/events/recent", headers=headers)
    assert events.status_code == 200
    feedback_events = [evt for evt in events.json() if evt["event_type"] == "zone_setpoint_feedback_received"]
    assert len(feedback_events) >= 1
    assert any(evt["payload"].get("command_id") == command_id for evt in feedback_events)


def test_accepted_setpoint_outcome_keeps_optimistic_target_until_twin_confirmation(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ZMART_EDGE_FORWARD_SETPOINT_TO_MQTT", "1")
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}
    device_id = _seed_domain_site_device(client, headers, "hvac-gateway-accepted01")
    zone_ref = client.get(f"/devices/{device_id}/zones", headers=headers).json()[0]["zone_uuid"]

    client.post(
        f"/devices/{device_id}/ingest/twin",
        headers=headers,
        json={"source": "firmware_periodic", "zones": [{"zone_id": 1, "target_temperature_c": 10.5}]},
    )

    import main

    monkeypatch.setattr(main, "publish_setpoint_command", lambda *_args, **_kwargs: None)
    pending = client.post(
        f"/mobile/zones/{zone_ref}/setpoint",
        headers=headers,
        json={"target_temperature_c": 21.0},
    )
    assert pending.status_code == 200
    command_id = pending.json()["command_id"]

    accepted = client.post(
        f"/api/v2/devices/{device_id}/ingest/mqtt/hvac/zones/1/setpoint-outcome",
        headers=headers,
        json={
            "schema_version": "2.0",
            "command_id": command_id,
            "result": "accepted",
            "source_timestamp": "2026-08-25T19:00:00Z",
            "requested_target_temperature_c": 21.0,
            "confirmed_target_temperature_c": 10.5,
        },
    )
    assert accepted.status_code == 200

    awaiting_twin = client.get(f"/mobile/devices/{device_id}", headers=headers).json()["zones"][0]
    assert awaiting_twin["target_temperature_c"] == 21.0
    assert awaiting_twin["setpoint_pending"] is True
    assert awaiting_twin["setpoint_command_state"] == "pending_device_feedback"

    with get_connection() as conn:
        conn.execute(
            "UPDATE event_log SET created_at = ? WHERE event_type = 'zone_setpoint_changed' AND zone_id = 1",
            ("2020-01-01T00:00:00+00:00",),
        )
        conn.commit()

    accepted_past_timeout = client.get(f"/mobile/devices/{device_id}", headers=headers).json()["zones"][0]
    assert accepted_past_timeout["target_temperature_c"] == 21.0
    assert accepted_past_timeout["setpoint_pending"] is True
    assert accepted_past_timeout["setpoint_command_state"] == "pending_device_feedback"

    with get_connection() as conn:
        conn.execute(
            "DELETE FROM event_log WHERE event_type = 'setpoint_command_outcome_received' AND device_id = (SELECT id FROM devices WHERE device_id = ?)",
            (device_id,),
        )
        conn.commit()

    confirmed_twin = client.post(
        f"/devices/{device_id}/ingest/twin",
        headers=headers,
        json={"source": "firmware_periodic", "zones": [{"zone_id": 1, "target_temperature_c": 21.0}]},
    )
    assert confirmed_twin.status_code == 200

    confirmed = client.get(f"/mobile/devices/{device_id}", headers=headers).json()["zones"][0]
    assert confirmed["target_temperature_c"] == 21.0
    assert confirmed["setpoint_pending"] is False
    assert confirmed["setpoint_command_state"] == "confirmed"


def test_profile_setpoint_outcome_confirms_without_replacing_active_target(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ZMART_EDGE_FORWARD_SETPOINT_TO_MQTT", "1")
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}
    device_id = _seed_domain_site_device(client, headers, "hvac-gateway-profile01")
    zone_ref = client.get(f"/devices/{device_id}/zones", headers=headers).json()[0]["zone_uuid"]

    client.post(
        f"/devices/{device_id}/ingest/twin",
        headers=headers,
        json={"source": "firmware_periodic", "zones": [{"zone_id": 1, "target_temperature_c": 21.0}]},
    )

    import main

    monkeypatch.setattr(main, "publish_setpoint_command", lambda *_args, **_kwargs: None)
    pending = client.post(
        f"/mobile/zones/{zone_ref}/setpoint",
        headers=headers,
        json={"target_temperature_c": 19.0, "setpoint_mode": 2},
    )
    assert pending.status_code == 200
    command_id = pending.json()["command_id"]

    confirmed = client.post(
        f"/api/v2/devices/{device_id}/ingest/mqtt/hvac/zones/1/setpoint-outcome",
        headers=headers,
        json={
            "schema_version": "2.0",
            "command_id": command_id,
            "result": "confirmed",
            "source_timestamp": "2026-08-25T19:00:00Z",
            "requested_target_temperature_c": 19.0,
            "confirmed_target_temperature_c": 21.0,
            "confirmation_scope": "profile",
        },
    )
    assert confirmed.status_code == 200

    zone = client.get(f"/mobile/devices/{device_id}", headers=headers).json()["zones"][0]
    assert zone["target_temperature_c"] == 21.0
    assert zone["setpoint_pending"] is False
    assert zone["setpoint_command_state"] == "confirmed"


def test_mobile_setpoint_records_pending_command_before_publish(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ZMART_EDGE_FORWARD_SETPOINT_TO_MQTT", "1")
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}
    device_id = _seed_domain_site_device(client, headers, "hvac-gateway-race01")
    zone_ref = client.get(f"/devices/{device_id}/zones", headers=headers).json()[0]["zone_uuid"]

    import main

    published_command_ids = []

    def _publish(_device_id, _zone_id, _target_temperature_c, *, command_id):
        with get_connection() as conn:
            row = conn.execute(
                "SELECT payload_json FROM event_log WHERE event_type = 'zone_setpoint_changed' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        assert row is not None
        assert f'"command_id":"{command_id}"' in row["payload_json"]
        published_command_ids.append(command_id)

    monkeypatch.setattr(main, "publish_setpoint_command", _publish)

    response = client.post(
        f"/mobile/zones/{zone_ref}/setpoint",
        headers=headers,
        json={"target_temperature_c": 22.5},
    )

    assert response.status_code == 200
    assert published_command_ids == [response.json()["command_id"]]


def test_contract_enforce_rejects_invalid_twin_timestamp(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ZMART_EDGE_CONTRACT_VALIDATION_MODE", "enforce")
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    device_id = _seed_domain_site_device(client, headers, "hvac-gateway-enf001")

    ingest = client.post(
        f"/devices/{device_id}/ingest/twin",
        headers=headers,
        json={
            "source": "firmware_periodic",
            "source_timestamp": "not-a-date",
            "zones": [{"zone_id": 1, "target_temperature_c": 21.0}],
        },
    )

    assert ingest.status_code == 400
    assert "validation failed" in str(ingest.json().get("detail", "")).lower()


def test_events_filtering_by_type_and_device(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    device_id = _seed_domain_site_device(client, headers, "hvac-gateway-ffeedd")
    zone_ref = client.get(f"/devices/{device_id}/zones", headers=headers).json()[0]["zone_uuid"]

    # Generate two setpoint-change events plus one metadata event.
    sp1 = client.post(f"/mobile/zones/{zone_ref}/setpoint", headers=headers, json={"target_temperature_c": 20.0})
    assert sp1.status_code == 200
    sp2 = client.post(f"/mobile/zones/{zone_ref}/setpoint", headers=headers, json={"target_temperature_c": 21.0})
    assert sp2.status_code == 200
    rename = client.post(f"/devices/{device_id}/zones/1/rename", headers=headers, json={"name": "Hall"})
    assert rename.status_code == 200

    filtered = client.get("/events/recent", headers=headers, params={"event_type": "zone_setpoint_changed"})
    assert filtered.status_code == 200
    assert len(filtered.json()) >= 2
    assert all(evt["event_type"] == "zone_setpoint_changed" for evt in filtered.json())

    device_filtered = client.get(
        f"/events/device/{device_id}",
        headers=headers,
        params={"event_type": "zone_setpoint_changed"},
    )
    assert device_filtered.status_code == 200
    assert len(device_filtered.json()) >= 2
    assert all(evt["event_type"] == "zone_setpoint_changed" for evt in device_filtered.json())


def test_notification_read_and_read_all(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    emergency = {"Authorization": "Bearer emergency-token"}

    created_user = client.post(
        "/users",
        headers=emergency,
        json={
            "username": "mobileviewer",
            "display_name": "Mobile Viewer",
            "password": "VeryStrongPass123!",
            "roles": [],
        },
    )
    assert created_user.status_code == 201

    login = client.post("/auth/login", json={"username": "mobileviewer", "password": "VeryStrongPass123!"})
    assert login.status_code == 200
    bearer = {"Authorization": f"Bearer {login.json()['access_token']}"}

    device_id = _seed_domain_site_device(client, emergency, "hvac-gateway-112233")
    zone_ref = client.get(f"/devices/{device_id}/zones", headers=emergency).json()[0]["zone_uuid"]

    # Generate notification-eligible event types.
    first = client.post(f"/mobile/zones/{zone_ref}/setpoint", headers=emergency, json={"target_temperature_c": 23.0})
    assert first.status_code == 200
    second = client.post(f"/mobile/zones/{zone_ref}/setpoint", headers=emergency, json={"target_temperature_c": 24.0})
    assert second.status_code == 200

    notifications = client.get("/mobile/notifications", headers=bearer)
    assert notifications.status_code == 200
    assert len(notifications.json()) >= 2

    unread = client.get("/mobile/notifications", headers=bearer, params={"unread_only": True})
    assert unread.status_code == 200
    assert len(unread.json()) >= 2
    first_notification_id = unread.json()[0]["notification_id"]

    mark_one = client.post(f"/mobile/notifications/{first_notification_id}/read", headers=bearer)
    assert mark_one.status_code == 200
    assert mark_one.json()["read"] is True

    unread_after_one = client.get("/mobile/notifications", headers=bearer, params={"unread_only": True})
    assert unread_after_one.status_code == 200
    assert len(unread_after_one.json()) >= 1

    mark_all = client.post("/mobile/notifications/read-all", headers=bearer)
    assert mark_all.status_code == 200
    assert mark_all.json()["updated"] >= 1

    unread_after_all = client.get("/mobile/notifications", headers=bearer, params={"unread_only": True})
    assert unread_after_all.status_code == 200
    assert unread_after_all.json() == []


def test_channel_metadata_state_and_mobile_shape(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    device_id = _seed_domain_site_device(client, headers, "hvac-gateway-aa3311")

    channels = client.get(f"/devices/{device_id}/channels", headers=headers)
    assert channels.status_code == 200
    assert len(channels.json()) >= 8

    set_meta = client.post(
        f"/devices/{device_id}/channels/1/metadata",
        headers=headers,
        json={"name": "Pump", "icon": "pump", "sort_order": 1},
    )
    assert set_meta.status_code == 200
    assert set_meta.json()["name"] == "Pump"
    assert set_meta.json()["icon"] == "pump"

    set_state = client.post(
        f"/devices/{device_id}/channels/1/state",
        headers=headers,
        json={"active": True, "fault": None},
    )
    assert set_state.status_code == 200
    assert set_state.json()["active"] is True

    mobile_channels = client.get(f"/mobile/devices/{device_id}/channels", headers=headers)
    assert mobile_channels.status_code == 200
    assert len(mobile_channels.json()["channels"]) >= 8
    assert mobile_channels.json()["channels"][0]["name"] == "Pump"

    mobile_device = client.get(f"/mobile/devices/{device_id}", headers=headers)
    assert mobile_device.status_code == 200
    assert "channels" in mobile_device.json()
    assert len(mobile_device.json()["channels"]) >= 8


def test_channel_zone_links_and_twin_ingest(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    device_id = _seed_domain_site_device(client, headers, "hvac-gateway-445566")

    links = client.post(
        f"/devices/{device_id}/channels/1/link-zones",
        headers=headers,
        json={"zone_ids": [1, 2]},
    )
    assert links.status_code == 200
    assert links.json()["linked_zone_ids"] == [1, 2]

    ingest = client.post(
        f"/devices/{device_id}/ingest/twin",
        headers=headers,
        json={
            "source": "device_push",
            "online": True,
            "mqtt_connected": True,
            "zones": [
                {
                    "zone_id": 1,
                    "name": "Living Room [1,2]",
                    "current_temperature_c": 21.2,
                    "target_temperature_c": 22.0,
                    "active": True,
                },
                {"zone_id": 2, "current_temperature_c": 20.1, "target_temperature_c": 21.0, "active": False},
            ],
            "channels": [
                {"channel_id": 1, "active": True},
                {"channel_id": 2, "active": False, "fault": "stuck"},
            ],
        },
    )
    assert ingest.status_code == 200
    body = ingest.json()
    assert body["applied"] is True
    assert body["skip_reason"] is None
    assert body["zone_updates"] == 2
    assert body["channel_updates"] == 2

    zone1 = client.get(f"/devices/{device_id}/zones/1", headers=headers)
    assert zone1.status_code == 200
    assert zone1.json()["current_temperature_c"] == 21.2
    assert zone1.json()["target_temperature_c"] == 22.0
    assert zone1.json()["demand"] is True
    assert zone1.json()["zone_key"] == "zone-1"
    assert zone1.json()["name"] == "zone-1"

    channel1 = client.get(f"/devices/{device_id}/channels/1", headers=headers)
    assert channel1.status_code == 200
    assert channel1.json()["active"] is True
    assert channel1.json()["linked_zone_ids"] == [1, 2]

    mobile = client.get(f"/mobile/devices/{device_id}", headers=headers)
    assert mobile.status_code == 200
    assert mobile.json()["channels"][0]["linked_zone_ids"] == [1, 2]


def test_older_twin_snapshot_cannot_overwrite_newer_setpoint(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}
    device_id = _seed_domain_site_device(client, headers, "hvac-gateway-aabbcc")

    newer = client.post(
        f"/devices/{device_id}/ingest/twin",
        headers=headers,
        json={
            "source": "firmware_periodic",
            "source_timestamp": "2026-09-06T17:35:00Z",
            "online": True,
            "zones": [{"zone_id": 4, "target_temperature_c": 16.0}],
        },
    )
    assert newer.status_code == 200
    assert newer.json()["applied"] is True

    older = client.post(
        f"/devices/{device_id}/ingest/twin",
        headers=headers,
        json={
            "source": "firmware_periodic",
            "source_timestamp": "2026-09-06T17:31:00Z",
            "online": True,
            "zones": [{"zone_id": 4, "target_temperature_c": 18.0}],
        },
    )
    assert older.status_code == 200
    assert older.json()["applied"] is False
    assert older.json()["skip_reason"] == "stale_source_timestamp"

    zone = client.get(f"/devices/{device_id}/zones/4", headers=headers)
    assert zone.status_code == 200
    assert zone.json()["target_temperature_c"] == 16.0


def test_ingest_dedup_and_rate_limit(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ZMART_EDGE_INGEST_MIN_INTERVAL_MS", "999999")
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    device_id = _seed_domain_site_device(client, headers, "hvac-gateway-123abc")

    first = client.post(
        f"/devices/{device_id}/ingest/twin",
        headers=headers,
        json={
            "source": "firmware_periodic",
            "online": True,
            "zones": [{"zone_id": 1, "current_temperature_c": 21.0}],
        },
    )
    assert first.status_code == 200
    assert first.json()["applied"] is True
    assert first.json()["skip_reason"] is None

    second = client.post(
        f"/devices/{device_id}/ingest/twin",
        headers=headers,
        json={
            "source": "firmware_periodic",
            "online": True,
            "zones": [{"zone_id": 1, "current_temperature_c": 21.0}],
        },
    )
    assert second.status_code == 200
    assert second.json()["applied"] is False
    assert second.json()["skip_reason"] == "rate_limited"


def test_mobile_device_freshness_endpoint(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    device_id = _seed_domain_site_device(client, headers, "hvac-gateway-fresh01")

    ingest = client.post(
        f"/devices/{device_id}/ingest/twin",
        headers=headers,
        json={
            "source": "firmware_periodic",
            "online": True,
            "mqtt_connected": True,
            "zones": [{"zone_id": 1, "current_temperature_c": 20.4, "target_temperature_c": 21.0}],
            "channels": [{"channel_id": 1, "active": True}],
        },
    )
    assert ingest.status_code == 200

    freshness = client.get(f"/mobile/devices/{device_id}/freshness", headers=headers)
    assert freshness.status_code == 200
    body = freshness.json()
    assert body["device_id"] == device_id
    assert body["device"]["freshness_age_ms"] is not None
    assert any(zone["zone_id"] == 1 and zone["freshness_age_ms"] is not None for zone in body["zones"])
    assert any(channel["channel_id"] == 1 and channel["freshness_age_ms"] is not None for channel in body["channels"])


def test_mobile_api_hides_internal_database_ids(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    device_id = _seed_domain_site_device(client, headers, "hvac-gateway-bnd001")
    zone_ref = client.get(f"/devices/{device_id}/zones", headers=headers).json()[0]["zone_uuid"]

    setpoint = client.post(
        f"/mobile/zones/{zone_ref}/setpoint",
        headers=headers,
        json={"target_temperature_c": 22.0},
    )
    assert setpoint.status_code == 200

    mobile_device = client.get(f"/mobile/devices/{device_id}", headers=headers)
    assert mobile_device.status_code == 200
    site_id = mobile_device.json()["site"]["site_id"]

    mobile_site = client.get(f"/mobile/sites/{site_id}", headers=headers)
    assert mobile_site.status_code == 200
    assert mobile_site.json()["devices"][0]["device_type"] == "hvac_ahc9000"
    assert mobile_site.json()["devices"][0]["integration_mode"] == "mqtt"

    site_devices = client.get(f"/mobile/sites/{site_id}/devices", headers=headers)
    assert site_devices.status_code == 200
    assert isinstance(site_devices.json()["site_id"], str)
    assert site_devices.json()["devices"][0]["device_type"] == "hvac_ahc9000"
    assert site_devices.json()["devices"][0]["integration_mode"] == "mqtt"

    assert isinstance(mobile_device.json()["site"]["site_id"], str)

    mobile_events = client.get("/mobile/events", headers=headers)
    assert mobile_events.status_code == 200
    assert len(mobile_events.json()["events"]) >= 1
    sample = mobile_events.json()["events"][0]
    assert "id" not in sample
    assert "domain_id" not in sample
    assert "site_id" not in sample


def test_mobile_viewer_site_scope_restricts_visible_properties(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    emergency = {"Authorization": "Bearer emergency-token"}

    domain = client.post("/domains", headers=emergency, json={"slug": "scope-house", "name": "Scope House"})
    assert domain.status_code == 201
    domain_id = domain.json()["id"]

    site_a = client.post(f"/domains/{domain_id}/sites", headers=emergency, json={"slug": "site-a", "name": "Site A"})
    assert site_a.status_code == 201
    site_a_id = site_a.json()["id"]

    site_b = client.post(f"/domains/{domain_id}/sites", headers=emergency, json={"slug": "site-b", "name": "Site B"})
    assert site_b.status_code == 201
    site_b_id = site_b.json()["id"]

    user = client.post(
        "/users",
        headers=emergency,
        json={
            "username": "peter",
            "display_name": "Peter Viewer",
            "password": "VeryStrongPass123!",
            "roles": [],
        },
    )
    assert user.status_code == 201

    _grant_site_membership(user.json()["id"], site_b_id, "viewer")

    login = client.post("/auth/login", json={"username": "peter", "password": "VeryStrongPass123!"})
    assert login.status_code == 200
    bearer = {"Authorization": f"Bearer {login.json()['access_token']}"}

    mobile_sites = client.get("/mobile/sites", headers=bearer)
    assert mobile_sites.status_code == 200
    assert len(mobile_sites.json()["sites"]) == 1
    assert mobile_sites.json()["sites"][0]["site_slug"] == "site-b"

    blocked = client.get("/mobile/sites/site-a", headers=bearer)
    assert blocked.status_code == 404


def test_mobile_viewer_without_site_assignments_sees_no_properties(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    emergency = {"Authorization": "Bearer emergency-token"}

    domain = client.post("/domains", headers=emergency, json={"slug": "house-empty", "name": "House Empty"})
    assert domain.status_code == 201
    domain_id = domain.json()["id"]

    site = client.post(f"/domains/{domain_id}/sites", headers=emergency, json={"slug": "site-empty", "name": "Site Empty"})
    assert site.status_code == 201

    user = client.post(
        "/users",
        headers=emergency,
        json={
            "username": "viewer-no-sites",
            "display_name": "Viewer No Sites",
            "password": "VeryStrongPass123!",
            "roles": [],
        },
    )
    assert user.status_code == 201

    login = client.post("/auth/login", json={"username": "viewer-no-sites", "password": "VeryStrongPass123!"})
    assert login.status_code == 200
    bearer = {"Authorization": f"Bearer {login.json()['access_token']}"}

    sites = client.get("/mobile/sites", headers=bearer)
    assert sites.status_code == 200
    assert sites.json()["sites"] == []

    domains = client.get("/mobile/domains", headers=bearer)
    assert domains.status_code == 200
    assert domains.json()["domains"] == []

    detail = client.get("/mobile/sites/site-empty", headers=bearer)
    assert detail.status_code == 404


def test_mobile_site_owner_sees_assigned_property(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    emergency = {"Authorization": "Bearer emergency-token"}

    domain = client.post("/domains", headers=emergency, json={"slug": "house-owner", "name": "House Owner"})
    assert domain.status_code == 201
    domain_id = domain.json()["id"]

    site = client.post(f"/domains/{domain_id}/sites", headers=emergency, json={"slug": "site-owner", "name": "Site Owner"})
    assert site.status_code == 201
    site_id = site.json()["id"]

    user = client.post(
        "/users",
        headers=emergency,
        json={
            "username": "site-owner",
            "display_name": "Site Owner",
            "password": "VeryStrongPass123!",
            "roles": [],
        },
    )
    assert user.status_code == 201
    _grant_site_membership(user.json()["id"], site_id, "owner")

    login = client.post("/auth/login", json={"username": "site-owner", "password": "VeryStrongPass123!"})
    assert login.status_code == 200
    bearer = {"Authorization": f"Bearer {login.json()['access_token']}"}

    sites = client.get("/mobile/sites", headers=bearer)
    assert sites.status_code == 200
    assert [item["site_slug"] for item in sites.json()["sites"]] == ["site-owner"]

    detail = client.get("/mobile/sites/site-owner", headers=bearer)
    assert detail.status_code == 200
    assert detail.json()["site_slug"] == "site-owner"


def test_legacy_devices_list_scoped_to_site_owner(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    emergency = {"Authorization": "Bearer emergency-token"}

    domain = client.post("/domains", headers=emergency, json={"slug": "devlist-house", "name": "Devlist House"})
    assert domain.status_code == 201
    domain_id = domain.json()["id"]
    site_ids = {}
    for slug in ("site-mine", "site-other"):
        site = client.post(f"/domains/{domain_id}/sites", headers=emergency, json={"slug": slug, "name": slug})
        assert site.status_code == 201
        site_ids[slug] = site.json()["id"]

    for device_id, slug in (("ctrl-mine", "site-mine"), ("ctrl-other", "site-other")):
        create = client.post(
            "/devices",
            headers=emergency,
            json={"device_id": device_id, "display_name": device_id, "mac": f"AA:BB:CC:DD:EE:{device_id[-2:].upper()}", "firmware_version": "0.1.2"},
        )
        assert create.status_code == 201
        assign = client.post(f"/devices/{device_id}/assign-site", headers=emergency, json={"site_id": site_ids[slug]})
        assert assign.status_code == 200

    user = client.post(
        "/users",
        headers=emergency,
        json={"username": "devlist-owner", "display_name": "Devlist Owner", "password": "VeryStrongPass123!", "roles": []},
    )
    assert user.status_code == 201
    _grant_site_membership(user.json()["id"], site_ids["site-mine"], "owner")

    login = client.post("/auth/login", json={"username": "devlist-owner", "password": "VeryStrongPass123!"})
    assert login.status_code == 200
    owner_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    owner_devices = client.get("/devices", headers=owner_headers)
    assert owner_devices.status_code == 200
    assert [item["device_id"] for item in owner_devices.json()] == ["ctrl-mine"]

    admin_devices = client.get("/devices", headers=emergency)
    assert admin_devices.status_code == 200
    assert {item["device_id"] for item in admin_devices.json()} >= {"ctrl-mine", "ctrl-other"}


def test_mobile_site_user_can_change_setpoint(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    emergency = {"Authorization": "Bearer emergency-token"}

    domain = client.post("/domains", headers=emergency, json={"slug": "house-viewer-sp", "name": "House Viewer SP"})
    assert domain.status_code == 201
    domain_id = domain.json()["id"]

    site = client.post(f"/domains/{domain_id}/sites", headers=emergency, json={"slug": "site-viewer-sp", "name": "Site Viewer SP"})
    assert site.status_code == 201
    site_id = site.json()["id"]

    device_id = "hvac-gateway-vsp001"
    create = client.post(
        "/devices",
        headers=emergency,
        json={
            "device_id": device_id,
            "display_name": "Viewer Device",
            "mac": "AA:00:00:00:00:01",
            "firmware_version": "0.1.2",
        },
    )
    assert create.status_code == 201
    assign = client.post(f"/devices/{device_id}/assign-site", headers=emergency, json={"site_id": site_id})
    assert assign.status_code == 200

    user = client.post(
        "/users",
        headers=emergency,
        json={
            "username": "user-setpoint",
            "display_name": "User Setpoint",
            "password": "VeryStrongPass123!",
            "roles": [],
        },
    )
    assert user.status_code == 201
    user_id = user.json()["id"]

    _grant_site_membership(user_id, site_id, "user")

    login = client.post("/auth/login", json={"username": "user-setpoint", "password": "VeryStrongPass123!"})
    assert login.status_code == 200
    bearer = {"Authorization": f"Bearer {login.json()['access_token']}"}

    zones = client.get(f"/mobile/devices/{device_id}", headers=bearer)
    assert zones.status_code == 200
    zone_ref = zones.json()["zones"][0]["zone_uuid"]

    setpoint = client.post(f"/mobile/zones/{zone_ref}/setpoint", headers=bearer, json={"target_temperature_c": 21.5})
    assert setpoint.status_code == 200
    assert setpoint.json()["zone"]["target_temperature_c"] == 21.5

    with get_connection() as conn:
        conn.execute("UPDATE site_memberships SET role = 'viewer' WHERE user_id = ? AND site_id = ?", (user_id, site_id))
        conn.commit()

    denied = client.post(f"/mobile/zones/{zone_ref}/setpoint", headers=bearer, json={"target_temperature_c": 22.0})
    assert denied.status_code == 403


def test_history_foundation_tables_populated(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    device_id = _seed_domain_site_device(client, headers, "hvac-gateway-hist01")
    zones = client.get(f"/devices/{device_id}/zones", headers=headers)
    assert zones.status_code == 200
    zone_ref = zones.json()[0]["zone_uuid"]

    first_ingest = client.post(
        f"/devices/{device_id}/ingest/twin",
        headers=headers,
        json={
            "source": "firmware_periodic",
            "online": True,
            "mqtt_connected": True,
            "zones": [{"zone_id": 1, "current_temperature_c": 20.5, "target_temperature_c": 21.0, "demand": True}],
        },
    )
    assert first_ingest.status_code == 200

    second_ingest = client.post(
        f"/devices/{device_id}/ingest/twin",
        headers=headers,
        json={
            "source": "firmware_periodic",
            "online": True,
            "mqtt_connected": True,
            "zones": [{"zone_id": 1, "current_temperature_c": 20.7, "target_temperature_c": 22.0, "demand": False}],
        },
    )
    assert second_ingest.status_code == 200

    setpoint = client.post(
        f"/mobile/zones/{zone_ref}/setpoint",
        headers=headers,
        json={"target_temperature_c": 22.5},
    )
    assert setpoint.status_code == 200

    with get_connection() as conn:
        device_row = conn.execute("SELECT id FROM devices WHERE device_id = ?", (device_id,)).fetchone()
        assert device_row is not None
        device_pk = int(device_row["id"])

        temp_count = conn.execute("SELECT COUNT(*) AS c FROM temperature_history WHERE device_id = ?", (device_pk,)).fetchone()["c"]
        setpoint_count = conn.execute("SELECT COUNT(*) AS c FROM setpoint_history WHERE device_id = ?", (device_pk,)).fetchone()["c"]
        demand_count = conn.execute("SELECT COUNT(*) AS c FROM demand_history WHERE device_id = ?", (device_pk,)).fetchone()["c"]
        health_count = conn.execute("SELECT COUNT(*) AS c FROM device_health_history WHERE device_id = ?", (device_pk,)).fetchone()["c"]

    assert temp_count >= 2
    assert setpoint_count >= 3
    assert demand_count >= 2
    assert health_count >= 1


def test_mobile_history_endpoints(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    device_id = _seed_domain_site_device(client, headers, "hvac-gateway-hist02")
    zones = client.get(f"/devices/{device_id}/zones", headers=headers)
    assert zones.status_code == 200
    zone_ref = zones.json()[0]["zone_uuid"]

    ingest = client.post(
        f"/devices/{device_id}/ingest/twin",
        headers=headers,
        json={
            "source": "firmware_periodic",
            "online": True,
            "mqtt_connected": True,
            "zones": [{"zone_id": 1, "current_temperature_c": 20.9, "target_temperature_c": 21.4, "demand": True}],
        },
    )
    assert ingest.status_code == 200

    ingest2 = client.post(
        f"/devices/{device_id}/ingest/twin",
        headers=headers,
        json={
            "source": "firmware_periodic",
            "online": True,
            "mqtt_connected": True,
            "zones": [{"zone_id": 1, "current_temperature_c": 21.0, "target_temperature_c": 21.4, "demand": False}],
        },
    )
    assert ingest2.status_code == 200

    zone_history = client.get(f"/mobile/zones/{zone_ref}/history", headers=headers, params={"window": "24h"})
    assert zone_history.status_code == 200
    zone_body = zone_history.json()
    assert zone_body["device_id"] == device_id
    assert zone_body["window"] == "24h"
    assert isinstance(zone_body["temperature_current"], list)
    assert all(point["value"] in (0.0, 1.0) for point in zone_body["demand"])

    device_history = client.get(f"/mobile/devices/{device_id}/history", headers=headers, params={"window": "24h"})
    assert device_history.status_code == 200
    device_body = device_history.json()
    assert device_body["device_id"] == device_id
    assert device_body["window"] == "24h"
    assert isinstance(device_body["online"], list)

    invalid = client.get(f"/mobile/devices/{device_id}/history", headers=headers, params={"window": "2h"})
    assert invalid.status_code == 400


def test_device_history_carries_pre_window_state(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    device_id = _seed_domain_site_device(client, headers, "hvac-gateway-hist03")

    ingest = client.post(
        f"/devices/{device_id}/ingest/twin",
        headers=headers,
        json={
            "source": "firmware_periodic",
            "online": True,
            "mqtt_connected": True,
            "zones": [{"zone_id": 1, "current_temperature_c": 21.1, "target_temperature_c": 21.6, "demand": False}],
        },
    )
    assert ingest.status_code == 200

    with get_connection() as conn:
        device_row = conn.execute("SELECT id FROM devices WHERE device_id = ?", (device_id,)).fetchone()
        assert device_row is not None
        device_pk = int(device_row["id"])
        conn.execute(
            "UPDATE device_health_history SET created_at = datetime('now', '-2 hours') WHERE device_id = ?",
            (device_pk,),
        )
        conn.commit()

    history = client.get(f"/mobile/devices/{device_id}/history", headers=headers, params={"window": "1h"})
    assert history.status_code == 200
    body = history.json()
    assert len(body["online"]) >= 1
    assert len(body["mqtt_connected"]) >= 1
    assert body["online"][0]["value"] in (0.0, 1.0)
    assert body["mqtt_connected"][0]["value"] in (0.0, 1.0)


def test_device_admin_token_can_ingest_for_own_device_only(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    admin_headers = {"Authorization": "Bearer emergency-token"}

    device_a = _seed_domain_site_device(client, admin_headers, "hvac-gateway-a1b2c3")
    device_b = _seed_domain_site_device(client, admin_headers, "hvac-gateway-d4e5f6")

    from app.registry import ensure_device_admin_token

    token = ensure_device_admin_token(device_a)
    device_headers = {"Authorization": f"Bearer {token}"}

    own = client.post(
        f"/devices/{device_a}/ingest/twin",
        headers=device_headers,
        json={"source": "firmware_periodic", "online": True, "zones": [{"zone_id": 1, "current_temperature_c": 22.0}]},
    )
    assert own.status_code == 200

    other = client.post(
        f"/devices/{device_b}/ingest/twin",
        headers=device_headers,
        json={"source": "firmware_periodic", "online": True, "zones": [{"zone_id": 1, "current_temperature_c": 22.0}]},
    )
    assert other.status_code == 403


def test_ingest_allows_high_zone_ids_beyond_default_bootstrap(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    device_id = _seed_domain_site_device(client, headers, "hvac-gateway-778899")

    ingest = client.post(
        f"/devices/{device_id}/ingest/twin",
        headers=headers,
        json={
            "source": "firmware_periodic",
            "online": True,
            "zones": [
                {"zone_id": 1, "current_temperature_c": 21.0},
                {"zone_id": 8, "current_temperature_c": 19.5},
            ],
        },
    )
    assert ingest.status_code == 200
    assert ingest.json()["zone_updates"] == 2

    zone_8 = client.get(f"/devices/{device_id}/zones/8", headers=headers)
    assert zone_8.status_code == 200
    assert zone_8.json()["current_temperature_c"] == 19.5


def test_identical_ingest_refreshes_zone_freshness_timestamp(monkeypatch, tmp_path: Path):
    client = _client(monkeypatch, tmp_path)
    headers = {"Authorization": "Bearer emergency-token"}

    device_id = _seed_domain_site_device(client, headers, "hvac-gateway-112233")

    ingest = client.post(
        f"/devices/{device_id}/ingest/twin",
        headers=headers,
        json={
            "source": "firmware_periodic",
            "online": True,
            "zones": [{"zone_id": 4, "current_temperature_c": 22.1, "target_temperature_c": 21.0, "demand": False, "active": False}],
        },
    )
    assert ingest.status_code == 200

    with get_connection() as conn:
        device_row = conn.execute("SELECT id FROM devices WHERE device_id = ?", (device_id,)).fetchone()
        assert device_row is not None
        device_pk = int(device_row["id"])
        conn.execute(
            """
            UPDATE zone_state
            SET source_timestamp = 'tick-1234',
                updated_at = datetime('now', '-10 minutes')
            WHERE device_id = ? AND zone_id = 4
            """,
            (device_pk,),
        )
        before = conn.execute(
            "SELECT updated_at FROM zone_state WHERE device_id = ? AND zone_id = 4",
            (device_pk,),
        ).fetchone()
        assert before is not None
        before_updated_at = before["updated_at"]
        conn.commit()

    ingest_same = client.post(
        f"/devices/{device_id}/ingest/twin",
        headers=headers,
        json={
            "source": "firmware_periodic",
            "online": True,
            "zones": [{"zone_id": 4, "current_temperature_c": 22.1, "target_temperature_c": 21.0, "demand": False, "active": False}],
        },
    )
    assert ingest_same.status_code == 200

    with get_connection() as conn:
        device_row = conn.execute("SELECT id FROM devices WHERE device_id = ?", (device_id,)).fetchone()
        assert device_row is not None
        device_pk = int(device_row["id"])
        after = conn.execute(
            "SELECT updated_at FROM zone_state WHERE device_id = ? AND zone_id = 4",
            (device_pk,),
        ).fetchone()
        assert after is not None
        assert after["updated_at"] != before_updated_at
