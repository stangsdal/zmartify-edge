# zmartify-edge

Edge control-plane repository for Zmartify HVAC and irrigation.

This repository contains:
- Public Edge API (FastAPI)
- Responsive user and system administration web app
- PostgreSQL/TimescaleDB runtime storage
- MQTT broker configuration
- Docker Compose deployment setup
- Versioned firmware catalog with OTA and USB recovery artifacts
- Ionic web, iOS, and Android application targets

## Repository Structure

- zmartify-edge-api/: FastAPI backend (public API, onboarding, ACL, registry, mobile APIs)
- zmartify-admin/: Ionic admin/mobile UI
- Caddyfile: HTTP-to-HTTPS redirect
- mosquitto/: broker config and runtime paths
- scripts/backup_edge_db.sh: PostgreSQL backup and restore-drill helper
- docs/: operations and setup guides
- docker-compose.yml: production-oriented service orchestration

## Current Platform Capabilities

- Site-scoped roles and product access for HVAC and irrigation installations.
- MQTT v2 reported-state ingest, command outcomes, retained state, and enforced
	JSON contracts.
- Controller fleet management, onboarding, online status, and catalog-only OTA
	staging from the admin application.
- AHC9000 firmware `0.3.63` and Nilan CTS602 firmware `0.3.7` in the public
	firmware catalog, including immutable OTA and USB recovery artifacts.
- Responsive Ionic application with explicit light/dark theme handling and
	Capacitor packaging for iOS and Android.
- PostgreSQL/TimescaleDB production storage with SQLite retained for local
	development and tests.

## Requirements

- Docker Engine 24+
- Docker Compose v2+
- Linux host (Raspberry Pi supported)
- TLS certificate files mounted under ./acme for HTTPS/TLS endpoints

## Quick Start (Compose)

1. Clone and enter repository.

```bash
git clone https://github.com/stangsdal/zmartify-edge.git
cd zmartify-edge
```

2. Ensure required directories exist.

```bash
mkdir -p mosquitto/config mosquitto/data mosquitto/log acme zmartify-admin/dist
```

3. Build frontend artifacts (if not already present).

```bash
cd zmartify-admin && npm ci && npm run build
cd ..
```

4. Start services.

```bash
docker compose up -d --build
```

5. Verify health.

```bash
curl -k https://localhost/health
curl -k https://localhost/health/ready
curl -k https://localhost/registry/status
```

## Local Validation

Frontend:

```bash
cd zmartify-admin
npm install
npm test
npm run lint
npm run build
```

Backend:

```bash
brew install python@3.13
python3.13 -m venv .venv
.venv/bin/python -m pip install -r zmartify-edge-api/requirements-dev.txt
cd zmartify-edge-api
PYTHONPATH=. ../.venv/bin/pytest -q
```

## Core Environment Variables

Configured in docker-compose.yml for zmartify-edge-api:

- MQTT_HOST=mosquitto
- MQTT_PORT=1883
- DATABASE_URL=postgresql://zmartify:<password>@postgres-timescale:5432/zmartify
- ZMART_EDGE_DB_PATH=/data/hvac-edge.sqlite (legacy/test SQLite fallback path; production runtime follows DATABASE_URL)
- ZMART_EDGE_CONTRACT_VALIDATION_MODE=warn|enforce
- ZMART_EDGE_APPLY_MQTT_COMMANDS=1
- ZMART_EDGE_MQTT_ACL_FILE=/mosquitto/config/acl
- ZMART_EDGE_MQTT_PASSWD_FILE=/mosquitto/config/passwd
- ZMART_EDGE_MQTT_RELOAD_CMD=docker kill -s HUP hvac-mosquitto
- ZMART_EDGE_MQTT_RESTART_CMD=docker restart hvac-mosquitto
- ZMART_EDGE_FORWARD_SETPOINT_TO_MQTT=1
- ZMART_EDGE_PUBLIC_API_BASE=https://api.zmartify.dk
- ZMART_EDGE_PUBLIC_MQTT_URI=mqtts://mqtt.zmartify.dk:8883
- ZMARTIFY_TLS_DOMAIN=zmartify.dk (certificate directory under ./acme)
- ADMIN_API_TOKEN=<token>

Optional:

- ZMART_EDGE_ENABLE_MANUAL_FIRMWARE_REFRESH=1 (enables manual firmware refresh endpoint)
- ZMART_EDGE_OTA_STAGE_DIR=/data/ota-stage
- ZMART_EDGE_BACKUP_INTERVAL_SECONDS=86400 (scheduled PostgreSQL backup interval)
- ZMART_EDGE_BACKUP_KEEP=14 (number of PostgreSQL dump snapshots retained)

## API Overview

Base URL examples:
- User app: https://app.zmartify.dk
- System administration: https://admin.zmartify.dk
- API: https://api.zmartify.dk
- Local HTTP container: http://localhost:8080
- Local HTTPS container: https://localhost

### Setup and Auth

- GET /setup/status
- POST /auth/login
- GET /auth/invite/validate
- POST /auth/register
- POST /auth/logout
- GET /auth/me
- GET /api/v2/auth/password-reset/validate
- POST /api/v2/auth/password-reset/complete

### Service and ACL

- GET /health
- GET /registry/status
- GET /admin/acl/status
- GET /admin/acl/preview/{client_id}
- POST /admin/acl/regenerate

### Local HVAC Controller API

These endpoints are served directly by the HVAC-AHC9000 device. Zone IDs and
channel IDs are 1-based. Zone state owns operating mode and temperature targets;
channel responses contain only channel status and diagnostics.

Base URL example: `http://192.168.10.57`

- GET `/zones` or `/zones?extended=1`
	- Each zone includes `zone_mode`, taken from the first controlled channel.
- GET `/zones/configuration`
	- Returns the first packed data configuration register for each zone, including the raw register and decoded `FLOOR_SENS`, `FLOOR_ENA`, `COOL_MODE`, `ADAPT_MODE`, `INT_LOCK`, `CTRL_LOCK`, `HOTEL_MODE`, `SCHED_ENA`, and `MODE` values.
	- `SCHED_ENA` is always disabled on the AHC9000; scheduling is managed by the Edge controller or firmware.
- GET `/zones/{zone_id}`
- GET `/channels` or `/channels?extended=1`
	- Does not include `channel_mode` or `target_temperature_c`; configure these through zones.
- POST `/zones/mode` or `/zone/mode`
	- Body: `{"zone_mode":0}` applies the mode to all controlled channels.
- POST `/zones/{zone_id}/mode` or `/zone/{zone_id}/mode`
	- Body: `{"zone_mode":0}` applies the mode to every channel controlled by that zone.
- POST `/zones/{zone_id}/setpoint`
	- Single profile: `{"setpoint_c":20.5}` writes the manual profile by default.
	- Specific profile: `{"setpoint_c":20.5,"zone_mode":1}`.
	- Multiple profiles: `{"setpoints":[{"zone_mode":0,"setpoint_c":20.5},{"zone_mode":1,"setpoint_c":21.0}]}`.
	- Profile values: `0` manual, `1` comfort, `2` eco, `3` holiday, `4` standby, `5` party.
	- The response includes `zone_mode`, the selected profile, `register_applied`, and `effective_confirmed`. `register_applied: true` means the immediate controller write and register readback succeeded. `confirmation_pending: true` means the register write succeeded but the effective target is still being applied or is controlled by another mode.
	- A successful register write may return `accepted: true` and `confirmation_pending: true` while the controller applies the effective target asynchronously.
	- GET `/zones/setpoint`
		- Returns the current setpoint status for all zones using the same fields as the single-zone endpoint.
	- GET `/zones/{zone_id}/setpoint`
		- Returns the current `zone_mode`, active `setpoint_c`, `effective_setpoint_c`, and all six profile values in `setpoints` before editing.
		- Profile values are read from the first controlled channel, which is also the zone mode authority.

The controller uses three Modbus timing lanes: slow polling for general state,
fast polling for change flags and freshness, and an immediate transaction path
for writes such as setpoints. Setpoint writes use the immediate path, serialize
through the controller operation lock, verify the echoed register, then perform
a targeted refresh before returning the result.

### Invite Management

- POST /admin/invites/register
- POST /admin/invites/register/bulk
- GET /admin/invites/register

### Domain and Site Management

- POST /domains
- GET /domains
- GET /domains/{domain_id}
- POST /domains/{domain_id}/rename
- DELETE /domains/{domain_id}
- POST /domains/{domain_id}/sites
- GET /domains/{domain_id}/sites
- GET /sites/{site_id}
- DELETE /sites/{site_id}

### Device Lifecycle and Onboarding

- POST /devices
- GET /devices
- GET /devices/{device_id}
- POST /devices/discover
- POST /devices/claim
- POST /devices/{device_id}/assign-site
- POST /devices/{device_id}/rename
- DELETE /devices/{device_id}
- POST /devices/{device_id}/push-config
- GET /devices/{device_id}/onboarding-status

### OTA

- POST /devices/{device_id}/ota
- POST /devices/{device_id}/ota/stage
- GET /devices/{device_id}/ota/poll
- GET /devices/{device_id}/ota/download
- POST /devices/{device_id}/firmware/refresh

### Device State and Twin Ingest

- GET /devices/{device_id}/zones
- GET /devices/{device_id}/zones/{zone_id}
- POST /devices/{device_id}/zones/{zone_id}/rename
- POST /devices/{device_id}/zones/{zone_id}/metadata
- GET /devices/{device_id}/channels
- GET /devices/{device_id}/channels/{channel_id}
- POST /devices/{device_id}/channels/{channel_id}/metadata
- POST /devices/{device_id}/channels/{channel_id}/state
- POST /devices/{device_id}/channels/{channel_id}/link-zones
- POST /devices/{device_id}/ingest/twin

### Mobile API

- WebSocket /mobile/ws/zones/{zone_ref}
- GET /mobile/devices/{device_id}/freshness
- GET /mobile/sites
- GET /mobile/domains
- GET /mobile/sites/{site_id}
- GET /mobile/sites/{site_id}/devices
- GET /mobile/sites/{site_id}/zones
- GET /mobile/devices/{device_id}
- GET /mobile/devices/{device_id}/zones
- GET /mobile/devices/{device_id}/channels
- POST /mobile/zones/{zone_ref}/setpoint
	- body: {"target_temperature_c": 21.5} updates the manual firmware profile by default
  - optional `setpoint_mode`: 0 manual, 1 comfort, 2 eco, 3 holiday, 4 standby, 5 party
- POST /mobile/zones/{zone_ref}/mode
	- body: {"zone_mode": 0} publishes the controller mode through MQTT v2
- POST /mobile/zones/{zone_ref}/rename
- GET /mobile/zones/{zone_ref}/history
- GET /mobile/devices/{device_id}/history
- GET /mobile/events
- GET /mobile/notifications
- POST /mobile/notifications/read-all
- POST /mobile/notifications/{notification_id}/read

### MQTT Client Management

- POST /mqtt/clients
- GET /mqtt/clients
- GET /mqtt/clients/{client_id}
- POST /mqtt/clients/{client_id}/rotate-password
- POST /mqtt/clients/{client_id}/disable
- POST /mqtt/clients/{client_id}/enable
- DELETE /mqtt/clients/{client_id}

### Users and Audit

- POST /users
- GET /users
- GET /users/{user_id}
- POST /users/{user_id}/disable
- POST /users/{user_id}/enable
- POST /users/{user_id}/reset-password
- POST /api/v2/users/{user_id}/send-password-reset
- POST /users/{user_id}/roles
- DELETE /users/{user_id}
- GET /users/{user_id}/site-access
- POST /users/{user_id}/site-access
- GET /admin/audit-log

### Events

- GET /events
- GET /events/recent
- GET /events/device/{device_id}

### Irrigation Scheduling

Irrigation controllers remain the runtime authority. The edge stores programs
and schedules, publishes a full configuration snapshot to the controller, and
shows its reported runtime state.

- A program zone's `sort_order` is its **run group**, starting at `1`.
- Zones in the same group start together; the current controller limit is two
	enabled zones per group.
- The controller completes one group before starting the next group.
- Site irrigation overview returns `next_run_at` and `next_program_name` from
	the controller's retained reported state.
- Controller outcomes include `zone.started` and `zone.stopped`, which appear
	in the edge event history.

## Operations

- Compose services:

```bash
docker compose ps
docker compose logs --tail=200 zmartify-edge-api
docker compose logs --tail=200 mosquitto
docker compose logs --tail=200 edge-db-backup
```

- Restart API only:

```bash
docker compose restart zmartify-edge-api
```

- Rebuild API image:

```bash
docker compose up -d --build zmartify-edge-api
```

- Apply database migrations after pulling a release that includes an Alembic
	revision, then recreate both API services:

```bash
docker compose run --rm zmartify-edge-api alembic upgrade head
docker compose up -d --force-recreate zmartify-edge-api http-redirect
```

- Run an immediate PostgreSQL backup into the `edge-backups` volume:

```bash
docker compose run --rm --entrypoint bash edge-db-backup \
	/usr/local/bin/backup_edge_db.sh backup --backend postgres --out /backups --keep "${ZMART_EDGE_BACKUP_KEEP:-14}"
```

- Verify the newest PostgreSQL backup catalog without writing to the live database:

```bash
docker compose run --rm --entrypoint bash edge-db-backup \
	/usr/local/bin/backup_edge_db.sh restore-drill --backend postgres --out /backups
```

## Documentation

- Full edge setup guide: docs/hvac-edge-setup.md
- v2 stage-gate test plan: docs/v2-stage-gate-test-plan.md
- v2 live device test notes: docs/v2-live-device-test-notes.md
- API implementation: zmartify-edge-api/main.py
- Backend service notes: zmartify-edge-api/README.md
- Device integration guide: docs/zmartify-device-integration.md
- Onboarding guide for app users: docs/onboarding-app-bruger-da.md
- Firmware provisioning guide for admins: docs/admin-firmware-provisionering-da.md

## Notes

- The firmware repository is separate: hvac-gateway.
- For production, keep TLS certificates current and restrict host-level access to 80/443/8883 as needed.
