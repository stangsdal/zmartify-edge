import re

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SLUG_RE = re.compile(r"^[a-z0-9-]+$")
DEVICE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
MQTT_CLIENT_TYPES = {"device", "homeassistant", "homey", "admin", "service"}


class DomainCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    slug: str = Field(min_length=1)
    name: str = Field(min_length=1)

    @field_validator("slug")
    @classmethod
    def validate_slug(cls, value: str) -> str:
        if not SLUG_RE.fullmatch(value):
            raise ValueError("slug must contain only a-z, 0-9, and hyphen")
        return value


class DomainRename(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1)


class DomainOut(BaseModel):
    id: int
    uuid: str | None = None
    slug: str
    name: str
    created_at: str


class SiteCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    slug: str = Field(min_length=1)
    name: str = Field(min_length=1)
    address: str | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("slug")
    @classmethod
    def validate_slug(cls, value: str) -> str:
        if not SLUG_RE.fullmatch(value):
            raise ValueError("slug must contain only a-z, 0-9, and hyphen")
        return value

    @model_validator(mode="after")
    def validate_location(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be provided together")
        return self


class SiteOut(BaseModel):
    id: int
    uuid: str | None = None
    domain_id: int
    slug: str
    name: str
    address: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    created_at: str


class SiteUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1)
    address: str | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def validate_location(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be provided together")
        return self


class SiteGeocodeIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    address: str | None = Field(default=None, min_length=1)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def validate_lookup(self):
        has_address = self.address is not None
        has_coordinates = self.latitude is not None and self.longitude is not None
        if has_address == has_coordinates:
            raise ValueError("provide either an address or latitude and longitude")
        return self


class SiteGeocodeOut(BaseModel):
    address: str
    latitude: float
    longitude: float


class DeviceCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    device_id: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    mac: str | None = None
    firmware_version: str | None = None

    @field_validator("device_id")
    @classmethod
    def validate_device_id(cls, value: str) -> str:
        if not DEVICE_ID_RE.fullmatch(value):
            raise ValueError("device_id must contain only lowercase a-z, 0-9, and hyphen")
        return value


class DeviceAssignSite(BaseModel):
    site_id: int


class DeviceRename(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    display_name: str = Field(min_length=1)


class DeviceOut(BaseModel):
    id: int
    uuid: str | None = None
    device_id: str
    display_name: str
    mac: str | None
    firmware_version: str | None
    site_id: int | None
    local_url: str | None = None
    device_type: str
    integration_mode: str
    created_at: str
    last_seen_at: str | None
    online: bool | None = None
    mqtt_connected: bool | None = None
    ahc_data: bool | None = None
    factory_label_installed: bool = False
    site_name: str | None = None
    domain_name: str | None = None
    site_users: list[str] = Field(default_factory=list)


class DeviceDiscoverIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    base_url: str = Field(min_length=1)


class DeviceDiscoverOut(BaseModel):
    base_url: str
    identity: dict
    claim: dict
    status: dict


class DeviceBootstrapStageIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    device_id: str = Field(min_length=1, max_length=128)
    claim_token: str = Field(pattern=r"^[0-9]{6}$")
    domain_id: int
    site_id: int
    display_name: str = Field(min_length=1, max_length=128)
    mac: str | None = Field(default=None, max_length=32)
    firmware_version: str | None = Field(default=None, max_length=64)


class DeviceClaimIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    base_url: str = Field(min_length=1)
    claim_token: str | None = None
    domain_id: int
    site_id: int
    display_name: str | None = None


class DevicePushConfigIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    claim_token: str | None = None


class DeviceClaimOut(BaseModel):
    device: DeviceOut
    onboarding_status: dict


class DeviceOnboardingStatusOut(BaseModel):
    state: str
    device_id: str
    edge_url: str | None
    mqtt_configured: bool
    mqtt_connected: bool
    last_error: str | None


class DeviceControllerSettingsIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    mqtt_broker_uri: str | None = Field(default=None, min_length=1, max_length=127)
    mqtt_port: int | None = Field(default=None, ge=0, le=65535)
    mqtt_username: str | None = Field(default=None, max_length=47)
    mqtt_password: str | None = Field(default=None, max_length=47)
    mqtt_tls_enabled: bool | None = None
    ntp_server: str | None = Field(default=None, min_length=1, max_length=63)
    timezone: str | None = Field(default=None, min_length=1, max_length=63)


class DeviceControllerSettingsOut(BaseModel):
    device_id: str
    local_url: str
    mqtt_broker_uri: str | None = None
    mqtt_port: int | None = None
    mqtt_username: str | None = None
    mqtt_password_configured: bool | None = None
    mqtt_tls_enabled: bool | None = None
    ntp_server: str | None = None
    timezone: str | None = None
    reboot_required: bool = False


class DeviceControllerModeIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    mode: str = Field(min_length=1)


class DeviceControllerModeOut(BaseModel):
    device_id: str
    mode: str
    command_id: str
    command_status: str | None = None
    command_topic: str | None = None


class DeviceControllerRebootOut(BaseModel):
    device_id: str
    local_url: str
    reboot_triggered: bool
    response: dict


class DeviceSdCardInitializeIn(BaseModel):
    format: bool = True


class DeviceSdCardStatusOut(BaseModel):
    device_id: str
    local_url: str
    state: str
    mounted: bool = False
    total_bytes: int | None = None
    card_total_bytes: int | None = None
    filesystem_total_bytes: int | None = None
    free_bytes: int | None = None
    mount_point: str | None = None
    card_name: str | None = None
    last_error: str | None = None
    source: str = "device_http"
    command_id: str | None = None
    command_status: str | None = None


class DeviceOtaOut(BaseModel):
    device_id: str
    local_url: str
    ota_response: dict
    written_bytes: int | None = None
    reboot_requested: bool = False
    reboot_triggered: bool = False
    reboot_response: dict | None = None
    reboot_error: str | None = None


class DeviceOtaStageOut(BaseModel):
    device_id: str
    version: str
    sha256: str
    size_bytes: int
    force: bool = False
    notes: str | None = None
    uploaded_at: str


class DeviceOtaPollOut(BaseModel):
    device_id: str
    update_available: bool
    version: str | None = None
    sha256: str | None = None
    size_bytes: int | None = None
    download_url: str | None = None
    reason: str | None = None


class ZoneRenameIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1)


class ZoneMetadataIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str | None = None
    icon: str | None = None
    sort_order: int | None = None
    floor: str | None = None
    area_m2: float | None = None


class ZoneOut(BaseModel):
    zone_uuid: str
    zone_id: int
    zone_key: str
    name: str
    icon: str | None = None
    sort_order: int
    floor: str | None = None
    area_m2: float | None = None
    current_temperature_c: float | None = None
    battery_percent: int | None = Field(default=None, ge=0, le=100)
    target_temperature_c: float | None = None
    demand: bool | None = None
    active: bool | None = None
    fault: str | None = None
    updated_at: str | None = None
    source_timestamp: str | None = None
    freshness_age_ms: int | None = None
    online: bool
    thermostat_element_id: int | None = None
    controlled_element_ids: list[int] = Field(default_factory=list)
    assigned_channel_ids: list[int] = Field(default_factory=list)


class ChannelMetadataIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str | None = None
    icon: str | None = None
    sort_order: int | None = None


class ChannelStateIn(BaseModel):
    active: bool | None = None
    fault: str | None = None


class ChannelZoneLinksIn(BaseModel):
    zone_ids: list[int] = Field(default_factory=list)


class TelemetryZoneIn(BaseModel):
    zone_id: int
    name: str | None = None
    current_temperature_c: float | None = None
    battery_percent: int | None = Field(default=None, ge=0, le=100)
    target_temperature_c: float | None = None
    demand: bool | None = None
    active: bool | None = None
    fault: str | None = None
    controlled_element_ids: list[int] | None = None
    assigned_channel_ids: list[int] | None = None
    configuration: dict[str, float] | None = None
    setpoint_profiles: dict[str, float] | None = None


class TelemetryChannelIn(BaseModel):
    channel_id: int
    active: bool | None = None
    fault: str | None = None


class TwinControllerIn(BaseModel):
    valid: bool | None = None
    inlet_sensor_present: bool | None = None
    inlet_temperature_c: float | None = None
    dhw_sensor_present: bool | None = None
    dhw_temperature_c: float | None = None
    total_current_ma: float | None = None
    raw_status: int | None = None


class DeviceTwinIngestIn(BaseModel):
    source: str = Field(default="device_ingest", min_length=1)
    source_timestamp: str | None = None
    firmware_version: str | None = None
    online: bool | None = None
    mqtt_connected: bool | None = None
    last_error: str | None = None
    controller: TwinControllerIn | None = None
    zones: list[TelemetryZoneIn] = Field(default_factory=list)
    channels: list[TelemetryChannelIn] = Field(default_factory=list)


class ChannelOut(BaseModel):
    channel_uuid: str
    channel_id: int
    name: str
    icon: str | None = None
    sort_order: int
    linked_zone_ids: list[int] = Field(default_factory=list)
    active: bool | None = None
    fault: str | None = None
    updated_at: str | None = None
    source_timestamp: str | None = None
    freshness_age_ms: int | None = None
    online: bool


class DeviceTwinIngestResult(BaseModel):
    device_id: str
    source: str
    source_timestamp: str | None = None
    zone_updates: int
    channel_updates: int
    setpoint_feedback_events: int = 0
    device_state: dict | None = None
    applied: bool = True
    skip_reason: str | None = None


class FreshnessDeviceOut(BaseModel):
    online: bool | None = None
    mqtt_connected: bool | None = None
    updated_at: str | None = None
    source_timestamp: str | None = None
    freshness_age_ms: int | None = None


class FreshnessZoneOut(BaseModel):
    zone_id: int
    updated_at: str | None = None
    source_timestamp: str | None = None
    freshness_age_ms: int | None = None


class FreshnessChannelOut(BaseModel):
    channel_id: int
    updated_at: str | None = None
    source_timestamp: str | None = None
    freshness_age_ms: int | None = None


class DeviceFreshnessOut(BaseModel):
    device_id: str
    device: FreshnessDeviceOut
    zones: list[FreshnessZoneOut] = Field(default_factory=list)
    channels: list[FreshnessChannelOut] = Field(default_factory=list)


class MobileSetpointIn(BaseModel):
    target_temperature_c: float
    # Firmware setpoint profiles: manual=0, comfort=1, eco=2, holiday=3,
    # standby=4, party=5. Omitted means the active profile.
    setpoint_mode: int | None = Field(default=None, ge=0, le=5)


class MobileZoneConfigurationIn(BaseModel):
    min_temperature_c: float | None = Field(default=None, ge=5, le=35)
    max_temperature_c: float | None = Field(default=None, ge=5, le=35)
    floor_min_temperature_c: float | None = Field(default=None, ge=5, le=45)
    floor_max_temperature_c: float | None = Field(default=None, ge=5, le=45)
    hysteresis_c: float | None = Field(default=None, ge=0, le=10)
    setpoint_profiles: dict[str, float] = Field(default_factory=dict)


class MobileZoneModeIn(BaseModel):
    zone_mode: int = Field(ge=0, le=5)


class EventOut(BaseModel):
    id: int
    uuid: str
    event_type: str
    domain_id: int | None = None
    site_id: int | None = None
    device_id: int | None = None
    zone_id: int | None = None
    payload: dict = Field(default_factory=dict)
    created_at: str


class NotificationOut(BaseModel):
    notification_id: str
    read: bool
    created_at: str
    event: dict


class MqttClientCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    client_type: str = Field(min_length=1)
    domain_id: int | None = None
    site_id: int | None = None
    device_id: int | None = None
    username: str | None = None

    @field_validator("client_type")
    @classmethod
    def validate_client_type(cls, value: str) -> str:
        if value not in MQTT_CLIENT_TYPES:
            raise ValueError("client_type must be one of: device, homeassistant, homey, admin, service")
        return value


class MqttClientOut(BaseModel):
    id: int
    username: str
    client_type: str
    domain_id: int | None
    site_id: int | None
    device_id: int | None
    created_at: str
    enabled: int


class MqttCredentialOut(BaseModel):
    mqtt_client_id: int
    username: str
    password: str
    password_one_time: bool = True


class AuthLoginIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    username: str = Field(min_length=1)
    password: str = Field(min_length=1)


class AuthLoginOut(BaseModel):
    access_token: str
    expires_at: str


class AuthChangePasswordIn(BaseModel):
    current_password: str = Field(min_length=1)
    new_password: str = Field(min_length=12)


class InviteCreateIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    device_id: str | None = None
    label: str | None = None
    expires_hours: int = Field(default=168, ge=1, le=24 * 90)


class InviteCreateOut(BaseModel):
    invite_token: str
    invite_code: str
    invite_url: str
    label_text: str
    expires_at: str
    device_id: str | None


class InviteBulkCreateIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    device_ids: list[str] = Field(min_length=1)
    label_prefix: str | None = None
    expires_hours: int = Field(default=168, ge=1, le=24 * 90)


class InviteBulkCreateOut(BaseModel):
    invites: list[InviteCreateOut]
    csv_content: str


class InviteValidateOut(BaseModel):
    valid: bool
    invite_code: str | None = None
    expires_at: str | None = None
    device_id: str | None = None
    label: str | None = None
    reason: str | None = None


class InviteListItemOut(BaseModel):
    id: int
    invite_code: str
    device_id: str | None = None
    label: str | None = None
    expires_at: str
    used_at: str | None = None
    created_at: str
    created_by_user_id: int | None = None
    used_by_user_id: int | None = None
    status: str


class AuthRegisterByInviteIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    invite_token: str = Field(min_length=16)
    username: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    password: str = Field(min_length=12)
    email: str | None = None


class SetupStatusOut(BaseModel):
    initialized: bool


class UserCreateIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    username: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    password: str = Field(min_length=12)
    email: str | None = Field(default=None, max_length=320)
    phone: str | None = Field(default=None, max_length=50)
    roles: list[str] = Field(default_factory=list)


class UserRoleUpdateIn(BaseModel):
    roles: list[str] = Field(default_factory=list)


class UserResetPasswordIn(BaseModel):
    password: str = Field(min_length=12)


class PasswordResetSendOut(BaseModel):
    sent: bool
    email: str
    expires_at: str


class PasswordResetValidateOut(BaseModel):
    valid: bool
    username: str | None = None
    expires_at: str | None = None
    reason: str | None = None


class PasswordResetCompleteIn(BaseModel):
    token: str = Field(min_length=16)
    new_password: str = Field(min_length=12)


class PasswordResetCompleteOut(BaseModel):
    ok: bool
    username: str


class UserProfileUpdateIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    display_name: str = Field(min_length=1, max_length=255)
    email: str | None = Field(default=None, max_length=320)
    phone: str | None = Field(default=None, max_length=50)


class SiteMembershipCreateIn(BaseModel):
    user_id: int
    role: str = Field(pattern=r"^(owner|user|viewer)$")
    status: str = Field(default="active", pattern=r"^(invited|active|disabled)$")
    product_types: list[str] = Field(default_factory=list)


class SiteMembershipUpdateIn(BaseModel):
    role: str | None = Field(default=None, pattern=r"^(owner|user|viewer)$")
    status: str | None = Field(default=None, pattern=r"^(invited|active|disabled)$")
    product_types: list[str] | None = None


class SiteMembershipOut(BaseModel):
    id: int
    uuid: str
    user_id: int
    username: str
    display_name: str
    email: str | None
    role: str
    status: str
    product_types: list[str]
    created_at: str
    updated_at: str | None


class SiteMembershipCandidateOut(BaseModel):
    id: int
    username: str
    display_name: str
    email: str | None


class SiteInvitationCreateIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    email: str = Field(min_length=3, max_length=320)
    role: str = Field(pattern=r"^(owner|user|viewer)$")
    product_types: list[str] = Field(default_factory=list)
    expires_hours: int = Field(default=168, ge=1, le=720)


class SiteInvitationOut(BaseModel):
    id: int
    uuid: str
    email: str
    site_id: int
    site_name: str
    role: str
    product_types: list[str]
    expires_at: str
    accepted_at: str | None
    created_at: str


class SiteInvitationAcceptIn(BaseModel):
    token: str = Field(min_length=16)


class SiteInvitationRegisterIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    token: str = Field(min_length=16)
    username: str = Field(min_length=1, max_length=128)
    display_name: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=12)


class SiteInvitationValidateOut(BaseModel):
    valid: bool
    site_name: str | None = None
    role: str | None = None
    product_types: list[str] = Field(default_factory=list)
    expires_at: str | None = None
    reason: str | None = None


class SystemEmailSettingsIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    host: str = Field(min_length=1, max_length=255)
    port: int = Field(default=465, ge=1, le=65535)
    username: str = Field(min_length=1, max_length=320)
    sender: str = Field(min_length=1, max_length=320)
    password: str | None = Field(default=None, min_length=1)


class SystemEmailSettingsOut(BaseModel):
    configured: bool
    source: str
    host: str | None
    port: int
    username: str | None
    sender: str | None
    password_configured: bool
    updated_at: str | None


class SystemEmailTestIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    recipient: str = Field(min_length=3, max_length=320)


class UserOut(BaseModel):
    id: int
    uuid: str | None = None
    username: str
    email: str | None
    phone: str | None = None
    display_name: str
    enabled: int
    created_at: str
    updated_at: str | None
    last_login_at: str | None
    roles: list[str]


class AuditLogOut(BaseModel):
    id: int
    user_id: int | None
    username: str | None
    action: str
    resource_type: str | None
    resource_id: str | None
    metadata: str | None
    created_at: str
