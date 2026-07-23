CREATE TABLE sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    role TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

-- Replacing a live token must be atomic: either the old row or its replacement
-- remains valid when persistence fails.
