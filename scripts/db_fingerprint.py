"""Read-only summary of a portal database: row counts and a fingerprint of the
details that must never change by themselves. Run it on the live database, on a
restored backup and after an upgrade; the lines must be identical.

    DATABASE_URL=... python scripts/db_fingerprint.py
"""
import hashlib
import os
from contextlib import closing

import psycopg2

# Only columns that existed before v0.65, so versions can be compared
QUERIES = {
    "batteries": "id, company, category, chemistry, weight, capacity, capacity_unit, voltage, "
                 "capacity_kwh, granularity, model_id, batch_number, serial_number, country, "
                 "manufacture_date, status, carbon_footprint, recycled_content_pct, "
                 "state_of_health_pct, manufacturer_address, organization_id, registered_at",
    "organizations": "id, name, email, password_hash, approved, kind, country",
    "battery_events": "id, battery_id, event_type, old_value, new_value, reason, occurred_at",
    "market_reports": "id, organization_id, year, category, units, weight_kg",
    "second_life_offers": "battery_id, organization_id, soh_pct, active",
    "second_life_interest": "id, battery_id, buyer_org_id",
}


def fingerprint(url):
    result = {}
    with closing(psycopg2.connect(url, options="-c TimeZone=UTC")) as conn:
        conn.set_session(readonly=True)
        with conn.cursor() as cur:
            for table, columns in QUERIES.items():
                cur.execute(f"SELECT {columns} FROM {table} ORDER BY 1")
                rows = cur.fetchall()
                result[table] = (len(rows), hashlib.sha256(repr(rows).encode()).hexdigest()[:16])
    return result


if __name__ == "__main__":
    for name, (count, digest) in fingerprint(os.environ["DATABASE_URL"]).items():
        print(f"{name:22} {count:6}  {digest}")
