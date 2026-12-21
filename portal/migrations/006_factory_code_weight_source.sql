-- A code printed by the factory that is not proven to be a serial number, and
-- where the weight comes from. Existing batteries keep NULL ("not stated").
-- The new lifecycle status "in_use" needs no change here: status is text.
ALTER TABLE batteries ADD COLUMN IF NOT EXISTS factory_code TEXT;
ALTER TABLE batteries ADD COLUMN IF NOT EXISTS weight_source TEXT
    CHECK (weight_source IN ('measured', 'manufacturer', 'estimated', 'unknown'));
