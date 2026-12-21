"""Protections that worked before v0.65 and must keep working."""
import csv
import io
import zipfile

import gradio as gr
import pytest
from starlette.testclient import TestClient

KEY = "test-admin-key"


def offer(app, org, bid, soh):
    return app.offer_second_life(org, bid, soh, app.TEST_METHODS[0], "2026-01-15",
                                 "", "", "en")


@pytest.mark.parametrize("soh", [0, 60, 100])
def test_soh_accepted(app, orgs, register, sql, soh):
    bid, _, _ = register(orgs[0], soh=soh)
    assert sql("SELECT state_of_health_pct FROM batteries") == [(float(soh),)]
    offer(app, orgs[0], bid, soh)
    assert sql("SELECT soh_pct, active FROM second_life_offers") == [(float(soh), True)]


@pytest.mark.parametrize("soh", [-10, -0.01, 100.01, 101])
def test_soh_refused(app, orgs, register, sql, soh):
    assert "state_of_health_pct" in register(orgs[0], soh=soh)[2]
    bid, _, _ = register(orgs[0])
    with pytest.raises(gr.Error):
        offer(app, orgs[0], bid, soh)
    assert sql("SELECT count(*) FROM second_life_offers") == [(0,)]


@pytest.mark.parametrize("bid", ["", "   ", "MCBI-0000000000000000"])
def test_empty_or_unknown_id_cannot_be_offered(app, orgs, bid):
    with pytest.raises(gr.Error):
        offer(app, orgs[0], bid, 80)


def test_waste_cannot_be_offered(app, orgs, register):
    bid, _, _ = register(orgs[0], status="waste")
    with pytest.raises(gr.Error):
        offer(app, orgs[0], bid, 80)


def test_offer_is_never_doubled_and_only_for_the_owner(app, orgs, register, sql):
    bid, _, _ = register(orgs[0])
    offer(app, orgs[0], bid, 80), offer(app, orgs[0], bid, 81)
    assert sql("SELECT soh_pct FROM second_life_offers") == [(81.0,)]
    with pytest.raises(gr.Error):
        offer(app, orgs[1], bid, 80)
    app.ask_for_battery(orgs[1], bid, "Interested", "en")
    with pytest.raises(gr.Error):
        app.ask_for_battery(orgs[0], bid, "", "en")
    app.withdraw_offer(orgs[0], bid, "en")
    assert bid not in app.browse_offers(orgs[1], None, None, None, "en")


@pytest.mark.parametrize("field, form", [
    ("category", "category"), ("chemistry", "chemistry"), ("weight", "weight"),
    ("capacity", "capacity"), ("granularity", "granularity"),
    ("country", "country"), ("manufacture_date", "manufacture_date")])
def test_required_fields(orgs, register, sql, field, form):
    empty = "" if form in ("country", "manufacture_date") else None
    assert field in register(orgs[0], **{form: empty})[2]
    assert sql("SELECT count(*) FROM batteries") == [(0,)]


@pytest.mark.parametrize("level, given, wrong", [
    ("SKU", {}, "model_id"), ("Batch", {}, "batch_number"),
    ("Unit", {"serial_number": ""}, None),      # optional since v0.65.1
    ("SKU", {"model_id": "M"}, None), ("Batch", {"batch_number": "B"}, None),
    ("Unit", {}, None)])
def test_registration_levels(orgs, register, sql, level, given, wrong):
    bid, _, errors = register(orgs[0], granularity=level, **given)
    assert (set(errors) == {wrong}) if wrong else bool(bid)
    if level == "SKU" and bid:      # details of other levels are not stored
        assert sql("SELECT serial_number, batch_number FROM batteries") == [("", "")]


def test_waste_battery_without_origin_date_serial(orgs, register, sql):
    assert register(orgs[0], status="waste", serial_number="", country="",
                    manufacture_date="", model_id="YTX9")[0]
    assert register(orgs[0], status="waste", serial_number="", country="",
                    manufacture_date="", model_id="YTX9")[0]
    assert sql("SELECT DISTINCT country FROM batteries") == [("Unknown",)]


def test_energy(orgs, register, sql):
    register(orgs[0], serial_number="1")
    register(orgs[0], serial_number="2", capacity=600, capacity_unit="Wh", voltage=None)
    assert sql("SELECT capacity_kwh FROM batteries ORDER BY serial_number") == [(1.14,), (0.6,)]
    assert "voltage" in register(orgs[0], serial_number="3", voltage=None)[2]


def write(tmp_path, app, columns, *rows):
    path = tmp_path / "b.csv"
    with open(path, "w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(columns), writer.writerows(rows)
    return str(path)


ROW = ["SLI", "Lead-acid", "12", "50", "Ah", "12", "unit", "", "", "C-1",
       "China", "2025-05", "", "", "", "", ""]


def test_old_and_new_csv(app, orgs, sql, tmp_path):
    old = write(tmp_path, app, app.CSV_COLUMNS[:17], ROW)
    message, archive = app.bulk_register(orgs[0], old, "en")
    assert archive, message
    table = zipfile.ZipFile(archive).read("registered.csv").decode("utf-8-sig")
    assert next(csv.DictReader(io.StringIO(table)))["battery_id"].startswith("MCBI-")
    new = write(tmp_path, app, app.CSV_COLUMNS,
                ROW[:9] + ["C-2"] + ROW[10:] + ["N", "Starline", "8592808004370", "", "", ""])
    assert app.bulk_register(orgs[0], new, "en")[1]
    assert sql("SELECT brand FROM batteries ORDER BY serial_number") == [(None,), ("Starline",)]
    assert app.bulk_register(orgs[0], app.csv_template("en"), "en")[1]


def test_csv_is_all_or_nothing(app, orgs, sql, tmp_path):
    bad = write(tmp_path, app, app.CSV_COLUMNS[:17], ROW,
                ["XX"] + ROW[1:9] + ["C-9"] + ROW[10:])
    message, archive = app.bulk_register(orgs[0], bad, "en")
    assert archive is None and "3" in message
    twice = write(tmp_path, app, app.CSV_COLUMNS[:17], ROW, ROW)
    assert app.bulk_register(orgs[0], twice, "en")[1] is None
    assert sql("SELECT count(*) FROM batteries") == [(0,)]


def test_admin_functions_need_the_key_and_keep_history(app, orgs, register, sql):
    bid, _, _ = register(orgs[0])
    for call in (lambda k: app.change_status(bid, "waste", "x", k, "en"),
                 lambda k: app.edit_battery(bid, "weight", "9", "x", k, "en"),
                 lambda k: app.admin_find_battery(bid, k, "en"),
                 lambda k: app.export_all(k, "en")):
        app.FAILED_LOGINS.clear()
        with pytest.raises(gr.Error):
            call("wrong")
        app.FAILED_LOGINS.clear()
        call(KEY)
    assert sql("SELECT event_type, actor_type FROM battery_events ORDER BY id") == [
        ("registered", "organization"), ("status_changed", "admin"), ("edited", "admin")]


def test_login_locks_after_repeated_failures(app, orgs):
    for _ in range(app.MAX_ATTEMPTS):
        with pytest.raises(app.AuthError):
            app.verify_org("a@example.com", "wrong")
    with pytest.raises(app.AuthError) as error:
        app.verify_org("a@example.com", "a-long-password")
    assert error.value.code == "locked"


def test_api_levels_and_qr_address(app, orgs, register):
    bid, _, _ = register(orgs[0])
    assert app.record_link(bid) == f"https://passport.mcbis.org/b/{bid}"
    client = TestClient(app.app, follow_redirects=False)
    assert client.get(f"/b/{bid}").headers["location"] == f"/?battery_id={bid}"
    url = f"/api/v1/batteries/{bid}"
    public = client.get(url).json()
    assert public["accessLevel"] == "public" and "SN-1" not in str(public)
    assert client.get(url, auth=("a@example.com", "a-long-password")).json()["accessLevel"] == "interest"
    assert "SN-1" not in client.get(url, auth=("b@example.com", "a-long-password")).text
    assert client.get(url, headers={"x-admin-key": KEY}).json()["history"][0]["by"] == "Org A"
    assert client.get("/api/v1/batteries/MCBI-NO").status_code == 404
    for page in ("/healthz", "/privacy", "/terms", "/impressum"):
        assert client.get(page).status_code == 200


def test_epr_report(app, orgs, sql):
    app.save_report(orgs[0], 2026, "SLI", 10, 200, "en")
    app.save_report(orgs[0], 2026, "SLI", 12, 240, "en")
    assert sql("SELECT units, weight_kg FROM market_reports") == [(12, 240.0)]
