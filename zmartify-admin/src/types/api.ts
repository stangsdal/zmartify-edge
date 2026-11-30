export interface Domain {
  id: number;
  slug: string;
  name: string;
}

export interface Site {
  id: number;
  domain_id: number;
  slug: string;
  name: string;
  address?: string | null;
  latitude?: number | null;
  longitude?: number | null;
}

export interface Device {
  id?: number;
  device_id: string;
  display_name: string;
  mac?: string;
  firmware_version?: string;
  site_id?: number;
  site_name?: string | null;
  domain_name?: string | null;
  site_users?: string[];
  local_url?: string;
  device_type?: string;
  integration_mode?: string;
  online?: boolean;
  mqtt_connected?: boolean;
  ahc_data?: boolean | null;
  factory_label_installed?: boolean;
  freshness_age_ms?: number | null;
  zones?: Zone[];
}

export interface DeviceDiscovery {
  base_url: string;
  identity: {
    device_id: string;
    mac?: string;
    firmware_version?: string;
    hardware?: string;
    manufacturer?: string;
    product_type?: string;
    product_model?: string;
    hardware_revision?: string;
    capabilities?: string[];
    firmware?: {
      version?: string;
      build_id?: string;
      esp_idf_version?: string;
    };
  };
  claim: {
    device_id: string;
    claim_token: string | null;
    expires_in_s: number;
    error?: string;
  };
  status: {
    state: string;
    device_id: string;
    edge_url?: string | null;
    mqtt_configured: boolean;
    mqtt_connected: boolean;
    last_error?: string | null;
  };
}

export interface DeviceOtaStage {
  device_id: string;
  version: string;
  sha256: string;
  size_bytes: number;
  force: boolean;
  notes?: string | null;
  uploaded_at: string;
}

export interface DeviceOtaTrigger {
  device_id: string;
  status: string;
  topic: string;
}

export interface FactoryNvsExport {
  device_id: string;
  mac: string;
  size: number;
  sha256: string;
  nvs_base64: string;
}

export interface FactoryLabelExport {
  device_id: string;
  mac: string;
  pairing_code: string;
  qr_url: string;
}

export interface FactoryLabelStatus {
  device_id: string;
  installed: boolean;
  installed_at: string | null;
}

export interface DeviceOtaStatus {
  device_id: string;
  state: 'not_staged' | 'staged' | 'awaiting_device' | 'deployed';
  deployed: boolean;
  staged_version?: string | null;
  current_version?: string | null;
  staged_at?: string | null;
  triggered_at?: string | null;
  trigger_status?: string | null;
  last_seen_at?: string | null;
  sha256?: string | null;
  size_bytes?: number | null;
  last_error?: string | null;
}

export interface DeviceClaimRequest {
  base_url: string;
  claim_token?: string;
  domain_id: number;
  site_id: number;
  display_name?: string;
}

export interface Zone {
  zone_uuid?: string;
  zone_id: string | number;
  name: string;
  target_temperature_c?: number;
  current_temperature_c?: number;
  freshness_age_ms?: number | null;
}

export interface DeviceFreshness {
  device_id: string;
  device: {
    online?: boolean | null;
    mqtt_connected?: boolean | null;
    updated_at?: string | null;
    source_timestamp?: string | null;
    freshness_age_ms?: number | null;
  };
  zones: Array<{
    zone_id: number;
    updated_at?: string | null;
    source_timestamp?: string | null;
    freshness_age_ms?: number | null;
  }>;
  channels: Array<{
    channel_id: number;
    updated_at?: string | null;
    source_timestamp?: string | null;
    freshness_age_ms?: number | null;
  }>;
}

export interface DeviceBootstrapStageRequest {
  device_id: string;
  claim_token: string;
  domain_id: number;
  site_id: number;
  display_name: string;
  mac?: string;
  product_type: 'hvac' | 'irrigation' | 'weather' | 'energy';
}

export interface DeviceBootstrapStage {
  device: Device;
  expires_at: string;
  state: 'staged';
}

export interface NilanHvacState {
  device_id: string;
  available: boolean;
  source_timestamp?: string | null;
  online?: boolean | null;
  controller_online?: boolean | null;
  freshness_age_ms?: number | null;
  run?: boolean | null;
  run_actual?: boolean | null;
  mode_actual?: number | null;
  bypass_open?: boolean | null;
  bypass_close?: boolean | null;
  ventilation_level?: number | null;
  actual_inlet_level?: number | null;
  actual_exhaust_level?: number | null;
  inlet_speed?: number | null;
  exhaust_speed?: number | null;
  run_set?: number | null;
  mode_set?: number | null;
  vent_set?: number | null;
  temp_set?: number | null;
  service_mode?: number | null;
  service_pct?: number | null;
  room_temperature_c?: number | null;
  inlet_temperature_c?: number | null;
  outlet_temperature_c?: number | null;
  extract_temperature_c?: number | null;
  t1_intake_c?: number | null;
  t2_inlet_c?: number | null;
  t3_exhaust_c?: number | null;
  t4_outlet_c?: number | null;
  t7_inlet_c?: number | null;
  t8_outdoor_c?: number | null;
  t9_heater_c?: number | null;
  controller_board_temperature_c?: number | null;
  bus_version?: number | null;
  app_version_major?: string | null;
  app_version_minor?: string | null;
  app_version_release?: string | null;
  humidity_pct?: number | null;
  co2_ppm?: number | null;
  filter_days_remaining?: number | null;
  filter_interval_days?: number | null;
  status?: string | null;
  poll_requests?: number | null;
  poll_responses?: number | null;
}

export type NilanCommand = 'ventilation' | 'vent_set' | 'mode_set' | 'inlet_speed' | 'exhaust_speed' | 'filter_interval' | 'filter_reset';

export interface NilanCommandResponse {
  command_id: string;
  status: string;
  topic: string;
}

export interface DeviceControllerSettings {
  device_id: string;
  local_url: string;
  mqtt_broker_uri?: string | null;
  mqtt_port?: number | null;
  mqtt_username?: string | null;
  mqtt_password_configured?: boolean | null;
  mqtt_tls_enabled?: boolean | null;
  ntp_server?: string | null;
  timezone?: string | null;
  reboot_required: boolean;
}

export interface DeviceControllerSettingsUpdate {
  mqtt_broker_uri?: string;
  mqtt_port?: number;
  mqtt_username?: string;
  mqtt_password?: string;
  mqtt_tls_enabled?: boolean;
  ntp_server?: string;
  timezone?: string;
}

export interface DeviceControllerModeSetResponse {
  device_id: string;
  mode: string;
  command_id: string;
  command_status?: string | null;
  command_topic?: string | null;
}

export interface DeviceControllerRebootResponse {
  device_id: string;
  local_url: string;
  reboot_triggered: boolean;
  response: Record<string, unknown>;
}

export interface DeviceSdCardStatus {
  device_id: string;
  local_url: string;
  state: string;
  mounted: boolean;
  total_bytes?: number | null;
  card_total_bytes?: number | null;
  filesystem_total_bytes?: number | null;
  free_bytes?: number | null;
  mount_point?: string | null;
  card_name?: string | null;
  last_error?: string | null;
  source: string;
  command_id?: string | null;
  command_status?: string | null;
}

export interface HistoryPoint {
  bucket_start: string;
  value: number;
  age_ms: number | null;
}

export interface DeviceHistory {
  device_id: string;
  window: '1h' | '24h' | '7d' | '30d';
  bucket_seconds: number;
  online: HistoryPoint[];
  mqtt_connected: HistoryPoint[];
}

export interface ZoneHistory {
  device_id: string;
  zone_id: number;
  zone_ref: string;
  window: '1h' | '24h' | '7d' | '30d';
  bucket_seconds: number;
  temperature_current: HistoryPoint[];
  temperature_target: HistoryPoint[];
  setpoint: HistoryPoint[];
  demand: HistoryPoint[];
}

export interface MqttClient {
  id: number;
  client_id: string;
  client_type: 'homey' | 'device' | 'admin' | 'service' | 'homeassistant';
  domain_id?: number;
  enabled: boolean;
  username: string;
  last_rotated?: string;
}

export interface SystemStatus {
  health: string;
  registry_status: string;
  acl_file_status: string;
  domain_count: number;
  site_count: number;
  device_count: number;
  mqtt_client_count: number;
  last_acl_generation?: string;
}

export interface AclPreview {
  client_id: string;
  rules: string[];
}

export interface LoginResponse {
  access_token: string;
  expires_at: string;
}

export interface InviteValidateResponse {
  valid: boolean;
  invite_code?: string;
  expires_at?: string;
  device_id?: string;
  label?: string;
  reason?: string;
}

export interface RegisterByInviteRequest {
  invite_token: string;
  username: string;
  display_name: string;
  password: string;
  email?: string;
}

export interface CreateInviteRequest {
  device_id?: string;
  label?: string;
  expires_hours?: number;
}

export interface CreateInviteResponse {
  invite_token: string;
  invite_code: string;
  invite_url: string;
  label_text: string;
  expires_at: string;
  device_id?: string;
}

export interface InviteListItem {
  id: number;
  invite_code: string;
  device_id?: string;
  label?: string;
  expires_at: string;
  used_at?: string;
  created_at: string;
  created_by_user_id?: number;
  used_by_user_id?: number;
  status: 'active' | 'used' | 'expired' | string;
}

export interface CreateInviteBulkRequest {
  device_ids: string[];
  label_prefix?: string;
  expires_hours?: number;
}

export interface CreateInviteBulkResponse {
  invites: CreateInviteResponse[];
  csv_content: string;
}

export interface SetupStatus {
  initialized: boolean;
}

export interface User {
  id: number;
  username: string;
  email?: string;
  phone?: string;
  display_name: string;
  enabled: number;
  created_at: string;
  updated_at?: string;
  last_login_at?: string;
  roles: string[];
}

export interface AuditLogEntry {
  id: number;
  user_id?: number;
  username?: string;
  action: string;
  resource_type?: string;
  resource_id?: string;
  metadata?: string;
  created_at: string;
}
