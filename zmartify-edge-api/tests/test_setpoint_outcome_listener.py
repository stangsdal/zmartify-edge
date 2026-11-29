from __future__ import annotations

import logging
import threading
import time

from app.setpoint_outcome_listener import SetpointOutcomeMqttListener


class _Msg:
    def __init__(self, topic: str, payload: bytes):
        self.topic = topic
        self.payload = payload


class _FakeMqttClient:
    def __init__(self, client_id: str, userdata: str):
        self.client_id = client_id
        self.userdata = userdata
        self.connected_to = None
        self.loop_kwargs = None
        self.on_connect = None
        self.on_message = None

    def username_pw_set(self, username: str, password: str):
        self.username = username
        self.password = password

    def connect_async(self, host: str, port: int, keepalive: int):
        self.connected_to = (host, port, keepalive)

    def loop_forever(self, **kwargs):
        self.loop_kwargs = kwargs


class _FakeMqttModule:
    def __init__(self):
        self.clients = []

    def Client(self, client_id: str, userdata: str):
        client = _FakeMqttClient(client_id, userdata)
        self.clients.append(client)
        return client


def test_parse_zone_topic_valid_and_invalid():
    parsed = SetpointOutcomeMqttListener._parse_zone_topic("homie/5/device-a/zone-3/last-setpoint-command")
    assert parsed == ("device-a", 3)

    parsed_v2 = SetpointOutcomeMqttListener._parse_zone_topic(
        "zmartify/v2/devices/device-a/events/hvac/zones/3/setpoint-outcome"
    )
    assert parsed_v2 == ("device-a", 3)

    assert SetpointOutcomeMqttListener._parse_zone_topic("homie/5/device-a/nope/last-setpoint-command") is None
    assert SetpointOutcomeMqttListener._parse_zone_topic("homie/5/device-a/zone-0/last-setpoint-command") is None
    assert SetpointOutcomeMqttListener._parse_zone_topic("bad") is None


def test_on_message_routes_irrigation_outcome_and_reported_state():
    outcomes = []
    states = []

    listener = SetpointOutcomeMqttListener(
        list_devices_fn=lambda: [],
        get_device_mqtt_credentials_fn=lambda _device_id: {},
        ingest_setpoint_command_outcome_fn=lambda *args, **kwargs: None,
        mqtt_client_module=None,
        ingest_irrigation_outcome_fn=lambda device_id, data: outcomes.append((device_id, data)),
        ingest_reported_state_fn=lambda device_id, data: states.append((device_id, data)),
    )

    listener._on_message(
        None,
        None,
        _Msg(
            "zmartify/v2/devices/zmartify-irrigation-01/events/irrigation/outcome",
            b'{"schema_version":"2.0","source_timestamp":"2026-07-12T20:30:00Z","event_type":"run.started","severity":"info","result":"accepted","zone_id":1}',
        ),
    )
    listener._on_message(
        None,
        None,
        _Msg(
            "zmartify/v2/devices/zmartify-irrigation-01/state/reported",
            b'{"schema_version":"2.0","source_timestamp":"2026-07-12T20:30:00Z","hydraulics":{"flow_lpm":12.0}}',
        ),
    )

    deadline = time.monotonic() + 1.0
    while not states and time.monotonic() < deadline:
        time.sleep(0.01)

    assert outcomes and outcomes[0][0] == "zmartify-irrigation-01"
    assert outcomes[0][1]["event_type"] == "run.started"
    assert states and states[0][0] == "zmartify-irrigation-01"
    assert states[0][1]["hydraulics"]["flow_lpm"] == 12.0


def test_on_message_ingests_nilan_hvac_state_before_returning():
    states = []
    listener = SetpointOutcomeMqttListener(
        list_devices_fn=lambda: [],
        get_device_mqtt_credentials_fn=lambda _device_id: {},
        ingest_setpoint_command_outcome_fn=lambda *args, **kwargs: None,
        mqtt_client_module=None,
        ingest_reported_state_fn=lambda device_id, data: states.append((device_id, data)),
    )

    listener._on_message(
        None,
        None,
        _Msg(
            "zmartify/v2/devices/zmartify-hvac-nilan-01/state/hvac",
            b'{"schema_version":"2.0","source_timestamp":"2026-09-07T08:50:00Z","hvac":{"nilan":{"inlet_speed":23,"exhaust_speed":25}}}',
        ),
    )

    assert states == [("zmartify-hvac-nilan-01", {"schema_version": "2.0", "source_timestamp": "2026-09-07T08:50:00Z", "hvac": {"nilan": {"inlet_speed": 23, "exhaust_speed": 25}}})]


def test_reported_state_queue_keeps_only_latest_snapshot_per_device():
    started = threading.Event()
    release = threading.Event()
    seen = []

    listener = SetpointOutcomeMqttListener(
        list_devices_fn=lambda: [],
        get_device_mqtt_credentials_fn=lambda _device_id: {},
        ingest_setpoint_command_outcome_fn=lambda *args, **kwargs: None,
        mqtt_client_module=None,
        ingest_reported_state_fn=lambda *_args: None,
    )

    def ingest(_device_id, data):
        seen.append(data["source_timestamp"])
        started.set()
        release.wait(1.0)

    listener._ingest_reported_state_async = ingest
    listener._queue_reported_state("device-a", {"source_timestamp": "first"})
    assert started.wait(1.0)
    listener._queue_reported_state("device-a", {"source_timestamp": "latest"})
    release.set()

    deadline = time.monotonic() + 1.0
    while len(seen) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)

    listener._reported_state_executor.shutdown(wait=True)
    assert seen == ["first", "latest"]


def test_reported_state_worker_recovers_after_unexpected_failure():
    seen = []
    failed = threading.Event()

    listener = SetpointOutcomeMqttListener(
        list_devices_fn=lambda: [],
        get_device_mqtt_credentials_fn=lambda _device_id: {},
        ingest_setpoint_command_outcome_fn=lambda *_args, **_kwargs: None,
        mqtt_client_module=None,
        ingest_reported_state_fn=lambda *_args: None,
    )

    def ingest(_device_id, data):
        if not failed.is_set():
            failed.set()
            raise RuntimeError("worker failure")
        seen.append(data["source_timestamp"])

    listener._ingest_reported_state_async = ingest
    listener._queue_reported_state("device-a", {"source_timestamp": "failed"})
    deadline = time.monotonic() + 1.0
    while not failed.is_set() and time.monotonic() < deadline:
        time.sleep(0.01)

    listener._queue_reported_state("device-a", {"source_timestamp": "recovered"})
    deadline = time.monotonic() + 1.0
    while not seen and time.monotonic() < deadline:
        time.sleep(0.01)

    listener._reported_state_executor.shutdown(wait=True)
    assert seen == ["recovered"]


def test_reported_state_workers_do_not_starve_a_third_device():
    release_hot_devices = threading.Event()
    stop_hot_devices = threading.Event()
    hot_started = {device_id: threading.Event() for device_id in ("device-a", "device-b")}
    irrigation_seen = threading.Event()

    listener = SetpointOutcomeMqttListener(
        list_devices_fn=lambda: [],
        get_device_mqtt_credentials_fn=lambda _device_id: {},
        ingest_setpoint_command_outcome_fn=lambda *_args, **_kwargs: None,
        mqtt_client_module=None,
        ingest_reported_state_fn=lambda *_args: None,
    )

    def ingest(device_id, data):
        if device_id in hot_started:
            hot_started[device_id].set()
            release_hot_devices.wait(1.0)
            if not stop_hot_devices.is_set():
                listener._queue_reported_state(device_id, {"sequence": data["sequence"] + 1})
            return
        irrigation_seen.set()

    listener._ingest_reported_state_async = ingest
    listener._queue_reported_state("device-a", {"sequence": 1})
    listener._queue_reported_state("device-b", {"sequence": 1})
    assert all(started.wait(1.0) for started in hot_started.values())

    listener._queue_reported_state("irrigation", {"sequence": 1})
    release_hot_devices.set()
    observed_irrigation = irrigation_seen.wait(1.0)
    stop_hot_devices.set()
    listener._reported_state_executor.shutdown(wait=True)

    assert observed_irrigation


def test_identity_message_updates_firmware_version_only_on_change():
    versions = []
    listener = SetpointOutcomeMqttListener(
        list_devices_fn=lambda: [],
        get_device_mqtt_credentials_fn=lambda _device_id: {},
        ingest_setpoint_command_outcome_fn=lambda *args, **kwargs: None,
        mqtt_client_module=None,
        update_firmware_version_fn=lambda device_id, version: versions.append((device_id, version)),
    )
    identity = _Msg(
        "zmartify/v2/devices/dev-1/identity",
        b'{"schema_version":"2.0","device_id":"dev-1","firmware_version":"0.3.58"}',
    )

    listener._on_message(None, None, identity)
    listener._on_message(None, None, identity)

    assert versions == [("dev-1", "0.3.58")]


def test_on_message_logs_v2_reported_state_ingest(caplog):
    listener = SetpointOutcomeMqttListener(
        list_devices_fn=lambda: [],
        get_device_mqtt_credentials_fn=lambda _device_id: {},
        ingest_setpoint_command_outcome_fn=lambda *args, **kwargs: None,
        mqtt_client_module=None,
        ingest_reported_state_fn=lambda device_id, data: None,
    )

    with caplog.at_level(logging.INFO):
        listener._on_message(
            None,
            None,
            _Msg(
                "zmartify/v2/devices/zmartify-irrigation-01/state/reported",
                b'{"schema_version":"2.0","source_timestamp":"2026-07-12T20:30:00Z","hydraulics":{"flow_lpm":12.0}}',
            ),
        )

    assert "Ingested MQTT v2 reported_state for zmartify-irrigation-01" in caplog.text


def test_on_message_ingests_last_setpoint_command():
    captured = []

    listener = SetpointOutcomeMqttListener(
        list_devices_fn=lambda: [],
        get_device_mqtt_credentials_fn=lambda _device_id: {},
        ingest_setpoint_command_outcome_fn=lambda *args, **kwargs: captured.append((args, kwargs)),
        mqtt_client_module=None,
    )

    msg = _Msg(
        "homie/5/device-a/zone-3/last-setpoint-command",
        b'{"result":"confirmed","requested":21.5,"confirmed":21.0,"detail":"ok"}',
    )
    listener._on_message(None, None, msg)

    assert len(captured) == 1
    args, kwargs = captured[0]
    assert args[0] == "device-a"
    assert args[1] == 3
    assert kwargs["result"] == "confirmed"
    assert kwargs["requested_target_c"] == 21.5
    assert kwargs["confirmed_target_c"] == 21.0


def test_on_message_ingests_v2_setpoint_outcome(monkeypatch):
    monkeypatch.setenv("ZMART_EDGE_CONTRACT_VALIDATION_MODE", "enforce")
    captured = []
    updates = []

    listener = SetpointOutcomeMqttListener(
        list_devices_fn=lambda: [],
        get_device_mqtt_credentials_fn=lambda _device_id: {},
        ingest_setpoint_command_outcome_fn=lambda *args, **kwargs: captured.append((args, kwargs)),
        mqtt_client_module=None,
        publish_setpoint_zone_update_fn=lambda device_id, zone_id: updates.append((device_id, zone_id)),
    )

    msg = _Msg(
        "zmartify/v2/devices/device-a/events/hvac/zones/3/setpoint-outcome",
        b'{"schema_version":"2.0","command_id":"cmd-123","result":"confirmed","source_timestamp":"2026-07-12T12:00:00Z","requested_target_temperature_c":21.5,"confirmed_target_temperature_c":21.0,"detail":"ok"}',
    )
    listener._on_message(None, None, msg)

    assert len(captured) == 1
    args, kwargs = captured[0]
    assert args[0] == "device-a"
    assert args[1] == 3
    assert kwargs["result"] == "confirmed"
    assert kwargs["command_id"] == "cmd-123"
    assert kwargs["requested_target_c"] == 21.5
    assert kwargs["confirmed_target_c"] == 21.0
    assert kwargs["payload"]["source"] == "mqtt_v2_setpoint_outcome"
    assert updates == [("device-a", 3)]


def test_on_message_ignores_invalid_v2_outcome_under_enforce(monkeypatch):
    monkeypatch.setenv("ZMART_EDGE_CONTRACT_VALIDATION_MODE", "enforce")
    captured = []

    listener = SetpointOutcomeMqttListener(
        list_devices_fn=lambda: [],
        get_device_mqtt_credentials_fn=lambda _device_id: {},
        ingest_setpoint_command_outcome_fn=lambda *args, **kwargs: captured.append((args, kwargs)),
        mqtt_client_module=None,
    )

    invalid_msg = _Msg(
        "zmartify/v2/devices/device-a/events/hvac/zones/3/setpoint-outcome",
        b'{"schema_version":"2.0","result":"confirmed","source_timestamp":"2026-07-12T12:00:00Z"}',
    )
    listener._on_message(None, None, invalid_msg)

    assert captured == []


def test_device_listener_targets_respects_override(monkeypatch):
    monkeypatch.setenv("ZMART_EDGE_SETPOINT_OUTCOME_DEVICE_ID", "device-b")

    listener = SetpointOutcomeMqttListener(
        list_devices_fn=lambda: [{"device_id": "device-a"}, {"device_id": "device-b"}],
        get_device_mqtt_credentials_fn=lambda device_id: {"username": device_id + "-u", "password": "pw"},
        ingest_setpoint_command_outcome_fn=lambda *_args, **_kwargs: None,
        mqtt_client_module=None,
    )

    targets = listener._device_listener_targets()
    assert targets == [("device-b", "device-b-u", "pw")]


def test_start_uses_async_connect_and_retries_first_connection(monkeypatch):
    monkeypatch.setenv("MQTT_HOST", "mosquitto")
    monkeypatch.setenv("MQTT_PORT", "1883")
    fake_mqtt = _FakeMqttModule()

    listener = SetpointOutcomeMqttListener(
        list_devices_fn=lambda: [{"device_id": "device-a"}],
        get_device_mqtt_credentials_fn=lambda _device_id: {"username": "device-a-u", "password": "pw"},
        ingest_setpoint_command_outcome_fn=lambda *_args, **_kwargs: None,
        mqtt_client_module=fake_mqtt,
    )

    listener.start()

    assert listener._running is True
    assert len(fake_mqtt.clients) == 1
    assert fake_mqtt.clients[0].connected_to == ("mosquitto", 1883, 120)
    assert fake_mqtt.clients[0].loop_kwargs == {"retry_first_connection": True}
