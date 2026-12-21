-- An organization asks for a lifecycle status change; an administrator decides.
CREATE TABLE IF NOT EXISTS status_requests (
    id BIGSERIAL PRIMARY KEY,
    battery_id TEXT NOT NULL REFERENCES batteries(id),
    organization_id BIGINT NOT NULL REFERENCES organizations(id),
    requested_status TEXT NOT NULL,
    reason TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending'
        CHECK (state IN ('pending', 'approved', 'rejected')),
    admin_note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    decided_at TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS status_requests_one_pending
    ON status_requests (battery_id) WHERE state = 'pending';
