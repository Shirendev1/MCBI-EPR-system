"""The tests need an empty PostgreSQL database of their own:

    export TEST_DATABASE_URL=postgresql://user:password@localhost:5432/mcbi_test
    python -m pytest tests

Its name must contain "test": every table in it is deleted first.
"""
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

import psycopg2
import pytest

URL = os.environ.get("TEST_DATABASE_URL", "")
if "test" not in urlsplit(URL).path:
    pytest.exit("Set TEST_DATABASE_URL to a database whose name contains 'test'.", 2)
with psycopg2.connect(URL) as conn, conn.cursor() as cur:
    cur.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
conn.close()

os.environ["DATABASE_URL"] = URL
os.environ["ADMIN_KEY"] = "test-admin-key"
os.environ["GRADIO_ANALYTICS_ENABLED"] = "False"
sys.path.insert(0, str(Path(__file__).parents[1] / "portal"))
import app as portal  # noqa: E402


@pytest.fixture
def app():
    portal.FAILED_LOGINS.clear()
    return portal


@pytest.fixture
def sql():
    def run(query, *params):
        with psycopg2.connect(URL) as conn, conn.cursor() as cur:
            cur.execute(query, params)
            rows = cur.fetchall() if cur.description else None
        conn.close()
        return rows
    return run


@pytest.fixture(autouse=True)
def clean(sql):
    sql("TRUNCATE status_requests, second_life_interest, second_life_offers, "
        "market_reports, battery_events, batteries, organizations RESTART IDENTITY")


@pytest.fixture
def orgs(app):
    """Two approved organizations, signed in."""
    for letter in "ab":
        app.create_organization(f"Org {letter.upper()}", f"{letter}@example.com",
                                "a-long-password", "importer", "Mongolia",
                                None, "", True, "en")
        app.approve_organization("ab".index(letter) + 1, "test-admin-key", "en")
    return [app.verify_org(f"{x}@example.com", "a-long-password") for x in "ab"]


BASE = dict(category="SLI", chemistry="Lead-acid", weight=20, capacity=95,
            capacity_unit="Ah", voltage=12, granularity="Unit", model_id="",
            batch_number="", serial_number="SN-1", country="Czech Republic",
            manufacture_date="2026-01", status="original", carbon=None,
            recycled=None, soh=None, address="", name="", brand="", ean="",
            quantity=None, factory_code="", weight_source="measured", no_serial=False,
            sold_on=None, buyer_type=None, return_terms=None)


@pytest.fixture
def register(app):
    """Fills in the form; returns (battery id, form message, {field: message})."""
    def run(org, lang="en", **values):
        out = app.register_battery(org, *dict(BASE, **values).values(), lang)
        count = len(app.ERROR_FIELDS)
        errors = {f: m for f, m in zip(app.ERROR_FIELDS, out[-count:]) if m}
        return (out[2] if isinstance(out[2], str) else None), out[-count - 1], errors
    return run
