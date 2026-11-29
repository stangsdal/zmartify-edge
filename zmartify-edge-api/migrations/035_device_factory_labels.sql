CREATE TABLE IF NOT EXISTS device_factory_labels (
    device_id TEXT PRIMARY KEY,
    nvs_sha256 TEXT NOT NULL,
    installed_by_user_id INTEGER,
    installed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(installed_by_user_id) REFERENCES users(id) ON DELETE SET NULL
);
