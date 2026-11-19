-- Reference data required before the server can boot.
-- Idempotent: re-running this file leaves exactly one row.
-- No domain data is seeded. Remaining objects are created by the application
-- as real work is performed.

INSERT OR IGNORE INTO system_state
    (id, app_power_state, shutdown_clean)
VALUES
    (1, 'POWER_OFF', 0);
