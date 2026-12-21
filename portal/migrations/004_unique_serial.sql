-- One organization cannot hold the same serial number twice. Batteries
-- without a serial number are not affected. If duplicates already exist this
-- step fails, nothing is changed, and the previous version keeps running.
CREATE UNIQUE INDEX IF NOT EXISTS batteries_org_serial_key
    ON batteries (organization_id, lower(btrim(serial_number)))
    WHERE btrim(serial_number) <> '';
