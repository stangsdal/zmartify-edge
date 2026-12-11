from app.db import get_connection, initialize_database
from app.registry import (
    RegistryConflictError,
    RegistryNotFoundError,
    assign_device_site,
    create_device,
    create_domain,
    create_site,
    delete_device,
    delete_domain,
    delete_site,
    get_device,
    get_domain,
    get_site,
    list_devices,
    list_domains,
    list_sites,
    rename_device,
    update_site,
)


def _set_db(monkeypatch, tmp_path):
    db_path = tmp_path / "registry.sqlite"
    monkeypatch.setenv("ZMART_EDGE_DB_PATH", str(db_path))
    monkeypatch.setenv("ZMART_EDGE_APPLY_MQTT_COMMANDS", "0")
    monkeypatch.setenv("ZMART_EDGE_DRY_RUN_ACL_WRITE", "1")
    initialize_database()
    return db_path


def test_schema_tables_exist(monkeypatch, tmp_path):
    db_path = _set_db(monkeypatch, tmp_path)
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN ('domains','sites','devices')"
        ).fetchall()
    assert len(rows) == 3


def test_domain_site_device_crud(monkeypatch, tmp_path):
    _set_db(monkeypatch, tmp_path)

    domain = create_domain("house", "Main House")
    assert domain["slug"] == "house"

    assert len(list_domains()) == 1
    assert get_domain(domain["id"])["name"] == "Main House"

    site = create_site(domain["id"], "ground-floor", "Ground Floor", "1 Main Street")
    assert site["domain_id"] == domain["id"]
    assert site["address"] == "1 Main Street"
    assert len(list_sites(domain["id"])) == 1
    assert get_site(site["id"])["slug"] == "ground-floor"

    updated_site = update_site(site["id"], name="Garden", address="2 Garden Lane")
    assert updated_site["name"] == "Garden"
    assert updated_site["address"] == "2 Garden Lane"
    assert get_site(site["id"])["address"] == "2 Garden Lane"

    device = create_device(
        device_id="hvac-gateway-7a254c",
        display_name="AHC9000 Gateway",
        mac="AA:BB:CC:DD:EE:FF",
        firmware_version="0.4.0",
    )
    assert device["site_id"] is None
    assert device["device_type"] == "hvac_ahc9000"

    assigned = assign_device_site("hvac-gateway-7a254c", site["id"])
    assert assigned["site_id"] == site["id"]

    renamed = rename_device("hvac-gateway-7a254c", "Gateway Renamed")
    assert renamed["display_name"] == "Gateway Renamed"

    assert len(list_devices()) == 1
    assert get_device("hvac-gateway-7a254c")["display_name"] == "Gateway Renamed"

    delete_device("hvac-gateway-7a254c")
    assert len(list_devices()) == 0

    delete_site(site["id"])
    assert len(list_sites(domain["id"])) == 0

    delete_domain(domain["id"])
    assert len(list_domains()) == 0


def test_site_names_are_unique_per_domain(monkeypatch, tmp_path):
    _set_db(monkeypatch, tmp_path)

    domain = create_domain("house", "Main House")
    other_domain = create_domain("cabin", "Cabin")
    site = create_site(domain["id"], "main-house", "Main House")
    other = create_site(domain["id"], "annex", "Annex")

    try:
        create_site(domain["id"], "second", "  main house ")
        assert False, "expected conflict on normalised name"
    except RegistryConflictError:
        pass

    try:
        update_site(other["id"], name="MAIN HOUSE")
        assert False, "expected conflict on rename"
    except RegistryConflictError:
        pass

    assert update_site(site["id"], name="Main House")["name"] == "Main House"
    assert create_site(other_domain["id"], "main-house", "Main House")["name"] == "Main House"


def test_create_device_distinguishes_hvac_controller_families(monkeypatch, tmp_path):
    _set_db(monkeypatch, tmp_path)

    ahc9000 = create_device(
        device_id="zmartify-hvac-ahc9000-aabbcc",
        display_name="Floor heating",
        mac=None,
        firmware_version="0.3.54",
    )
    nilan = create_device(
        device_id="zmartify-hvac-nilan-ddeeff",
        display_name="Comfort 302",
        mac=None,
        firmware_version="0.3.7",
    )

    assert ahc9000["device_type"] == "hvac_ahc9000"
    assert nilan["device_type"] == "hvac_nilan"


def test_list_devices_includes_connectivity_state(monkeypatch, tmp_path):
    _set_db(monkeypatch, tmp_path)
    online_device = create_device(
        device_id="ahc9000-online", display_name="Online", mac=None, firmware_version="1.0.0"
    )
    create_device(
        device_id="ahc9000-unknown", display_name="Unknown", mac=None, firmware_version="1.0.0"
    )

    with get_connection() as conn:
        conn.execute(
            "INSERT INTO device_state(device_id, online, mqtt_connected) VALUES (?, ?, ?)",
            (online_device["id"], 1, 1),
        )

    devices = {device["device_id"]: device for device in list_devices()}
    assert devices["ahc9000-online"]["online"] == 1
    assert devices["ahc9000-online"]["mqtt_connected"] == 1
    assert devices["ahc9000-unknown"]["online"] is None
    assert devices["ahc9000-unknown"]["mqtt_connected"] is None


def test_list_devices_includes_site_context(monkeypatch, tmp_path):
    _set_db(monkeypatch, tmp_path)
    domain = create_domain("customer", "Customer Domain")
    site = create_site(domain["id"], "home", "Customer Home")
    device = create_device(
        device_id="ahc9000-site",
        display_name="Site Controller",
        mac=None,
        firmware_version="1.0.0",
    )
    assign_device_site(device["device_id"], site["id"])

    with get_connection() as conn:
        user = conn.execute(
            "INSERT INTO users(uuid, username, display_name, password_hash, enabled) VALUES (?, ?, ?, ?, 1)",
            ("user-uuid", "owner", "Site Owner", "unused"),
        )
        conn.execute(
            "INSERT INTO site_memberships(uuid, user_id, site_id, role, status) VALUES (?, ?, ?, 'owner', 'active')",
            ("membership-uuid", user.lastrowid, site["id"]),
        )
        conn.commit()

    listed = next(item for item in list_devices() if item["device_id"] == device["device_id"])
    assert listed["site_name"] == "Customer Home"
    assert listed["domain_name"] == "Customer Domain"
    assert listed["site_users"] == ["Site Owner"]


def test_conflicts_and_not_found(monkeypatch, tmp_path):
    _set_db(monkeypatch, tmp_path)

    domain = create_domain("house", "Main House")

    try:
        create_domain("house", "Duplicate")
        assert False, "expected conflict"
    except RegistryConflictError:
        pass

    site = create_site(domain["id"], "main-house", "Main House")
    try:
        create_site(domain["id"], "main-house", "Duplicate Site")
        assert False, "expected conflict"
    except RegistryConflictError:
        pass

    try:
        get_domain(999999)
        assert False, "expected not found"
    except RegistryNotFoundError:
        pass

    create_device(
        device_id="hvac-gateway-aabbcc",
        display_name="Device 1",
        mac=None,
        firmware_version=None,
    )
    try:
        assign_device_site("hvac-gateway-aabbcc", 999999)
        assert False, "expected site not found"
    except RegistryNotFoundError:
        pass

    try:
        assign_device_site("missing-device", site["id"])
        assert False, "expected device not found"
    except RegistryNotFoundError:
        pass
