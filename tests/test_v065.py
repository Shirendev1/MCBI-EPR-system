"""v0.65: list, search, corrections, history, status requests, messages."""
import re
import threading

import gradio as gr
import pytest

KEY = "test-admin-key"


def ids(html):
    return re.findall(r'data-open="([^"]+)"', html)


def find(app, org, text="", chem="", state="", page=0, lang="en"):
    return app.mine_list(org, text, chem, state, page, lang)


# ---------- TC-065-01 list and pages ----------
def test_all_25_batteries_on_two_pages(app, orgs, register):
    made = {register(orgs[0], serial_number=f"S{i}")[0] for i in range(25)}
    first, second = find(app, orgs[0]), find(app, orgs[0], page=1)
    assert len(ids(first[0])) == 20 and len(ids(second[0])) == 5
    assert set(ids(first[0]) + ids(second[0])) == made
    assert (first[2]["interactive"], first[3]["interactive"]) == (False, True)
    assert (second[2]["interactive"], second[3]["interactive"]) == (True, False)
    assert find(app, orgs[0], page=99)[1] == 1      # past the end: last page
    assert "1–20 of 25" in first[0]


# ---------- TC-065-02 search ----------
def test_search_finds_the_right_battery(app, orgs, register):
    star, _, _ = register(orgs[0], serial_number="AB-77", name="SL 100P",
                          brand="Starline", model_id="BA SL 100P", ean="8592808004370")
    other, _, _ = register(orgs[0], serial_number="ZZ_9", chemistry="LFP",
                           category="Stationary", brand="Other%Brand")
    for text in (star, star[5:12].lower(), "sl 100p", "starline", "BA SL",
                 "8592808004370", "ab-77", "тугалга", "lead-acid", "асаагуур"):
        assert ids(find(app, orgs[0], text)[0]) == [star], text
    assert ids(find(app, orgs[0], "%")[0]) == [other]      # not a wildcard
    assert ids(find(app, orgs[0], "z_9")[0]) == [other]
    assert ids(find(app, orgs[0], chem="LFP")[0]) == [other]
    assert ids(find(app, orgs[0], state="waste")[0]) == []
    assert ids(find(app, orgs[0], "'; DROP TABLE batteries; --")[0]) == []
    assert len(ids(find(app, orgs[0])[0])) == 2


# ---------- TC-065-03 organizations are isolated ----------
def test_other_organization_sees_and_changes_nothing(app, orgs, register, sql):
    a, b = orgs
    bid, _, _ = register(a, serial_number="SECRET-1")
    assert ids(find(app, b)[0]) == [] and ids(find(app, b, bid)[0]) == []
    assert app.show_mine(b, bid, "en")[0] == ""
    assert "SECRET-1" not in str(app.show_mine(b, bid, "en"))
    assert "SECRET-1" not in str(app.field_editor(b, bid, "serial_number", "en"))
    assert "not registered by your" in app.save_mine(b, bid, "weight", "1", None, "x", "en")[0]
    assert "not registered by your" in app.request_status(b, bid, "waste", "x", "en")[0]
    assert sql("SELECT weight, status FROM batteries") == [(20.0, "original")]
    assert sql("SELECT count(*) FROM status_requests") == [(0,)]


def test_signed_out_visitor_gets_nothing(app, orgs, register):
    bid, _, _ = register(orgs[0])
    assert ids(find(app, None)[0]) == []
    assert app.show_mine(None, bid, "en")[0] == ""
    assert "err" in app.save_mine(None, bid, "weight", "1", None, "x", "en")[0]


# ---------- TC-065-04 corrections and their history ----------
def test_correction_keeps_old_new_author_time_reason(app, orgs, register, sql):
    bid, _, _ = register(orgs[0])
    message, details, _ = app.save_mine(orgs[0], bid, "weight", "21,5", None,
                                        "Weighed again", "en")
    assert "mcbi-ok-text" in message
    assert sql("SELECT weight FROM batteries") == [(21.5,)]
    row = sql("SELECT old_value, new_value, reason, actor_type, actor_org_id, "
              "occurred_at IS NOT NULL FROM battery_events WHERE event_type='edited'")
    assert row == [("weight: 20.0", "weight: 21.5", "Weighed again",
                    "organization", 1, True)]
    for text in ("Org A", "20.0", "21.5", "Weighed again"):
        assert text in details
    assert "Org A" in app.admin_history(bid, KEY, "mn")


def test_energy_follows_a_corrected_capacity(app, orgs, register, sql):
    bid, _, _ = register(orgs[0])
    app.save_mine(orgs[0], bid, "capacity", "100", None, "x", "en")
    assert sql("SELECT capacity_kwh FROM batteries") == [(1.2,)]


@pytest.mark.parametrize("column, text, reason", [
    ("weight", "-1", "x"), ("weight", "abc", "x"), ("weight", "5", ""),
    ("state_of_health_pct", "101", "x"), ("serial_number", "", "x"),
    ("voltage", "", "x"), ("ean", "123", "x"), ("status", "waste", "x"),
    ("company", "Other", "x"), ("granularity", "SKU", "x"),
    ("organization_id", "2", "x"), ("id", "MCBI-1", "x"),
    ("weight = 0; --", "1", "x")])
def test_wrong_correction_changes_nothing(app, orgs, register, sql, column, text, reason):
    bid, _, _ = register(orgs[0])
    before = sql("SELECT * FROM batteries")
    assert "mcbi-err-text" in app.save_mine(orgs[0], bid, column, text, text, reason, "en")[0]
    assert sql("SELECT * FROM batteries") == before
    assert sql("SELECT count(*) FROM battery_events") == [(1,)]


# ---------- TC-065-05 messages under the fields ----------
def test_every_wrong_field_has_its_own_message(app, orgs, register, sql):
    bid, message, errors = register(orgs[0], category=None, weight=-5, voltage=None,
                                    serial_number="", soh=101, manufacture_date="2026")
    assert bid is None and "mcbi-err-text" in message
    assert set(errors) == {"category", "weight", "voltage", "serial_number",
                           "state_of_health_pct", "manufacture_date"}
    assert sql("SELECT count(*) FROM batteries") == [(0,)]


def test_corrected_form_saves_and_leaves_no_message(orgs, register):
    assert register(orgs[0], weight=None)[2]
    bid, message, errors = register(orgs[0])
    assert bid and message == "" and errors == {}


def test_signed_out_registration_shows_a_message(register):
    bid, message, _ = register(None)
    assert bid is None and "mcbi-err-text" in message


# ---------- TC-065-06 duplicates ----------
def test_duplicate_serial_is_refused(orgs, register, sql):
    first, _, _ = register(orgs[0], serial_number="Dup-1")
    bid, _, errors = register(orgs[0], serial_number=" dup-1 ")
    assert bid is None and first in errors["serial_number"]
    assert register(orgs[1], serial_number="Dup-1")[0]      # another organization
    assert sql("SELECT count(*) FROM batteries") == [(2,)]


def test_two_requests_at_the_same_time_save_one(orgs, register, sql):
    results, start = [], threading.Barrier(8)

    def go():
        start.wait()
        results.append(register(orgs[0], serial_number="RACE"))
    threads = [threading.Thread(target=go) for _ in range(8)]
    [x.start() for x in threads], [x.join() for x in threads]
    assert sum(1 for r in results if r[0]) == 1
    assert all("serial_number" in r[2] for r in results if not r[0])
    assert sql("SELECT count(*) FROM batteries") == [(1,)]


def test_correction_cannot_create_a_duplicate(app, orgs, register):
    register(orgs[0], serial_number="ONE")
    bid, _, _ = register(orgs[0], serial_number="TWO")
    assert "mcbi-err-text" in app.save_mine(orgs[0], bid, "serial_number", "one",
                                            None, "x", "en")[0]
    with pytest.raises(gr.Error):
        app.edit_battery(bid, "serial_number", "one", "x", KEY, "en")


# ---------- status requests ----------
def test_status_changes_only_after_approval(app, orgs, register, sql):
    bid, _, _ = register(orgs[0])
    assert "mcbi-ok-text" in app.request_status(orgs[0], bid, "waste", "Broken", "en")[0]
    assert sql("SELECT status FROM batteries") == [("original",)]
    assert "already waiting" in app.request_status(orgs[0], bid, "waste", "x", "en")[0]
    assert bid in app.list_status_requests(KEY, "mn")
    app.decide_request(1, "Checked", True, KEY, "en")
    assert sql("SELECT status FROM batteries") == [("waste",)]
    history = app.admin_history(bid, KEY, "en")
    assert "Org A" in history and "MCBI administrator" in history and "Checked" in history
    with pytest.raises(gr.Error):
        app.decide_request(1, "", True, KEY, "en")          # already decided


def test_rejected_request_leaves_the_status(app, orgs, register, sql):
    bid, _, _ = register(orgs[0])
    app.request_status(orgs[0], bid, "waste", "Broken", "en")
    with pytest.raises(gr.Error):
        app.decide_request(1, "", False, KEY, "en")         # a note is required
    app.decide_request(1, "Still works", False, KEY, "en")
    assert sql("SELECT status FROM batteries") == [("original",)]
    assert "Still works" in app.show_mine(orgs[0], bid, "en")[1]
    assert "mcbi-ok-text" in app.request_status(orgs[0], bid, "waste", "Again", "en")[0]


@pytest.mark.parametrize("status, reason", [
    ("original", "x"), ("waste", ""), (None, "x"), ("recycled", "x")])
def test_wrong_status_request(app, orgs, register, status, reason):
    bid, _, _ = register(orgs[0])
    assert "mcbi-err-text" in app.request_status(orgs[0], bid, status, reason, "en")[0]


def test_requests_need_the_admin_key(app, orgs):
    for call in (lambda: app.list_status_requests("wrong", "en"),
                 lambda: app.decide_request(1, "x", True, "wrong", "en")):
        with pytest.raises(gr.Error):
            call()


# ---------- EAN, quantity, JSON ----------
def test_ean(app, orgs, register, sql):
    assert app.clean_ean("8592808004370", "en") == "8592808004370"
    assert app.clean_ean(" 9638-5074 ", "en") == "96385074"
    for wrong in ("8592808004371", "8.59281E+12", "123", "85928080043700"):
        with pytest.raises(app.InputError):
            app.clean_ean(wrong, "en")
    # a barcode names the model: two batteries may share it
    assert register(orgs[0], serial_number="1", ean="8592808004370")[0]
    assert register(orgs[0], serial_number="2", ean="8592808004370")[0]
    assert "ean" in register(orgs[0], serial_number="3", ean="1")[2]


def test_batch_quantity_counts_in_the_dashboard(app, orgs, register, sql):
    assert register(orgs[0], granularity="Batch", batch_number="B1", quantity=100)[0]
    assert register(orgs[0], serial_number="1", quantity=50)[0]     # one unit is one
    page = app.dashboard_html(None, "en")
    assert "<strong>101</strong>" in page and "2,020 kg" in page
    for wrong in (0, -1, 1.5, "abc"):
        assert "quantity" in register(orgs[0], granularity="Batch", batch_number="B2",
                                      quantity=wrong)[2]


def test_json_names_the_registering_organization(app, orgs, register, sql):
    bid, _, _ = register(orgs[0], brand="Starline", ean="8592808004370")
    import psycopg2
    with psycopg2.connect(app.DATABASE_URL) as conn, conn.cursor() as cur:
        b = app.fetch_battery(cur, bid)
    conn.close()
    info = app.battery_json(b, "interest")["generalProductInformation"]
    assert info["registeredBy"] == "Org A" and "manufacturer" not in info
    assert info["brand"] == "Starline" and info["gtin"] == "8592808004370"
    public = str(app.battery_json(b, "public")) + app.public_card(b, "en")
    for private in ("Org A", "Starline", "8592808004370", "SN-1"):
        assert private not in public


def test_html_in_user_text_is_escaped(app, orgs, register):
    bad = "<img src=x onerror=alert(1)>"
    bid, _, _ = register(orgs[0], name=bad, brand=bad, model_id=bad)
    app.save_mine(orgs[0], bid, "name", bad + "2", None, bad, "en")
    assert "<img src=x" not in find(app, orgs[0])[0] + app.show_mine(orgs[0], bid, "en")[1]


def test_both_languages_have_the_same_texts(app):
    en, mn = app.TEXT["en"], app.TEXT["mn"]
    assert set(en) == set(mn)
    fields = lambda text: set(re.findall(r"{(\w+)}", text)) if isinstance(text, str) else None
    assert [k for k in en if fields(en[k]) != fields(mn[k])] == []
    assert all({"en", "mn"} <= set(names) for names in app.FIELD_LABELS.values())
