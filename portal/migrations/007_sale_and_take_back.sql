-- v0.66: the sale of a battery and the return of an old one. No name, phone
-- number or other detail of the buyer is stored, only the type of buyer.
-- All columns are optional; existing batteries keep NULL ("not stated").
ALTER TABLE batteries ADD COLUMN IF NOT EXISTS sold_on TEXT;
ALTER TABLE batteries ADD COLUMN IF NOT EXISTS shop TEXT;
ALTER TABLE batteries ADD COLUMN IF NOT EXISTS buyer_type TEXT
    CHECK (buyer_type IN ('individual', 'organization'));
ALTER TABLE batteries ADD COLUMN IF NOT EXISTS return_terms TEXT
    CHECK (return_terms IN ('offered', 'not_offered', 'deposit'));
ALTER TABLE batteries ADD COLUMN IF NOT EXISTS returned_on TEXT;
ALTER TABLE batteries ADD COLUMN IF NOT EXISTS returned_to TEXT
    CHECK (returned_to IN ('recycler', 'collector'));
-- 'exchange': an old battery the buyer brought in; 'self': this very battery
ALTER TABLE batteries ADD COLUMN IF NOT EXISTS returned_battery TEXT
    CHECK (returned_battery IN ('exchange', 'self'));
