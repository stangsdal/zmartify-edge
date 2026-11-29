CREATE TABLE IF NOT EXISTS site_device_quotas (
    site_id INTEGER PRIMARY KEY,
    max_devices INTEGER NOT NULL CHECK (max_devices >= 0),
    updated_by_user_id INTEGER,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(site_id) REFERENCES sites(id) ON DELETE CASCADE,
    FOREIGN KEY(updated_by_user_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS device_claim_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uuid TEXT NOT NULL UNIQUE,
    token_hash TEXT NOT NULL UNIQUE,
    site_id INTEGER NOT NULL,
    recipient_email TEXT NOT NULL,
    max_devices INTEGER NOT NULL CHECK (max_devices >= 1),
    claimed_devices INTEGER NOT NULL DEFAULT 0,
    created_by_user_id INTEGER,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(site_id) REFERENCES sites(id) ON DELETE CASCADE,
    FOREIGN KEY(created_by_user_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_device_claim_links_site ON device_claim_links(site_id, expires_at);
