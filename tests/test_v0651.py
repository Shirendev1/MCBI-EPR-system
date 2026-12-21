"""v0.65.1: batteries without a serial number, "in use", source of the weight."""
import csv
import re

import gradio as gr
import pytest
from starlette.testclient import TestClient

KEY = "test-admin-key"
USED = dict(status="in_use", serial_number="", no_serial=True, country="",
            manufacture_date="")


def row(sql, columns):
    return sql(f"SELECT {columns} FROM batteries ORDER BY registered_at, id")


def test_with_a_serial_number(orgs, register, sql):
    assert register(orgs[0], serial_number="AB-1")[0]
    assert row(sql, "serial_number, status") == [("AB-1", "original")]


@pytest.mark.parametrize("given", [
    dict(serial_number="", no_serial=True), dict(serial_number="", no_serial=False),
    dict(serial_number="typed before ticking", no_serial=True)])
def test_without_a_serial_number(orgs, register, sql, given):
    bid, message, errors = register(orgs[0], **given)
    assert re.fullmatch(r"MCBI-[0-9A-F]{16}", bid) and not message and not errors
    assert row(sql, "serial_number") == [("",)]          # nothing is made up


@pytest.mark.parametrize("word", ["N/A", "unknown", " - ", "Байхгүй", "тодорхойгүй", "none"])
def test_words_for_no_serial_are_not_serials(orgs, register, sql, word):
    assert register(orgs[0], serial_number=word)[0]
    assert register(orgs[0], serial_number=word)[0]
    assert sql("SELECT DISTINCT serial_number FROM batteries") == [("",)]


def test_two_batteries_of_the_same_model(app, orgs, register, sql):
    same = dict(USED, model_id="YTX9-BS", brand="Yuasa", ean="8592808004370")
    one, two = register(orgs[0], **same)[0], register(orgs[0], **same)[0]
    assert one != two and app.record_link(one) != app.record_link(two)
    for bid in (one, two):
        assert bid in app.show_mine(orgs[0], bid, "en")[1]
    listed = app.mine_list(orgs[0], "YTX9", "", "", 0, "en")[0]
    assert one in listed and two in listed
    assert register(orgs[0], serial_number="S")[0]
    assert "serial_number" in register(orgs[0], serial_number="s")[2]   # still refused


def test_in_use_is_not_waste(app, orgs, register, sql):
    bid = register(orgs[0], **USED)[0]
    assert row(sql, "status, country, manufacture_date") == [("in_use", "Unknown", "")]
    assert "Ашиглалтад байгаа" in app.find_battery(bid, "mn")[0]
    assert "In use" in app.find_battery(bid, "en")[0]
    # it may be offered for second life, unlike waste
    app.offer_second_life(orgs[0], bid, 80, app.TEST_METHODS[0], "2026-01-15", "", "", "en")
    assert app.change_status(bid, "waste", "Broken", KEY, "en")
    assert "In use" in app.admin_history(bid, KEY, "en")


def test_origin_is_still_required_for_a_new_battery(orgs, register):
    errors = register(orgs[0], country="", manufacture_date="", no_serial=True)[2]
    assert set(errors) == {"country", "manufacture_date"}


def test_codes_are_kept_apart(app, orgs, register, sql):
    bid = register(orgs[0], serial_number="SER", batch_number="BAT", ean="8592808004370",
                   factory_code="L3K21", model_id="MOD")[0]
    assert row(sql, "serial_number, batch_number, ean, factory_code, model_id") == [
        ("SER", "BAT", "8592808004370", "L3K21", "MOD")]
    assert bid in app.mine_list(orgs[0], "l3k21", "", "", 0, "en")[0]
    assert "L3K21" not in app.public_card(app.fetch_battery(__import__("psycopg2").connect(
        app.DATABASE_URL).cursor(), bid), "en")


@pytest.mark.parametrize("source, text", [
    ("measured", "20 кг (бодитоор хэмжсэн)"),
    ("manufacturer", "20 кг (үйлдвэрлэгчийн мэдээллээр)"),
    ("estimated", "20 кг (ойролцоолсон)")])
def test_weight_source(app, orgs, register, sql, source, text):
    bid = register(orgs[0], weight_source=source)[0]
    assert row(sql, "weight, weight_source") == [(20.0, source)]
    assert text in app.show_mine(orgs[0], bid, "mn")[1]


def test_unknown_weight(app, orgs, register, sql):
    bid = register(orgs[0], weight=None, weight_source="unknown")[0]
    assert row(sql, "weight, weight_source") == [(None, "unknown")]
    register(orgs[0], serial_number="2")
    page = app.dashboard_html(orgs[0], "en")
    assert "<strong>20 kg</strong>" in page and "leaves out 1 batteries" in page
    assert "Unknown" in app.show_mine(orgs[0], bid, "en")[1]
    assert app.mine_list(orgs[0], "", "", "", 0, "en")[0]


@pytest.mark.parametrize("weight, source, wrong", [
    (20, "unknown", "weight"), (None, "measured", "weight"), (0, "measured", "weight"),
    (20, None, "weight_source"), (20, "guess", "weight_source")])
def test_weight_and_source_must_agree(orgs, register, weight, source, wrong):
    assert set(register(orgs[0], weight=weight, weight_source=source)[2]) == {wrong}


def test_correcting_weight_and_source(app, orgs, register, sql):
    bid = register(orgs[0])[0]
    fix = lambda column, text: app.save_mine(orgs[0], bid, column, text, text, "x", "en")[0]
    assert "ok-text" in fix("weight_source", "unknown")
    assert row(sql, "weight, weight_source") == [(None, "unknown")]
    assert "err-text" in fix("weight_source", "measured")       # there is no weight yet
    assert "ok-text" in fix("weight", "21")
    assert row(sql, "weight, weight_source") == [(21.0, None)]  # not claimed as measured
    assert "ok-text" in fix("weight_source", "manufacturer")
    history = sql("SELECT old_value, new_value FROM battery_events WHERE event_type='edited' ORDER BY id")
    assert ("weight: 20.0", "weight: —") in history and len(history) == 5
    with pytest.raises(gr.Error):
        app.edit_battery(bid, "weight_source", "guess", "x", KEY, "en")


def test_adding_a_serial_number_later(app, orgs, register, sql):
    bid = register(orgs[0], **USED)[0]
    assert "ok-text" in app.save_mine(orgs[0], bid, "serial_number", "FOUND-1", None, "Label cleaned", "en")[0]
    assert "ok-text" in app.save_mine(orgs[0], bid, "serial_number", "", None, "Misread", "en")[0]
    assert row(sql, "serial_number") == [("",)]


def test_csv(app, orgs, sql, tmp_path):
    def upload(columns, *rows):
        path = tmp_path / "x.csv"
        with open(path, "w", newline="") as handle:
            csv.writer(handle).writerows([columns, *rows])
        return app.bulk_register(orgs[0], str(path), "en")
    base = ["SLI", "Lead-acid", "", "50", "Ah", "12", "unit", "", "", "", "", "", "in_use"]
    good = base + [""] * 8 + ["K7", "Unknown"]
    assert upload(app.CSV_COLUMNS, good, good)[1]
    assert row(sql, "status, weight_source, factory_code") == [("in_use", "unknown", "K7")] * 2
    message, archive = upload(app.CSV_COLUMNS, base + [""] * 8 + ["", ""])
    assert archive is None and "Weight" in message          # no weight and no reason
    # files made for v0.65.0 and before still work; the source stays "not stated"
    old = base[:2] + ["12"] + base[3:]
    assert upload(app.CSV_COLUMNS[:21], old + [""] * 8)[1]
    assert sql("SELECT count(*) FROM batteries WHERE weight_source IS NULL") == [(1,)]
    assert upload(app.CSV_COLUMNS, list(app.CSV_EXAMPLE))[1]


def test_qr_and_json(app, orgs, register):
    bid = register(orgs[0], **dict(USED, weight=None, weight_source="unknown"))[0]
    client = TestClient(app.app, follow_redirects=False)
    assert client.get(f"/b/{bid}").headers["location"] == f"/?battery_id={bid}"
    assert app.make_qr(bid).size[0] > 100
    data = client.get(f"/api/v1/batteries/{bid}", auth=("a@example.com", "a-long-password")).json()
    assert data["generalProductInformation"]["status"] == "in_use"
    assert data["performanceAndDurability"]["weightKg"] is None
    assert data["performanceAndDurability"]["weightSource"] == "unknown"


def test_names_exist_in_both_languages(app):
    for names, codes in ((app.STATUS_NAMES, app.STATUSES),
                         (app.WEIGHT_SOURCE_NAMES, app.WEIGHT_SOURCES)):
        for lang in ("en", "mn"):
            assert set(names[lang]) == set(codes)
