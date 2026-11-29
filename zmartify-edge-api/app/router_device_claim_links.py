from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.auth import AuthError, AuthenticatedUser
from app.device_claim_links import (
    consume_device_claim_link,
    create_device_claim_link,
    device_claim_url,
    ensure_site_device_capacity,
    get_active_device_claim_link,
    get_site_device_quota,
    revoke_device_claim_link,
    set_site_device_quota,
)
from app.device_onboarding import DeviceOnboardingError, normalize_device_base_url
from app.email_delivery import EmailDeliveryError, send_device_claim_link
from app.permissions import PRODUCT_TYPES, require_global_admin, require_site_role
from app.registry import (
    RegistryConflictError,
    RegistryNotFoundError,
    assign_device_site,
    create_device,
    delete_device,
    ensure_device_admin_token,
    get_device,
    get_site,
    update_device_local_url,
)
from app.router_v2_device_lifecycle import _build_device_push_payload


class SiteDeviceQuotaIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_devices: int = Field(ge=0, le=1000)


class DeviceClaimLinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recipient_email: str = Field(min_length=3, max_length=320)
    max_devices: int = Field(default=1, ge=1, le=50)


class DeviceClaimPrepareIn(BaseModel):
    """Identity and claim token read by the app from the controller on the local network."""

    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=1, max_length=256)
    device_id: str = Field(min_length=1, max_length=128)
    base_url: str = Field(min_length=1, max_length=512)
    mac: str | None = Field(default=None, max_length=64)
    firmware_version: str | None = Field(default=None, max_length=64)
    product_type: str = Field(default="hvac", max_length=32)
    claim_token: str = Field(min_length=1, max_length=64)
    display_name: str | None = Field(default=None, max_length=120)


class DeviceClaimConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=1, max_length=256)
    device_id: str = Field(min_length=1, max_length=128)


def _auth_user(request: Request) -> AuthenticatedUser:
    auth_user: AuthenticatedUser | None = getattr(request.state, "auth_user", None)
    if auth_user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication required")
    return auth_user


def create_device_claim_links_v2_router() -> APIRouter:
    router = APIRouter(prefix="/api/v2", tags=["api-v2-device-claim-links"])

    @router.put("/sites/{site_id}/device-quota")
    def v2_set_site_device_quota(site_id: int, payload: SiteDeviceQuotaIn, request: Request) -> dict:
        auth_user = _auth_user(request)
        try:
            require_global_admin(auth_user)
            return set_site_device_quota(site_id=site_id, max_devices=payload.max_devices, actor_user_id=auth_user.user_id)
        except AuthError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
        except RegistryNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @router.get("/sites/{site_id}/device-quota")
    def v2_get_site_device_quota(site_id: int, request: Request) -> dict:
        auth_user = _auth_user(request)
        try:
            require_site_role(auth_user, site_id, {"owner"})
            return get_site_device_quota(site_id)
        except AuthError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
        except RegistryNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @router.post("/sites/{site_id}/device-claim-links", status_code=status.HTTP_201_CREATED)
    def v2_create_device_claim_link(site_id: int, payload: DeviceClaimLinkIn, request: Request) -> dict:
        auth_user = _auth_user(request)
        try:
            require_site_role(auth_user, site_id, {"owner"})
            link, raw_token = create_device_claim_link(
                site_id=site_id,
                recipient_email=payload.recipient_email,
                max_devices=payload.max_devices,
                actor_user_id=auth_user.user_id,
            )
        except AuthError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
        except RegistryNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

        site = get_site(site_id)
        try:
            send_device_claim_link(
                recipient=link["recipient_email"],
                site_name=site["name"],
                claim_url=device_claim_url(raw_token),
                expires_at=link["expires_at"],
            )
        except EmailDeliveryError as exc:
            revoke_device_claim_link(link["uuid"], auth_user.user_id)
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
        return link

    @router.post("/device-claim-links/prepare", status_code=status.HTTP_201_CREATED)
    def v2_prepare_device_claim_link(payload: DeviceClaimPrepareIn, request: Request) -> dict:
        """Register the controller for the link's site and return the config the app must push to it.

        The link is not consumed here; POST /device-claim-links/confirm does that once the controller is claimed.
        Repeating prepare for the same controller and site is allowed, so a failed push can be retried.
        """
        auth_user = _auth_user(request)
        try:
            link = get_active_device_claim_link(payload.token)
        except AuthError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        try:
            require_site_role(auth_user, link["site_id"], {"owner"})
        except AuthError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

        product_type = payload.product_type.strip().lower()
        if product_type not in PRODUCT_TYPES:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="unsupported device product type")

        site_id = link["site_id"]
        device_id = payload.device_id.strip()
        created = False
        try:
            existing = get_device(device_id)
        except RegistryNotFoundError:
            existing = None

        try:
            if existing is not None:
                if existing.get("site_id") != site_id:
                    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="controller is already registered")
            else:
                try:
                    ensure_site_device_capacity(site_id)
                except AuthError as exc:
                    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
                create_device(
                    device_id=device_id,
                    display_name=payload.display_name or device_id,
                    mac=payload.mac,
                    firmware_version=payload.firmware_version,
                    product_type=product_type,
                )
                created = True
            device = assign_device_site(device_id, site_id)
            device = update_device_local_url(device_id, normalize_device_base_url(payload.base_url))
            ensure_device_admin_token(device_id)
            push_payload = _build_device_push_payload(device_id, payload.claim_token)
        except RegistryConflictError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="controller is already registered") from exc
        except DeviceOnboardingError as exc:
            if created:
                delete_device(device_id)
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except HTTPException:
            if created:
                delete_device(device_id)
            raise

        return {"device": device, "push_payload": push_payload}

    @router.post("/device-claim-links/confirm")
    def v2_confirm_device_claim_link(payload: DeviceClaimConfirmIn, request: Request) -> dict:
        """Consume one slot on the link after the app has confirmed the controller is claimed."""
        auth_user = _auth_user(request)
        try:
            link = get_active_device_claim_link(payload.token)
        except AuthError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        try:
            require_site_role(auth_user, link["site_id"], {"owner"})
        except AuthError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
        try:
            device = get_device(payload.device_id.strip())
        except RegistryNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        if device.get("site_id") != link["site_id"]:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="controller does not belong to the link's site")
        try:
            consume_device_claim_link(link_uuid=link["uuid"], device_id=device["device_id"], actor_user_id=auth_user.user_id)
        except AuthError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        return device

    return router
