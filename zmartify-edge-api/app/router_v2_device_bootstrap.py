from __future__ import annotations

import base64
import csv
import hashlib
import hmac
import io
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from app.auth import AuthError, AuthenticatedUser, audit_action
from app.db import get_connection
from app.permissions import require_global_admin, require_site_role
from app.registry import (
    RegistryConflictError,
    RegistryNotFoundError,
    assign_device_site,
    create_device,
    ensure_device_admin_token,
    get_device_mqtt_credentials,
    get_device_onboarding_context,
    get_device,
    rotate_mqtt_client_password,
    unassign_device_site,
    update_device_firmware_version,
)
from esp_idf_nvs_partition_gen.nvs_partition_gen import Page, nvs_close, nvs_open, write_entry

_EDGE_URL = (os.getenv("ZMART_EDGE_PUBLIC_API_BASE") or "https://api.zmartify.dk").strip().rstrip("/")
_MQTT_URI = (os.getenv("ZMART_EDGE_PUBLIC_MQTT_URI") or "mqtts://mqtt.zmartify.dk:8883").strip()
_CLAIM_LIFETIME_S = 600
_PAIRING_CODE_CONTEXT = b"zmartify-factory-pairing-v1\0"


class DeviceBootstrapStageIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    device_id: str = Field(min_length=1, max_length=128)
    claim_token: str = Field(pattern=r"^[0-9]{6}$")
    domain_id: int
    site_id: int
    display_name: str = Field(min_length=1, max_length=128)
    mac: str | None = Field(default=None, max_length=32)
    firmware_version: str | None = Field(default=None, max_length=64)
    product_type: Literal["hvac", "irrigation", "weather", "energy"] = "hvac"


class DeviceBootstrapProvisionIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    mac: str = Field(min_length=12, max_length=32)
    device_family: Literal["ahc9000", "nilan"] = "ahc9000"


class DeviceBootstrapPollIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    device_id: str = Field(min_length=1, max_length=128)
    claim_token: str = Field(pattern=r"^[0-9]{6}$")


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _normalize_mac(value: str) -> str:
    hex_digits = re.sub(r"[^0-9A-Fa-f]", "", value)
    if len(hex_digits) != 12:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="MAC address must contain 12 hex digits")
    return ":".join(hex_digits[i : i + 2] for i in range(0, 12, 2)).upper()


def _factory_nvs_export(device_id: str, mac: str) -> dict:
    image = _build_factory_nvs_image(_factory_pairing_code(device_id, mac))
    return {
        "device_id": device_id,
        "mac": mac.upper(),
        "size": len(image),
        "sha256": hashlib.sha256(image).hexdigest(),
        "nvs_base64": base64.b64encode(image).decode("ascii"),
    }


def _factory_pairing_code(device_id: str, mac: str) -> str:
    master_key = os.getenv("ZMART_EDGE_FACTORY_PAIRING_KEY", "").strip()
    if len(master_key) < 32:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="factory pairing export is not configured",
        )
    normalized_mac = "".join(character for character in mac.lower() if character in "0123456789abcdef")
    digest = hmac.new(
        master_key.encode("utf-8"),
        _PAIRING_CODE_CONTEXT + device_id.encode("utf-8") + b"\0" + normalized_mac.encode("ascii"),
        hashlib.sha256,
    ).digest()
    encoded = base64.b32encode(digest[:10]).decode("ascii").rstrip("=")
    return "-".join(encoded[index:index + 4] for index in range(0, 16, 4))


def _factory_label_url(device_id: str, pairing_code: str) -> str:
    return f"https://app.zmartify.dk/app/onboarding/ble?{urlencode({'device_id': device_id, 'pairing_code': pairing_code})}"


def _safe_csv_cell(value: str) -> str:
    return f"'{value}" if value.startswith(("=", "+", "-", "@")) else value


_FACTORY_NVS_SIZE = 0x10000


def _build_factory_nvs_image(pairing_code: str) -> bytes:
    """Build the same NVS image as scripts/generate_factory_nvs.py (namespace cfg, key factory_pop)."""
    output = io.BytesIO()
    nvs = nvs_open(output, _FACTORY_NVS_SIZE, Page.VERSION2)
    write_entry(nvs, "cfg", "namespace", "", "")
    write_entry(nvs, "factory_pop", "data", "string", pairing_code)
    nvs_close(nvs)
    # The generator appends a trailing spare page; the partition is exactly _FACTORY_NVS_SIZE bytes.
    return output.getvalue()[:_FACTORY_NVS_SIZE]


class FactoryLabelInstalledIn(BaseModel):
    nvs_sha256: str = Field(pattern=r"^[0-9a-fA-F]{64}$")
    firmware_version: str | None = Field(default=None, max_length=64)


def create_device_bootstrap_v2_router() -> APIRouter:
    router = APIRouter(prefix="/api/v2", tags=["api-v2-device-bootstrap"])

    def require_target_site_owner(payload: DeviceBootstrapStageIn, request: Request) -> None:
        auth_user: AuthenticatedUser | None = getattr(request.state, "auth_user", None)
        if auth_user is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication required")
        try:
            require_site_role(auth_user, payload.site_id, {"owner"})
        except AuthError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    def require_existing_device_owner(device: dict, request: Request) -> None:
        auth_user: AuthenticatedUser | None = getattr(request.state, "auth_user", None)
        if auth_user is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication required")
        site_id = device.get("site_id")
        try:
            # Unassigned devices have no owning site; the target-site owner check has already run.
            if site_id is not None:
                require_site_role(auth_user, int(site_id), {"owner"})
        except AuthError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    @router.get("/devices/bootstrap/labels.csv", response_class=Response)
    def export_factory_labels(request: Request) -> Response:
        auth_user: AuthenticatedUser | None = getattr(request.state, "auth_user", None)
        if auth_user is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication required")
        try:
            require_global_admin(auth_user)
        except AuthError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT d.device_id, d.mac
                FROM devices d
                WHERE d.mac IS NOT NULL
                  AND TRIM(d.mac) <> ''
                  AND d.last_seen_at IS NULL
                  AND NOT EXISTS (
                      SELECT 1
                      FROM device_health_history history
                      WHERE history.device_id = d.id AND history.online = 1
                  )
                ORDER BY d.device_id
                """
            ).fetchall()

        output = io.StringIO(newline="")
        writer = csv.DictWriter(output, fieldnames=["device_id", "mac", "pairing_code", "qr_url"])
        writer.writeheader()
        for row in rows:
            device_id = str(row["device_id"])
            mac = str(row["mac"]).upper()
            pairing_code = _factory_pairing_code(device_id, mac)
            qr_url = _factory_label_url(device_id, pairing_code)
            writer.writerow({
                "device_id": _safe_csv_cell(device_id),
                "mac": _safe_csv_cell(mac),
                "pairing_code": pairing_code,
                "qr_url": qr_url,
            })

        audit_action(
            actor_user_id=auth_user.user_id,
            action="export_factory_device_labels",
            resource_type="device",
            metadata={"device_count": len(rows)},
        )
        return Response(
            content=output.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="zmartify-device-labels.csv"'},
        )

    @router.get("/devices/{device_id}/bootstrap/factory-nvs")
    def export_factory_nvs(device_id: str, request: Request) -> dict:
        auth_user: AuthenticatedUser | None = getattr(request.state, "auth_user", None)
        if auth_user is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication required")
        try:
            require_global_admin(auth_user)
        except AuthError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

        try:
            device = get_device(device_id)
        except RegistryNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        mac = str(device.get("mac") or "").strip()
        if not mac:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="device has no MAC address")

        image = _build_factory_nvs_image(_factory_pairing_code(device_id, mac))
        audit_action(
            actor_user_id=auth_user.user_id,
            action="export_factory_device_nvs",
            resource_type="device",
            resource_id=device_id,
        )
        return _factory_nvs_export(device_id, mac)

    @router.post("/devices/bootstrap/provision")
    def provision_device_by_mac(payload: DeviceBootstrapProvisionIn, request: Request) -> dict:
        auth_user: AuthenticatedUser | None = getattr(request.state, "auth_user", None)
        if auth_user is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication required")
        try:
            require_global_admin(auth_user)
        except AuthError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

        mac = _normalize_mac(payload.mac)
        mac_hex = mac.replace(":", "").lower()
        if payload.device_family == "nilan":
            # Matches device_id() in zmartify-hvac-nilan nilan_onboarding.c: last three MAC bytes.
            device_id = f"zmartify-hvac-nilan-{mac_hex[-6:]}"
            display_name = f"NILAN {mac_hex[-6:].upper()}"
        else:
            device_id = f"zmartify-hvac-ahc9000-{mac_hex}"
            display_name = f"AHC9000 {mac_hex[-6:].upper()}"
        created = False
        try:
            device = get_device(device_id)
        except RegistryNotFoundError:
            try:
                device = create_device(
                    device_id=device_id,
                    display_name=display_name,
                    mac=mac,
                    firmware_version=None,
                    product_type="hvac",
                )
                created = True
            except RegistryConflictError:
                device = get_device(device_id)

        registered_mac = str(device.get("mac") or "").strip().upper()
        if registered_mac != mac:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="registered device has a different MAC address")

        audit_action(
            actor_user_id=auth_user.user_id,
            action="provision_factory_device",
            resource_type="device",
            resource_id=device_id,
        )
        return {"created": created, **_factory_nvs_export(device_id, mac)}

    @router.get("/devices/{device_id}/bootstrap/label")
    def export_factory_label(device_id: str, request: Request) -> dict:
        auth_user: AuthenticatedUser | None = getattr(request.state, "auth_user", None)
        if auth_user is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication required")
        try:
            require_global_admin(auth_user)
        except AuthError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

        try:
            device = get_device(device_id)
        except RegistryNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        mac = str(device.get("mac") or "").strip()
        if not mac:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="device has no MAC address")

        pairing_code = _factory_pairing_code(device_id, mac)
        audit_action(
            actor_user_id=auth_user.user_id,
            action="export_factory_device_label",
            resource_type="device",
            resource_id=device_id,
        )
        return {
            "device_id": device_id,
            "mac": mac.upper(),
            "pairing_code": pairing_code,
            "qr_url": _factory_label_url(device_id, pairing_code),
        }

    @router.post("/devices/{device_id}/bootstrap/factory-label-installed")
    def mark_factory_label_installed(device_id: str, payload: FactoryLabelInstalledIn, request: Request) -> dict:
        auth_user: AuthenticatedUser | None = getattr(request.state, "auth_user", None)
        if auth_user is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication required")
        try:
            require_global_admin(auth_user)
        except AuthError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

        try:
            device = get_device(device_id)
        except RegistryNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        mac = str(device.get("mac") or "").strip()
        if not mac:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="device has no MAC address")

        expected_sha256 = hashlib.sha256(_build_factory_nvs_image(_factory_pairing_code(device_id, mac))).hexdigest()
        if not hmac.compare_digest(payload.nvs_sha256.lower(), expected_sha256):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="factory label image does not match device")

        # Reflashing the label wipes the controller's onboarding, so drop any site link.
        if device.get("site_id") is not None:
            unassign_device_site(device_id)

        installed_at = datetime.now(timezone.utc).isoformat()
        with get_connection() as conn:
            conn.execute(
                """
                INSERT INTO device_factory_labels(device_id, nvs_sha256, installed_by_user_id, installed_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(device_id) DO UPDATE SET
                    nvs_sha256 = excluded.nvs_sha256,
                    installed_by_user_id = excluded.installed_by_user_id,
                    installed_at = excluded.installed_at
                """,
                (device_id, expected_sha256, auth_user.user_id, installed_at),
            )
            conn.commit()
        # The controller stays offline until onboarding, so the flashed version is the only fresh source.
        if payload.firmware_version and payload.firmware_version.strip():
            update_device_firmware_version(device_id, payload.firmware_version.strip())
        audit_action(
            actor_user_id=auth_user.user_id,
            action="mark_factory_label_installed",
            resource_type="device",
            resource_id=device_id,
        )
        return {"device_id": device_id, "installed": True, "installed_at": installed_at}

    @router.get("/devices/{device_id}/bootstrap/factory-label-status")
    def get_factory_label_status(device_id: str, request: Request) -> dict:
        auth_user: AuthenticatedUser | None = getattr(request.state, "auth_user", None)
        if auth_user is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication required")
        try:
            require_global_admin(auth_user)
        except AuthError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

        with get_connection() as conn:
            row = conn.execute(
                "SELECT installed_at FROM device_factory_labels WHERE device_id = ?",
                (device_id,),
            ).fetchone()
        return {
            "device_id": device_id,
            "installed": row is not None,
            "installed_at": row["installed_at"] if row is not None else None,
        }

    @router.post("/devices/bootstrap/stage", status_code=status.HTTP_201_CREATED)
    def stage_device_bootstrap(payload: DeviceBootstrapStageIn, request: Request) -> dict:
        require_target_site_owner(payload, request)
        existing_device = False
        try:
            device = create_device(
                device_id=payload.device_id,
                display_name=payload.display_name,
                mac=payload.mac,
                firmware_version=payload.firmware_version,
                product_type=payload.product_type,
            )
        except RegistryConflictError:
            existing_device = True
            try:
                device = get_device(payload.device_id)
                require_existing_device_owner(device, request)
            except RegistryNotFoundError as exc:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

        try:
            device = assign_device_site(payload.device_id, payload.site_id)
            context = get_device_onboarding_context(payload.device_id)
            if int(context.get("domain_id") or 0) != payload.domain_id:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="site does not belong to domain")
            if existing_device:
                credentials = get_device_mqtt_credentials(payload.device_id)
                rotate_mqtt_client_password(int(credentials["mqtt_client_id"]))
            expires_at = datetime.now(timezone.utc) + timedelta(seconds=_CLAIM_LIFETIME_S)
            with get_connection() as conn:
                conn.execute("DELETE FROM device_bootstrap_claims WHERE device_id = ?", (payload.device_id,))
                conn.execute(
                    "INSERT INTO device_bootstrap_claims(device_id, claim_token_hash, expires_at) VALUES (?, ?, ?)",
                    (payload.device_id, _token_hash(payload.claim_token), expires_at.isoformat()),
                )
            audit_action(actor_user_id=request.state.auth_user.user_id, action="stage_device_bootstrap", resource_type="device", resource_id=payload.device_id)
            return {"device": device, "expires_at": expires_at.isoformat(), "state": "staged"}
        except Exception:
            if existing_device:
                raise
            from app.registry import delete_device

            delete_device(payload.device_id)
            raise

    @router.post("/device-bootstrap/config")
    def poll_device_bootstrap(payload: DeviceBootstrapPollIn) -> dict:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT claim_token_hash, expires_at FROM device_bootstrap_claims WHERE device_id = ?",
                (payload.device_id,),
            ).fetchone()
            if row is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="bootstrap claim not found")
            if datetime.now(timezone.utc) >= datetime.fromisoformat(str(row["expires_at"])):
                conn.execute("DELETE FROM device_bootstrap_claims WHERE device_id = ?", (payload.device_id,))
                raise HTTPException(status_code=status.HTTP_410_GONE, detail="bootstrap claim expired")
            if not secrets.compare_digest(str(row["claim_token_hash"]), _token_hash(payload.claim_token)):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="invalid bootstrap claim")

        try:
            context = get_device_onboarding_context(payload.device_id)
            credentials = get_device_mqtt_credentials(payload.device_id)
            response = {
                "device_admin_token": ensure_device_admin_token(payload.device_id),
                "edge_url": _EDGE_URL,
                "mqtt_uri": _MQTT_URI,
                "mqtt_username": credentials["username"],
                "mqtt_password": credentials["password"],
                "mqtt_base": "homie/5",
                "domain_id": context["domain_id"],
                "site_id": context["site_id"],
                "claim_token": payload.claim_token,
            }
        except RegistryNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

        # Consume the claim only after the credentials are built, so a failed poll can be retried.
        with get_connection() as conn:
            conn.execute("DELETE FROM device_bootstrap_claims WHERE device_id = ?", (payload.device_id,))
        return response

    return router
