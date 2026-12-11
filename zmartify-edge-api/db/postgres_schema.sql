-- Zmartify Edge v2: PostgreSQL schema bootstrap
-- Machine-translated from the SQLite runtime schema in creation order (greenfield: no data migration).

CREATE TABLE IF NOT EXISTS schema_migrations (
            filename TEXT PRIMARY KEY,
            applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

CREATE TABLE IF NOT EXISTS domains (
    id BIGSERIAL PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
, uuid TEXT);

CREATE TABLE IF NOT EXISTS sites (
    id BIGSERIAL PRIMARY KEY,
    domain_id INTEGER NOT NULL,
    slug TEXT NOT NULL,
    name TEXT NOT NULL,
    address TEXT,
    latitude DOUBLE PRECISION,
    longitude DOUBLE PRECISION,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, uuid TEXT,
    UNIQUE(domain_id, slug),
    FOREIGN KEY(domain_id) REFERENCES domains(id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_sites_domain_name_unique ON sites(domain_id, lower(trim(name)));

CREATE TABLE IF NOT EXISTS devices (
    id BIGSERIAL PRIMARY KEY,
    device_id TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    mac TEXT,
    firmware_version TEXT,
    site_id INTEGER,
    device_type TEXT NOT NULL DEFAULT 'hvac_ahc9000',
    product_type TEXT NOT NULL DEFAULT 'unknown',
    integration_mode TEXT NOT NULL DEFAULT 'mqtt',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_seen_at TEXT, local_url TEXT, device_admin_token TEXT, uuid TEXT,
    FOREIGN KEY(site_id) REFERENCES sites(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS device_bootstrap_claims (
    device_id TEXT PRIMARY KEY,
    claim_token_hash TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(device_id) REFERENCES devices(device_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS mqtt_clients (
    id BIGSERIAL PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    client_type TEXT NOT NULL,
    domain_id INTEGER,
    site_id INTEGER,
    device_id INTEGER,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    enabled INTEGER NOT NULL DEFAULT 1, uuid TEXT,
    FOREIGN KEY(domain_id) REFERENCES domains(id) ON DELETE CASCADE,
    FOREIGN KEY(site_id) REFERENCES sites(id) ON DELETE CASCADE,
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS mqtt_credentials (
    id BIGSERIAL PRIMARY KEY,
    mqtt_client_id INTEGER NOT NULL UNIQUE,
    password_hash TEXT,
    password_plain_for_initial_display TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    rotated_at TEXT,
    FOREIGN KEY(mqtt_client_id) REFERENCES mqtt_clients(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS acl_generation_log (
    id BIGSERIAL PRIMARY KEY,
    generated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    success INTEGER NOT NULL,
    message TEXT
);

CREATE TABLE IF NOT EXISTS users (
    id BIGSERIAL PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    email TEXT,
    phone TEXT,
    display_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT,
    last_login_at TEXT
, uuid TEXT);

CREATE TABLE IF NOT EXISTS roles (
    id BIGSERIAL PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS user_roles (
    user_id INTEGER NOT NULL,
    role_id INTEGER NOT NULL,
    PRIMARY KEY(user_id, role_id),
    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY(role_id) REFERENCES roles(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS site_memberships (
    id BIGSERIAL PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    site_id INTEGER NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    invited_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(user_id, site_id),
    CHECK (role IN ('owner', 'user', 'viewer')),
    CHECK (status IN ('invited', 'active', 'disabled'))
);

CREATE TABLE IF NOT EXISTS site_membership_product_access (
    membership_id INTEGER NOT NULL REFERENCES site_memberships(id) ON DELETE CASCADE,
    product_type TEXT NOT NULL,
    PRIMARY KEY(membership_id, product_type),
    CHECK (product_type IN ('hvac', 'irrigation', 'weather', 'energy'))
);

CREATE INDEX IF NOT EXISTS idx_site_memberships_user ON site_memberships(user_id, status);
CREATE INDEX IF NOT EXISTS idx_site_memberships_site ON site_memberships(site_id, status);
CREATE INDEX IF NOT EXISTS idx_devices_product_type ON devices(product_type);

CREATE TABLE IF NOT EXISTS site_invitations (
    id BIGSERIAL PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,
    token_hash TEXT NOT NULL UNIQUE,
    email TEXT NOT NULL,
    site_id INTEGER NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    invited_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    expires_at TEXT NOT NULL,
    accepted_at TEXT,
    accepted_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (role IN ('owner', 'user', 'viewer'))
);

CREATE TABLE IF NOT EXISTS site_invitation_product_access (
    invitation_id BIGINT NOT NULL REFERENCES site_invitations(id) ON DELETE CASCADE,
    product_type TEXT NOT NULL,
    PRIMARY KEY(invitation_id, product_type),
    CHECK (product_type IN ('hvac', 'irrigation', 'weather', 'energy'))
);

CREATE INDEX IF NOT EXISTS idx_site_invitations_email ON site_invitations(email, expires_at);
CREATE INDEX IF NOT EXISTS idx_site_invitations_site ON site_invitations(site_id, expires_at);

CREATE TABLE IF NOT EXISTS password_reset_tokens (
    id BIGSERIAL PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,
    token_hash TEXT NOT NULL UNIQUE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_password_reset_tokens_user ON password_reset_tokens(user_id, expires_at);

CREATE TABLE IF NOT EXISTS site_device_quotas (
    site_id INTEGER PRIMARY KEY REFERENCES sites(id) ON DELETE CASCADE,
    max_devices INTEGER NOT NULL CHECK (max_devices >= 0),
    updated_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS device_claim_links (
    id BIGSERIAL PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,
    token_hash TEXT NOT NULL UNIQUE,
    site_id INTEGER NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    recipient_email TEXT NOT NULL,
    max_devices INTEGER NOT NULL CHECK (max_devices >= 1),
    claimed_devices INTEGER NOT NULL DEFAULT 0,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_device_claim_links_site ON device_claim_links(site_id, expires_at);

CREATE TABLE IF NOT EXISTS device_factory_labels (
    device_id TEXT PRIMARY KEY,
    nvs_sha256 TEXT NOT NULL,
    installed_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    installed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS system_email_settings (
    id SMALLINT PRIMARY KEY CHECK (id = 1),
    host TEXT NOT NULL,
    port INTEGER NOT NULL,
    username TEXT NOT NULL,
    sender TEXT NOT NULL,
    password_encrypted TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS api_tokens (
    id BIGSERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL,
    token_hash TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at TEXT,
    last_used_at TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS audit_log (
    id BIGSERIAL PRIMARY KEY,
    user_id INTEGER,
    action TEXT NOT NULL,
    resource_type TEXT,
    resource_id TEXT,
    metadata TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS auth_login_state (
    username TEXT PRIMARY KEY,
    failed_count INTEGER NOT NULL DEFAULT 0,
    window_started_at TEXT,
    lock_until TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS zone_metadata (
    id BIGSERIAL PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,
    device_id INTEGER NOT NULL,
    zone_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    icon TEXT,
    sort_order INTEGER NOT NULL DEFAULT 0,
    floor TEXT,
    area_m2 DOUBLE PRECISION,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT,
    UNIQUE(device_id, zone_id),
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS channel_metadata (
    id BIGSERIAL PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,
    device_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    icon TEXT,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT, linked_zone_ids_json TEXT,
    UNIQUE(device_id, channel_id),
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS zone_state (
    device_id INTEGER NOT NULL,
    zone_id INTEGER NOT NULL,
    thermostat_element_id INTEGER,
    controlled_element_ids_json TEXT,
    assigned_channel_ids_json TEXT,
    current_temperature DOUBLE PRECISION,
    battery_percent INTEGER,
    target_temperature DOUBLE PRECISION,
    zone_mode INTEGER,
    demand INTEGER,
    active INTEGER,
    fault TEXT,
    source TEXT,
    source_timestamp TEXT,
    updated_at TEXT,
    PRIMARY KEY(device_id, zone_id),
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS hvac_controller_state (
    device_id INTEGER PRIMARY KEY,
    valid INTEGER,
    inlet_sensor_present INTEGER,
    inlet_temperature_c DOUBLE PRECISION,
    dhw_sensor_present INTEGER,
    dhw_temperature_c DOUBLE PRECISION,
    total_current_ma DOUBLE PRECISION,
    raw_status INTEGER,
    source_timestamp TEXT,
    updated_at TEXT,
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS hvac_element_state (
    device_id INTEGER NOT NULL,
    element_id INTEGER NOT NULL,
    thermostat INTEGER,
    status INTEGER,
    fault TEXT,
    battery_percent INTEGER,
    current_temperature_c DOUBLE PRECISION,
    assigned_channel_ids_json TEXT,
    source_timestamp TEXT,
    updated_at TEXT,
    PRIMARY KEY(device_id, element_id),
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS channel_state (
    device_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    active INTEGER,
    fault TEXT,
    source_timestamp TEXT,
    updated_at TEXT,
    PRIMARY KEY(device_id, channel_id),
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS device_state (
    device_id INTEGER PRIMARY KEY,
    online INTEGER,
    mqtt_connected INTEGER,
    last_seen_at TEXT,
    source_timestamp TEXT,
    updated_at TEXT,
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS nilan_hvac_state (
    device_id BIGINT PRIMARY KEY,
    source_timestamp TEXT,
    online INTEGER,
    controller_online INTEGER,
    freshness_age_ms INTEGER,
    run INTEGER,
    ventilation_level INTEGER,
    run_actual INTEGER,
    mode_actual INTEGER,
    bypass_open INTEGER,
    bypass_close INTEGER,
    actual_inlet_level INTEGER,
    actual_exhaust_level INTEGER,
    inlet_speed INTEGER,
    exhaust_speed INTEGER,
    run_set INTEGER,
    mode_set INTEGER,
    vent_set INTEGER,
    temp_set DOUBLE PRECISION,
    service_mode INTEGER,
    service_pct INTEGER,
    room_temperature_c DOUBLE PRECISION,
    inlet_temperature_c DOUBLE PRECISION,
    outlet_temperature_c DOUBLE PRECISION,
    extract_temperature_c DOUBLE PRECISION,
    t1_intake_c DOUBLE PRECISION,
    t2_inlet_c DOUBLE PRECISION,
    t3_exhaust_c DOUBLE PRECISION,
    t4_outlet_c DOUBLE PRECISION,
    t7_inlet_c DOUBLE PRECISION,
    t8_outdoor_c DOUBLE PRECISION,
    t9_heater_c DOUBLE PRECISION,
    controller_board_temperature_c DOUBLE PRECISION,
    bus_version INTEGER,
    app_version_major TEXT,
    app_version_minor TEXT,
    app_version_release TEXT,
    humidity_pct DOUBLE PRECISION,
    co2_ppm INTEGER,
    filter_days_remaining INTEGER,
    filter_interval_days INTEGER,
    status TEXT,
    poll_requests INTEGER NOT NULL DEFAULT 0,
    poll_responses INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_nilan_hvac_state_updated_at ON nilan_hvac_state(updated_at);

CREATE TABLE IF NOT EXISTS event_log (
    id BIGSERIAL PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,
    event_type TEXT NOT NULL,
    domain_id INTEGER,
    site_id INTEGER,
    device_id INTEGER,
    zone_id INTEGER,
    payload_json TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(domain_id) REFERENCES domains(id) ON DELETE SET NULL,
    FOREIGN KEY(site_id) REFERENCES sites(id) ON DELETE SET NULL,
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS notifications (
    id BIGSERIAL PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,
    user_id INTEGER,
    event_id INTEGER,
    read INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE SET NULL,
    FOREIGN KEY(event_id) REFERENCES event_log(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS temperature_history (
    id BIGSERIAL PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,
    device_id INTEGER,
    zone_id INTEGER,
    current_temperature DOUBLE PRECISION,
    target_temperature DOUBLE PRECISION,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS site_weather (
    id BIGSERIAL PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,
    site_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    weather_at TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    temperature_c DOUBLE PRECISION,
    apparent_temperature_c DOUBLE PRECISION,
    relative_humidity_percent DOUBLE PRECISION,
    precipitation_mm DOUBLE PRECISION,
    cloud_cover_percent DOUBLE PRECISION,
    surface_pressure_hpa DOUBLE PRECISION,
    wind_speed_kmh DOUBLE PRECISION,
    wind_direction_degrees DOUBLE PRECISION,
    shortwave_radiation_wm2 DOUBLE PRECISION,
    weather_code INTEGER,
    provider TEXT NOT NULL,
    UNIQUE(site_id, kind, weather_at),
    FOREIGN KEY(site_id) REFERENCES sites(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS hvac_telemetry_samples (
    id BIGSERIAL PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,
    site_id INTEGER NOT NULL,
    device_id INTEGER NOT NULL,
    zone_id INTEGER NOT NULL,
    sampled_at TEXT NOT NULL,
    source_timestamp TEXT,
    current_temperature_c DOUBLE PRECISION,
    target_temperature_c DOUBLE PRECISION,
    floor_temperature_c DOUBLE PRECISION,
    demand INTEGER,
    active INTEGER,
    zone_mode INTEGER,
    battery_percent INTEGER,
    rssi_element_dbm DOUBLE PRECISION,
    rssi_control_unit_dbm DOUBLE PRECISION,
    inlet_temperature_c DOUBLE PRECISION,
    dhw_temperature_c DOUBLE PRECISION,
    total_current_ma DOUBLE PRECISION,
    UNIQUE(device_id, zone_id, sampled_at),
    FOREIGN KEY(site_id) REFERENCES sites(id) ON DELETE CASCADE,
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS twin_ingest_state (
    device_id INTEGER PRIMARY KEY,
    last_source TEXT,
    last_payload_hash TEXT,
    last_ingested_at TEXT,
    last_applied_at TEXT,
    last_result TEXT,
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS setpoint_history (
    id BIGSERIAL PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,
    device_id INTEGER NOT NULL,
    zone_id INTEGER NOT NULL,
    target_temperature DOUBLE PRECISION,
    source TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS demand_history (
    id BIGSERIAL PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,
    device_id INTEGER NOT NULL,
    zone_id INTEGER NOT NULL,
    demand INTEGER,
    source TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS device_health_history (
    id BIGSERIAL PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,
    device_id INTEGER NOT NULL,
    online INTEGER,
    mqtt_connected INTEGER,
    last_error TEXT,
    source TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS user_site_access (
    user_id INTEGER NOT NULL,
    site_id INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(user_id, site_id),
    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY(site_id) REFERENCES sites(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS registration_invites (
    id BIGSERIAL PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    invite_code TEXT NOT NULL,
    device_id TEXT,
    label TEXT,
    expires_at TEXT NOT NULL,
    used_at TEXT,
    used_by_user_id INTEGER,
    created_by_user_id INTEGER,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(used_by_user_id) REFERENCES users(id) ON DELETE SET NULL,
    FOREIGN KEY(created_by_user_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS irrigation_zones (
    id BIGSERIAL PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,
    device_id INTEGER NOT NULL,
    local_ref TEXT NOT NULL,
    name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE,
    UNIQUE(device_id, local_ref)
);

CREATE TABLE IF NOT EXISTS irrigation_programs (
    id BIGSERIAL PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,
    device_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    seasonal_adjustment DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    weather_mode TEXT NOT NULL DEFAULT 'automatic',
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS irrigation_schedule_rules (
    id BIGSERIAL PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,
    program_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    start_local_time TEXT NOT NULL,
    weekdays_json TEXT NOT NULL DEFAULT '[]',
    recurrence_type TEXT NOT NULL DEFAULT 'weekdays',
    interval_days INTEGER,
    anchor_date TEXT,
    dates_json TEXT NOT NULL DEFAULT '[]',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(program_id) REFERENCES irrigation_programs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS irrigation_program_zones (
    id BIGSERIAL PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,
    program_id INTEGER NOT NULL,
    zone_id INTEGER NOT NULL,
    sort_order INTEGER NOT NULL DEFAULT 0,
    duration_seconds INTEGER NOT NULL DEFAULT 600,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(program_id) REFERENCES irrigation_programs(id) ON DELETE CASCADE,
    FOREIGN KEY(zone_id) REFERENCES irrigation_zones(id) ON DELETE CASCADE,
    UNIQUE(program_id, zone_id)
);

CREATE TABLE IF NOT EXISTS irrigation_runs (
    id BIGSERIAL PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,
    device_id INTEGER NOT NULL,
    program_id INTEGER,
    trigger_type TEXT NOT NULL DEFAULT 'manual',
    status TEXT NOT NULL DEFAULT 'running',
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT,
    total_runtime_seconds INTEGER,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE,
    FOREIGN KEY(program_id) REFERENCES irrigation_programs(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS irrigation_run_steps (
    id BIGSERIAL PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,
    run_id INTEGER NOT NULL,
    zone_id INTEGER,
    zone_name TEXT,
    duration_seconds INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'planned',
    started_at TEXT,
    finished_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(run_id) REFERENCES irrigation_runs(id) ON DELETE CASCADE,
    FOREIGN KEY(zone_id) REFERENCES irrigation_zones(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS irrigation_outputs (
    id BIGSERIAL PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,
    device_id INTEGER NOT NULL,
    local_ref TEXT NOT NULL,
    name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    active INTEGER NOT NULL DEFAULT 0,
    fault TEXT,
    is_master_valve INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE,
    UNIQUE(device_id, local_ref)
);

CREATE TABLE IF NOT EXISTS irrigation_hydraulics_state (
    device_id INTEGER PRIMARY KEY,
    flow_lpm DOUBLE PRECISION,
    pressure_bar DOUBLE PRECISION,
    water_liters DOUBLE PRECISION,
    source_timestamp TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS irrigation_power_state (
    device_id INTEGER PRIMARY KEY,
    voltage_rms_v DOUBLE PRECISION,
    current_rms_a DOUBLE PRECISION,
    real_power_w DOUBLE PRECISION,
    power_factor DOUBLE PRECISION,
    source_timestamp TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS irrigation_weather_state (
    device_id INTEGER PRIMARY KEY,
    temperature_c DOUBLE PRECISION,
    rain_mm DOUBLE PRECISION,
    wind_mps DOUBLE PRECISION,
    eto_mm DOUBLE PRECISION,
    source_timestamp TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS irrigation_runtime_state (
    device_id INTEGER PRIMARY KEY,
    active_program_name TEXT,
    active_zone_id INTEGER,
    active_zone_name TEXT,
    remaining_seconds INTEGER,
    next_run_at TEXT,
    next_program_name TEXT,
    rain_delay_active INTEGER,
    blocked_reason TEXT,
    max_zones INTEGER,
    source_timestamp TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS irrigation_rain_delay (
    id BIGSERIAL PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,
    device_id INTEGER NOT NULL,
    active_until TEXT NOT NULL,
    reason TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_sites_domain_id ON sites(domain_id);

CREATE INDEX IF NOT EXISTS idx_devices_site_id ON devices(site_id);

CREATE INDEX IF NOT EXISTS idx_mqtt_clients_domain_id ON mqtt_clients(domain_id);

CREATE INDEX IF NOT EXISTS idx_mqtt_clients_site_id ON mqtt_clients(site_id);

CREATE INDEX IF NOT EXISTS idx_mqtt_clients_device_id ON mqtt_clients(device_id);

CREATE INDEX IF NOT EXISTS idx_users_username ON users(username);

CREATE INDEX IF NOT EXISTS idx_api_tokens_hash ON api_tokens(token_hash);

CREATE INDEX IF NOT EXISTS idx_api_tokens_user ON api_tokens(user_id);

CREATE INDEX IF NOT EXISTS idx_audit_log_created ON audit_log(created_at);

CREATE INDEX IF NOT EXISTS idx_auth_login_state_lock_until ON auth_login_state(lock_until);

CREATE INDEX IF NOT EXISTS idx_zone_metadata_device_sort ON zone_metadata(device_id, sort_order, zone_id);

CREATE INDEX IF NOT EXISTS idx_zone_state_updated ON zone_state(updated_at);

CREATE INDEX IF NOT EXISTS idx_event_log_created ON event_log(created_at);

CREATE INDEX IF NOT EXISTS idx_event_log_device ON event_log(device_id, created_at);

CREATE INDEX IF NOT EXISTS idx_event_log_device_zone_type ON event_log(device_id, zone_id, event_type, id DESC);

CREATE INDEX IF NOT EXISTS idx_notifications_user_read ON notifications(user_id, read, created_at);

CREATE INDEX IF NOT EXISTS idx_temp_history_zone_created ON temperature_history(device_id, zone_id, created_at);
CREATE INDEX IF NOT EXISTS idx_site_weather_site_kind_time ON site_weather(site_id, kind, weather_at);
CREATE INDEX IF NOT EXISTS idx_hvac_telemetry_site_time ON hvac_telemetry_samples(site_id, sampled_at);
CREATE INDEX IF NOT EXISTS idx_hvac_telemetry_device_zone_time ON hvac_telemetry_samples(device_id, zone_id, sampled_at);

CREATE UNIQUE INDEX IF NOT EXISTS idx_domains_uuid ON domains(uuid);

CREATE UNIQUE INDEX IF NOT EXISTS idx_sites_uuid ON sites(uuid);

CREATE UNIQUE INDEX IF NOT EXISTS idx_devices_uuid ON devices(uuid);

CREATE UNIQUE INDEX IF NOT EXISTS idx_mqtt_clients_uuid ON mqtt_clients(uuid);

CREATE INDEX IF NOT EXISTS idx_channel_metadata_device_sort
ON channel_metadata(device_id, sort_order, channel_id);

CREATE INDEX IF NOT EXISTS idx_twin_ingest_state_applied
ON twin_ingest_state(last_applied_at);

CREATE INDEX IF NOT EXISTS idx_setpoint_history_zone_created
ON setpoint_history(device_id, zone_id, created_at);

CREATE INDEX IF NOT EXISTS idx_demand_history_zone_created
ON demand_history(device_id, zone_id, created_at);

CREATE INDEX IF NOT EXISTS idx_device_health_history_created
ON device_health_history(device_id, created_at);

CREATE UNIQUE INDEX IF NOT EXISTS idx_users_uuid ON users(uuid);

CREATE INDEX IF NOT EXISTS idx_user_site_access_user_id ON user_site_access(user_id);

CREATE INDEX IF NOT EXISTS idx_user_site_access_site_id ON user_site_access(site_id);

CREATE INDEX IF NOT EXISTS idx_registration_invites_token_hash ON registration_invites(token_hash);

CREATE INDEX IF NOT EXISTS idx_registration_invites_expires_at ON registration_invites(expires_at);

CREATE INDEX IF NOT EXISTS idx_registration_invites_device_id ON registration_invites(device_id);

CREATE INDEX IF NOT EXISTS idx_irrigation_zones_device_id ON irrigation_zones(device_id);

CREATE INDEX IF NOT EXISTS idx_irrigation_programs_device_id ON irrigation_programs(device_id);

CREATE INDEX IF NOT EXISTS idx_irrigation_schedule_rules_program_id ON irrigation_schedule_rules(program_id);

CREATE INDEX IF NOT EXISTS idx_irrigation_runs_device_id ON irrigation_runs(device_id);

CREATE INDEX IF NOT EXISTS idx_irrigation_runs_program_id ON irrigation_runs(program_id);

CREATE INDEX IF NOT EXISTS idx_irrigation_run_steps_run_id ON irrigation_run_steps(run_id);

CREATE INDEX IF NOT EXISTS idx_irrigation_outputs_device_id ON irrigation_outputs(device_id);

CREATE INDEX IF NOT EXISTS idx_irrigation_rain_delay_device_id ON irrigation_rain_delay(device_id);

CREATE INDEX IF NOT EXISTS idx_irrigation_rain_delay_active_until ON irrigation_rain_delay(active_until);
