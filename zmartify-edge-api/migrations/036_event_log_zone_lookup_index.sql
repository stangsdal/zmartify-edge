CREATE INDEX IF NOT EXISTS idx_event_log_device_zone_type ON event_log(device_id, zone_id, event_type, id DESC);
