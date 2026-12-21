-- Who made each change. Older events keep NULL: their author is not known.
ALTER TABLE battery_events ADD COLUMN IF NOT EXISTS actor_type TEXT;
ALTER TABLE battery_events ADD COLUMN IF NOT EXISTS actor_org_id BIGINT REFERENCES organizations(id);
