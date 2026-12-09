from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from app.contracts import (
    ContractValidationError,
    validate_mqtt_v2_irrigation_outcome,
    validate_mqtt_v2_reported_state,
    validate_mqtt_v2_setpoint_command_outcome,
)
from app.db import get_connection
from app.domain_model import (
    ingest_device_twin_snapshot,
    ingest_setpoint_command_outcome,
    list_device_zones,
    upsert_device_state,
    upsert_hvac_controller_state,
    upsert_hvac_element_state,
)
from app.domain_model import log_event
from app.irrigation_domain import (
    complete_irrigation_run,
    deactivate_irrigation_outputs,
    ensure_irrigation_run_started,
    ensure_controller_zones,
    set_irrigation_rain_delay,
    upsert_irrigation_hydraulics_state,
    upsert_irrigation_output_state,
    upsert_irrigation_power_state,
    upsert_irrigation_runtime_state,
    upsert_irrigation_weather_state,
)
from app.registry import RegistryNotFoundError
from app.nilan_domain import upsert_nilan_state


def _safe_source_timestamp(payload: dict[str, Any]) -> str:
    raw = payload.get("source_timestamp")
    if isinstance(raw, str) and raw.strip():
        return raw
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _latest_sd_card_status(device_id: str) -> dict[str, Any]:
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT e.payload_json
            FROM event_log e
            JOIN devices d ON d.id = e.device_id
            WHERE d.device_id = ? AND e.event_type = 'device_storage_status'
            ORDER BY e.id DESC
            LIMIT 1
            """,
            (device_id,),
        ).fetchone()
    if row is None:
        return {}
    try:
        payload = json.loads(row["payload_json"] or "{}")
    except json.JSONDecodeError:
        return {}
    storage = _as_dict(payload.get("storage"))
    return _as_dict(storage.get("sd_card"))


def _zone_id_for_command(device_id: str, command_id: str | None) -> int | None:
    if not command_id:
        return None
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT e.payload_json
            FROM event_log e
            JOIN devices d ON d.id = e.device_id
            WHERE d.device_id = ? AND e.event_type = 'irrigation_command_published'
            ORDER BY e.id DESC
            LIMIT 100
            """,
            (device_id,),
        ).fetchall()
    for candidate in row:
        try:
            payload = json.loads(candidate["payload_json"] or "{}")
        except json.JSONDecodeError:
            continue
        if payload.get("command_id") != command_id:
            continue
        zone_id = _as_dict(payload.get("parameters")).get("zone_id")
        return int(zone_id) if isinstance(zone_id, int) and zone_id > 0 else None
    return None


def _sync_nilan_unit_status(device_id: str, nilan: dict[str, Any], *, source_timestamp: str | None) -> None:
    if "controller_online" not in nilan:
        return
    upsert_hvac_controller_state(
        device_id,
        {"valid": nilan.get("controller_online")},
        source_timestamp=source_timestamp,
    )


def ingest_mqtt_v2_reported_state(
    device_id: str,
    payload: dict[str, Any],
    *,
    source: str = "mqtt_v2_ingest",
    publish_zone_state_update_hook=None,
    publish_nilan_state_update_hook=None,
) -> dict[str, Any]:
    reported = dict(payload or {})
    # The first Nilan firmware publishes its read-only projection directly on
    # the v2 HVAC state topic. Normalize it here while the device is migrated
    # to the full reported-state envelope.
    if "hvac" not in reported and "ventilation_level" in reported and "device_id" in reported:
        device_state = upsert_device_state(
            device_id,
            online=reported.get("online"),
            mqtt_connected=True,
            source=source,
            source_timestamp=reported.get("source_timestamp") or _safe_source_timestamp(reported),
            last_error=None,
        )
        source_timestamp = reported.get("source_timestamp") or _safe_source_timestamp(reported)
        state = upsert_nilan_state(device_id, reported, source_timestamp=source_timestamp)
        _sync_nilan_unit_status(device_id, reported, source_timestamp=source_timestamp)
        if publish_nilan_state_update_hook is not None:
            publish_nilan_state_update_hook(device_id, state)
        return {
            "device_id": device_id,
            "source": source,
            "source_timestamp": state.get("source_timestamp"),
            "device_state": device_state,
            "nilan": {"applied": True, "state": state},
            "hvac": {"applied": False, "zone_updates": 0, "channel_updates": 0},
        }
    validate_mqtt_v2_reported_state(reported)

    hvac = _as_dict(reported.get("hvac"))
    nilan = _as_dict(hvac.get("nilan"))
    zones = [item for item in _as_list(hvac.get("zones")) if isinstance(item, dict)]
    channels = [item for item in _as_list(hvac.get("channels")) if isinstance(item, dict)]
    controller = _as_dict(hvac.get("controller"))

    hvac_result = ingest_device_twin_snapshot(
        device_id,
        source=source,
        source_timestamp=reported.get("source_timestamp"),
        firmware_version=reported.get("firmware_version"),
        online=reported.get("online"),
        mqtt_connected=reported.get("mqtt_connected"),
        last_error=reported.get("last_error"),
        zones=zones,
        channels=channels,
        publish_zone_state_update_hook=publish_zone_state_update_hook,
    )

    if controller:
        upsert_hvac_controller_state(
            device_id,
            controller,
            source_timestamp=reported.get("source_timestamp"),
        )
    for zone in zones:
        for element_id in _as_list(zone.get("controlled_element_ids")):
            if isinstance(element_id, int) and element_id > 0:
                upsert_hvac_element_state(
                    device_id,
                    {"element_id": element_id, "thermostat": element_id == zone.get("thermostat_element_id")},
                    source_timestamp=reported.get("source_timestamp"),
                )

    nilan_result = None
    if nilan:
        nilan_source_timestamp = reported.get("source_timestamp") or _safe_source_timestamp(reported)
        nilan_result = upsert_nilan_state(device_id, nilan, source_timestamp=nilan_source_timestamp)
        _sync_nilan_unit_status(device_id, nilan, source_timestamp=nilan_source_timestamp)
        if publish_nilan_state_update_hook is not None:
            publish_nilan_state_update_hook(device_id, nilan_result)

    irrigation = _as_dict(reported.get("irrigation"))
    hydraulics = _as_dict(reported.get("hydraulics"))
    power = _as_dict(reported.get("power"))

    if not hydraulics:
        hydraulics = _as_dict(irrigation.get("hydraulics"))
    if not power:
        power = _as_dict(irrigation.get("power"))

    weather = _as_dict(irrigation.get("weather"))
    scheduler = _as_dict(irrigation.get("scheduler"))
    capabilities = _as_dict(irrigation.get("capabilities"))

    outputs_updated = 0
    for index, output in enumerate(_as_list(irrigation.get("outputs"))):
        if not isinstance(output, dict):
            continue
        local_ref = str(output.get("local_ref") or output.get("output_ref") or output.get("output_id") or f"output-{index + 1}").strip()
        if not local_ref:
            continue
        name = str(output.get("name") or local_ref).strip() or local_ref
        upsert_irrigation_output_state(
            device_id,
            local_ref=local_ref,
            name=name,
            enabled=bool(output.get("enabled", True)),
            active=bool(output.get("active", False)),
            fault=str(output["fault"]) if output.get("fault") is not None else None,
            is_master_valve=bool(output.get("is_master_valve", False)),
            metadata=_as_dict(output.get("metadata")),
        )
        outputs_updated += 1

    hydraulics_updated = False
    if hydraulics:
        upsert_irrigation_hydraulics_state(
            device_id,
            flow_lpm=hydraulics.get("flow_lpm"),
            pressure_bar=hydraulics.get("pressure_bar"),
            water_liters=hydraulics.get("water_liters"),
            source_timestamp=str(hydraulics.get("source_timestamp") or _safe_source_timestamp(reported)),
        )
        hydraulics_updated = True

    power_updated = False
    if power:
        upsert_irrigation_power_state(
            device_id,
            voltage_rms_v=power.get("voltage_rms_v"),
            current_rms_a=power.get("current_rms_a"),
            real_power_w=power.get("real_power_w"),
            power_factor=power.get("power_factor"),
            source_timestamp=str(power.get("source_timestamp") or _safe_source_timestamp(reported)),
        )
        power_updated = True

    weather_updated = False
    if weather:
        upsert_irrigation_weather_state(
            device_id,
            temperature_c=weather.get("temperature_c"),
            rain_mm=weather.get("rain_mm"),
            wind_mps=weather.get("wind_mps"),
            eto_mm=weather.get("eto_mm"),
            source_timestamp=str(weather.get("source_timestamp") or _safe_source_timestamp(reported)),
        )
        weather_updated = True

    runtime_updated = False
    if scheduler:
        max_zones = capabilities.get("max_zones")
        if not isinstance(max_zones, int) or max_zones < 1:
            max_zones = None
        upsert_irrigation_runtime_state(
            device_id,
            active_program_name=str(scheduler.get("active_program_name")) if scheduler.get("active_program_name") is not None else None,
            active_zone_id=int(scheduler.get("active_zone_id")) if scheduler.get("active_zone_id") is not None else None,
            active_zone_name=str(scheduler.get("active_zone_name")) if scheduler.get("active_zone_name") is not None else None,
            remaining_seconds=int(scheduler.get("remaining_seconds")) if scheduler.get("remaining_seconds") is not None else None,
            next_run_at=str(scheduler.get("next_run_at")) if scheduler.get("next_run_at") is not None else None,
            next_program_name=str(scheduler.get("next_program_name")) if scheduler.get("next_program_name") is not None else None,
            rain_delay_active=bool(scheduler.get("rain_delay_active")) if scheduler.get("rain_delay_active") is not None else None,
            blocked_reason=str(scheduler.get("blocked_reason")) if scheduler.get("blocked_reason") is not None else None,
            max_zones=max_zones,
            source_timestamp=str(reported.get("source_timestamp") or _safe_source_timestamp(reported)),
        )
        if max_zones is not None:
            ensure_controller_zones(device_id, max_zones)
        runtime_updated = True

    storage = _as_dict(reported.get("storage"))
    sd_card = _as_dict(storage.get("sd_card"))
    storage_updated = False
    if sd_card and sd_card != _latest_sd_card_status(device_id):
        context = _resolve_device_context(device_id)
        log_event(
            "device_storage_status",
            domain_id=context.get("domain_id"),
            site_id=context.get("site_id"),
            device_pk_id=context.get("device_pk_id"),
            payload={
                "device_id": device_id,
                "source": source,
                "source_timestamp": reported.get("source_timestamp"),
                "storage": {"sd_card": sd_card},
            },
        )
        storage_updated = True

    rain_delay_set = False
    rain_delay_payload = _as_dict(irrigation.get("rain_delay"))
    delay_hours_raw = rain_delay_payload.get("delay_hours", irrigation.get("rain_delay_hours"))
    if isinstance(delay_hours_raw, (int, float)) and int(delay_hours_raw) > 0:
        set_irrigation_rain_delay(
            device_id,
            delay_hours=int(delay_hours_raw),
            reason=(str(rain_delay_payload.get("reason")).strip() or None) if rain_delay_payload.get("reason") is not None else None,
        )
        rain_delay_set = True

    return {
        "device_id": device_id,
        "source": source,
        "source_timestamp": reported.get("source_timestamp"),
        "hvac": hvac_result,
        "nilan": {"applied": nilan_result is not None, "state": nilan_result} if nilan_result is not None else {"applied": False},
        "irrigation": {
            "outputs_updated": outputs_updated,
            "hydraulics_updated": hydraulics_updated,
            "power_updated": power_updated,
            "weather_updated": weather_updated,
            "runtime_updated": runtime_updated,
            "storage_updated": storage_updated,
            "rain_delay_set": rain_delay_set,
        },
    }


def ingest_mqtt_v2_setpoint_outcome(device_id: str, zone_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    normalized = parse_mqtt_v2_setpoint_outcome_payload(payload)

    result = ingest_setpoint_command_outcome(
        device_id,
        int(zone_id),
        result=normalized["result"],
        command_id=normalized["command_id"],
        detail=normalized["detail"],
        requested_target_c=normalized["requested_target_c"],
        confirmed_target_c=normalized["confirmed_target_c"],
        confirmation_scope=normalized["confirmation_scope"],
        payload={"source": "mqtt_v2_setpoint_outcome_ingest", "raw": normalized["raw"]},
    )

    return {
        "device_id": device_id,
        "zone_id": int(zone_id),
        "command_id": result.get("command_id"),
        "event": result.get("event"),
    }


def parse_mqtt_v2_setpoint_outcome_payload(payload: dict[str, Any]) -> dict[str, Any]:
    outcome = dict(payload or {})
    validate_mqtt_v2_setpoint_command_outcome(outcome)

    result = str(outcome.get("result") or "").strip().lower()
    if not result:
        raise ContractValidationError("setpoint outcome result is required")

    requested_target_c = (
        float(outcome["requested_target_temperature_c"])
        if isinstance(outcome.get("requested_target_temperature_c"), (int, float))
        else None
    )
    confirmed_target_c = (
        float(outcome["confirmed_target_temperature_c"])
        if isinstance(outcome.get("confirmed_target_temperature_c"), (int, float))
        else None
    )
    detail = str(outcome["detail"]) if outcome.get("detail") is not None else None
    confirmation_scope = str(outcome.get("confirmation_scope") or "active").strip().lower()
    if confirmation_scope not in {"active", "profile"}:
        raise ContractValidationError("confirmation_scope must be active or profile")

    return {
        "command_id": str(outcome["command_id"]),
        "result": result,
        "detail": detail,
        "requested_target_c": requested_target_c,
        "confirmed_target_c": confirmed_target_c,
        "confirmation_scope": confirmation_scope,
        "raw": outcome,
    }


def _resolve_device_context(device_id: str) -> dict[str, Any]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id, site_id FROM devices WHERE device_id = ?",
            (device_id,),
        ).fetchone()
        if row is None:
            raise RegistryNotFoundError("device not found")
        site_id = int(row["site_id"]) if row["site_id"] is not None else None
        domain_id = None
        if site_id is not None:
            site_row = conn.execute("SELECT domain_id FROM sites WHERE id = ?", (site_id,)).fetchone()
            if site_row is not None and site_row["domain_id"] is not None:
                domain_id = int(site_row["domain_id"])
    return {"device_pk_id": int(row["id"]), "site_id": site_id, "domain_id": domain_id}


def ingest_mqtt_v2_irrigation_outcome(device_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    outcome = dict(payload or {})
    validate_mqtt_v2_irrigation_outcome(outcome)

    normalized_event_type = str(outcome.get("event_type") or "irrigation.status.feedback").strip().lower()
    severity = str(outcome.get("severity") or "info").strip().lower()
    result = str(outcome.get("result") or "").strip().lower()
    detail = str(outcome.get("detail") or "").strip() or None
    outcome_payload = outcome.get("payload") if isinstance(outcome.get("payload"), dict) else {}
    command_id = str(outcome.get("command_id") or "").strip() or None
    if not command_id:
        for candidate in (
            outcome.get("run_id"),
            outcome_payload.get("command_id"),
            outcome_payload.get("run_id"),
            (outcome_payload.get("command") or {}).get("command_id") if isinstance(outcome_payload.get("command"), dict) else None,
            (outcome_payload.get("command") or {}).get("id") if isinstance(outcome_payload.get("command"), dict) else None,
            outcome_payload.get("id"),
            outcome_payload.get("correlation_id"),
        ):
            value = str(candidate or "").strip()
            if value:
                command_id = value
                break
    category = classify_irrigation_outcome_event_type(normalized_event_type)
    is_failure = severity in {"alarm", "critical"} or result in {"failed", "fault", "error"}

    mapped_event_type = "irrigation_status_feedback"
    if normalized_event_type == "zone.started":
        mapped_event_type = "irrigation_zone_started"
    elif normalized_event_type == "zone.stopped":
        mapped_event_type = "irrigation_zone_stopped"
    if is_failure:
        mapped_event_type = "controller_fault"

    side_effects: list[str] = []

    run_id = str(outcome.get("run_id") or "").strip()
    if not run_id and category == "run" and command_id:
        run_id = command_id
    zone_id = outcome.get("zone_id") if isinstance(outcome.get("zone_id"), int) else _zone_id_for_command(device_id, command_id)
    if normalized_event_type == "run.started" and run_id:
        try:
            ensure_irrigation_run_started(
                device_id,
                run_id,
                started_at=_safe_source_timestamp(outcome),
            )
            side_effects.append("run.started")
        except RegistryNotFoundError:
            pass

    if category == "run" and run_id:
        terminal_status = None
        if normalized_event_type.endswith(".completed"):
            terminal_status = "completed"
        elif result == "rejected" or normalized_event_type.endswith(".rejected"):
            terminal_status = "failed"
        elif is_failure or normalized_event_type.endswith((".failed", ".aborted")):
            terminal_status = "failed"
        if terminal_status is not None:
            try:
                complete_irrigation_run(device_id, run_id, status=terminal_status)
                side_effects.append(f"run.{terminal_status}")
            except RegistryNotFoundError:
                pass

    if category == "valve":
        local_ref = str(outcome_payload.get("local_ref") or outcome_payload.get("output_ref") or "").strip()
        if local_ref:
            output_name = str(outcome_payload.get("name") or local_ref).strip() or local_ref
            try:
                upsert_irrigation_output_state(
                    device_id,
                    local_ref=local_ref,
                    name=output_name,
                    enabled=bool(outcome_payload.get("enabled", True)),
                    active=bool(outcome_payload.get("active", False)),
                    fault=(detail or result or "fault") if is_failure else None,
                    is_master_valve=bool(outcome_payload.get("is_master_valve", False)),
                    metadata={"last_outcome_event": normalized_event_type},
                )
                side_effects.append("output.fault" if is_failure else "output.updated")
            except RegistryNotFoundError:
                pass

    if zone_id is not None and normalized_event_type in {"zone.started", "run.started", "zone.stopped", "run.stopped", "run.completed"}:
        try:
            active = normalized_event_type in {"zone.started", "run.started"}
            upsert_irrigation_output_state(
                device_id,
                local_ref=f"output-{zone_id}",
                name=f"Zone {zone_id}",
                active=active,
                metadata={"last_outcome_event": normalized_event_type},
            )
            side_effects.append("output.updated")
        except RegistryNotFoundError:
            pass

    if normalized_event_type == "run.stopped" and detail == "stop_all":
        try:
            deactivated_count = deactivate_irrigation_outputs(device_id)
            side_effects.append(f"outputs.deactivated:{deactivated_count}")
        except RegistryNotFoundError:
            pass

    context = _resolve_device_context(device_id)
    event = log_event(
        mapped_event_type,
        domain_id=context["domain_id"],
        site_id=context["site_id"],
        device_pk_id=context["device_pk_id"],
        zone_id=zone_id,
        payload={
            "device_id": device_id,
            "event_type": normalized_event_type,
            "category": category,
            "command_id": command_id,
            "severity": severity,
            "result": result or None,
            "detail": detail,
            "run_id": run_id or None,
            "program_id": outcome.get("program_id"),
            "side_effects": side_effects,
            "payload": outcome_payload,
            "source": "mqtt_v2_irrigation_outcome_ingest",
        },
    )

    return {
        "device_id": device_id,
        "command_id": command_id,
        "mapped_event_type": mapped_event_type,
        "category": category,
        "side_effects": side_effects,
        "event": event,
    }


_OUTCOME_CATEGORY_PREFIXES: tuple[tuple[str, str], ...] = (
    ("run.", "run"),
    ("step.", "run"),
    ("valve.", "valve"),
    ("output.", "valve"),
    ("master_valve.", "valve"),
    ("hydraulics.", "hydraulics"),
    ("flow.", "hydraulics"),
    ("pressure.", "hydraulics"),
    ("water.", "hydraulics"),
    ("power.", "power"),
    ("transformer.", "power"),
    ("weather.", "weather"),
    ("rain.", "weather"),
    ("pump.", "hydraulics"),
)


def classify_irrigation_outcome_event_type(event_type: str) -> str:
    normalized = str(event_type or "").strip().lower()
    for prefix, category in _OUTCOME_CATEGORY_PREFIXES:
        if normalized.startswith(prefix):
            return category
    return "generic"
