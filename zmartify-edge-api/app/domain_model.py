from __future__ import annotations

import json
import hashlib
import os
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from app.db import get_connection, get_database_backend
from app.registry import RegistryNotFoundError

NOTIFICATION_EVENT_TYPES = {
    "device_offline",
    "device_online",
    "ota_failed",
    "controller_fault",
    "temperature_alarm",
    "setpoint_write_failed",
    "zone_setpoint_changed",
}

_EVENT_EMIT_HOOK = None
_NOTIFICATION_EMIT_HOOK = None
_NOTIFICATION_STATE_EMIT_HOOK = None


def set_realtime_emit_hooks(*, event_hook=None, notification_hook=None, notification_state_hook=None) -> None:
    global _EVENT_EMIT_HOOK, _NOTIFICATION_EMIT_HOOK, _NOTIFICATION_STATE_EMIT_HOOK
    _EVENT_EMIT_HOOK = event_hook
    _NOTIFICATION_EMIT_HOOK = notification_hook
    _NOTIFICATION_STATE_EMIT_HOOK = notification_state_hook


def _floats_close(a: float | None, b: float | None, tolerance: float = 0.05) -> bool:
    if a is None or b is None:
        return False
    return abs(float(a) - float(b)) <= tolerance


_hvac_projection_schema_ready = False
_default_metadata_ready_devices: set[str] = set()


def _ensure_hvac_projection_schema(conn: Any) -> None:
    """Keep the thermostat-rooted projection available on existing edge DBs."""
    global _hvac_projection_schema_ready
    # Postgres: this runs on every zones request, so skip it once the schema is verified.
    if _hvac_projection_schema_ready and get_database_backend() == "postgres":
        return
    conn.execute(
        """CREATE TABLE IF NOT EXISTS hvac_controller_state (
            device_id INTEGER PRIMARY KEY, valid INTEGER, inlet_sensor_present INTEGER,
            inlet_temperature_c DOUBLE PRECISION, dhw_sensor_present INTEGER,
            dhw_temperature_c DOUBLE PRECISION, total_current_ma DOUBLE PRECISION,
            raw_status INTEGER, source_timestamp TEXT, updated_at TEXT)"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS hvac_element_state (
            device_id INTEGER NOT NULL, element_id INTEGER NOT NULL, thermostat INTEGER,
            status INTEGER, fault TEXT, battery_percent INTEGER,
            current_temperature_c DOUBLE PRECISION, assigned_channel_ids_json TEXT,
            source_timestamp TEXT, updated_at TEXT, PRIMARY KEY(device_id, element_id))"""
    )
    if get_database_backend() == "postgres":
        existing_columns = {
            str(row["column_name"])
            for row in conn.execute(
                """SELECT column_name
                   FROM information_schema.columns
                   WHERE table_schema = 'public' AND table_name = 'zone_state'"""
            ).fetchall()
        }
        # PostgreSQL aborts the whole transaction on a duplicate-column error.
        # Keep this projection migration idempotent without relying on an
        # exception that leaves the connection unusable.
        for column_name, sql in (
            ("thermostat_element_id", "ALTER TABLE zone_state ADD COLUMN IF NOT EXISTS thermostat_element_id INTEGER"),
            ("controlled_element_ids_json", "ALTER TABLE zone_state ADD COLUMN IF NOT EXISTS controlled_element_ids_json TEXT"),
            ("assigned_channel_ids_json", "ALTER TABLE zone_state ADD COLUMN IF NOT EXISTS assigned_channel_ids_json TEXT"),
            ("rssi_element_dbm", "ALTER TABLE zone_state ADD COLUMN IF NOT EXISTS rssi_element_dbm DOUBLE PRECISION"),
            ("rssi_control_unit_dbm", "ALTER TABLE zone_state ADD COLUMN IF NOT EXISTS rssi_control_unit_dbm DOUBLE PRECISION"),
            ("floor_temperature_c", "ALTER TABLE zone_state ADD COLUMN IF NOT EXISTS floor_temperature_c DOUBLE PRECISION"),
            ("configuration_json", "ALTER TABLE zone_state ADD COLUMN IF NOT EXISTS configuration_json TEXT"),
            ("setpoint_profiles_json", "ALTER TABLE zone_state ADD COLUMN IF NOT EXISTS setpoint_profiles_json TEXT"),
            ("zone_mode", "ALTER TABLE zone_state ADD COLUMN IF NOT EXISTS zone_mode INTEGER"),
        ):
            if column_name not in existing_columns:
                conn.execute(sql)
        _hvac_projection_schema_ready = True
    else:
        for sql in (
            "ALTER TABLE zone_state ADD COLUMN thermostat_element_id INTEGER",
            "ALTER TABLE zone_state ADD COLUMN controlled_element_ids_json TEXT",
            "ALTER TABLE zone_state ADD COLUMN assigned_channel_ids_json TEXT",
            "ALTER TABLE zone_state ADD COLUMN rssi_element_dbm DOUBLE PRECISION",
            "ALTER TABLE zone_state ADD COLUMN rssi_control_unit_dbm DOUBLE PRECISION",
            "ALTER TABLE zone_state ADD COLUMN floor_temperature_c DOUBLE PRECISION",
            "ALTER TABLE zone_state ADD COLUMN configuration_json TEXT",
            "ALTER TABLE zone_state ADD COLUMN setpoint_profiles_json TEXT",
            "ALTER TABLE zone_state ADD COLUMN zone_mode INTEGER",
        ):
            try:
                conn.execute(sql)
            except Exception:
                pass


def upsert_hvac_controller_state(device_external_id: str, state: dict[str, Any], *, source_timestamp: str | None) -> None:
    now = _now_iso()
    with get_connection() as conn:
        _ensure_hvac_projection_schema(conn)
        device = _resolve_device(conn, device_external_id)
        conn.execute(
            """INSERT INTO hvac_controller_state
               (device_id, valid, inlet_sensor_present, inlet_temperature_c,
                dhw_sensor_present, dhw_temperature_c, total_current_ma, raw_status,
                source_timestamp, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(device_id) DO UPDATE SET
                valid=excluded.valid, inlet_sensor_present=excluded.inlet_sensor_present,
                inlet_temperature_c=excluded.inlet_temperature_c,
                dhw_sensor_present=excluded.dhw_sensor_present,
                dhw_temperature_c=excluded.dhw_temperature_c,
                total_current_ma=excluded.total_current_ma, raw_status=excluded.raw_status,
                source_timestamp=excluded.source_timestamp, updated_at=excluded.updated_at""",
            (device["id"], int(bool(state.get("valid"))), int(bool(state.get("inlet_sensor_present"))),
             state.get("inlet_temperature_c"), int(bool(state.get("dhw_sensor_present"))),
             state.get("dhw_temperature_c"), state.get("total_current_ma"), state.get("raw_status"),
             source_timestamp, now),
        )


def upsert_hvac_element_state(device_external_id: str, element: dict[str, Any], *, source_timestamp: str | None) -> None:
    element_id = int(element["element_id"])
    now = _now_iso()
    with get_connection() as conn:
        _ensure_hvac_projection_schema(conn)
        device = _resolve_device(conn, device_external_id)
        conn.execute(
            """INSERT INTO hvac_element_state
               (device_id, element_id, thermostat, status, fault, battery_percent,
                current_temperature_c, assigned_channel_ids_json, source_timestamp, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(device_id, element_id) DO UPDATE SET
                thermostat=excluded.thermostat, status=excluded.status, fault=excluded.fault,
                battery_percent=excluded.battery_percent,
                current_temperature_c=excluded.current_temperature_c,
                assigned_channel_ids_json=excluded.assigned_channel_ids_json,
                source_timestamp=excluded.source_timestamp, updated_at=excluded.updated_at""",
            (device["id"], element_id, int(bool(element.get("thermostat"))), element.get("status"),
             element.get("fault"), element.get("battery_percent"), element.get("current_temperature_c"),
             json.dumps(element.get("assigned_channel_ids") or [], separators=(",", ":")), source_timestamp, now),
        )

def _find_pending_setpoint_command_id(
    conn: Any,
    *,
    device_pk_id: int,
    zone_id: int,
    confirmed_target_c: float,
) -> str | None:
    rows = conn.execute(
        """
        SELECT payload_json
        FROM event_log
        WHERE event_type = 'zone_setpoint_changed' AND device_id = ? AND zone_id = ?
        ORDER BY id DESC
        LIMIT 25
        """,
        (device_pk_id, zone_id),
    ).fetchall()
    for row in rows:
        raw_payload = row["payload_json"]
        if not raw_payload:
            continue
        try:
            payload = json.loads(raw_payload)
        except json.JSONDecodeError:
            continue
        if payload.get("command_state") != "pending_device_feedback":
            continue
        requested = payload.get("target_temperature_c")
        command_id = payload.get("command_id")
        if command_id and _floats_close(requested, confirmed_target_c):
            return str(command_id)
    return None

def _setpoint_command_timeout_ms() -> int:
    raw = os.getenv("ZMART_EDGE_SETPOINT_PENDING_TIMEOUT_S", "45").strip()
    try:
        timeout_s = max(1, int(raw))
    except ValueError:
        timeout_s = 20
    return timeout_s * 1000


def _iter_recent_pending_setpoint_events(
    conn: Any,
    *,
    device_pk_id: int,
    zone_id: int,
    limit: int = 50,
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id, payload_json, created_at
        FROM event_log
        WHERE event_type = 'zone_setpoint_changed' AND device_id = ? AND zone_id = ?
        ORDER BY id DESC
        LIMIT ?
        """,
        (device_pk_id, zone_id, max(1, int(limit))),
    ).fetchall()
    pending_events: list[dict[str, Any]] = []
    for row in rows:
        raw_payload = row["payload_json"]
        if not raw_payload:
            continue
        try:
            payload = json.loads(raw_payload)
        except json.JSONDecodeError:
            continue
        if payload.get("command_state") != "pending_device_feedback":
            continue
        command_id = payload.get("command_id")
        if not command_id:
            continue
        pending_events.append(
            {
                "id": int(row["id"]),
                "command_id": str(command_id),
                "requested_target_temperature_c": payload.get("target_temperature_c"),
                "created_at": row["created_at"],
            }
        )
    return pending_events


def _zone_setpoint_command_state(
    conn: Any,
    *,
    device_pk_id: int,
    zone_id: int,
    current_target_c: float | None,
    now: datetime,
) -> dict[str, Any]:
    pending_events = _iter_recent_pending_setpoint_events(
        conn,
        device_pk_id=device_pk_id,
        zone_id=zone_id,
    )
    if not pending_events:
        return {
            "setpoint_command_state": "confirmed",
            "setpoint_pending": False,
            "setpoint_command_id": None,
            "setpoint_requested_target_c": None,
            "setpoint_failure_reason": None,
            "setpoint_command_age_ms": None,
        }

    feedback_rows = conn.execute(
        """
        SELECT payload_json
        FROM event_log
        WHERE event_type = 'zone_setpoint_feedback_received' AND device_id = ? AND zone_id = ?
        ORDER BY id DESC
        LIMIT 100
        """,
        (device_pk_id, zone_id),
    ).fetchall()
    feedback_by_command: dict[str, dict[str, Any]] = {}
    for row in feedback_rows:
        raw_payload = row["payload_json"]
        if not raw_payload:
            continue
        try:
            payload = json.loads(raw_payload)
        except json.JSONDecodeError:
            continue
        command_id = payload.get("command_id")
        if not command_id:
            continue
        feedback_by_command.setdefault(str(command_id), payload)

    outcome_rows = conn.execute(
        """
        SELECT payload_json
        FROM event_log
        WHERE event_type = 'setpoint_command_outcome_received' AND device_id = ? AND zone_id = ?
        ORDER BY id DESC
        LIMIT 100
        """,
        (device_pk_id, zone_id),
    ).fetchall()
    outcome_by_command: dict[str, dict[str, Any]] = {}
    for row in outcome_rows:
        raw_payload = row["payload_json"]
        if not raw_payload:
            continue
        try:
            payload = json.loads(raw_payload)
        except json.JSONDecodeError:
            continue
        command_id = payload.get("command_id")
        if not command_id:
            continue
        outcome_by_command.setdefault(str(command_id), payload)

    timeout_ms = _setpoint_command_timeout_ms()
    for candidate in pending_events:
        command_id = candidate["command_id"]
        requested_target_c = candidate.get("requested_target_temperature_c")
        created_dt = _parse_iso_datetime(candidate.get("created_at"))
        age_ms = None
        if created_dt is not None:
            age_ms = max(0, int((now - created_dt).total_seconds() * 1000))

        feedback = feedback_by_command.get(command_id)
        if feedback and feedback.get("pending_cleared"):
            return {
                "setpoint_command_state": "confirmed",
                "setpoint_pending": False,
                "setpoint_command_id": command_id,
                "setpoint_requested_target_c": requested_target_c,
                "setpoint_failure_reason": None,
                "setpoint_command_age_ms": age_ms,
            }

        outcome = outcome_by_command.get(command_id)
        if outcome:
            result = str(outcome.get("result") or "").strip().lower()
            confirmation_scope = str(outcome.get("confirmation_scope") or "active").strip().lower()
            detail = outcome.get("detail")
            if result == "accepted":
                return {
                    "setpoint_command_state": "pending_device_feedback",
                    "setpoint_pending": True,
                    "setpoint_command_id": command_id,
                    "setpoint_requested_target_c": requested_target_c,
                    "setpoint_failure_reason": None,
                    "setpoint_command_age_ms": age_ms,
                }
            if result == "confirmed":
                if confirmation_scope == "profile":
                    return {
                        "setpoint_command_state": "confirmed",
                        "setpoint_pending": False,
                        "setpoint_command_id": command_id,
                        "setpoint_requested_target_c": requested_target_c,
                        "setpoint_failure_reason": None,
                        "setpoint_command_age_ms": age_ms,
                    }
                if (
                    current_target_c is not None
                    and requested_target_c is not None
                    and _floats_close(float(current_target_c), float(requested_target_c))
                ):
                    return {
                        "setpoint_command_state": "confirmed",
                        "setpoint_pending": False,
                        "setpoint_command_id": command_id,
                        "setpoint_requested_target_c": requested_target_c,
                        "setpoint_failure_reason": None,
                        "setpoint_command_age_ms": age_ms,
                    }
            elif result:
                return {
                    "setpoint_command_state": "failed_device_rejected",
                    "setpoint_pending": False,
                    "setpoint_command_id": command_id,
                    "setpoint_requested_target_c": requested_target_c,
                    "setpoint_failure_reason": detail or result,
                    "setpoint_command_age_ms": age_ms,
                }

        if (
            current_target_c is not None
            and requested_target_c is not None
            and _floats_close(float(current_target_c), float(requested_target_c))
        ):
            return {
                "setpoint_command_state": "confirmed",
                "setpoint_pending": False,
                "setpoint_command_id": command_id,
                "setpoint_requested_target_c": requested_target_c,
                "setpoint_failure_reason": None,
                "setpoint_command_age_ms": age_ms,
            }

        if (
            age_ms is not None
            and age_ms >= timeout_ms
            and current_target_c is not None
            and requested_target_c is not None
            and not _floats_close(float(current_target_c), float(requested_target_c))
        ):
            return {
                "setpoint_command_state": "failed_timeout",
                "setpoint_pending": False,
                "setpoint_command_id": command_id,
                "setpoint_requested_target_c": requested_target_c,
                "setpoint_failure_reason": "device did not report requested target before timeout",
                "setpoint_command_age_ms": age_ms,
            }

        return {
            "setpoint_command_state": "pending_device_feedback",
            "setpoint_pending": True,
            "setpoint_command_id": command_id,
            "setpoint_requested_target_c": requested_target_c,
            "setpoint_failure_reason": None,
            "setpoint_command_age_ms": age_ms,
        }

    return {
        "setpoint_command_state": "confirmed",
        "setpoint_pending": False,
        "setpoint_command_id": None,
        "setpoint_requested_target_c": None,
        "setpoint_failure_reason": None,
        "setpoint_command_age_ms": None,
    }


def ingest_setpoint_command_outcome(
    device_external_id: str,
    zone_id: int,
    *,
    result: str,
    command_id: str | None = None,
    detail: str | None = None,
    requested_target_c: float | None = None,
    confirmed_target_c: float | None = None,
    payload: dict[str, Any] | None = None,
    confirmation_scope: str = "active",
) -> dict[str, Any]:
    normalized_result = str(result or "").strip().lower()
    command_had_terminal_outcome = False
    with get_connection() as conn:
        device = _resolve_device(conn, device_external_id)
        device_pk_id = int(device["id"])
        pending_events = _iter_recent_pending_setpoint_events(
            conn,
            device_pk_id=device_pk_id,
            zone_id=int(zone_id),
        )

        matched_command_id = str(command_id).strip() if command_id is not None else None
        if not matched_command_id and requested_target_c is not None:
            for candidate in pending_events:
                requested = candidate.get("requested_target_temperature_c")
                if _floats_close(requested, requested_target_c):
                    matched_command_id = candidate["command_id"]
                    break
        if not matched_command_id and pending_events:
            matched_command_id = pending_events[0]["command_id"]

        if matched_command_id and normalized_result not in {"confirmed", "accepted"}:
            prior_outcomes = conn.execute(
                """
                SELECT payload_json
                FROM event_log
                WHERE event_type = 'setpoint_command_outcome_received'
                  AND device_id = ? AND zone_id = ?
                ORDER BY id DESC
                LIMIT 100
                """,
                (device_pk_id, int(zone_id)),
            ).fetchall()
            for row in prior_outcomes:
                try:
                    prior = json.loads(row["payload_json"] or "{}")
                except json.JSONDecodeError:
                    continue
                if (
                    str(prior.get("command_id") or "") == matched_command_id
                    and str(prior.get("result") or "").strip().lower() in {"confirmed", "rejected", "failed"}
                ):
                    command_had_terminal_outcome = True
                    break

    event_payload: dict[str, Any] = {
        "device_id": device_external_id,
        "zone_id": int(zone_id),
        "result": normalized_result,
        "detail": detail,
        "command_id": matched_command_id,
        "requested_target_temperature_c": requested_target_c,
        "confirmed_target_temperature_c": confirmed_target_c,
        "confirmation_scope": confirmation_scope,
        "payload": payload or {},
    }

    outcome_event = log_event(
        "setpoint_command_outcome_received",
        domain_id=device.get("domain_id"),
        site_id=device.get("site_id"),
        device_pk_id=int(device["id"]),
        zone_id=int(zone_id),
        payload=event_payload,
    )

    # Only a confirmed outcome proves the controller applied the requested
    # target. An accepted outcome merely acknowledges the queued write.
    if normalized_result == "confirmed" and confirmed_target_c is not None and confirmation_scope != "profile":
        zone = upsert_zone_state(
            device_external_id,
            int(zone_id),
            target_temperature=float(confirmed_target_c),
            source="mqtt_setpoint_outcome",
        )
        log_event(
            "zone_setpoint_feedback_received",
            domain_id=device.get("domain_id"),
            site_id=device.get("site_id"),
            device_pk_id=int(device["id"]),
            zone_id=int(zone_id),
            payload={
                "device_id": device_external_id,
                "zone_id": int(zone_id),
                "command_id": matched_command_id,
                "previous_target_temperature_c": None,
                "confirmed_target_temperature_c": float(confirmed_target_c),
                "source": "mqtt_setpoint_outcome",
                "pending_cleared": True,
                "zone_target_after_update": zone.get("target_temperature_c"),
            },
        )

    if normalized_result not in {"confirmed", "accepted"} and not command_had_terminal_outcome:
        log_event(
            "setpoint_write_failed",
            domain_id=device.get("domain_id"),
            site_id=device.get("site_id"),
            device_pk_id=int(device["id"]),
            zone_id=int(zone_id),
            payload={
                "device_id": device_external_id,
                "zone_id": int(zone_id),
                "command_id": matched_command_id,
                "reason": detail or normalized_result or "failed",
            },
        )

    return {
        "command_id": matched_command_id,
        "event": outcome_event,
    }


class DomainModelError(ValueError):
    """Domain model validation/lookup errors."""


def _now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _new_uuid() -> str:
    return str(uuid.uuid4())


def _row_to_dict(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    return {k: row[k] for k in row.keys()}


def _parse_iso_datetime(raw: str | None) -> datetime | None:
    if not raw:
        return None
    normalized = raw.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _age_ms(raw: str | None, now: datetime | None = None) -> int | None:
    timestamp = _parse_iso_datetime(raw)
    if timestamp is None:
        return None
    ref = now or datetime.now(UTC)
    delta_ms = int((ref - timestamp).total_seconds() * 1000)
    return max(0, delta_ms)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _ingest_min_interval_ms() -> int:
    raw = os.getenv("ZMART_EDGE_INGEST_MIN_INTERVAL_MS", "0").strip()
    try:
        return max(0, int(raw))
    except ValueError:
        return 0


def _history_retention_days() -> int:
    raw = os.getenv("ZMART_EDGE_HISTORY_RETENTION_DAYS", "30").strip()
    try:
        return max(1, int(raw))
    except ValueError:
        return 30


HISTORY_PRUNE_INTERVAL_SECONDS = 3600.0
_last_history_prune: dict[int | None, float] = {}


def _prune_history(conn: Any, *, device_pk_id: int | None = None) -> None:
    # Pruning runs inside ingest transactions; throttle it so every MQTT message does not issue DELETEs that block each other.
    now_monotonic = time.monotonic()
    last_pruned = _last_history_prune.get(device_pk_id)
    if last_pruned is not None and now_monotonic - last_pruned < HISTORY_PRUNE_INTERVAL_SECONDS:
        return

    cutoff = (datetime.now(UTC) - timedelta(days=_history_retention_days())).replace(microsecond=0).isoformat()
    if device_pk_id is None:
        conn.execute("DELETE FROM temperature_history WHERE created_at < ?", (cutoff,))
        conn.execute("DELETE FROM setpoint_history WHERE created_at < ?", (cutoff,))
        conn.execute("DELETE FROM demand_history WHERE created_at < ?", (cutoff,))
        conn.execute("DELETE FROM device_health_history WHERE created_at < ?", (cutoff,))
    else:
        conn.execute("DELETE FROM temperature_history WHERE device_id = ? AND created_at < ?", (device_pk_id, cutoff))
        conn.execute("DELETE FROM setpoint_history WHERE device_id = ? AND created_at < ?", (device_pk_id, cutoff))
        conn.execute("DELETE FROM demand_history WHERE device_id = ? AND created_at < ?", (device_pk_id, cutoff))
        conn.execute("DELETE FROM device_health_history WHERE device_id = ? AND created_at < ?", (device_pk_id, cutoff))
    _last_history_prune[device_pk_id] = now_monotonic


def _parse_int_list_json(raw: str | None) -> list[int]:
    if not raw:
        return []
    try:
        values = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(values, list):
        return []
    result: list[int] = []
    for value in values:
        try:
            int_value = int(value)
        except (TypeError, ValueError):
            continue
        if int_value > 0:
            result.append(int_value)
    return sorted(set(result))


def _resolve_device(conn: Any, device_external_id: str) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT d.id, d.uuid, d.device_id, d.display_name, d.site_id, d.last_seen_at,
               s.uuid AS site_uuid, s.name AS site_name, s.domain_id,
               dm.uuid AS domain_uuid, dm.slug AS domain_slug, dm.name AS domain_name
        FROM devices d
        LEFT JOIN sites s ON s.id = d.site_id
        LEFT JOIN domains dm ON dm.id = s.domain_id
        WHERE d.device_id = ?
        """,
        (device_external_id,),
    ).fetchone()
    result = _row_to_dict(row)
    if result is None:
        raise RegistryNotFoundError("device not found")
    return result


def _resolve_site(conn: Any, site_ref: str) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT s.id, s.uuid, s.name, s.slug, s.address, s.latitude, s.longitude, s.domain_id,
               d.uuid AS domain_uuid, d.slug AS domain_slug, d.name AS domain_name
        FROM sites s
        JOIN domains d ON d.id = s.domain_id
        WHERE s.uuid = ? OR s.slug = ? OR CAST(s.id AS TEXT) = ?
        """,
        (site_ref, site_ref, site_ref),
    ).fetchone()
    result = _row_to_dict(row)
    if result is None:
        raise RegistryNotFoundError("site not found")
    return result


def ensure_default_zones(device_external_id: str, zone_count: int = 3) -> None:
    with get_connection() as conn:
        device = _resolve_device(conn, device_external_id)
        existing = conn.execute(
            "SELECT zone_id FROM zone_metadata WHERE device_id = ?",
            (device["id"],),
        ).fetchall()
        have = {int(row["zone_id"]) for row in existing}
        for zone_id in range(1, zone_count + 1):
            if zone_id in have:
                continue
            conn.execute(
                """
                INSERT INTO zone_metadata(uuid, device_id, zone_id, name, sort_order)
                VALUES (?, ?, ?, ?, ?)
                """,
                (_new_uuid(), device["id"], zone_id, f"zone-{zone_id}", zone_id),
            )
        conn.commit()


def ensure_default_channels(device_external_id: str, channel_count: int = 16) -> None:
    with get_connection() as conn:
        device = _resolve_device(conn, device_external_id)
        existing = conn.execute(
            "SELECT channel_id FROM channel_metadata WHERE device_id = ?",
            (device["id"],),
        ).fetchall()
        have = {int(row["channel_id"]) for row in existing}
        for channel_id in range(1, channel_count + 1):
            if channel_id in have:
                continue
            conn.execute(
                """
                INSERT INTO channel_metadata(uuid, device_id, channel_id, name, sort_order)
                VALUES (?, ?, ?, ?, ?)
                """,
                (_new_uuid(), device["id"], channel_id, f"channel-{channel_id}", channel_id),
            )
        conn.commit()


def list_device_zones(
    device_external_id: str,
    *,
    optimistic_setpoint: bool = True,
    include_unmapped: bool = False,
) -> list[dict[str, Any]]:
    # Postgres: default metadata rows are never deleted, so check them once per process.
    postgres = get_database_backend() == "postgres"
    if not postgres or device_external_id not in _default_metadata_ready_devices:
        ensure_default_zones(device_external_id)
        ensure_default_channels(device_external_id)
        if postgres:
            _default_metadata_ready_devices.add(device_external_id)
    with get_connection() as conn:
        _ensure_hvac_projection_schema(conn)
        device = _resolve_device(conn, device_external_id)
        rows = conn.execute(
            """
            SELECT zm.uuid AS zone_uuid, zm.zone_id, zm.name, zm.icon, zm.sort_order, zm.floor, zm.area_m2,
                   zs.thermostat_element_id, zs.controlled_element_ids_json, zs.assigned_channel_ids_json,
                   zs.current_temperature, zs.battery_percent, zs.target_temperature, zs.demand, zs.active, zs.fault,
                   zs.rssi_element_dbm, zs.rssi_control_unit_dbm,
                   zs.floor_temperature_c,
                   zs.configuration_json, zs.setpoint_profiles_json, zs.zone_mode,
                   zs.source_timestamp, zs.updated_at,
                   ds.online AS device_online
            FROM zone_metadata zm
            LEFT JOIN zone_state zs ON zs.device_id = zm.device_id AND zs.zone_id = zm.zone_id
            LEFT JOIN device_state ds ON ds.device_id = zm.device_id
            WHERE zm.device_id = ?
            ORDER BY zm.sort_order ASC, zm.zone_id ASC
            """,
            (device["id"],),
        ).fetchall()

        channel_link_rows = conn.execute(
            "SELECT channel_id, linked_zone_ids_json FROM channel_metadata WHERE device_id = ?",
            (device["id"],),
        ).fetchall()
        controlled_elements_by_channel: dict[int, list[int]] = {}
        for channel_row in channel_link_rows:
            channel_id = int(channel_row["channel_id"])
            controlled_elements_by_channel[channel_id] = sorted(
                _parse_int_list_json(channel_row["linked_zone_ids_json"])
            )
        has_controller_mapping = any(
            row["controlled_element_ids_json"] not in (None, "", "[]") for row in rows
        )
        if has_controller_mapping and not include_unmapped:
            rows = [
                row for row in rows
                if row["controlled_element_ids_json"] not in (None, "", "[]")
            ]
        has_assigned_channel_mapping = any(
            row["assigned_channel_ids_json"] not in (None, "", "[]") for row in rows
        )
        if has_assigned_channel_mapping and not include_unmapped:
            rows = [
                row for row in rows
                if row["assigned_channel_ids_json"] not in (None, "", "[]")
            ]

        now = datetime.now(UTC)
        command_states: dict[int, dict[str, Any]] = {}
        for row in rows:
            zid = int(row["zone_id"])
            command_states[zid] = _zone_setpoint_command_state(
                conn,
                device_pk_id=int(device["id"]),
                zone_id=zid,
                current_target_c=row["target_temperature"],
                now=now,
            )

    zones: list[dict[str, Any]] = []
    for row in rows:
        zone_state = command_states.get(int(row["zone_id"]), {})
        requested_target_c = zone_state.get("setpoint_requested_target_c")
        pending = bool(zone_state.get("setpoint_pending", False))
        displayed_target_c = (
            requested_target_c
            if optimistic_setpoint and pending and requested_target_c is not None
            else row["target_temperature"]
        )
        source_age_ms = _age_ms(row["source_timestamp"], now)
        device_online = row["device_online"]
        inferred_online = source_age_ms is not None and source_age_ms <= 120_000
        raw_fault = row["fault"]
        normalized_fault = None if isinstance(raw_fault, str) and raw_fault.strip().lower() in {"false", "0", "none", "null", ""} else raw_fault
        zones.append(
            {
                "zone_uuid": row["zone_uuid"],
                "zone_id": row["zone_id"],
                "zone_key": f"zone-{row['zone_id']}",
                "name": row["name"],
                "icon": row["icon"],
                "sort_order": row["sort_order"],
                "floor": row["floor"],
                "area_m2": row["area_m2"],
                "current_temperature_c": row["current_temperature"],
                "battery_percent": row["battery_percent"],
                "rssi_element_dbm": row["rssi_element_dbm"],
                "rssi_control_unit_dbm": row["rssi_control_unit_dbm"],
                "floor_temperature_c": row["floor_temperature_c"],
                "configuration": json.loads(row["configuration_json"]) if row["configuration_json"] else None,
                "setpoint_profiles": json.loads(row["setpoint_profiles_json"]) if row["setpoint_profiles_json"] else {},
                "setpoint_mode": row["zone_mode"],
                "target_temperature_c": displayed_target_c,
                "demand": None if row["demand"] is None else bool(row["demand"]),
                "active": None if row["active"] is None else bool(row["active"]),
                "fault": normalized_fault,
                "updated_at": row["updated_at"],
                "source_timestamp": row["source_timestamp"],
                "freshness_age_ms": _age_ms(row["updated_at"], now),
                "online": bool(device_online) if device_online is not None else inferred_online,
                "thermostat_element_id": row["thermostat_element_id"],
                "controlled_element_ids": (
                    _parse_int_list_json(row["controlled_element_ids_json"])
                    if row["controlled_element_ids_json"] not in (None, "")
                    else controlled_elements_by_channel.get(int(row["zone_id"]), [])
                ),
                "assigned_channel_ids": _parse_int_list_json(row["assigned_channel_ids_json"])
                    if row["assigned_channel_ids_json"] not in (None, "") else [],
                "setpoint_command_state": zone_state.get("setpoint_command_state", "confirmed"),
                "setpoint_pending": pending,
                "setpoint_command_id": zone_state.get("setpoint_command_id"),
                "setpoint_requested_target_c": zone_state.get("setpoint_requested_target_c"),
                "setpoint_failure_reason": zone_state.get("setpoint_failure_reason"),
                "setpoint_command_age_ms": zone_state.get("setpoint_command_age_ms"),
            }
        )
    return zones


def get_device_zone(
    device_external_id: str,
    zone_id: int,
    *,
    optimistic_setpoint: bool = True,
    include_unmapped: bool = False,
) -> dict[str, Any]:
    ensure_default_zones(device_external_id, zone_count=max(3, int(zone_id)))
    zones = list_device_zones(
        device_external_id,
        optimistic_setpoint=optimistic_setpoint,
        include_unmapped=include_unmapped,
    )
    for zone in zones:
        if int(zone["zone_id"]) == int(zone_id):
            return zone
    raise RegistryNotFoundError("zone not found")


def list_device_channels(device_external_id: str) -> list[dict[str, Any]]:
    ensure_default_channels(device_external_id)
    with get_connection() as conn:
        device = _resolve_device(conn, device_external_id)
        rows = conn.execute(
            """
                 SELECT cm.uuid AS channel_uuid, cm.channel_id, cm.name, cm.icon, cm.sort_order, cm.linked_zone_ids_json,
                   cs.active, cs.fault, cs.source_timestamp, cs.updated_at,
                   ds.online AS device_online
            FROM channel_metadata cm
            LEFT JOIN channel_state cs ON cs.device_id = cm.device_id AND cs.channel_id = cm.channel_id
            LEFT JOIN device_state ds ON ds.device_id = cm.device_id
            WHERE cm.device_id = ?
            ORDER BY cm.sort_order ASC, cm.channel_id ASC
            """,
            (device["id"],),
        ).fetchall()

    channels: list[dict[str, Any]] = []
    now = datetime.now(UTC)
    for row in rows:
        channels.append(
            {
                "channel_uuid": row["channel_uuid"],
                "channel_id": row["channel_id"],
                "name": row["name"],
                "icon": row["icon"],
                "sort_order": row["sort_order"],
                "linked_zone_ids": _parse_int_list_json(row["linked_zone_ids_json"]),
                "active": None if row["active"] is None else bool(row["active"]),
                "fault": row["fault"],
                "updated_at": row["updated_at"],
                "source_timestamp": row["source_timestamp"],
                "freshness_age_ms": _age_ms(row["updated_at"], now),
                "online": bool(row["device_online"]) if row["device_online"] is not None else bool(device["last_seen_at"]),
            }
        )
    return channels


def get_device_channel(device_external_id: str, channel_id: int) -> dict[str, Any]:
    channels = list_device_channels(device_external_id)
    for channel in channels:
        if int(channel["channel_id"]) == int(channel_id):
            return channel
    raise RegistryNotFoundError("channel not found")


def _write_zone_metadata(
    device_external_id: str,
    zone_id: int,
    *,
    name: str | None = None,
    icon: str | None = None,
    sort_order: int | None = None,
    floor: str | None = None,
    area_m2: float | None = None,
) -> dict[str, Any]:
    if zone_id < 1:
        raise DomainModelError("zone_id must be >= 1")

    ensure_default_zones(device_external_id)
    now = _now_iso()
    with get_connection() as conn:
        device = _resolve_device(conn, device_external_id)
        row = conn.execute(
            "SELECT id FROM zone_metadata WHERE device_id = ? AND zone_id = ?",
            (device["id"], zone_id),
        ).fetchone()
        if row is None:
            raise RegistryNotFoundError("zone not found")

        current = conn.execute(
            "SELECT name, icon, sort_order, floor, area_m2 FROM zone_metadata WHERE id = ?",
            (row["id"],),
        ).fetchone()
        conn.execute(
            """
            UPDATE zone_metadata
            SET name = ?,
                icon = ?,
                sort_order = ?,
                floor = ?,
                area_m2 = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                name if name is not None else current["name"],
                icon if icon is not None else current["icon"],
                sort_order if sort_order is not None else current["sort_order"],
                floor if floor is not None else current["floor"],
                area_m2 if area_m2 is not None else current["area_m2"],
                now,
                row["id"],
            ),
        )
        conn.commit()

    return get_device_zone(device_external_id, zone_id, include_unmapped=True)


def rename_zone(device_external_id: str, zone_id: int, name: str) -> dict[str, Any]:
    if not name.strip():
        raise DomainModelError("name is required")
    return _write_zone_metadata(device_external_id, zone_id, name=name.strip())


def set_zone_metadata(
    device_external_id: str,
    zone_id: int,
    *,
    name: str | None = None,
    icon: str | None = None,
    sort_order: int | None = None,
    floor: str | None = None,
    area_m2: float | None = None,
) -> dict[str, Any]:
    if name is not None and not name.strip():
        raise DomainModelError("name cannot be blank")
    return _write_zone_metadata(
        device_external_id,
        zone_id,
        name=name.strip() if name is not None else None,
        icon=icon,
        sort_order=sort_order,
        floor=floor,
        area_m2=area_m2,
    )


def _write_channel_metadata(
    device_external_id: str,
    channel_id: int,
    *,
    name: str | None = None,
    icon: str | None = None,
    sort_order: int | None = None,
) -> dict[str, Any]:
    if channel_id < 1:
        raise DomainModelError("channel_id must be >= 1")

    ensure_default_channels(device_external_id)
    now = _now_iso()
    with get_connection() as conn:
        device = _resolve_device(conn, device_external_id)
        row = conn.execute(
            "SELECT id FROM channel_metadata WHERE device_id = ? AND channel_id = ?",
            (device["id"], channel_id),
        ).fetchone()
        if row is None:
            raise RegistryNotFoundError("channel not found")

        current = conn.execute(
            "SELECT name, icon, sort_order FROM channel_metadata WHERE id = ?",
            (row["id"],),
        ).fetchone()
        conn.execute(
            """
            UPDATE channel_metadata
            SET name = ?,
                icon = ?,
                sort_order = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                name if name is not None else current["name"],
                icon if icon is not None else current["icon"],
                sort_order if sort_order is not None else current["sort_order"],
                now,
                row["id"],
            ),
        )
        conn.commit()

    return get_device_channel(device_external_id, channel_id)


def set_channel_zone_links(device_external_id: str, channel_id: int, zone_ids: list[int]) -> dict[str, Any]:
    ensure_default_channels(device_external_id)
    max_zone_id = 3
    if zone_ids:
        max_zone_id = max(max_zone_id, max(int(zone_id) for zone_id in zone_ids))
    ensure_default_zones(device_external_id, zone_count=max_zone_id)

    cleaned = sorted({int(zone_id) for zone_id in zone_ids if int(zone_id) > 0})
    now = _now_iso()
    with get_connection() as conn:
        device = _resolve_device(conn, device_external_id)

        existing = conn.execute(
            "SELECT 1 FROM channel_metadata WHERE device_id = ? AND channel_id = ?",
            (device["id"], channel_id),
        ).fetchone()
        if existing is None:
            raise RegistryNotFoundError("channel not found")

        if cleaned:
            placeholders = ",".join("?" for _ in cleaned)
            valid_rows = conn.execute(
                f"SELECT zone_id FROM zone_metadata WHERE device_id = ? AND zone_id IN ({placeholders})",
                (device["id"], *cleaned),
            ).fetchall()
            valid_zone_ids = {int(row["zone_id"]) for row in valid_rows}
            missing = [zone_id for zone_id in cleaned if zone_id not in valid_zone_ids]
            if missing:
                raise DomainModelError("zone_ids contain unknown zones for this device")

        conn.execute(
            """
            UPDATE channel_metadata
            SET linked_zone_ids_json = ?,
                updated_at = ?
            WHERE device_id = ? AND channel_id = ?
            """,
            (json.dumps(cleaned, separators=(",", ":")), now, device["id"], channel_id),
        )
        conn.commit()

    return get_device_channel(device_external_id, channel_id)


def set_channel_metadata(
    device_external_id: str,
    channel_id: int,
    *,
    name: str | None = None,
    icon: str | None = None,
    sort_order: int | None = None,
) -> dict[str, Any]:
    if name is not None and not name.strip():
        raise DomainModelError("name cannot be blank")
    return _write_channel_metadata(
        device_external_id,
        channel_id,
        name=name.strip() if name is not None else None,
        icon=icon,
        sort_order=sort_order,
    )


def upsert_channel_state(
    device_external_id: str,
    channel_id: int,
    *,
    active: bool | None = None,
    fault: str | None = None,
    source: str = "rest",
    source_timestamp: str | None = None,
) -> dict[str, Any]:
    ensure_default_channels(device_external_id)
    now = _now_iso()
    with get_connection() as conn:
        device = _resolve_device(conn, device_external_id)
        row = conn.execute(
            "SELECT active, fault FROM channel_state WHERE device_id = ? AND channel_id = ?",
            (device["id"], channel_id),
        ).fetchone()
        persisted_active = row["active"] if active is None and row is not None else (None if active is None else int(bool(active)))
        persisted_fault = row["fault"] if fault is None and row is not None else fault
        conn.execute(
            """
            INSERT INTO channel_state(device_id, channel_id, active, fault, source_timestamp, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(device_id, channel_id) DO UPDATE SET
                active = excluded.active,
                fault = excluded.fault,
                source_timestamp = excluded.source_timestamp,
                updated_at = excluded.updated_at
            """,
            (
                device["id"],
                channel_id,
                persisted_active,
                persisted_fault,
                source_timestamp or now,
                now,
            ),
        )
        conn.commit()

    result = get_device_channel(device_external_id, channel_id)
    if active is not None:
        log_event(
            "channel_state_updated",
            domain_id=device.get("domain_id"),
            site_id=device.get("site_id"),
            device_pk_id=device["id"],
            payload={"device_id": device_external_id, "channel_id": channel_id, "active": bool(active), "source": source},
        )
    return result


def ingest_device_twin_snapshot(
    device_external_id: str,
    *,
    source: str,
    source_timestamp: str | None,
    firmware_version: str | None,
    online: bool | None,
    mqtt_connected: bool | None,
    last_error: str | None,
    zones: list[dict[str, Any]] | None,
    channels: list[dict[str, Any]] | None,
    publish_zone_state_update_hook: Callable[[str, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "source": source,
                "source_timestamp": source_timestamp,
                "firmware_version": firmware_version,
                "online": online,
                "mqtt_connected": mqtt_connected,
                "last_error": last_error,
                "zones": zones or [],
                "channels": channels or [],
            },
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    now_iso = _now_iso()

    with get_connection() as conn:
        device = _resolve_device(conn, device_external_id)
        current_state = conn.execute(
            "SELECT source_timestamp FROM device_state WHERE device_id = ?",
            (device["id"],),
        ).fetchone()
        current_source_timestamp = None if current_state is None else current_state["source_timestamp"]
        incoming_dt = _parse_iso_datetime(source_timestamp)
        current_dt = _parse_iso_datetime(current_source_timestamp)
        if incoming_dt is not None and current_dt is not None and incoming_dt < current_dt:
            return {
                "device_id": device_external_id,
                "source": source,
                "source_timestamp": source_timestamp,
                "zone_updates": 0,
                "channel_updates": 0,
                "applied": False,
                "skip_reason": "stale_source_timestamp",
            }
        if firmware_version is not None and str(firmware_version).strip() != "":
            conn.execute(
                "UPDATE devices SET firmware_version = ? WHERE id = ?",
                (str(firmware_version).strip(), device["id"]),
            )
        ingest_row = conn.execute(
            "SELECT last_source, last_payload_hash, last_ingested_at FROM twin_ingest_state WHERE device_id = ?",
            (device["id"],),
        ).fetchone()

        min_interval_ms = _ingest_min_interval_ms()
        last_ingested_at = None if ingest_row is None else ingest_row["last_ingested_at"]
        if min_interval_ms > 0 and last_ingested_at:
            elapsed = _age_ms(last_ingested_at)
            if elapsed is not None and elapsed < min_interval_ms:
                conn.execute(
                    """
                    INSERT INTO twin_ingest_state(device_id, last_source, last_payload_hash, last_ingested_at, last_result)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(device_id) DO UPDATE SET
                        last_source = excluded.last_source,
                        last_payload_hash = excluded.last_payload_hash,
                        last_ingested_at = excluded.last_ingested_at,
                        last_result = excluded.last_result
                    """,
                    (device["id"], source, fingerprint, now_iso, "rate_limited"),
                )
                conn.commit()
                return {
                    "device_id": device_external_id,
                    "source": source,
                    "source_timestamp": source_timestamp,
                    "zone_updates": 0,
                    "channel_updates": 0,
                    "applied": False,
                    "skip_reason": "rate_limited",
                }

        dedup_enabled = _env_bool("ZMART_EDGE_INGEST_DEDUP_ENABLED", True)
        if dedup_enabled and ingest_row is not None:
            if ingest_row["last_source"] == source and ingest_row["last_payload_hash"] == fingerprint:
                conn.execute(
                    """
                    INSERT INTO twin_ingest_state(device_id, last_source, last_payload_hash, last_ingested_at, last_result)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(device_id) DO UPDATE SET
                        last_source = excluded.last_source,
                        last_payload_hash = excluded.last_payload_hash,
                        last_ingested_at = excluded.last_ingested_at,
                        last_result = excluded.last_result
                    """,
                    (device["id"], source, fingerprint, now_iso, "deduplicated"),
                )

                # Keep freshness moving on heartbeat payloads even when deduplicated.
                conn.execute(
                    """
                    INSERT INTO device_state(device_id, online, mqtt_connected, last_seen_at, source_timestamp, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(device_id) DO UPDATE SET
                        online = COALESCE(excluded.online, device_state.online),
                        mqtt_connected = COALESCE(excluded.mqtt_connected, device_state.mqtt_connected),
                        last_seen_at = excluded.last_seen_at,
                        source_timestamp = COALESCE(excluded.source_timestamp, device_state.source_timestamp),
                        updated_at = excluded.updated_at
                    """,
                    (
                        device["id"],
                        None if online is None else int(bool(online)),
                        None if mqtt_connected is None else int(bool(mqtt_connected)),
                        now_iso,
                        source_timestamp,
                        now_iso,
                    ),
                )

                for zone in zones or []:
                    zone_id = int(zone["zone_id"])
                    conn.execute(
                        """
                        UPDATE zone_state
                        SET updated_at = ?,
                            source_timestamp = COALESCE(?, source_timestamp),
                            source = ?
                        WHERE device_id = ? AND zone_id = ?
                        """,
                        (now_iso, source_timestamp, source, device["id"], zone_id),
                    )

                for channel in channels or []:
                    channel_id = int(channel["channel_id"])
                    conn.execute(
                        """
                        UPDATE channel_state
                        SET updated_at = ?,
                            source_timestamp = COALESCE(?, source_timestamp)
                        WHERE device_id = ? AND channel_id = ?
                        """,
                        (now_iso, source_timestamp, device["id"], channel_id),
                    )

                conn.commit()
                return {
                    "device_id": device_external_id,
                    "source": source,
                    "source_timestamp": source_timestamp,
                    "zone_updates": 0,
                    "channel_updates": 0,
                    "applied": False,
                    "skip_reason": "deduplicated",
                }

    device_state = upsert_device_state(
        device_external_id,
        online=online,
        mqtt_connected=mqtt_connected,
        source=source,
        source_timestamp=source_timestamp,
        last_error=last_error,
    )

    with get_connection() as conn:
        device = _resolve_device(conn, device_external_id)
        device_pk_id = int(device["id"])
        device_domain_id = device.get("domain_id")
        device_site_id = device.get("site_id")

    zone_count = 0
    setpoint_feedback_count = 0
    for zone in zones or []:
        zone_id = int(zone["zone_id"])
        reported_target_c = zone.get("target_temperature_c")
        try:
            previous_zone = get_device_zone(device_external_id, zone_id, optimistic_setpoint=False)
            previous_target_c = previous_zone.get("target_temperature_c")
        except RegistryNotFoundError:
            # A complete controller snapshot may introduce a channel before
            # its metadata/mapping has been materialised in Edge.
            previous_target_c = None
        zone_demand = zone.get("demand")
        zone_active = zone.get("active")
        if zone_demand is None and zone.get("heating") is not None:
            zone_demand = bool(zone["heating"])
        if zone_active is None and zone.get("heating") is not None:
            zone_active = bool(zone["heating"])
        if zone_demand is None and zone_active is not None:
            zone_demand = bool(zone_active)
        persisted_zone = upsert_zone_state(
            device_external_id,
            zone_id,
            current_temperature=zone.get("current_temperature_c"),
            battery_percent=zone.get("battery_percent"),
            target_temperature=zone.get("target_temperature_c"),
            zone_mode=zone.get("zone_mode"),
            demand=zone_demand,
            active=zone_active,
            fault=zone.get("fault"),
            source=source,
            source_timestamp=source_timestamp,
            thermostat_element_id=zone.get("thermostat_element_id"),
            controlled_element_ids=[int(value) for value in zone.get("controlled_element_ids", []) if isinstance(value, int)],
            assigned_channel_ids=[int(value) for value in zone.get("assigned_channel_ids", []) if isinstance(value, int)],
            rssi_element_dbm=zone.get("rssi_element_dbm"),
            rssi_control_unit_dbm=zone.get("rssi_control_unit_dbm"),
            floor_temperature_c=zone.get("floor_temperature_c"),
            floor_temperature_provided="floor_temperature_c" in zone,
            configuration=zone.get("configuration"),
            setpoint_profiles=(
                zone["setpoint_profiles"]
                if zone.get("setpoint_profiles")
                else None
            ),
        )
        if publish_zone_state_update_hook is not None:
            publish_zone_state_update_hook(device_external_id, persisted_zone)
        if (
            source != "mobile_api"
            and reported_target_c is not None
            and not _floats_close(previous_target_c, reported_target_c)
        ):
            with get_connection() as conn:
                matched_command_id = _find_pending_setpoint_command_id(
                    conn,
                    device_pk_id=device_pk_id,
                    zone_id=zone_id,
                    confirmed_target_c=float(reported_target_c),
                )
            log_event(
                "zone_setpoint_feedback_received",
                domain_id=device_domain_id,
                site_id=device_site_id,
                device_pk_id=device_pk_id,
                zone_id=zone_id,
                payload={
                    "device_id": device_external_id,
                    "zone_id": zone_id,
                    "previous_target_temperature_c": previous_target_c,
                    "confirmed_target_temperature_c": float(reported_target_c),
                    "source": source,
                    "command_id": matched_command_id,
                    "pending_cleared": matched_command_id is not None,
                },
            )
            setpoint_feedback_count += 1
        zone_count += 1

    # The controller is authoritative for channel -> element assignments.
    # Store the reported mapping, rather than maintaining a manually curated
    # list in Edge. Here zone_id is the channel/zone ID in the channel-centric
    # HVAC model.
    if zones and any(zone.get("controlled_element_ids") is not None for zone in zones):
        ensure_default_channels(device_external_id)
        with get_connection() as conn:
            device = _resolve_device(conn, device_external_id)
            # A device twin is a complete controller snapshot. Clear old
            # mappings first so removed channels/elements cannot remain as
            # phantom HVAC zones in Edge.
            conn.execute(
                """
                UPDATE channel_metadata
                SET linked_zone_ids_json = '[]', updated_at = ?
                WHERE device_id = ?
                """,
                (now_iso, device["id"]),
            )
            for zone in zones:
                channel_id = int(zone["zone_id"])
                element_ids = sorted({int(item) for item in (zone.get("controlled_element_ids") or []) if int(item) > 0})
                conn.execute(
                    """
                    UPDATE channel_metadata
                    SET linked_zone_ids_json = ?, updated_at = ?
                    WHERE device_id = ? AND channel_id = ?
                    """,
                    (json.dumps(element_ids, separators=(",", ":")), now_iso, device["id"], channel_id),
                )
            conn.commit()

    channel_count = 0
    for channel in channels or []:
        channel_id = int(channel["channel_id"])
        upsert_channel_state(
            device_external_id,
            channel_id,
            active=channel.get("active"),
            fault=channel.get("fault"),
            source=source,
            source_timestamp=source_timestamp,
        )
        channel_count += 1

    with get_connection() as conn:
        device = _resolve_device(conn, device_external_id)
        conn.execute(
            """
            INSERT INTO twin_ingest_state(device_id, last_source, last_payload_hash, last_ingested_at, last_applied_at, last_result)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(device_id) DO UPDATE SET
                last_source = excluded.last_source,
                last_payload_hash = excluded.last_payload_hash,
                last_ingested_at = excluded.last_ingested_at,
                last_applied_at = excluded.last_applied_at,
                last_result = excluded.last_result
            """,
            (device["id"], source, fingerprint, now_iso, now_iso, "applied"),
        )
        conn.commit()

    return {
        "device_id": device_external_id,
        "source": source,
        "source_timestamp": source_timestamp,
        "device_state": device_state,
        "zone_updates": zone_count,
        "channel_updates": channel_count,
        "setpoint_feedback_events": setpoint_feedback_count,
        "applied": True,
    }


def get_device_freshness(device_external_id: str) -> dict[str, Any]:
    now = datetime.now(UTC)
    zones = list_device_zones(device_external_id)
    channels = list_device_channels(device_external_id)

    with get_connection() as conn:
        device = _resolve_device(conn, device_external_id)
        row = conn.execute(
            "SELECT updated_at, source_timestamp, online, mqtt_connected FROM device_state WHERE device_id = ?",
            (device["id"],),
        ).fetchone()

    device_updated_at = None if row is None else row["updated_at"]
    source_timestamp = None if row is None else row["source_timestamp"]

    return {
        "device_id": device_external_id,
        "device": {
            "online": None if row is None or row["online"] is None else bool(row["online"]),
            "mqtt_connected": None if row is None or row["mqtt_connected"] is None else bool(row["mqtt_connected"]),
            "updated_at": device_updated_at,
            "source_timestamp": source_timestamp,
            "freshness_age_ms": _age_ms(device_updated_at, now),
        },
        "zones": [
            {
                "zone_id": zone["zone_id"],
                "updated_at": zone["updated_at"],
                "source_timestamp": zone["source_timestamp"],
                "freshness_age_ms": zone.get("freshness_age_ms"),
            }
            for zone in zones
        ],
        "channels": [
            {
                "channel_id": channel["channel_id"],
                "updated_at": channel["updated_at"],
                "source_timestamp": channel["source_timestamp"],
                "freshness_age_ms": channel.get("freshness_age_ms"),
            }
            for channel in channels
        ],
    }


_HISTORY_WINDOWS: dict[str, tuple[timedelta, int]] = {
    "1h": (timedelta(hours=1), 60),
    "24h": (timedelta(hours=24), 300),
    "7d": (timedelta(days=7), 3600),
    "30d": (timedelta(days=30), 21600),
}


def _history_window(window: str) -> tuple[timedelta, int]:
    if window not in _HISTORY_WINDOWS:
        raise DomainModelError("window must be one of: 1h, 24h, 7d, 30d")
    return _HISTORY_WINDOWS[window]


def _aggregate_numeric_points(
    rows: list[Any],
    *,
    value_key: str,
    bucket_seconds: int,
    now: datetime,
    strategy: str = "avg",
    binary: bool = False,
) -> list[dict[str, Any]]:
    grouped: dict[int, list[float]] = {}
    for row in rows:
        created = _parse_iso_datetime(row["created_at"])
        if created is None:
            continue
        value = row[value_key]
        if value is None:
            continue
        epoch = int(created.timestamp())
        bucket = epoch - (epoch % bucket_seconds)
        grouped.setdefault(bucket, []).append(float(value))

    result: list[dict[str, Any]] = []
    for bucket in sorted(grouped.keys()):
        values = grouped[bucket]
        if strategy == "last":
            bucket_value = values[-1]
        else:
            bucket_value = sum(values) / len(values)

        if binary:
            bucket_value = 1.0 if bucket_value >= 0.5 else 0.0

        bucket_dt = datetime.fromtimestamp(bucket, tz=UTC)
        result.append({"bucket_start": bucket_dt.isoformat(), "value": round(bucket_value, 3), "age_ms": _age_ms(bucket_dt.isoformat(), now)})
    return result


def _series_numeric_points(rows: list[Any], *, value_key: str, now: datetime, binary: bool = False) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in rows:
        created_at = row["created_at"]
        created = _parse_iso_datetime(created_at)
        if created is None:
            continue

        value = row[value_key]
        if value is None:
            continue

        point_value = float(value)
        if binary:
            point_value = 1.0 if point_value >= 0.5 else 0.0

        result.append({
            "bucket_start": created.isoformat(),
            "value": round(point_value, 3),
            "age_ms": _age_ms(created.isoformat(), now),
        })
    return result


def get_zone_history(zone_ref: str, *, window: str = "24h", offset_ms: int = 0) -> dict[str, Any]:
    span, bucket_seconds = _history_window(window)
    base_now = datetime.now(UTC)
    now = (base_now - timedelta(milliseconds=max(0, offset_ms))).replace(microsecond=0)
    now_iso = now.isoformat()
    cutoff = (now - span).replace(microsecond=0).isoformat()
    device_external_id, zone_id = resolve_zone_ref(zone_ref)

    with get_connection() as conn:
        device = _resolve_device(conn, device_external_id)
        temp_rows = conn.execute(
            """
            SELECT current_temperature, target_temperature, created_at
            FROM temperature_history
            WHERE device_id = ? AND zone_id = ? AND created_at >= ? AND created_at <= ?
            ORDER BY created_at ASC
            """,
            (device["id"], zone_id, cutoff, now_iso),
        ).fetchall()
        setpoint_rows = conn.execute(
            """
            SELECT target_temperature, created_at
            FROM setpoint_history
            WHERE device_id = ? AND zone_id = ? AND created_at >= ? AND created_at <= ?
            ORDER BY created_at ASC
            """,
            (device["id"], zone_id, cutoff, now_iso),
        ).fetchall()
        demand_rows = conn.execute(
            """
            SELECT demand, created_at
            FROM demand_history
            WHERE device_id = ? AND zone_id = ? AND created_at >= ? AND created_at <= ?
            ORDER BY created_at ASC
            """,
            (device["id"], zone_id, cutoff, now_iso),
        ).fetchall()

    temperature_current = _aggregate_numeric_points(temp_rows, value_key="current_temperature", bucket_seconds=bucket_seconds, now=now)
    temperature_target = _aggregate_numeric_points(temp_rows, value_key="target_temperature", bucket_seconds=bucket_seconds, now=now)
    setpoint_points = _aggregate_numeric_points(setpoint_rows, value_key="target_temperature", bucket_seconds=bucket_seconds, now=now)
    demand_points = _series_numeric_points(demand_rows, value_key="demand", now=now, binary=True)

    return {
        "device_id": device_external_id,
        "zone_id": zone_id,
        "zone_ref": zone_ref,
        "window": window,
        "offset_ms": max(0, offset_ms),
        "window_start": cutoff,
        "window_end": now.isoformat(),
        "bucket_seconds": bucket_seconds,
        "temperature_current": temperature_current,
        "temperature_target": temperature_target,
        "setpoint": setpoint_points,
        "demand": demand_points,
    }


def get_device_history(device_external_id: str, *, window: str = "24h", offset_ms: int = 0) -> dict[str, Any]:
    span, bucket_seconds = _history_window(window)
    base_now = datetime.now(UTC)
    now = (base_now - timedelta(milliseconds=max(0, offset_ms))).replace(microsecond=0)
    now_iso = now.isoformat()
    cutoff_dt = (now - span).replace(microsecond=0)
    cutoff = cutoff_dt.isoformat()

    def _with_baseline(points: list[dict[str, Any]], baseline: Any) -> list[dict[str, Any]]:
        if baseline is None:
            return points

        baseline_value = float(baseline)
        baseline_point = {
            "bucket_start": cutoff,
            "value": round(baseline_value, 3),
            "age_ms": _age_ms(cutoff, now),
        }

        if not points:
            return [baseline_point]

        first_dt = _parse_iso_datetime(points[0].get("bucket_start"))
        if first_dt is None or first_dt > cutoff_dt:
            return [baseline_point, *points]
        return points

    with get_connection() as conn:
        device = _resolve_device(conn, device_external_id)
        baseline_row = conn.execute(
            """
            SELECT online, mqtt_connected, created_at
            FROM device_health_history
            WHERE device_id = ? AND created_at < ?
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (device["id"], cutoff),
        ).fetchone()
        health_rows = conn.execute(
            """
            SELECT online, mqtt_connected, created_at
            FROM device_health_history
            WHERE device_id = ? AND created_at >= ? AND created_at <= ?
            ORDER BY created_at ASC
            """,
            (device["id"], cutoff, now_iso),
        ).fetchall()

    online_points = _aggregate_numeric_points(health_rows, value_key="online", bucket_seconds=bucket_seconds, now=now)
    mqtt_points = _aggregate_numeric_points(health_rows, value_key="mqtt_connected", bucket_seconds=bucket_seconds, now=now)
    if baseline_row is not None:
        online_points = _with_baseline(online_points, baseline_row["online"])
        mqtt_points = _with_baseline(mqtt_points, baseline_row["mqtt_connected"])

    return {
        "device_id": device_external_id,
        "window": window,
        "offset_ms": max(0, offset_ms),
        "window_start": cutoff,
        "window_end": now.isoformat(),
        "bucket_seconds": bucket_seconds,
        "online": online_points,
        "mqtt_connected": mqtt_points,
    }


def _insert_notifications_for_event(conn: Any, event_id: int, event_type: str) -> list[dict[str, Any]]:
    if event_type not in NOTIFICATION_EVENT_TYPES:
        return []
    users = conn.execute("SELECT id FROM users WHERE enabled = 1").fetchall()
    now = _now_iso()
    created: list[dict[str, Any]] = []
    for row in users:
        notification_uuid = _new_uuid()
        conn.execute(
            """
            INSERT INTO notifications(uuid, user_id, event_id, read, created_at)
            VALUES (?, ?, ?, 0, ?)
            """,
            (notification_uuid, row["id"], event_id, now),
        )
        created.append(
            {
                "notification_id": notification_uuid,
                "user_id": int(row["id"]),
                "event_id": int(event_id),
                "read": False,
                "created_at": now,
            }
        )
    return created


def log_event(
    event_type: str,
    *,
    domain_id: int | None = None,
    site_id: int | None = None,
    device_pk_id: int | None = None,
    zone_id: int | None = None,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = _now_iso()
    payload_json = json.dumps(payload or {}, separators=(",", ":"), sort_keys=True)
    created_notifications: list[dict[str, Any]] = []
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO event_log(uuid, event_type, domain_id, site_id, device_id, zone_id, payload_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (_new_uuid(), event_type, domain_id, site_id, device_pk_id, zone_id, payload_json, now),
        )
        created_notifications = _insert_notifications_for_event(conn, int(cur.lastrowid), event_type)
        row = conn.execute(
            "SELECT id, uuid, event_type, domain_id, site_id, device_id, zone_id, payload_json, created_at FROM event_log WHERE id = ?",
            (cur.lastrowid,),
        ).fetchone()
        conn.commit()
    event = _row_to_dict(row) or {}
    try:
        payload_dict = json.loads(event.get("payload_json") or "{}")
    except json.JSONDecodeError:
        payload_dict = {}
    event_for_emit = {
        "event_id": event.get("uuid"),
        "event_type": event.get("event_type"),
        "domain_id": event.get("domain_id"),
        "site_id": event.get("site_id"),
        "device_id": event.get("device_id"),
        "zone_id": event.get("zone_id"),
        "payload": payload_dict,
        "created_at": event.get("created_at"),
    }

    if _EVENT_EMIT_HOOK is not None:
        try:
            _EVENT_EMIT_HOOK(event_for_emit)
        except Exception:
            pass
    if _NOTIFICATION_EMIT_HOOK is not None and created_notifications:
        for notification in created_notifications:
            enriched = {
                **notification,
                "event": event_for_emit,
            }
            try:
                _NOTIFICATION_EMIT_HOOK(enriched)
            except Exception:
                continue

    return event


def upsert_device_state(
    device_external_id: str,
    *,
    online: bool | None = None,
    mqtt_connected: bool | None = None,
    source: str = "rest",
    source_timestamp: str | None = None,
    last_error: str | None = None,
) -> dict[str, Any]:
    now = _now_iso()
    with get_connection() as conn:
        device = _resolve_device(conn, device_external_id)
        existing = conn.execute(
            "SELECT online, mqtt_connected FROM device_state WHERE device_id = ?",
            (device["id"],),
        ).fetchone()
        prev_online = None if existing is None else existing["online"]
        prev_mqtt = None if existing is None else existing["mqtt_connected"]

        conn.execute(
            """
            INSERT INTO device_state(device_id, online, mqtt_connected, last_seen_at, source_timestamp, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(device_id) DO UPDATE SET
                online = excluded.online,
                mqtt_connected = excluded.mqtt_connected,
                last_seen_at = excluded.last_seen_at,
                source_timestamp = excluded.source_timestamp,
                updated_at = excluded.updated_at
            """,
            (
                device["id"],
                None if online is None else int(bool(online)),
                None if mqtt_connected is None else int(bool(mqtt_connected)),
                now if online else None,
                source_timestamp or now,
                now,
            ),
        )

        conn.execute(
            "UPDATE devices SET last_seen_at = ? WHERE id = ?",
            (now if online else None, device["id"]),
        )

        conn.execute(
            """
            INSERT INTO device_health_history(uuid, device_id, online, mqtt_connected, last_error, source, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _new_uuid(),
                device["id"],
                None if online is None else int(bool(online)),
                None if mqtt_connected is None else int(bool(mqtt_connected)),
                last_error,
                source,
                now,
            ),
        )

        _prune_history(conn, device_pk_id=device["id"])

        state_row = conn.execute(
            "SELECT device_id, online, mqtt_connected, last_seen_at, source_timestamp, updated_at FROM device_state WHERE device_id = ?",
            (device["id"],),
        ).fetchone()

        if online is not None and prev_online is not None and int(bool(online)) != int(prev_online):
            log_payload = {"device_id": device_external_id, "online": bool(online), "source": source, "last_error": last_error}
            conn.execute(
                """
                INSERT INTO event_log(uuid, event_type, domain_id, site_id, device_id, zone_id, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, NULL, ?, ?)
                """,
                (
                    _new_uuid(),
                    "device_online" if online else "device_offline",
                    device.get("domain_id"),
                    device.get("site_id"),
                    device["id"],
                    json.dumps(log_payload, separators=(",", ":"), sort_keys=True),
                    now,
                ),
            )
        if mqtt_connected is not None and prev_mqtt is not None and int(bool(mqtt_connected)) != int(prev_mqtt):
            conn.execute(
                """
                INSERT INTO event_log(uuid, event_type, domain_id, site_id, device_id, zone_id, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, NULL, ?, ?)
                """,
                (
                    _new_uuid(),
                    "mqtt_connected" if mqtt_connected else "mqtt_disconnected",
                    device.get("domain_id"),
                    device.get("site_id"),
                    device["id"],
                    json.dumps({"device_id": device_external_id, "source": source, "last_error": last_error}, separators=(",", ":"), sort_keys=True),
                    now,
                ),
            )

        conn.commit()

    result = _row_to_dict(state_row) or {}
    if "online" in result and result["online"] is not None:
        result["online"] = bool(result["online"])
    if "mqtt_connected" in result and result["mqtt_connected"] is not None:
        result["mqtt_connected"] = bool(result["mqtt_connected"])
    return result


def upsert_zone_state(
    device_external_id: str,
    zone_id: int,
    *,
    current_temperature: float | None = None,
    battery_percent: int | None = None,
    target_temperature: float | None = None,
    zone_mode: int | None = None,
    demand: bool | None = None,
    active: bool | None = None,
    fault: str | None = None,
    source: str = "rest",
    source_timestamp: str | None = None,
    thermostat_element_id: int | None = None,
    controlled_element_ids: list[int] | None = None,
    assigned_channel_ids: list[int] | None = None,
    rssi_element_dbm: float | None = None,
    rssi_control_unit_dbm: float | None = None,
    floor_temperature_c: float | None = None,
    floor_temperature_provided: bool = False,
    configuration: dict[str, float] | None = None,
    setpoint_profiles: dict[str, float] | None = None,
) -> dict[str, Any]:
    ensure_default_zones(device_external_id, zone_count=max(3, int(zone_id)))
    now = _now_iso()
    with get_connection() as conn:
        _ensure_hvac_projection_schema(conn)
        device = _resolve_device(conn, device_external_id)
        row = conn.execute(
            "SELECT current_temperature, battery_percent, target_temperature, demand, active, fault, rssi_element_dbm, rssi_control_unit_dbm, floor_temperature_c, configuration_json, setpoint_profiles_json, zone_mode, source_timestamp, thermostat_element_id, controlled_element_ids_json, assigned_channel_ids_json FROM zone_state WHERE device_id = ? AND zone_id = ?",
            (device["id"], zone_id),
        ).fetchone()

        persisted_current_temperature = row["current_temperature"] if current_temperature is None and row is not None else current_temperature
        persisted_battery_percent = row["battery_percent"] if battery_percent is None and row is not None else battery_percent
        persisted_target_temperature = row["target_temperature"] if target_temperature is None and row is not None else target_temperature
        persisted_zone_mode = row["zone_mode"] if zone_mode is None and row is not None else zone_mode
        persisted_demand = row["demand"] if demand is None and row is not None else (None if demand is None else int(bool(demand)))
        persisted_active = row["active"] if active is None and row is not None else (None if active is None else int(bool(active)))
        persisted_fault = row["fault"] if fault is None and row is not None else fault
        persisted_rssi_element_dbm = rssi_element_dbm if rssi_element_dbm is not None else (row["rssi_element_dbm"] if row is not None else None)
        persisted_rssi_control_unit_dbm = rssi_control_unit_dbm if rssi_control_unit_dbm is not None else (row["rssi_control_unit_dbm"] if row is not None else None)
        persisted_floor_temperature_c = (
            floor_temperature_c
            if floor_temperature_provided or floor_temperature_c is not None
            else (row["floor_temperature_c"] if row is not None else None)
        )
        persisted_configuration = json.dumps(configuration, separators=(",", ":")) if configuration is not None else (row["configuration_json"] if row is not None else None)
        if setpoint_profiles is not None:
            existing_profiles = json.loads(row["setpoint_profiles_json"] or "{}") if row is not None and row["setpoint_profiles_json"] else {}
            existing_profiles.update(setpoint_profiles)
            persisted_setpoint_profiles = json.dumps(existing_profiles, separators=(",", ":"))
        else:
            persisted_setpoint_profiles = row["setpoint_profiles_json"] if row is not None else "{}"
        persisted_source_timestamp = source_timestamp if source_timestamp is not None else (row["source_timestamp"] if row is not None else now)
        persisted_thermostat_element_id = thermostat_element_id if thermostat_element_id is not None else (row["thermostat_element_id"] if row is not None else None)
        persisted_controlled_element_ids = json.dumps(controlled_element_ids, separators=(",", ":")) if controlled_element_ids is not None else (row["controlled_element_ids_json"] if row is not None else "[]")
        persisted_assigned_channel_ids = json.dumps(assigned_channel_ids, separators=(",", ":")) if assigned_channel_ids is not None else (row["assigned_channel_ids_json"] if row is not None else "[]")

        conn.execute(
            """
            INSERT INTO zone_state(device_id, zone_id, thermostat_element_id, controlled_element_ids_json, assigned_channel_ids_json, current_temperature, battery_percent, target_temperature, demand, active, fault, rssi_element_dbm, rssi_control_unit_dbm, floor_temperature_c, configuration_json, setpoint_profiles_json, zone_mode, source_timestamp, updated_at, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(device_id, zone_id) DO UPDATE SET
                thermostat_element_id = excluded.thermostat_element_id,
                controlled_element_ids_json = excluded.controlled_element_ids_json,
                assigned_channel_ids_json = excluded.assigned_channel_ids_json,
                current_temperature = excluded.current_temperature,
                battery_percent = excluded.battery_percent,
                target_temperature = excluded.target_temperature,
                demand = excluded.demand,
                active = excluded.active,
                fault = excluded.fault,
                rssi_element_dbm = excluded.rssi_element_dbm,
                rssi_control_unit_dbm = excluded.rssi_control_unit_dbm,
                floor_temperature_c = excluded.floor_temperature_c,
                configuration_json = excluded.configuration_json,
                setpoint_profiles_json = excluded.setpoint_profiles_json,
                zone_mode = excluded.zone_mode,
                source_timestamp = excluded.source_timestamp,
                updated_at = excluded.updated_at,
                source = excluded.source
            """,
            (
                device["id"],
                zone_id,
                persisted_thermostat_element_id,
                persisted_controlled_element_ids,
                persisted_assigned_channel_ids,
                persisted_current_temperature,
                persisted_battery_percent,
                persisted_target_temperature,
                persisted_demand,
                persisted_active,
                persisted_fault,
                persisted_rssi_element_dbm,
                persisted_rssi_control_unit_dbm,
                persisted_floor_temperature_c,
                persisted_configuration,
                persisted_setpoint_profiles,
                persisted_zone_mode,
                persisted_source_timestamp,
                now,
                source,
            ),
        )

        if current_temperature is not None or target_temperature is not None:
            conn.execute(
                """
                INSERT INTO temperature_history(uuid, device_id, zone_id, current_temperature, target_temperature, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (_new_uuid(), device["id"], zone_id, current_temperature, target_temperature, now),
            )

        should_log_snapshot = current_temperature is not None or target_temperature is not None
        if should_log_snapshot and persisted_target_temperature is not None:
            conn.execute(
                """
                INSERT INTO setpoint_history(uuid, device_id, zone_id, target_temperature, source, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (_new_uuid(), device["id"], zone_id, persisted_target_temperature, source, now),
            )

        if demand is not None:
            previous_demand = None if row is None else row["demand"]
            if previous_demand is None or int(bool(demand)) != int(previous_demand):
                conn.execute(
                    """
                    INSERT INTO demand_history(uuid, device_id, zone_id, demand, source, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (_new_uuid(), device["id"], zone_id, int(bool(demand)), source, now),
                )

        _prune_history(conn, device_pk_id=device["id"])

        if row is not None:
            if current_temperature is not None and row["current_temperature"] != current_temperature:
                conn.execute(
                    """
                    INSERT INTO event_log(uuid, event_type, domain_id, site_id, device_id, zone_id, payload_json, created_at)
                    VALUES (?, 'zone_temperature_changed', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        _new_uuid(),
                        device.get("domain_id"),
                        device.get("site_id"),
                        device["id"],
                        zone_id,
                        json.dumps({"device_id": device_external_id, "zone_id": zone_id, "current_temperature_c": current_temperature}, separators=(",", ":"), sort_keys=True),
                        now,
                    ),
                )
            if target_temperature is not None and row["target_temperature"] != target_temperature:
                conn.execute(
                    """
                    INSERT INTO event_log(uuid, event_type, domain_id, site_id, device_id, zone_id, payload_json, created_at)
                    VALUES (?, 'zone_setpoint_changed', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        _new_uuid(),
                        device.get("domain_id"),
                        device.get("site_id"),
                        device["id"],
                        zone_id,
                        json.dumps({"device_id": device_external_id, "zone_id": zone_id, "target_temperature_c": target_temperature}, separators=(",", ":"), sort_keys=True),
                        now,
                    ),
                )

        conn.commit()

    return get_device_zone(device_external_id, zone_id, include_unmapped=True)


def resolve_zone_ref(zone_ref: str) -> tuple[str, int]:
    # Preferred public ref: zone_metadata.uuid
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT d.device_id, zm.zone_id
            FROM zone_metadata zm
            JOIN devices d ON d.id = zm.device_id
            WHERE zm.uuid = ?
            """,
            (zone_ref,),
        ).fetchone()
        if row is not None:
            return str(row["device_id"]), int(row["zone_id"])

    # Compatibility: <device_id>:<zone_id>
    if ":" in zone_ref:
        dev, raw_zone = zone_ref.split(":", 1)
        try:
            zid = int(raw_zone)
        except ValueError as exc:
            raise DomainModelError("zone reference must be uuid or <device_id>:<zone_id>") from exc
        return dev, zid

    raise RegistryNotFoundError("zone not found")


def list_mobile_domains(*, site_ids: set[int] | None = None) -> list[dict[str, Any]]:
    if site_ids is not None and not site_ids:
        return []

    with get_connection() as conn:
        where_clause = ""
        params: list[Any] = []
        if site_ids is not None:
            placeholders = ",".join("?" for _ in sorted(site_ids))
            where_clause = f"WHERE s.id IN ({placeholders})"
            params.extend(sorted(site_ids))

        rows = conn.execute(
            """
                 SELECT COALESCE(d.uuid, d.slug) AS domain_id, d.slug AS domain_slug, d.name AS domain_name,
                   COUNT(s.id) AS site_count,
                   COUNT(dev.id) AS device_count
            FROM domains d
            LEFT JOIN sites s ON s.domain_id = d.id
            LEFT JOIN devices dev ON dev.site_id = s.id
            {where_clause}
            GROUP BY d.id, d.uuid, d.slug, d.name
            ORDER BY d.id
            """
            .format(where_clause=where_clause),
            params,
        ).fetchall()
    return [_row_to_dict(row) or {} for row in rows]


def list_mobile_sites(*, site_ids: set[int] | None = None) -> list[dict[str, Any]]:
    if site_ids is not None and not site_ids:
        return []

    with get_connection() as conn:
        where_clause = ""
        params: list[Any] = []
        if site_ids is not None:
            placeholders = ",".join("?" for _ in sorted(site_ids))
            where_clause = f"WHERE s.id IN ({placeholders})"
            params.extend(sorted(site_ids))

        rows = conn.execute(
            """
                 SELECT COALESCE(s.uuid, s.slug) AS site_id, s.slug AS site_slug, s.name AS site_name,
                     s.address AS site_address, s.latitude, s.longitude,
                     COALESCE(d.uuid, d.slug) AS domain_id, d.name AS domain_name, d.slug AS domain_slug,
                   COUNT(dev.id) AS device_count
            FROM sites s
            JOIN domains d ON d.id = s.domain_id
            LEFT JOIN devices dev ON dev.site_id = s.id
            {where_clause}
            GROUP BY s.id, s.uuid, s.slug, s.name, s.address, s.latitude, s.longitude, d.uuid, d.slug, d.name
            ORDER BY s.id
            """
            .format(where_clause=where_clause),
            params,
        ).fetchall()
    return [_row_to_dict(row) or {} for row in rows]


def get_mobile_site(site_ref: str) -> dict[str, Any]:
    with get_connection() as conn:
        site = _resolve_site(conn, site_ref)
        rows = conn.execute(
            """
                 SELECT d.device_id, d.uuid, d.display_name, d.firmware_version, d.local_url,
                   d.device_type, d.integration_mode, ds.online, ds.mqtt_connected, ds.updated_at
            FROM devices d
            LEFT JOIN device_state ds ON ds.device_id = d.id
            WHERE d.site_id = ?
            ORDER BY d.id
            """,
            (site["id"],),
        ).fetchall()
    return {
        "site_id": site["uuid"] or site["slug"],
        "site_name": site["name"],
        "site_slug": site["slug"],
        "site_address": site["address"],
        "latitude": site["latitude"],
        "longitude": site["longitude"],
        "domain": {
            "domain_id": site["domain_uuid"] or site["domain_slug"],
            "domain_name": site["domain_name"],
        },
        "devices": [
            {
                "device_id": row["device_id"],
                "device_uuid": row["uuid"],
                "display_name": row["display_name"],
                "firmware_version": row["firmware_version"],
                "local_url": row["local_url"],
                "device_type": row["device_type"],
                "integration_mode": row["integration_mode"],
                "online": bool(row["online"]) if row["online"] is not None else False,
                "mqtt_connected": bool(row["mqtt_connected"]) if row["mqtt_connected"] is not None else False,
                "updated_at": row["updated_at"],
            }
            for row in rows
        ],
    }


def list_events(
    *,
    limit: int = 100,
    device_external_id: str | None = None,
    event_type: str | None = None,
    domain_id: int | None = None,
    site_id: int | None = None,
    allowed_site_ids: set[int] | None = None,
) -> list[dict[str, Any]]:
    if allowed_site_ids is not None and not allowed_site_ids:
        return []

    safe_limit = max(1, min(limit, 500))
    with get_connection() as conn:
        params: list[Any] = []
        where_clauses: list[str] = []
        if device_external_id:
            dev = _resolve_device(conn, device_external_id)
            where_clauses.append("e.device_id = ?")
            params.append(dev["id"])
        if event_type:
            where_clauses.append("e.event_type = ?")
            params.append(event_type)
        if domain_id is not None:
            where_clauses.append("e.domain_id = ?")
            params.append(domain_id)
        if site_id is not None:
            where_clauses.append("e.site_id = ?")
            params.append(site_id)
        if allowed_site_ids is not None:
            placeholders = ",".join("?" for _ in sorted(allowed_site_ids))
            where_clauses.append(f"e.site_id IN ({placeholders})")
            params.extend(sorted(allowed_site_ids))

        where = ""
        if where_clauses:
            where = "WHERE " + " AND ".join(where_clauses)

        rows = conn.execute(
            f"""
            SELECT e.id, e.uuid, e.event_type, e.domain_id, e.site_id, e.device_id, e.zone_id, e.payload_json, e.created_at,
                   d.device_id AS device_external_id
            FROM event_log e
            LEFT JOIN devices d ON d.id = e.device_id
            {where}
            ORDER BY e.id DESC
            LIMIT ?
            """,
            (*params, safe_limit),
        ).fetchall()

    events: list[dict[str, Any]] = []
    for row in rows:
        event = _row_to_dict(row) or {}
        try:
            event["payload"] = json.loads(event.pop("payload_json") or "{}")
        except json.JSONDecodeError:
            event["payload"] = {}
        events.append(event)
    return events


def list_notifications_for_user(user_id: int, *, limit: int = 100) -> list[dict[str, Any]]:
    safe_limit = max(1, min(limit, 500))
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT n.id, n.uuid, n.read, n.created_at,
                   e.uuid AS event_uuid, e.event_type, e.payload_json, e.created_at AS event_created_at
            FROM notifications n
            JOIN event_log e ON e.id = n.event_id
            WHERE n.user_id = ?
            ORDER BY n.id DESC
            LIMIT ?
            """,
            (user_id, safe_limit),
        ).fetchall()

    result: list[dict[str, Any]] = []
    for row in rows:
        payload = {}
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except json.JSONDecodeError:
            payload = {}
        result.append(
            {
                "notification_id": row["uuid"],
                "read": bool(row["read"]),
                "created_at": row["created_at"],
                "event": {
                    "event_id": row["event_uuid"],
                    "event_type": row["event_type"],
                    "payload": payload,
                    "created_at": row["event_created_at"],
                },
            }
        )
    return result


def mark_notification_read(notification_uuid: str, *, user_id: int, read: bool = True) -> dict[str, Any]:
    previous_read_value: int | None = None
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT n.id, n.read
            FROM notifications n
            WHERE n.uuid = ? AND n.user_id = ?
            """,
            (notification_uuid, user_id),
        ).fetchone()
        if row is None:
            raise RegistryNotFoundError("notification not found")
        previous_read_value = int(row["read"])

        conn.execute(
            """
            UPDATE notifications
            SET read = ?
            WHERE id = ?
            """,
            (1 if read else 0, row["id"]),
        )
        conn.commit()

    notifications = list_notifications_for_user(user_id, limit=500)
    for notification in notifications:
        if notification["notification_id"] == notification_uuid:
            if _NOTIFICATION_STATE_EMIT_HOOK is not None and (previous_read_value != int(bool(read))):
                try:
                    _NOTIFICATION_STATE_EMIT_HOOK(
                        {
                            "event_type": "notification.read" if read else "notification.unread",
                            "user_id": user_id,
                            "notification": notification,
                        }
                    )
                except Exception:
                    pass
            return notification
    raise RegistryNotFoundError("notification not found")


def mark_all_notifications_read(*, user_id: int) -> int:
    changed_notification_ids: list[str] = []
    with get_connection() as conn:
        pending_rows = conn.execute(
            """
            SELECT uuid
            FROM notifications
            WHERE user_id = ? AND read = 0
            """,
            (user_id,),
        ).fetchall()
        changed_notification_ids = [str(row["uuid"]) for row in pending_rows]
        cur = conn.execute(
            """
            UPDATE notifications
            SET read = 1
            WHERE user_id = ? AND read = 0
            """,
            (user_id,),
        )
        conn.commit()
    if _NOTIFICATION_STATE_EMIT_HOOK is not None and changed_notification_ids:
        try:
            _NOTIFICATION_STATE_EMIT_HOOK(
                {
                    "event_type": "notification.read_all",
                    "user_id": user_id,
                    "updated": int(cur.rowcount or 0),
                    "notification_ids": changed_notification_ids,
                }
            )
        except Exception:
            pass
    return int(cur.rowcount or 0)
