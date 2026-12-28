"""v0.66: retailers, the sale, returned old batteries, the sample passport."""
import csv
import re

import gradio as gr
import pytest
from fastapi.testclient import TestClient

KEY = "test-admin-key"
SOLD = dict(sold_on="2026-02-03", buyer_type="individual", return_terms="deposit")


def row(sql, columns):
    return sql(f"SELECT {columns} FROM batteries ORDER BY registered_at")


def sell(app, org, bid, day="2026-02-03", buyer="individual", terms="offered"):
    return app.save_sale(org, bid, day, buyer, terms, "en")[0]


def give_back(app, org, bid, day="2026-02-03", to="recycler", which="exchange"):
    return app.save_return(org, bid, day, to, which, "en")[0]


def test_retailer_can_sign_up(app, sql):
    app.create_organization("Shop", "s@example.com", "a-long-password", "retailer",
                            "Mongolia", None, "", True, "mn")
    assert sql("SELECT kind, approved FROM organizations") == [("retailer", False)]
    assert app.kind_name("mn", "retailer") == "Дэлгүүр / борлуулагч"
    assert "one working day" in app.t("en", "org_intro")


def test_sale_while_registering(orgs, register, sql):
    assert register(orgs[0], **SOLD)[0]
    assert row(sql, "sold_on, shop, buyer_type, return_terms, returned_on") == [
        ("2026-02-03", "Org A", "individual", "deposit", None)]
    assert [x for x, in sql("SELECT event_type FROM battery_events ORDER BY id")] == [
        "registered", "sold"]


@pytest.mark.parametrize("values, wrong", [
    (dict(buyer_type="individual"), "sold_on"),
    (dict(sold_on="2999-01-01"), "sold_on"), (dict(sold_on="2026-02-30"), "sold_on"),
    (dict(sold_on="03.02.2026"), "sold_on"),
    (dict(sold_on="2025-12-31"), "sold_on"),              # before it was made
    (dict(sold_on="2026-02-03", buyer_type="Bold, 99112233"), "buyer_type"),
    (dict(return_terms="maybe"), "return_terms"),
    (dict(SOLD, granularity="SKU", model_id="M"), "sold_on")])
def test_wrong_sale_is_not_saved(orgs, register, sql, values, wrong):
    assert set(register(orgs[0], **values)[2]) == {wrong}
    assert row(sql, "id") == []


def test_sale_and_return_later(app, orgs, register, sql):
    bid = register(orgs[0])[0]
    assert "err-text" in sell(app, orgs[0], bid, buyer=None)
    assert "err-text" in sell(app, orgs[1], bid)          # not their battery
    assert "ok-text" in sell(app, orgs[0], bid)
    assert "already" in sell(app, orgs[0], bid)
    assert "err-text" in give_back(app, orgs[0], bid, to=None)
    assert "ok-text" in give_back(app, orgs[0], bid)
    assert row(sql, "shop, sold_on, returned_on, returned_to, returned_battery, status") == [
        ("Org A", "2026-02-03", "2026-02-03", "recycler", "exchange", "original")]
    page = app.show_mine(orgs[0], bid, "mn")[1]
    assert "Хувь хүн" in page and "Дахин боловсруулагч" in page and "individual" not in page


def test_dashboard_sales_stock_returns_and_public_privacy(app, orgs, register, sql):
    languages = (
        ("en", ("Batteries sold", "In stock, not yet sold", "Old batteries returned")),
        ("mn", ("Зарагдсан батарей", "Нөөцөд байгаа, зарагдаагүй",
                "Буцаж ирсэн хуучин батарей")),
    )
    for lang, labels in languages:
        empty_page = app.dashboard_html(None, lang)
        for label in labels:
            assert f"<span>{label}</span><strong>0</strong>" in empty_page

    offered = register(orgs[0], serial_number="PRIVATE-OFFERED",
                       sold_on="2026-02-03", buyer_type="individual",
                       return_terms="offered")[0]
    assert offered
    returned = register(orgs[0], serial_number="PRIVATE-RETURNED")[0]
    assert "ok-text" in sell(app, orgs[0], returned, terms="offered")
    assert "ok-text" in give_back(app, orgs[0], returned)
    assert register(orgs[0], serial_number="PRIVATE-STOCK")[0]
    assert register(orgs[0], granularity="Batch", batch_number="PRIVATE-BATCH",
                    quantity=7)[0]
    assert register(orgs[0], status="waste", serial_number="PRIVATE-WASTE",
                    quantity=9)[0]

    for lang, labels in languages:
        page = app.dashboard_html(None, lang)
        assert f"<span>{labels[0]}</span><strong>2</strong>" in page
        assert f"<span>{labels[1]}</span><strong>8</strong>" in page
        assert f"<span>{labels[2]}</span><strong>1</strong>" in page
        for private in ("Org A", "PRIVATE-OFFERED", "PRIVATE-RETURNED",
                        "PRIVATE-STOCK", "PRIVATE-BATCH", "PRIVATE-WASTE"):
            assert private not in page


def test_only_single_batteries_are_sold(app, orgs, register):
    bid = register(orgs[0], granularity="Batch", batch_number="B", quantity=10)[0]
    assert "one battery at a time" in sell(app, orgs[0], bid)
    assert "one battery at a time" in give_back(app, orgs[0], bid)


def test_correcting_a_sale(app, orgs, register, sql):
    bid = register(orgs[0])[0]
    fix = lambda column, value: app.save_mine(orgs[0], bid, column, value, value, "typo", "en")[0]
    assert "err-text" in fix("sold_on", "2026-02-04")     # nothing recorded yet
    assert "err-text" in fix("shop", "Another shop")      # never typed by hand
    with pytest.raises(gr.Error):
        app.edit_battery(bid, "shop", "Another shop", "x", KEY, "en")
    sell(app, orgs[0], bid)
    give_back(app, orgs[0], bid)
    assert "ok-text" in fix("sold_on", "2026-02-04")
    assert "err-text" in fix("sold_on", "2025-01-01")
    assert "ok-text" in fix("buyer_type", "organization")
    with pytest.raises(gr.Error):
        app.edit_battery(bid, "sold_on", "2025-01-01", "x", KEY, "en")
    assert "ok-text" in fix("sold_on", "") and "ok-text" in fix("returned_on", "")
    assert row(sql, "sold_on, shop, buyer_type, returned_on, returned_to, returned_battery") == [
        (None,) * 6]
    assert "ok-text" in sell(app, orgs[0], bid)


def test_who_sees_the_sale(app, orgs, register):
    app.create_organization("Rec", "r@example.com", "a-long-password", "recycler",
                            "Mongolia", None, "", True, "en")
    app.approve_organization(3, KEY, "en")
    bid = register(orgs[0], **SOLD)[0]
    give_back(app, orgs[0], bid)
    client = TestClient(app.app)
    see = lambda **kw: client.get(f"/api/v1/batteries/{bid}", **kw).json()
    login = lambda x: dict(auth=(f"{x}@example.com", "a-long-password"))
    assert "saleAndTakeBack" not in see() and "saleAndTakeBack" not in see(**login("b"))
    assert "Org A" not in str(see()) + app.find_battery(bid, "en")[0]
    assert see(**login("r"))["saleAndTakeBack"] == {
        "takeBackTerms": "deposit", "returnedOn": "2026-02-03",
        "returnedTo": "recycler", "returnedBattery": "exchange"}
    assert see(**login("a"))["saleAndTakeBack"]["buyerType"] == "individual"
    assert see(headers={"x-admin-key": KEY})["saleAndTakeBack"]["shop"] == "Org A"
    assert app.LEVEL_RANK[app.FIELD_ACCESS["buyer_type"]] > app.LEVEL_RANK["interest"]


def test_csv_and_export(app, orgs, tmp_path, sql):
    path = tmp_path / "x.csv"
    old = dict(zip(app.CSV_COLUMNS, app.CSV_EXAMPLE), serial_number="", status="waste",
               returned_on="2026-10-01", returned_to="Collector")
    new = dict(old, status="original", sold_on="2026-10-02", buyer_type="Individual",
               returned_on="", returned_to="")
    with open(path, "w", newline="") as handle:
        writer = csv.DictWriter(handle, app.CSV_COLUMNS)
        writer.writeheader(); writer.writerows([old, new])
    message, archive = app.bulk_register(orgs[0], str(path), "en")
    assert archive, message
    for file in (app.export_mine(orgs[0], "en"), app.export_all(KEY, "en")):
        rows = {r["status"]: r for r in csv.DictReader(open(file, encoding="utf-8-sig"))}
        assert rows["waste"]["returned_battery"] == "self"
        assert rows["waste"]["returned_to"] == "collector"
        assert (rows["original"]["shop"], rows["original"]["buyer_type"]) == ("Org A", "individual")


def test_sample_passport(app, orgs, register, sql):
    register(orgs[0])
    client = TestClient(app.app, follow_redirects=False)
    assert client.get("/b/MCBI-SAMPLE").headers["location"] == "/?battery_id=MCBI-SAMPLE"
    data = client.get("/api/v1/batteries/MCBI-SAMPLE").json()
    assert data["sample"] is True and data["accessLevel"] == "public"
    assert "ЖИШЭЭ / SAMPLE" in app.find_battery("mcbi-sample", "en")[0]
    assert "ЖИШЭЭ / SAMPLE" in app.sample_html("mn")
    # it is not a record: not counted, exported, sold or changed
    assert len(list(csv.DictReader(open(app.export_all(KEY, "en"), encoding="utf-8-sig")))) == 1
    assert "err-text" in sell(app, orgs[0], "MCBI-SAMPLE")
    assert row(sql, "count(*) OVER ()") == [(1,)]


def test_legal_pages(app, monkeypatch):
    client = TestClient(app.app)
    for name in ("LEGAL_COMPANY_ADDRESS", "LEGAL_COMPANY_REG_NO", "LEGAL_CONTACT_EMAIL",
                 "LEGAL_HOSTING_REGION"):
        monkeypatch.setenv(name, "x")
    monkeypatch.delenv("LEGAL_EFFECTIVE_DATE", raising=False)
    monkeypatch.delenv("LEGAL_CONTACT_PHONE", raising=False)
    text = client.get("/impressum?lang=en").text
    assert "Effective from 2026-12-27" in text and "Phone" not in text
    assert "Not in force yet" not in text
    monkeypatch.delenv("LEGAL_CONTACT_EMAIL")
    assert "Not in force yet" in client.get("/terms?lang=en").text
    monkeypatch.setenv("LEGAL_CONTACT_EMAIL", "x")
    monkeypatch.setenv("LEGAL_EFFECTIVE_DATE", "2027-01-15")
    monkeypatch.setenv("LEGAL_CONTACT_PHONE", "+000 000")
    for lang in ("en", "mn"):
        for page in ("terms", "privacy", "impressum"):
            text = client.get(f"/{page}?lang={lang}").text
            assert not re.search(r'class="(draft|missing)"|\{\w+\}', text)
            assert "2027-01-15" in text
        terms = client.get(f"/terms?lang={lang}").text
        assert all(app.html.escape(app.field_label(lang, c)) in terms for c in app.FIELD_ACCESS)
        assert "+000 000" in text
    assert "responsible for the data you enter being correct" in client.get("/terms?lang=en").text


def test_nothing_is_kept_in_the_browser(app):
    assert app.demo.run_history is False


def test_new_texts_exist_in_both_languages(app):
    assert set(app.TEXT["en"]) == set(app.TEXT["mn"])
    for names in app.CODE_NAMES.values():
        assert set(names["en"]) == set(names["mn"])
