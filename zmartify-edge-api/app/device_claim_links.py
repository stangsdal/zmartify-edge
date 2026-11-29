from __future__ import annotations

import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.auth import AuthError, audit_action, hash_token
from app.db import get_connection
from app.registry import get_site

DEFAULT_CLAIM_LINK_TTL_HOURS = 72
MAX_CLAIM_LINK_TTL_HOURS = 168


def _now() -> datetime:
    return datetime.now(timezone.utc)


def device_claim_url(token: str) -> str:
    base_url = os.environ.get("ZMART_EDGE_APP_LOGIN_URL", "https://api.zmartify.dk/app/login").strip()
    parsed = urlsplit(base_url)
    params = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True) if key != "device_claim_token"]
    params.append(("device_claim_token", token))
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(params), parsed.fragment))


def _normalize_email(email: str) -> str:
    normalized = email.strip().lower()
    if "@" not in normalized or normalized.startswith("@") or normalized.endswith("@"):
        raise AuthError("a valid email address is required")
    return normalized


def _site_device_count(conn, site_id: int) -> int:
    row = conn.execute("SELECT COUNT(*) AS total FROM devices WHERE site_id = ?", (site_id,)).fetchone()
    return int(row["total"])


def _site_reserved_slots(conn, site_id: int, now_iso: str) -> int:
    row = conn.execute(
        """
        SELECT COALESCE(SUM(max_devices - claimed_devices), 0) AS reserved
        FROM device_claim_links
        WHERE site_id = ? AND revoked_at IS NULL AND expires_at > ?
        """,
        (site_id, now_iso),
    ).fetchone()
    return int(row["reserved"])


def get_site_device_quota(site_id: int) -> dict:
    """Return the admin-set quota and current usage for a site. A missing quota row means no self-service links."""
    with get_connection() as conn:
        get_site(site_id)
        row = conn.execute("SELECT max_devices FROM site_device_quotas WHERE site_id = ?", (site_id,)).fetchone()
        max_devices = int(row["max_devices"]) if row is not None else 0
        devices = _site_device_count(conn, site_id)
        reserved = _site_reserved_slots(conn, site_id, _now().isoformat())
    return {
        "site_id": site_id,
        "max_devices": max_devices,
        "device_count": devices,
        "reserved_slots": reserved,
        "available_slots": max(0, max_devices - devices - reserved),
    }


def set_site_device_quota(*, site_id: int, max_devices: int, actor_user_id: int | None) -> dict:
    with get_connection() as conn:
        get_site(site_id)
        conn.execute(
            """
            INSERT INTO site_device_quotas(site_id, max_devices, updated_by_user_id, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(site_id) DO UPDATE SET
                max_devices = excluded.max_devices,
                updated_by_user_id = excluded.updated_by_user_id,
                updated_at = excluded.updated_at
            """,
            (site_id, max_devices, actor_user_id, _now().isoformat()),
        )
        conn.commit()
    audit_action(
        actor_user_id=actor_user_id,
        action="set_site_device_quota",
        resource_type="site",
        resource_id=str(site_id),
        metadata={"max_devices": max_devices},
    )
    return get_site_device_quota(site_id)


def create_device_claim_link(
    *,
    site_id: int,
    recipient_email: str,
    max_devices: int,
    actor_user_id: int | None,
    expires_hours: int = DEFAULT_CLAIM_LINK_TTL_HOURS,
) -> tuple[dict, str]:
    """Create a one-time device claim link. Its slots are reserved against the site quota until used or expired."""
    if max_devices < 1:
        raise AuthError("a claim link must allow at least one device")
    ttl_hours = max(1, min(int(expires_hours), MAX_CLAIM_LINK_TTL_HOURS))
    normalized_email = _normalize_email(recipient_email)
    raw_token = secrets.token_urlsafe(32)
    now = _now()
    expires_at = now + timedelta(hours=ttl_hours)
    link_uuid = str(uuid.uuid4())

    with get_connection() as conn:
        get_site(site_id)
        quota_row = conn.execute("SELECT max_devices FROM site_device_quotas WHERE site_id = ?", (site_id,)).fetchone()
        quota = int(quota_row["max_devices"]) if quota_row is not None else 0
        in_use = _site_device_count(conn, site_id) + _site_reserved_slots(conn, site_id, now.isoformat())
        if in_use + max_devices > quota:
            raise AuthError(f"site device quota exceeded ({in_use} of {quota} controllers in use or reserved)")

        conn.execute(
            """
            INSERT INTO device_claim_links(
                uuid, token_hash, site_id, recipient_email, max_devices, claimed_devices,
                created_by_user_id, expires_at, created_at
            ) VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?)
            """,
            (
                link_uuid,
                hash_token(raw_token),
                site_id,
                normalized_email,
                max_devices,
                actor_user_id,
                expires_at.isoformat(),
                now.isoformat(),
            ),
        )
        conn.commit()

    audit_action(
        actor_user_id=actor_user_id,
        action="create_device_claim_link",
        resource_type="site",
        resource_id=str(site_id),
        metadata={"link_uuid": link_uuid, "max_devices": max_devices, "recipient_email": normalized_email},
    )
    return {
        "uuid": link_uuid,
        "site_id": site_id,
        "recipient_email": normalized_email,
        "max_devices": max_devices,
        "claimed_devices": 0,
        "expires_at": expires_at.isoformat(),
    }, raw_token


def revoke_device_claim_link(link_uuid: str, actor_user_id: int | None) -> None:
    with get_connection() as conn:
        conn.execute(
            "UPDATE device_claim_links SET revoked_at = ? WHERE uuid = ? AND revoked_at IS NULL",
            (_now().isoformat(), link_uuid),
        )
        conn.commit()
    audit_action(actor_user_id=actor_user_id, action="revoke_device_claim_link", resource_type="device_claim_link", resource_id=link_uuid)


def get_active_device_claim_link(raw_token: str) -> dict:
    """Return the link for a raw token if it is unused, unrevoked and unexpired; otherwise raise AuthError."""
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT uuid, site_id, recipient_email, max_devices, claimed_devices, expires_at, revoked_at
            FROM device_claim_links WHERE token_hash = ?
            """,
            (hash_token(raw_token),),
        ).fetchone()
    if row is None:
        raise AuthError("device claim link not found")
    if row["revoked_at"] is not None:
        raise AuthError("device claim link has been revoked")
    if row["expires_at"] <= _now().isoformat():
        raise AuthError("device claim link has expired")
    if int(row["claimed_devices"]) >= int(row["max_devices"]):
        raise AuthError("device claim link has already been used")
    return {
        "uuid": row["uuid"],
        "site_id": int(row["site_id"]),
        "recipient_email": row["recipient_email"],
        "max_devices": int(row["max_devices"]),
        "claimed_devices": int(row["claimed_devices"]),
        "expires_at": row["expires_at"],
    }


def consume_device_claim_link(*, link_uuid: str, device_id: str, actor_user_id: int | None) -> None:
    """Count one device against a link. Fails if another request has already used the last slot."""
    with get_connection() as conn:
        cur = conn.execute(
            """
            UPDATE device_claim_links SET claimed_devices = claimed_devices + 1
            WHERE uuid = ? AND revoked_at IS NULL AND expires_at > ? AND claimed_devices < max_devices
            """,
            (link_uuid, _now().isoformat()),
        )
        if cur.rowcount != 1:
            conn.rollback()
            raise AuthError("device claim link is no longer available")
        conn.commit()
    audit_action(
        actor_user_id=actor_user_id,
        action="claim_device_via_link",
        resource_type="device",
        resource_id=device_id,
        metadata={"link_uuid": link_uuid},
    )


def ensure_site_device_capacity(site_id: int) -> None:
    """Reject a redemption when the admin has lowered the quota below the devices already registered."""
    summary = get_site_device_quota(site_id)
    if summary["device_count"] >= summary["max_devices"]:
        raise AuthError("site device quota reached")
