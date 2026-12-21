-- New optional details. Existing batteries keep NULL (quantity NULL counts as 1).
ALTER TABLE batteries ADD COLUMN IF NOT EXISTS name TEXT;
ALTER TABLE batteries ADD COLUMN IF NOT EXISTS brand TEXT;
ALTER TABLE batteries ADD COLUMN IF NOT EXISTS ean TEXT;
ALTER TABLE batteries ADD COLUMN IF NOT EXISTS quantity INTEGER;
