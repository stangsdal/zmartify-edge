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
from app.device_onboarding import DeviceOnboardingError, discover_remote_device, get_remote_onboarding_status, push_remote_onboarding_config
from app.email_delivery import EmailDeliveryError, send_device_claim_link
from app.permissions import PRODUCT_TYPES, require_global_admin, require_site_role
from app.registry import (
    RegistryConflictError,
    RegistryNotFoundError,
    assign_device_site,
    create_device,
    delete_device,
    ensure_device_admin_token,
    get_site,
    update_device_local_url,
)
from app.router_v2_device_lifecycle import _build_device_push_payload
from app.schemas import DeviceClaimOut


class SiteDeviceQuotaIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_devices: int = Field(ge=0, le=1000)


class DeviceClaimLinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recipient_email: str = Field(min_length=3, max_length=320)
    max_devices: int = Field(default=1, ge=1, le=50)


class DeviceClaimLinkRedeemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=1, max_length=256)
    base_url: str = Field(min_length=1, max_length=512)
    claim_token: str = Field(min_length=1, max_length=64)
    display_name: str | None = Field(default=None, max_length=120)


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

    @router.post("/device-claim-links/redeem", response_model=DeviceClaimOut, status_code=status.HTTP_201_CREATED)
    def v2_redeem_device_claim_link(payload: DeviceClaimLinkRedeemIn, request: Request) -> dict:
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
            ensure_site_device_capacity(link["site_id"])
        except AuthError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        try:
            discovered = discover_remote_device(payload.base_url)
        except DeviceOnboardingError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        identity = discovered["identity"]
        device_id = identity["device_id"]
        product_type = str(identity.get("product_type") or "hvac").strip().lower()
        if product_type not in PRODUCT_TYPES:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="unsupported device product type")

        try:
            device = create_device(
                device_id=device_id,
                display_name=payload.display_name or device_id,
                mac=identity.get("mac"),
                firmware_version=identity.get("firmware_version"),
                product_type=product_type,
            )
        except RegistryConflictError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="controller is already registered") from exc

        try:
            device = assign_device_site(device_id, link["site_id"])
            device = update_device_local_url(device_id, discovered["base_url"])
            ensure_device_admin_token(device_id)
            push_remote_onboarding_config(payload.base_url, _build_device_push_payload(device_id, payload.claim_token))
            consume_device_claim_link(link_uuid=link["uuid"], device_id=device_id, actor_user_id=auth_user.user_id)
        except (DeviceOnboardingError, AuthError) as exc:
            delete_device(device_id)
            status_code = status.HTTP_409_CONFLICT if isinstance(exc, AuthError) else status.HTTP_400_BAD_REQUEST
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc

        return {"device": device, "onboarding_status": get_remote_onboarding_status(payload.base_url)}

    return router
