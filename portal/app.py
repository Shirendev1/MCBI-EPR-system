import base64
import csv
import hmac
import html
import io
import json
import math
import hashlib
import secrets
import os
import re
import tempfile
import time
import uuid
import zipfile
from collections import defaultdict
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from urllib.parse import quote

# Gradio would otherwise send anonymous usage statistics to its developers.
# The portal promises no tracking, so this must be set before gradio loads.
os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")

import gradio as gr
import psycopg2
import qrcode
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

import migrate
from legal import LEGAL_VERSION, render_page
from voice import voice_head


DATABASE_URL = os.getenv("DATABASE_URL")
# Public address of the portal. Every QR code points to PORTAL_URL/b/<ID>.
# Set it to your own domain (for example https://passport.mcbis.org) and keep
# that domain for good: printed QR labels live as long as the batteries do.
PORTAL_URL = os.getenv(
    "PORTAL_URL",
    "https://passport.mcbis.org"
).rstrip("/")

# Version of the program. N-064 is the COP17 project number, not a version.
VERSION = "0.66.1"

CATEGORIES = ("SLI", "EV", "LMT", "Stationary", "Industrial", "Consumer")
CHEMISTRIES = ("LFP", "NMC", "NCA", "LCO", "LMO", "Lead-acid", "Other")
LEVELS = ("SKU", "Batch", "Unit")
CAPACITY_UNITS = ("Wh", "Ah")
STATUSES = ("original", "in_use", "repurposed", "re-used", "remanufactured", "waste")
# Where the weight comes from. "unknown" means that no weight is stored.
WEIGHT_SOURCES = ("measured", "manufacturer", "estimated", "unknown")
# Batteries already in people's hands: origin and date are often unreadable
ORIGIN_OPTIONAL = ("in_use", "waste")
# The sale and the take-back. Nothing else about the buyer is ever stored.
BUYER_TYPES = ("individual", "organization")
RETURN_TERMS = ("offered", "not_offered", "deposit")
RETURNED_TO = ("recycler", "collector")
RETURNED_BATTERY = ("exchange", "self")   # an old battery brought in / this one
SALE_COLUMNS = ("sold_on", "shop", "buyer_type", "return_terms",
                "returned_on", "returned_to", "returned_battery")
# The demo battery exists only in the program, not in the database, so it is
# never counted, exported or changed.
SAMPLE_ID = "MCBI-SAMPLE"
ORG_KINDS = ("manufacturer", "importer", "retailer", "recycler", "repurposer", "other")
# Economic operator identifier schemes (EN 18219 asks for unique operator
# identifiers next to product identifiers). The value is checked by format
# only; it is not looked up in the issuing register.
OPERATOR_ID_SCHEMES = {
    "EORI": r"[A-Z]{2}[A-Z0-9]{1,15}",
    "VAT": r"[A-Z]{2}[A-Z0-9]{2,13}",
    "LEI": r"[A-Z0-9]{18}[0-9]{2}",
    "national": r"[A-Z0-9][A-Z0-9./-]{1,49}",
}
# Organization types treated as "persons with a legitimate interest"
INTEREST_KINDS = ("recycler", "repurposer")
MAX_CSV_ROWS = 500
MAX_CSV_BYTES = 2_000_000

LOCAL_TZ = ZoneInfo(os.getenv("LOCAL_TIMEZONE", "Asia/Ulaanbaatar"))
SHOP_TZ = ZoneInfo("Asia/Ulaanbaatar")   # "today" in the pilot shop

# ======================================================================
# LANGUAGES
# Every piece of text the user sees lives in TEXT below, one language at a
# time. To add a language (for example Czech), add its code to LANGUAGES
# and copy the "en" block under a new key, then translate the values.
# The database always stores the English codes (LFP, original, SKU ...).
# ======================================================================

LANGUAGES = (("Монгол", "mn"), ("English", "en"))
DEFAULT_LANG = "en"   # used when the browser does not ask for Mongolian

TEXT = {
    "en": {
        # header and tabs
        "brand_sub": "Mongolia Circular Battery Initiative · Battery registration portal",
        "badge": "PILOT · N-064",
        "tab_find": "Find",
        # pilot explanation and sample passport (v0.66)
        "pilot_title": "Battery registration for shops",
        "pilot_text": "MCBI (Mongolia Circular Battery Initiative) is building a register that follows each battery from importer to shop, user and recycler. When a shop registers a battery, it gets an ID and a QR passport, and there is proof when an old battery comes back. The pilot is free and asks a shop to do three things: register its batteries, record each sale and record returned old batteries, with no buyer names or phone numbers.",
        "btn_join": "Join the pilot",
        "sample_title": "Sample battery passport",
        "sample_text": "Scan the code with your phone or open the link. No sign-in needed.",
        "sample_open": "Open the sample passport",
        "sample_note": "This is a demonstration, not a real battery.",
        "lookup_sample": "The box already holds the ID of a sample battery. Press Find to try it, or type your own Battery ID.",
        # sale and take-back (v0.66)
        "sale_acc": "Sale and take-back (optional)",
        "sale_note": "Only if the battery is being sold now. For a battery in stock leave this empty and record the sale later under My batteries. The shop is taken from the organization you are signed in with.",
        "buyer_info": "Nothing else about the buyer is recorded. Never enter a buyer's name or phone number in any field.",
        "sale_title": "Sale and take-back",
        "sale_form": "Record the sale",
        "btn_save_sale": "Save sale",
        "return_form": "Record a returned old battery",
        "btn_save_return": "Save return",
        "msg_sale_saved": "The sale is saved.",
        "msg_return_saved": "The returned battery is saved.",
        "sale_done": "Sold {day} by {shop} · buyer: {buyer} · take-back: {terms}",
        "return_done": "{what}: returned {day}, handed to: {to}",
        "sale_fix": "To fix a mistake, use \"Correct a detail\" below.",
        "sold_word": "Sold",
        "err_day": "{label} must be a real date in the format YYYY-MM-DD, not in the future.",
        "err_sale_day_first": "Enter the sale date first.",
        "err_sold_before_made": "The sale date is earlier than the manufacturing month.",
        "err_return_before_sale": "The return date is earlier than the sale date of this battery.",
        "err_return_pair": "Enter both the return date and who received the battery.",
        "err_unit_only": "A sale or a return is recorded for one battery at a time. This record covers a whole model or batch; register the battery individually.",
        "err_sale_exists": "The sale of this battery is already recorded.",
        "err_return_exists": "A return is already recorded here.",
        "err_not_recorded": "Nothing is recorded yet. Record the sale or the return first.",
        "ev_sold": "sale recorded",
        "ev_old_returned": "old battery returned",
        # my batteries (v0.65)
        "tab_mine": "My batteries",
        "mine_title": "My batteries",
        "mine_intro": "Every battery your organization has registered. Open one to see its details and history or to correct it.",
        "mine_search": "Search",
        "mine_search_ph": "ID, name, brand, model, serial number, barcode...",
        "mine_all": "All",
        "btn_search": "Search",
        "btn_prev": "← Previous",
        "btn_next": "Next →",
        "btn_all_mine": "Show all my batteries",
        "mine_range": "{a}–{b} of {n} records",
        "mine_none": "No battery matches this search.",
        "mine_open": "Open",
        "mine_edit": "Correct a detail",
        "mine_edit_note": "Say why you are correcting it. The old value, the new value, the time and your organization are kept in the history.",
        "mine_status": "Ask for a status change",
        "mine_status_note": "Only an MCBI administrator changes the lifecycle status. Your request is sent for a decision.",
        "btn_send_request": "Send request",
        "msg_request_sent": "Request no. {id} was sent. An administrator will decide.",
        "err_request_pending": "A status request for this battery is already waiting for a decision.",
        "err_request_same": "The battery already has this status.",
        "err_request_missing": "There is no open request with this number.",
        "err_open_first": "Open a battery from the list first.",
        "requests_title": "Status change requests",
        "btn_show_requests": "Show open requests",
        "request_no": "Request number",
        "request_note": "Note (required when rejecting)",
        "btn_approve_request": "Approve",
        "btn_reject_request": "Reject",
        "msg_no_requests": "There are no open requests.",
        "msg_request_approved": "Request no. {id} approved. New status: {status}.",
        "msg_request_rejected": "Request no. {id} rejected. The status was not changed.",
        "name": "Battery name (optional)",
        "brand": "Brand (optional)",
        "ean": "Product barcode, EAN (optional)",
        "ean_info": "The digits under the barcode. They identify the product model, not one battery.",
        "quantity": "Number of batteries (optional)",
        "quantity_info": "How many batteries this record covers. Empty counts as 1. Weight and capacity are for one battery.",
        "country_info": "May stay empty for a battery in use or waste if it is not known",
        "err_ean": "The barcode (EAN) is not valid. Enter all 8, 12, 13 or 14 digits under the barcode.",
        "err_quantity": "Enter a whole number from 1 to 10,000,000.",
        "err_form": "Not saved yet. Please correct the marked fields.",
        "required_note": "Fields marked \\* must be filled in.",
        "actor_admin": "MCBI administrator",
        "ev_status_requested": "status change requested",
        "ev_status_request_rejected": "status request rejected",
        "weight_source": "Where does the weight come from?",
        "weight_source_info": "If you do not know the weight, choose Unknown and leave it empty.",
        "err_weight_unknown": "The weight is marked as unknown. Leave it empty or choose where it comes from.",
        "err_weight_first": "Enter the weight first, then its source.",
        "no_serial": "No serial number / not known",
        "no_serial_info": "The battery is identified by its MCBI ID and QR code. No serial number is made up.",
        "serial_missing": "None / not known",
        "factory_code": "Factory code (optional)",
        "factory_code_info": "A code stamped or printed on the battery that may not be a serial number.",
        "dash_no_weight": "The total weight leaves out {n} batteries whose weight is unknown.",
        "tab_register": "Register",
        "tab_epr": "EPR report",
        "tab_org": "Organization signup",
        "tab_admin": "Admin",
        "tab_dash": "Dashboard",
        "dash_title": "Pilot dashboard",
        "dash_intro": "Totals for all registered batteries. The public sees only counts, never company names or serial numbers.",
        "btn_dash": "Refresh",
        "btn_add_new": "+ Register battery",
        "dash_mine_title": "My latest batteries",
        "dash_mine_note": "Only you can see this list.",
        "dash_mine_empty": "Your organization has not registered a battery yet.",
        "dash_mine_signin": "Sign in to see your organization's own batteries here.",
        "th_battery": "Battery",
        "th_energy": "Energy",
        "th_registered": "Registered",
        "th_status": "Status",
        "dash_total": "Batteries registered",
        "dash_sold": "Batteries sold",
        "dash_in_stock": "In stock, not yet sold",
        "dash_returned": "Old batteries returned",
        "dash_orgs": "Approved organizations",
        "dash_energy": "Total energy",
        "dash_weight": "Total weight",
        "dash_by_category": "By category",
        "dash_by_status": "By lifecycle status",
        "dash_by_chemistry": "By chemistry",
        "dash_by_month": "Registrations per month (last 12 months)",
        "dash_empty": "No batteries registered yet.",
        "dash_updated": "Updated {time} ({tz} time)",
        "footer": "Mongolia Circular Battery Initiative · Pilot prototype",

        # account bar (sign in once)
        "signin_hint": "Sign in with your approved organization account to register batteries and file EPR reports.",
        "acct_email": "Organization email",
        "acct_password": "Password",
        "btn_signin": "Sign in",
        "btn_signout": "Sign out",
        "btn_open_signin": "Sign in",
        "err_login_empty": "Please enter your organization email and password.",
        "no_account": "No account yet? Register your organization first:",
        "btn_go_signup": "Register organization →",
        "signed_in_as": "Signed in as **{name}** · {kind}",
        "err_sign_in": "Please sign in first (Sign in button, top right).",

        # find tab
        "find_title": "Find a battery",
        "find_intro": "Enter a Battery ID or scan its QR code.",
        "battery_id": "Battery ID",
        "btn_find": "Find",
        "public_link": "Public link",
        "public_link_info": "Copy it to share this record",
        "lookup_empty": "Enter a Battery ID or scan the QR code on the battery.",
        "lookup_notfound": "No battery record found for this ID. Please check the ID.",

        # public passport card
        "pp_eyebrow": "BATTERY PASSPORT",
        "battery_word": "battery",
        "lifecycle": "Lifecycle",
        "registered": "Registered",
        "public_note": "Public: category, chemistry, status, energy, carbon footprint and recycled content. Company, weight and serial number need access.",
        "qr_alt": "QR code",
        "life_1": "New · in use",
        "life_2": "Reuse / second life",
        "life_3": "Collection and recycling",
        "waste_title": "Do not dispose of with household waste",
        "waste_text": "Take used batteries to a collection point.",
        "energy_word": "Energy",
        "passport_word": "Battery passport",
        "passport_yes": "Required (EU, from 18 February 2027)",
        "passport_no": "Not required",
        "passport_unknown": "Depends on capacity (required above 2 kWh)",
        "carbon_word": "Carbon footprint",
        "recycled_word": "Recycled content",
        "json_word": "Machine-readable record (JSON)",

        # private card (after registering)
        "success_title": "Battery registered successfully",
        "success_text": "Print the QR code and attach it to the battery.",
        "battery_id_caps": "BATTERY ID",
        "company": "Company",
        "serial": "Serial number",
        "model": "Model",
        "batch": "Batch",
        "weight_word": "Weight",
        "voltage_word": "Voltage",
        "kg": "kg",
        "made": "Made",
        "level": "Level",
        "private_note": "Company, weight and serial number need access. Anyone who scans the QR code sees the public details only.",

        # organization signup
        "org_title": "Organization signup",
        "org_intro": "Every registration is reviewed and approved by the MCBI admin; pilot shops are reviewed within one working day.",
        "org_name": "Organization name",
        "org_email": "Organization email",
        "org_password_new": "Password (12+ characters)",
        "org_kind": "Organization type",
        "org_country": "Country",
        "org_id_scheme": "Company identifier type (optional)",
        "org_id_value": "Company identifier (optional)",
        "org_id_info": "EORI, EU VAT number, LEI or national company register number. It identifies your organization in battery passports.",
        "err_operator_id": "The company identifier does not match the {scheme} format. Use capital letters and digits only, without spaces.",
        "err_org_id_missing": "Enter the company identifier or clear the identifier type.",
        "result": "Result",
        "btn_org_submit": "Submit organization request",
        "org_accept": "I accept the terms of use and the privacy policy on behalf of my organization",
        "org_legal_links": 'Please read the <a href="/terms?lang=en" target="_blank" rel="noopener">terms of use</a> and the <a href="/privacy?lang=en" target="_blank" rel="noopener">privacy policy</a> before you sign up.',
        "footer_links": "[Privacy policy](/privacy?lang=en) · [Terms of use](/terms?lang=en) · [Legal notice](/impressum?lang=en)",

        # register tab
        "reg_title": "Register a battery",
        "reg_intro": "Every record gets a unique ID, a QR code and a public link.",
        "step1": "Basic information",
        "step2": "Identification",
        "step3": "Manufacturing",
        "step4": "Confirm",
        "company_note": "The company is taken from the organization you are signed in with.",
        "category": "Category",
        "chemistry": "Chemistry",
        "weight_kg": "Weight, kg",
        "capacity": "Capacity",
        "unit": "Unit",
        "voltage": "Nominal voltage, V",
        "voltage_info": "Needed when capacity is in Ah",
        "reg_level": "Registration level",
        "level_hint_none": "Select a registration level first; the identification fields depend on it.",
        "level_hint_SKU": "**Model / SKU** — registers a whole model. A model identifier is required.",
        "level_hint_Batch": "**Batch** — registers one production batch. Batch number is required; model is optional.",
        "level_hint_Unit": "**Individual unit** — registers a single battery. Enter the serial number if the battery has one; model and batch are optional.",
        "id_model": "Model / SKU",
        "id_batch": "Batch number",
        "id_serial": "Serial number",
        "optional_suffix": " (optional)",
        "country": "Country of manufacture",
        "country_ph": "e.g. Czech Republic, China, South Korea",
        "mfg_date": "Manufacturing month",
        "mfg_date_info": "Format YYYY-MM. May stay empty for a battery in use or waste",
        "lifecycle_status": "Lifecycle status",
        "passport_acc": "Passport details (optional)",
        "carbon": "Carbon footprint, kg CO₂e per kWh",
        "recycled": "Recycled content, %",
        "soh": "State of health, %",
        "mfr_address": "Manufacturer address",
        "btn_register": "Register battery",
        "btn_clear": "Clear",
        "btn_download_qr": "Download QR label (PNG)",
        "btn_register_another": "Register another battery",

        # bulk (csv)
        "bulk_title": "Register many batteries (CSV)",
        "bulk_intro": "Download the template, replace the example row with one battery per row (up to {max} rows) and upload it. All rows are checked first; nothing is saved unless every row is valid. You get a ZIP with the new IDs and one QR image per battery.",
        "btn_template": "Download CSV template",
        "bulk_file": "CSV file",
        "btn_bulk": "Register all from CSV",
        "bulk_result": "Result",
        "bulk_zip": "Results and QR labels (ZIP)",
        "btn_export_mine": "Download my batteries (CSV)",
        "file_word": "File",
        "err_no_file": "Choose a CSV file first.",
        "err_csv_read": "Could not read the file. Save it as CSV (UTF-8).",
        "err_csv_empty": "The file has no data rows.",
        "err_csv_cols": "Missing columns: {cols}.",
        "err_csv_too_many": "Too many rows ({n}). The maximum is {max}.",
        "msg_csv_errors": "Nothing was saved. Fix these rows and upload again:",
        "msg_csv_row": "Row {n}: {msg}",
        "msg_csv_done": "Registered {n} batteries. Download the ZIP below.",

        # EPR report tab
        "epr_title": "EPR report: batteries placed on the market",
        "epr_intro": "Report how many batteries your organization placed on the market each year. Saving again for the same year and category replaces the earlier figure.",
        "epr_year": "Year",
        "epr_units": "Units placed on the market",
        "epr_weight": "Total weight, kg",
        "btn_save_report": "Save report",
        "btn_show_reports": "Show my reports",
        "msg_report_saved": "Saved: {year} · {category}: {units} units, {weight} kg.",
        "msg_no_reports": "No reports yet.",
        "th_year": "Year",
        "th_category": "Category",
        "th_units": "Units",
        "th_weight": "Weight, kg",
        "th_orgs": "Organizations",
        "th_total": "Total",
        "err_year": "Year must be between 2020 and 2100.",
        "err_int": "{label} must be a whole number, zero or more.",

        # admin tab
        "admin_title": "Administration",
        "admin_intro": "Do not share your key or leave it on a shared computer.",
        "admin_key": "Admin key",
        "recent_regs": "Recent registrations",
        "btn_show_regs": "Show registrations",
        "btn_admin_lock": "Lock admin (clear key)",
        "btn_export_all": "Export all batteries (CSV)",
        "btn_market": "Market summary (EPR)",
        "market_summary": "Market summary",
        "org_section": "### Approve organization requests",
        "organizations": "Organizations",
        "btn_show_orgs": "Show organizations",
        "approve_id": "Organization ID to approve",
        "approve_result": "Approval result",
        "btn_approve": "Approve organization",
        "btn_private": "Full record",
        "btn_history": "History",
        "private_record": "Full record",
        "history": "Registration and status history",
        "status_title": "Change status",
        "new_status": "New status",
        "reason": "Reason",
        "btn_update_status": "Update status",
        "edit_title": "Correct a record",
        "edit_note": "Fix a mistyped field. The old value is kept in the history. Leave the value empty to clear an optional field.",
        "edit_field": "Field to correct",
        "edit_value": "Correct value",
        "edit_reason_ph": "e.g. Correcting a mistyped capacity",
        "btn_save_edit": "Save correction",

        # messages
        "err_too_many": "Too many failed attempts. Try again in 15 minutes.",
        "err_admin_key": "Admin key is missing or incorrect.",
        "err_email": "Please enter a valid email address.",
        "err_password_short": "Password must contain at least 12 characters.",
        "err_org_exists": "An organization with this email is already registered.",
        "err_accept_terms": "Please accept the terms of use and the privacy policy to sign up.",
        "msg_org_submitted": "Request submitted. You can register batteries after approval by an MCBI administrator.",
        "err_login": "Incorrect organization email or password.",
        "err_not_approved": "Your organization is awaiting administrator approval.",
        "err_select_kind": "Select the organization type.",
        "msg_no_orgs": "No organizations found.",
        "org_approved_word": "Approved",
        "org_pending_word": "Pending",
        "err_org_id": "Organization ID must be a number.",
        "err_org_missing": "Organization not found.",
        "msg_org_approved": "{name} has been approved.",
        "err_required": "{label} is required.",
        "err_positive": "{label} must be a positive number.",
        "err_range": "{label} must be between {lo} and {hi}.",
        "err_too_long": "{label} is too long (at most {n} characters).",
        "err_select_main": "Select a category, chemistry and registration level.",
        "err_select_status": "Select a lifecycle status and capacity unit.",
        "err_voltage_required": "Nominal voltage is required when capacity is in Ah.",
        "err_date": "Manufacturing date must use YYYY-MM, for example 2026-09.",
        "err_need_model": "Model / SKU is required for SKU registrations.",
        "err_need_batch": "Batch number is required for Batch registrations.",
        "err_duplicate_serial": "Serial number {serial} is already registered by your organization (Battery ID {id}).",
        "err_csv_dup_in_file": "Row {n}: serial number {serial} appears more than once in this file.",
        "err_enter_id": "Enter a Battery ID.",
        "err_battery_missing": "No battery record found for this ID.",
        "msg_no_batteries": "No batteries registered yet.",
        "list_header": "Total registered: {total}. Showing the newest {n}:",
        "err_status_inputs": "Enter a Battery ID and a valid lifecycle status.",
        "msg_status_same": "Status is already set to this value. Nothing changed.",
        "msg_status_updated": "Status updated: {old} → {new}.",
        "msg_no_history": "No recorded events for this Battery ID.",
        "err_select_field": "Select the field to correct.",
        "err_allowed": "{field}: allowed values are {values}.",
        "err_number": "{field} must be a number.",
        "msg_no_change": "No change: the new value is the same as the current one.",
        "msg_edited": "Updated {column}: {old} → {new}.",
        "ev_registered": "registered",
        "ev_status_changed": "status changed",
        "ev_edited": "edited",
    },
    "mn": {
        "brand_sub": "Монголын тойрог батарейн санаачилга · Батарей бүртгэлийн портал",
        "badge": "ТУРШИЛТ · N-064",
        "tab_find": "Хайх",
        # pilot explanation and sample passport (v0.66)
        "pilot_title": "Дэлгүүрт зориулсан батарейн бүртгэл",
        "pilot_text": "MCBI (Монголын тойрог батарейн санаачилга) нь батарей бүрийг импортлогчоос дэлгүүр, хэрэглэгч, дахин боловсруулагч хүртэл дагах бүртгэл хөгжүүлж байна. Дэлгүүр батарейгаа бүртгэхэд батарей ID, QR паспорттой болж, хуучин батарей буцаж ирсэн нь баримттай үлдэнэ. Туршилт үнэгүй бөгөөд дэлгүүр гурван зүйл хийнэ: батарейгаа бүртгэх, борлуулалт бүрээ тэмдэглэх, буцаж ирсэн хуучин батарейг тэмдэглэх; худалдан авагчийн нэр, утас хэрэггүй.",
        "btn_join": "Pilot-д нэгдэх",
        "sample_title": "Жишээ батарейн паспорт",
        "sample_text": "Кодыг утсаараа уншуулах эсвэл холбоосыг нээнэ үү. Нэвтрэх шаардлагагүй.",
        "sample_open": "Жишээ паспорт нээх",
        "sample_note": "Энэ бол үзүүлэх жишээ, жинхэнэ батарей биш.",
        "lookup_sample": "Талбарт жишээ батарейн ID бэлэн байна. «Хайх» товчийг дарж туршиж үзэх эсвэл өөрийн батарейн ID-г бичнэ үү.",
        # sale and take-back (v0.66)
        "sale_acc": "Борлуулалт ба буцаан авалт (заавал биш)",
        "sale_note": "Батарейг яг одоо зарж байгаа бол л бөглөнө. Агуулахад байгаа батарейд хоосон орхиж, зарсны дараа «Миний батарей» хэсэгт тэмдэглэнэ. Дэлгүүрийн нэрийг таны нэвтэрсэн байгууллагаас автоматаар авна.",
        "buyer_info": "Худалдан авагчийн талаар өөр юу ч бүртгэхгүй. Нэр, утасны дугаарыг аль ч талбарт бүү бичээрэй.",
        "sale_title": "Борлуулалт ба буцаан авалт",
        "sale_form": "Борлуулалт тэмдэглэх",
        "btn_save_sale": "Борлуулалт хадгалах",
        "return_form": "Буцаж ирсэн хуучин батарей тэмдэглэх",
        "btn_save_return": "Буцаалт хадгалах",
        "msg_sale_saved": "Борлуулалтыг хадгаллаа.",
        "msg_return_saved": "Буцаж ирсэн батарейг хадгаллаа.",
        "sale_done": "{day}-нд зарсан, дэлгүүр: {shop} · худалдан авагч: {buyer} · буцаан авах нөхцөл: {terms}",
        "return_done": "{what}: {day}-нд буцаж ирсэн, хүлээлгэн өгсөн: {to}",
        "sale_fix": "Алдаа гарвал доорх «Мэдээлэл засах» хэсгээс засна.",
        "sold_word": "Зарагдсан",
        "err_day": "{label}: ОООО-СС-ӨӨ хэлбэртэй бодит огноо байх ба ирээдүйн огноо байж болохгүй.",
        "err_sale_day_first": "Эхлээд зарсан огноог оруулна уу.",
        "err_sold_before_made": "Зарсан огноо үйлдвэрлэсэн сараас өмнө байна.",
        "err_return_before_sale": "Буцаасан огноо энэ батарейг зарсан огнооноос өмнө байна.",
        "err_return_pair": "Буцаасан огноо, хэнд хүлээлгэн өгснийг хоёуланг нь оруулна уу.",
        "err_unit_only": "Борлуулалт, буцаалтыг нэг нэг батарейгаар тэмдэглэнэ. Энэ бүртгэл бүхэл загвар эсвэл багцыг хамарч байгаа тул батарейг ширхэгээр нь бүртгэнэ үү.",
        "err_sale_exists": "Энэ батарейн борлуулалтыг аль хэдийн тэмдэглэсэн байна.",
        "err_return_exists": "Энд буцаалтыг аль хэдийн тэмдэглэсэн байна.",
        "err_not_recorded": "Одоогоор тэмдэглэсэн зүйл алга. Эхлээд борлуулалт эсвэл буцаалтыг тэмдэглэнэ үү.",
        "ev_sold": "борлуулалт тэмдэглэсэн",
        "ev_old_returned": "хуучин батарей буцаж ирсэн",
        # my batteries (v0.65)
        "tab_mine": "Миний батарей",
        "mine_title": "Миний батарей",
        "mine_intro": "Танай байгууллагын бүртгэсэн бүх батарей. Нэгийг нь нээж дэлгэрэнгүй мэдээлэл, түүхийг харах, засах боломжтой.",
        "mine_search": "Хайх",
        "mine_search_ph": "ID, нэр, брэнд, загвар, серийн дугаар, баркод...",
        "mine_all": "Бүгд",
        "btn_search": "Хайх",
        "btn_prev": "← Өмнөх",
        "btn_next": "Дараах →",
        "btn_all_mine": "Бүх батарейгаа харах",
        "mine_range": "Нийт {n} бүртгэлээс {a}–{b}",
        "mine_none": "Энэ хайлтад тохирох батарей олдсонгүй.",
        "mine_open": "Нээх",
        "mine_edit": "Мэдээлэл засах",
        "mine_edit_note": "Яагаад засаж байгаагаа бичнэ үү. Хуучин утга, шинэ утга, огноо, танай байгууллагын нэр түүхэнд үлдэнэ.",
        "mine_status": "Төлөв өөрчлөх хүсэлт",
        "mine_status_note": "Амьдралын мөчлөгийн төлөвийг зөвхөн MCBI-ийн админ өөрчилнө. Таны хүсэлт админд очиж шийдэгдэнэ.",
        "btn_send_request": "Хүсэлт илгээх",
        "msg_request_sent": "{id} дугаартай хүсэлт илгээгдлээ. Админ шийдвэрлэнэ.",
        "err_request_pending": "Энэ батарейн төлөв өөрчлөх хүсэлт аль хэдийн шийдвэр хүлээж байна.",
        "err_request_same": "Батарей аль хэдийн энэ төлөвт байна.",
        "err_request_missing": "Ийм дугаартай шийдээгүй хүсэлт алга.",
        "err_open_first": "Эхлээд жагсаалтаас батарейгаа нээнэ үү.",
        "requests_title": "Төлөв өөрчлөх хүсэлтүүд",
        "btn_show_requests": "Шийдээгүй хүсэлтийг харах",
        "request_no": "Хүсэлтийн дугаар",
        "request_note": "Тайлбар (татгалзвал заавал)",
        "btn_approve_request": "Зөвшөөрөх",
        "btn_reject_request": "Татгалзах",
        "msg_no_requests": "Шийдээгүй хүсэлт алга.",
        "msg_request_approved": "{id} дугаартай хүсэлтийг зөвшөөрлөө. Шинэ төлөв: {status}.",
        "msg_request_rejected": "{id} дугаартай хүсэлтээс татгалзлаа. Төлөв өөрчлөгдөөгүй.",
        "name": "Батарейн нэр (заавал биш)",
        "brand": "Брэнд (заавал биш)",
        "ean": "Бүтээгдэхүүний баркод, EAN (заавал биш)",
        "ean_info": "Баркодын доорх тоо. Энэ нь нэг батарейг биш, бүтээгдэхүүний загварыг таньдаг.",
        "quantity": "Батарейн тоо ширхэг (заавал биш)",
        "quantity_info": "Энэ бүртгэл хэдэн батарейг хамрах вэ. Хоосон бол 1 гэж тооцно. Жин, багтаамжийг нэг батарейгаар бичнэ.",
        "country_info": "Ашиглалтад байгаа, хаягдал батарейд тодорхойгүй бол хоосон орхиж болно",
        "err_ean": "Баркод (EAN) буруу байна. Баркодын доорх 8, 12, 13 эсвэл 14 оронтой тоог бүтнээр нь бичнэ үү.",
        "err_quantity": "1-ээс 10,000,000 хүртэлх бүхэл тоо бичнэ үү.",
        "err_form": "Хараахан хадгалагдаагүй. Тэмдэглэсэн талбаруудыг засна уу.",
        "required_note": "\\* тэмдэгтэй талбарыг заавал бөглөнө.",
        "actor_admin": "MCBI админ",
        "ev_status_requested": "төлөв өөрчлөх хүсэлт",
        "ev_status_request_rejected": "төлөвийн хүсэлтээс татгалзсан",
        "weight_source": "Жинг хаанаас авсан бэ?",
        "weight_source_info": "Жинг мэдэхгүй бол «Тодорхойгүй»-г сонгож, хоосон орхино.",
        "err_weight_unknown": "Жинг тодорхойгүй гэж сонгосон байна. Жинг хоосон орхих эсвэл эх сурвалжийг нь сонгоно уу.",
        "err_weight_first": "Эхлээд жинг, дараа нь эх сурвалжийг оруулна уу.",
        "no_serial": "Серийн дугаар байхгүй / тодорхойгүй",
        "no_serial_info": "Батарейг MCBI ID, QR кодоор нь танина. Серийн дугаар зохиож үүсгэхгүй.",
        "serial_missing": "Байхгүй / тодорхойгүй",
        "factory_code": "Үйлдвэрийн код (заавал биш)",
        "factory_code_info": "Батарей дээр дарсан эсвэл хэвлэсэн, серийн дугаар мөн эсэх нь тодорхойгүй код.",
        "dash_no_weight": "Жин нь тодорхойгүй {n} батарей нийт жинд ороогүй.",
        "tab_register": "Бүртгэх",
        "tab_epr": "EPR тайлан",
        "tab_org": "Байгууллага бүртгүүлэх",
        "tab_admin": "Админ",
        "tab_dash": "Хяналтын самбар",
        "dash_title": "Туршилтын хяналтын самбар",
        "dash_intro": "Бүртгэгдсэн бүх батарейн нэгдсэн тоо. Олон нийтэд зөвхөн тоо харагдана, компанийн нэр, серийн дугаар харагдахгүй.",
        "btn_dash": "Шинэчлэх",
        "btn_add_new": "+ Батарей бүртгэх",
        "dash_mine_title": "Манай сүүлд бүртгэсэн батарей",
        "dash_mine_note": "Энэ жагсаалтыг зөвхөн та харна.",
        "dash_mine_empty": "Танай байгууллага батарей хараахан бүртгээгүй байна.",
        "dash_mine_signin": "Нэвтэрвэл байгууллагынхаа батарейг энд харна.",
        "th_battery": "Батарей",
        "th_energy": "Эрчим хүч",
        "th_registered": "Бүртгэсэн",
        "th_status": "Төлөв",
        "dash_total": "Бүртгэгдсэн батарей",
        "dash_sold": "Зарагдсан батарей",
        "dash_in_stock": "Нөөцөд байгаа, зарагдаагүй",
        "dash_returned": "Буцаж ирсэн хуучин батарей",
        "dash_orgs": "Зөвшөөрөгдсөн байгууллага",
        "dash_energy": "Нийт эрчим хүч",
        "dash_weight": "Нийт жин",
        "dash_by_category": "Ангиллаар",
        "dash_by_status": "Амьдралын мөчлөгийн төлвөөр",
        "dash_by_chemistry": "Химийн төрлөөр",
        "dash_by_month": "Сар бүрийн бүртгэл (сүүлийн 12 сар)",
        "dash_empty": "Одоогоор батарей бүртгэгдээгүй байна.",
        "dash_updated": "Шинэчилсэн: {time} ({tz} цагаар)",
        "footer": "Монголын тойрог батарейн санаачилга · Туршилтын хувилбар",

        "signin_hint": "Батарей бүртгэх, EPR тайлан өгөхийн тулд зөвшөөрөгдсөн байгууллагынхаа бүртгэлээр нэвтэрнэ үү.",
        "acct_email": "Байгууллагын имэйл",
        "acct_password": "Нууц үг",
        "btn_signin": "Нэвтрэх",
        "btn_signout": "Гарах",
        "btn_open_signin": "Нэвтрэх",
        "err_login_empty": "Байгууллагын имэйл болон нууц үгээ оруулна уу.",
        "no_account": "Бүртгэлгүй юу? Эхлээд байгууллагаа бүртгүүлнэ үү:",
        "btn_go_signup": "Байгууллага бүртгүүлэх →",
        "signed_in_as": "Нэвтэрсэн: **{name}** · {kind}",
        "err_sign_in": "Эхлээд нэвтэрнэ үү (баруун дээд булан дахь Нэвтрэх товч).",

        "find_title": "Батарей хайх",
        "find_intro": "Батарейн ID-г оруулах эсвэл QR кодыг уншуулна уу.",
        "battery_id": "Батарейн ID",
        "btn_find": "Хайх",
        "public_link": "Нийтийн холбоос",
        "public_link_info": "Хуулж аваад бүртгэлийг хуваалцана уу",
        "lookup_empty": "Батарейн ID-г оруулах эсвэл батарей дээрх QR кодыг утсаараа уншуулна уу.",
        "lookup_notfound": "Энэ ID-тай батарей олдсонгүй. ID-г дахин шалгана уу.",

        "pp_eyebrow": "БАТАРЕЙН ПАСПОРТ",
        "battery_word": "батарей",
        "lifecycle": "Амьдралын мөчлөг",
        "registered": "Бүртгэсэн",
        "public_note": "Нийтэд харагдах: ангилал, химийн төрөл, төлөв, энерги, нүүрстөрөгчийн ул мөр, дахин боловсруулсан материалын хувь. Компани, жин, серийн дугаарыг эрхтэй хүн л харна.",
        "qr_alt": "QR код",
        "life_1": "Шинэ · ашиглалтад",
        "life_2": "Дахин ашиглалт / хоёр дахь амьдрал",
        "life_3": "Цуглуулалт ба дахин боловсруулалт",
        "waste_title": "Энгийн хогтой хамт хаяж болохгүй",
        "waste_text": "Ашиглалтаас гарсан батарейг цуглуулах цэгт хүлээлгэн өгнө.",
        "energy_word": "Энерги",
        "passport_word": "Батарейн паспорт",
        "passport_yes": "Шаардлагатай (ЕХ, 2027 оны 2-р сарын 18-наас)",
        "passport_no": "Шаардлагагүй",
        "passport_unknown": "Багтаамжаас хамаарна (2 кВт·цагаас дээш бол шаардлагатай)",
        "carbon_word": "Нүүрстөрөгчийн ул мөр",
        "recycled_word": "Дахин боловсруулсан материал",
        "json_word": "Машин уншихуйц бүртгэл (JSON)",

        "success_title": "Батарей амжилттай бүртгэгдлээ",
        "success_text": "QR кодыг хэвлээд батарейн их бие дээр наана уу.",
        "battery_id_caps": "БАТАРЕЙН ID",
        "company": "Компани",
        "serial": "Серийн дугаар",
        "model": "Загвар",
        "batch": "Багц",
        "weight_word": "Жин",
        "voltage_word": "Хүчдэл",
        "kg": "кг",
        "made": "Үйлдвэрлэсэн",
        "level": "Түвшин",
        "private_note": "Компани, жин, серийн дугаарыг эрхтэй хүн л харна. QR уншуулсан хүн зөвхөн нийтийн мэдээллийг харна.",

        "org_title": "Байгууллагын бүртгэл",
        "org_intro": "Бүртгэл бүрийг MCBI-ийн админ хянаж зөвшөөрөх бөгөөд туршилтын дэлгүүрийг ажлын нэг өдөрт багтаан хянана.",
        "org_name": "Байгууллагын нэр",
        "org_email": "Байгууллагын имэйл",
        "org_password_new": "Нууц үг (12+ тэмдэгт)",
        "org_kind": "Байгууллагын төрөл",
        "org_country": "Улс",
        "org_id_scheme": "Компанийн дугаарын төрөл (сонголтоор)",
        "org_id_value": "Компанийн дугаар (сонголтоор)",
        "org_id_info": "EORI, ЕХ-ны НӨАТ-ын дугаар, LEI эсвэл улсын бүртгэлийн дугаар. Батарейн паспортад таны байгууллагыг энэ дугаараар таних болно.",
        "err_operator_id": "Компанийн дугаар {scheme} хэлбэрт тохирохгүй байна. Зай авалгүй, зөвхөн том үсэг, тоо ашиглана уу.",
        "err_org_id_missing": "Компанийн дугаараа оруулах эсвэл дугаарын төрлийг арилгана уу.",
        "result": "Үр дүн",
        "btn_org_submit": "Байгууллага бүртгүүлэх",
        "org_accept": "Би байгууллагынхаа нэрийн өмнөөс үйлчилгээний нөхцөл болон нууцлалын бодлогыг зөвшөөрч байна",
        "org_legal_links": 'Бүртгүүлэхийн өмнө <a href="/terms?lang=mn" target="_blank" rel="noopener">үйлчилгээний нөхцөл</a> болон <a href="/privacy?lang=mn" target="_blank" rel="noopener">нууцлалын бодлогыг</a> уншина уу.',
        "footer_links": "[Нууцлалын бодлого](/privacy?lang=mn) · [Үйлчилгээний нөхцөл](/terms?lang=mn) · [Хууль ёсны мэдээлэл](/impressum?lang=mn)",

        "reg_title": "Батарей бүртгэх",
        "reg_intro": "Бүртгэл бүр өвөрмөц ID, QR код, нийтийн холбоос авна.",
        "step1": "Үндсэн мэдээлэл",
        "step2": "Таних мэдээлэл",
        "step3": "Үйлдвэрлэл",
        "step4": "Баталгаажуулах",
        "company_note": "Компани нь таны нэвтэрсэн байгууллагын нэрээр автоматаар бүртгэгдэнэ.",
        "category": "Ангилал",
        "chemistry": "Химийн төрөл",
        "weight_kg": "Жин, кг",
        "capacity": "Багтаамж",
        "unit": "Нэгж",
        "voltage": "Нэрлэсэн хүчдэл, В",
        "voltage_info": "Багтаамж Ah-аар бол заавал",
        "reg_level": "Бүртгэлийн түвшин",
        "level_hint_none": "Эхлээд бүртгэлийн түвшнээ сонгоно уу. Доорх талбарууд түүнээс хамаарна.",
        "level_hint_SKU": "**Загвараар** — нэг загварыг бүхэлд нь бүртгэнэ. Загварын дугаар заавал.",
        "level_hint_Batch": "**Багцаар** — нэг үйлдвэрлэлийн багцыг бүртгэнэ. Багцын дугаар заавал, загвар нь сонголтоор.",
        "level_hint_Unit": "**Ширхэгээр** — нэг ширхэг батарейг бүртгэнэ. Серийн дугаар байвал бичнэ, загвар болон багц заавал биш.",
        "id_model": "Загвар / SKU",
        "id_batch": "Багцын дугаар",
        "id_serial": "Серийн дугаар",
        "optional_suffix": " (сонголтоор)",
        "country": "Үйлдвэрлэсэн улс",
        "country_ph": "ж: Чех, Хятад, Өмнөд Солонгос",
        "mfg_date": "Үйлдвэрлэсэн сар",
        "mfg_date_info": "ОООО-СС хэлбэрээр. Ашиглалтад байгаа, хаягдал батарейд хоосон байж болно",
        "lifecycle_status": "Амьдралын мөчлөг",
        "passport_acc": "Паспортын мэдээлэл (сонголтоор)",
        "carbon": "Нүүрстөрөгчийн ул мөр, кг CO₂e/кВт·цаг",
        "recycled": "Дахин боловсруулсан материал, %",
        "soh": "Эрүүл мэндийн төлөв (SoH), %",
        "mfr_address": "Үйлдвэрлэгчийн хаяг",
        "btn_register": "Батарей бүртгэх",
        "btn_clear": "Цэвэрлэх",
        "btn_download_qr": "QR шошго татах (PNG)",
        "btn_register_another": "Дараагийн батарей бүртгэх",

        "bulk_title": "Олон батарей нэг дор бүртгэх (CSV)",
        "bulk_intro": "Загвар файлыг татаж, жишээ мөрийг солиод нэг мөрөнд нэг батарей бичнэ (хамгийн ихдээ {max} мөр). Дараа нь файлаа оруулна. Бүх мөрийг эхлээд шалгана, нэг мөр алдаатай бол юу ч хадгалагдахгүй. Шинэ ID-нууд болон батарей бүрийн QR зурагтай ZIP файл авна.",
        "btn_template": "CSV загвар татах",
        "bulk_file": "CSV файл",
        "btn_bulk": "CSV-ээс бүгдийг бүртгэх",
        "bulk_result": "Үр дүн",
        "bulk_zip": "Үр дүн ба QR шошгууд (ZIP)",
        "btn_export_mine": "Миний батарейнууд (CSV татах)",
        "file_word": "Файл",
        "err_no_file": "Эхлээд CSV файлаа сонгоно уу.",
        "err_csv_read": "Файлыг уншиж чадсангүй. CSV (UTF-8) хэлбэрээр хадгална уу.",
        "err_csv_empty": "Файлд өгөгдлийн мөр алга.",
        "err_csv_cols": "Дутуу багана: {cols}.",
        "err_csv_too_many": "Мөр хэт их байна ({n}). Дээд хязгаар {max}.",
        "msg_csv_errors": "Юу ч хадгалагдсангүй. Дараах мөрүүдийг засаад дахин оруулна уу:",
        "msg_csv_row": "{n}-р мөр: {msg}",
        "msg_csv_done": "{n} батарей бүртгэгдлээ. Доорх ZIP файлыг татаж аваарай.",

        "epr_title": "EPR тайлан: зах зээлд нийлүүлсэн батарей",
        "epr_intro": "Байгууллага жил бүр зах зээлд хэдэн батарей нийлүүлснээ тайлагнана. Нэг жил, нэг ангилалд дахин хадгалбал өмнөх тоог солино.",
        "epr_year": "Он",
        "epr_units": "Зах зээлд нийлүүлсэн ширхэг",
        "epr_weight": "Нийт жин, кг",
        "btn_save_report": "Тайлан хадгалах",
        "btn_show_reports": "Миний тайлангууд",
        "msg_report_saved": "Хадгалагдлаа: {year} · {category}: {units} ширхэг, {weight} кг.",
        "msg_no_reports": "Тайлан алга.",
        "th_year": "Он",
        "th_category": "Ангилал",
        "th_units": "Ширхэг",
        "th_weight": "Жин, кг",
        "th_orgs": "Байгууллага",
        "th_total": "Нийт",
        "err_year": "Он 2020-оос 2100 хооронд байна.",
        "err_int": "{label}: 0 ба түүнээс их бүхэл тоо оруулна уу.",

        "admin_title": "Админ",
        "admin_intro": "Түлхүүрээ бусадтай хуваалцах, нийтийн компьютер дээр үлдээхгүй байгаарай.",
        "admin_key": "Админ түлхүүр",
        "recent_regs": "Сүүлийн бүртгэлүүд",
        "btn_show_regs": "Бүртгэлүүдийг харах",
        "btn_admin_lock": "Админаас гарах (түлхүүр арилгах)",
        "btn_export_all": "Бүх батарейг CSV-ээр татах",
        "btn_market": "Зах зээлийн нэгтгэл (EPR)",
        "market_summary": "Зах зээлийн нэгтгэл",
        "org_section": "### Байгууллагын хүсэлт зөвшөөрөх",
        "organizations": "Байгууллагууд",
        "btn_show_orgs": "Байгууллагуудыг харах",
        "approve_id": "Зөвшөөрөх байгууллагын ID",
        "approve_result": "Зөвшөөрлийн үр дүн",
        "btn_approve": "Байгууллага зөвшөөрөх",
        "btn_private": "Бүрэн мэдээлэл",
        "btn_history": "Түүх",
        "private_record": "Бүрэн мэдээлэл",
        "history": "Бүртгэл ба төлөвийн түүх",
        "status_title": "Төлөв өөрчлөх",
        "new_status": "Шинэ төлөв",
        "reason": "Шалтгаан",
        "btn_update_status": "Төлөв шинэчлэх",
        "edit_title": "Бүртгэл засах",
        "edit_note": "Алдаатай бичсэн талбарыг засна. Хуучин утга түүхэнд хадгалагдана. Сонголтоор бөглөдөг талбарыг арилгахын тулд утгыг хоосон үлдээнэ.",
        "edit_field": "Засах талбар",
        "edit_value": "Зөв утга",
        "edit_reason_ph": "Жишээ нь: Багтаамжийг буруу бичсэн",
        "btn_save_edit": "Засвар хадгалах",

        "err_too_many": "Хэт олон буруу оролдлого. 15 минутын дараа дахин оролдоно уу.",
        "err_admin_key": "Админ түлхүүр хоосон эсвэл буруу байна.",
        "err_email": "Имэйл хаягаа шалгана уу.",
        "err_password_short": "Нууц үг хамгийн багадаа 12 тэмдэгттэй байна.",
        "err_org_exists": "Энэ имэйлээр байгууллага бүртгэлтэй байна.",
        "err_accept_terms": "Бүртгүүлэхийн тулд үйлчилгээний нөхцөл болон нууцлалын бодлогыг зөвшөөрнө үү.",
        "msg_org_submitted": "Хүсэлт илгээгдлээ. MCBI админ зөвшөөрсний дараа батарей бүртгэх боломжтой.",
        "err_login": "Байгууллагын имэйл эсвэл нууц үг буруу.",
        "err_not_approved": "Байгууллагын бүртгэлийг админ хараахан зөвшөөрөөгүй байна.",
        "err_select_kind": "Байгууллагын төрлөө сонгоно уу.",
        "msg_no_orgs": "Байгууллага алга.",
        "org_approved_word": "Зөвшөөрсөн",
        "org_pending_word": "Хүлээгдэж буй",
        "err_org_id": "Байгууллагын ID тоо байх ёстой.",
        "err_org_missing": "Байгууллага олдсонгүй.",
        "msg_org_approved": "{name} байгууллагыг зөвшөөрлөө.",
        "err_required": "{label}: заавал бөглөнө.",
        "err_positive": "{label}: 0-ээс их тоо оруулна уу.",
        "err_range": "{label}: {lo}-оос {hi} хооронд байна.",
        "err_too_long": "{label} хэт урт байна (хамгийн ихдээ {n} тэмдэгт).",
        "err_select_main": "Ангилал, химийн төрөл, бүртгэлийн түвшнээ сонгоно уу.",
        "err_select_status": "Төлөв болон багтаамжийн нэгжээ сонгоно уу.",
        "err_voltage_required": "Багтаамж Ah-аар бол нэрлэсэн хүчдэл заавал.",
        "err_date": "Огноог ОООО-СС хэлбэрээр бичнэ үү, жишээ нь 2026-09.",
        "err_need_model": "Загвараар бүртгэхэд загварын дугаар заавал.",
        "err_need_batch": "Багцаар бүртгэхэд багцын дугаар заавал.",
        "err_duplicate_serial": "{serial} серийн дугаартай батарейг танай байгууллага аль хэдийн бүртгэсэн байна (Батарейн ID {id}).",
        "err_csv_dup_in_file": "{n}-р мөр: {serial} серийн дугаар энэ файлд нэгээс олон удаа орсон байна.",
        "err_enter_id": "Батарейн ID оруулна уу.",
        "err_battery_missing": "Энэ ID-тай батарей олдсонгүй.",
        "msg_no_batteries": "Бүртгэл алга байна.",
        "list_header": "Нийт бүртгэсэн: {total}. Сүүлийн {n}:",
        "err_status_inputs": "Батарейн ID болон шинэ төлөвөө сонгоно уу.",
        "msg_status_same": "Төлөв аль хэдийн ийм байна, өөрчлөлт хийгдээгүй.",
        "msg_status_updated": "Төлөв шинэчлэгдлээ: {old} → {new}.",
        "msg_no_history": "Энэ ID-д түүх алга.",
        "err_select_field": "Засах талбараа сонгоно уу.",
        "err_allowed": "{field}: зөвшөөрөгдсөн утгууд: {values}.",
        "err_number": "{field}: тоо оруулна уу.",
        "msg_no_change": "Өөрчлөлт алга: шинэ утга одоогийнхтой ижил.",
        "msg_edited": "Засагдлаа {column}: {old} → {new}.",
        "ev_registered": "бүртгэсэн",
        "ev_status_changed": "төлөв өөрчилсөн",
        "ev_edited": "засвар",
    },
}

CATEGORY_NAMES = {
    "en": {
        "SLI": "Starting, lighting and ignition (SLI)",
        "EV": "Electric vehicle (EV)",
        "LMT": "Light means of transport (LMT)",
        "Stationary": "Stationary storage",
        "Industrial": "Industrial",
        "Consumer": "Portable / consumer",
    },
    "mn": {
        "SLI": "Асаагуурын батарей (SLI)",
        "EV": "Цахилгаан тээврийн хэрэгслийн (EV)",
        "LMT": "Хөнгөн тээврийн (LMT)",
        "Stationary": "Суурин хадгалалтын",
        "Industrial": "Үйлдвэрийн",
        "Consumer": "Зөөврийн / өргөн хэрэглээний",
    },
}
CHEMISTRY_NAMES = {
    "en": {"Lead-acid": "Lead-acid", "Other": "Other"},
    "mn": {"Lead-acid": "Хар тугалга-хүчил", "Other": "Бусад"},
}
STATUS_NAMES = {
    "en": {
        "original": "Original",
        "in_use": "In use",
        "repurposed": "Repurposed",
        "re-used": "Re-used",
        "remanufactured": "Remanufactured",
        "waste": "Waste",
    },
    "mn": {
        "original": "Шинэ",
        "in_use": "Ашиглалтад байгаа",
        "repurposed": "Өөр зориулалтад шилжүүлсэн",
        "re-used": "Дахин ашигласан",
        "remanufactured": "Дахин үйлдвэрлэсэн",
        "waste": "Хаягдал",
    },
}
WEIGHT_SOURCE_NAMES = {
    "en": {"measured": "Measured", "manufacturer": "From the manufacturer",
           "estimated": "Estimated", "unknown": "Unknown"},
    "mn": {"measured": "Бодитоор хэмжсэн", "manufacturer": "Үйлдвэрлэгчийн мэдээллээр",
           "estimated": "Ойролцоолсон", "unknown": "Тодорхойгүй"},
}
BUYER_TYPE_NAMES = {
    "en": {"individual": "Individual", "organization": "Organization"},
    "mn": {"individual": "Хувь хүн", "organization": "Байгууллага"},
}
RETURN_TERMS_NAMES = {
    "en": {"offered": "Offered", "not_offered": "Not offered",
           "deposit": "With deposit"},
    "mn": {"offered": "Буцаан авна", "not_offered": "Авахгүй",
           "deposit": "Барьцаатай"},
}
RETURNED_TO_NAMES = {
    "en": {"recycler": "Recycler", "collector": "Collector"},
    "mn": {"recycler": "Дахин боловсруулагч", "collector": "Цуглуулагч"},
}
RETURNED_BATTERY_NAMES = {
    "en": {"exchange": "Old battery the buyer brought in", "self": "This battery itself"},
    "mn": {"exchange": "Худалдан авагчийн авчирсан хуучин батарей",
           "self": "Энэ батарей өөрөө"},
}
# Columns whose stored codes are shown by name
CODE_NAMES = {
    "weight_source": WEIGHT_SOURCE_NAMES, "buyer_type": BUYER_TYPE_NAMES,
    "return_terms": RETURN_TERMS_NAMES, "returned_to": RETURNED_TO_NAMES,
    "returned_battery": RETURNED_BATTERY_NAMES,
}
LEVEL_NAMES = {
    "en": {"SKU": "Model (SKU)", "Batch": "Batch", "Unit": "Individual unit"},
    "mn": {"SKU": "Загвараар (SKU)", "Batch": "Багцаар", "Unit": "Ширхэгээр"},
}
KIND_NAMES = {
    "en": {
        "manufacturer": "Manufacturer",
        "importer": "Importer",
        "retailer": "Retailer / distributor",
        "recycler": "Recycler",
        "repurposer": "Repurposer / second-life operator",
        "other": "Other",
    },
    "mn": {
        "manufacturer": "Үйлдвэрлэгч",
        "importer": "Импортлогч",
        "retailer": "Дэлгүүр / борлуулагч",
        "recycler": "Дахин боловсруулагч",
        "repurposer": "Дахин ашиглагч (хоёр дахь амьдрал)",
        "other": "Бусад",
    },
}

# Labels of every battery column, per language (used in the admin views,
# the correction form and the CSV).
FIELD_LABELS = {
    "id": {"en": "Battery ID", "mn": "Батарейн ID"},
    "company": {"en": "Company", "mn": "Компани"},
    "category": {"en": "Category", "mn": "Ангилал"},
    "chemistry": {"en": "Chemistry", "mn": "Химийн төрөл"},
    "weight": {"en": "Weight (kg)", "mn": "Жин (кг)"},
    "capacity": {"en": "Capacity", "mn": "Багтаамж"},
    "capacity_unit": {"en": "Capacity unit", "mn": "Багтаамжийн нэгж"},
    "voltage": {"en": "Nominal voltage (V)", "mn": "Нэрлэсэн хүчдэл (В)"},
    "capacity_kwh": {"en": "Energy (kWh)", "mn": "Энерги (кВт·цаг)"},
    "granularity": {"en": "Registration level", "mn": "Бүртгэлийн түвшин"},
    "model_id": {"en": "Model / SKU", "mn": "Загвар / SKU"},
    "batch_number": {"en": "Batch number", "mn": "Багцын дугаар"},
    "serial_number": {"en": "Serial number", "mn": "Серийн дугаар"},
    "country": {"en": "Country of manufacture", "mn": "Үйлдвэрлэсэн улс"},
    "manufacture_date": {"en": "Manufacturing date", "mn": "Үйлдвэрлэсэн огноо"},
    "status": {"en": "Lifecycle status", "mn": "Амьдралын мөчлөг"},
    "carbon_footprint": {"en": "Carbon footprint (kg CO₂e/kWh)", "mn": "Нүүрстөрөгчийн ул мөр (кг CO₂e/кВт·цаг)"},
    "recycled_content_pct": {"en": "Recycled content (%)", "mn": "Дахин боловсруулсан материал (%)"},
    "state_of_health_pct": {"en": "State of health (%)", "mn": "Эрүүл мэндийн төлөв SoH (%)"},
    "manufacturer_address": {"en": "Manufacturer address", "mn": "Үйлдвэрлэгчийн хаяг"},
    "name": {"en": "Name", "mn": "Нэр"},
    "brand": {"en": "Brand", "mn": "Брэнд"},
    "ean": {"en": "Product barcode (EAN)", "mn": "Бүтээгдэхүүний баркод (EAN)"},
    "quantity": {"en": "Number of batteries", "mn": "Батарейн тоо ширхэг"},
    "factory_code": {"en": "Factory code", "mn": "Үйлдвэрийн код"},
    "weight_source": {"en": "Source of the weight", "mn": "Жингийн эх сурвалж"},
    "sold_on": {"en": "Sale date", "mn": "Зарсан огноо"},
    "shop": {"en": "Shop", "mn": "Дэлгүүр"},
    "buyer_type": {"en": "Buyer type", "mn": "Худалдан авагчийн төрөл"},
    "return_terms": {"en": "Take-back of the old battery", "mn": "Хуучин батарейг буцаан авах нөхцөл"},
    "returned_on": {"en": "Return date", "mn": "Буцаж ирсэн огноо"},
    "returned_to": {"en": "Handed to", "mn": "Хэнд хүлээлгэн өгсөн"},
    "returned_battery": {"en": "Which battery came back?", "mn": "Аль батарей буцаж ирсэн бэ?"},
    "passport_required": {"en": "Battery passport required", "mn": "Батарейн паспорт шаардлагатай эсэх"},
    "registered_at": {"en": "Registered", "mn": "Бүртгэсэн"},
}
# Order of the fields in the admin "full record" view
ADMIN_ORDER = (
    "id", "company", "category", "chemistry", "weight", "capacity",
    "capacity_unit", "voltage", "capacity_kwh", "passport_required",
    "granularity", "model_id", "batch_number", "serial_number", "country",
    "manufacture_date", "status", "carbon_footprint", "recycled_content_pct",
    "state_of_health_pct", "manufacturer_address",
    "name", "brand", "ean", "quantity", *SALE_COLUMNS, "registered_at",
)
# Fields an admin may correct after registration
EDITABLE_COLUMNS = (
    "company", "category", "chemistry", "weight", "capacity",
    "capacity_unit", "voltage", "granularity", "model_id", "batch_number",
    "serial_number", "country", "manufacture_date", "carbon_footprint",
    "recycled_content_pct", "state_of_health_pct", "manufacturer_address",
    "name", "brand", "ean", "quantity",
    "factory_code", "weight_source",
    # the shop is always taken from the signed-in organization
    *(c for c in SALE_COLUMNS if c != "shop"),
)
# What an organization may correct on its own batteries. The status, the
# registered organization and the registration level stay with the admin.
ORG_EDITABLE = tuple(c for c in EDITABLE_COLUMNS
                     if c not in ("company", "granularity"))
EVENT_KEYS = {
    "registered": "ev_registered",
    "status_changed": "ev_status_changed",
    "edited": "ev_edited",
    "soh_tested": "ev_soh_tested",
    "offered_second_life": "ev_offered",
    "offer_withdrawn": "ev_withdrawn",
    "sold": "ev_sold",
    "old_returned": "ev_old_returned",
    "status_requested": "ev_status_requested",
    "status_request_rejected": "ev_status_request_rejected",
}


def t(lang, key, **kw):
    """Look up a piece of text in the chosen language (English if missing)."""
    table = TEXT.get(lang) or TEXT[DEFAULT_LANG]
    value = table[key] if key in table else TEXT["en"][key]
    if kw and isinstance(value, str):
        return value.format(**kw)
    return value


def category_name(lang, code):
    return CATEGORY_NAMES.get(lang, CATEGORY_NAMES["en"]).get(code, code)


def chemistry_name(lang, code):
    return CHEMISTRY_NAMES.get(lang, CHEMISTRY_NAMES["en"]).get(code, code)


def status_name(lang, code):
    return STATUS_NAMES.get(lang, STATUS_NAMES["en"]).get(code, code)


def level_name(lang, code):
    return LEVEL_NAMES.get(lang, LEVEL_NAMES["en"]).get(code, code)


def kind_name(lang, code):
    return KIND_NAMES.get(lang, KIND_NAMES["en"]).get(code, code or "—")


def field_label(lang, column):
    return FIELD_LABELS[column].get(lang, FIELD_LABELS[column]["en"])


def category_choices(lang):
    return [(category_name(lang, c), c) for c in CATEGORIES]


def chemistry_choices(lang):
    return [(chemistry_name(lang, c), c) for c in CHEMISTRIES]


def status_choices(lang):
    return [(status_name(lang, s), s) for s in STATUSES]


def weight_source_name(lang, code):
    return WEIGHT_SOURCE_NAMES[lang].get(code, code)


def weight_source_choices(lang):
    return [(weight_source_name(lang, c), c) for c in WEIGHT_SOURCES]


def code_name(lang, column, code):
    """A stored code by name; every other value stays as it is."""
    return CODE_NAMES[column][lang].get(code, code) if column in CODE_NAMES else code


def code_choices(column, empty=False):
    """Choices for a list; empty adds a line that undoes a choice."""
    return lambda lang: ([("—", "")] if empty else []) + [
        (name, code) for code, name in CODE_NAMES[column][lang].items()]


def label_of(column, mark=""):
    return lambda lang: field_label(lang, column) + mark


def level_choices(lang):
    return [(level_name(lang, v), v) for v in LEVELS]


def kind_choices(lang):
    return [(kind_name(lang, k), k) for k in ORG_KINDS]


def field_choices(lang):
    return [(field_label(lang, c), c) for c in EDITABLE_COLUMNS]


def detect_lang(request):
    """?lang=mn / ?lang=en wins; otherwise follow the browser language."""
    if request is None:
        return DEFAULT_LANG
    try:
        asked = dict(request.query_params).get("lang", "").strip().lower()
        if asked in TEXT:
            return asked
        header = (request.headers.get("accept-language") or "").lower()
        first = header.split(",")[0].strip()
        if first.startswith("mn"):
            return "mn"
    except Exception:
        pass
    return DEFAULT_LANG


def local_time(value):
    """Show a stored timestamp in local time (LOCAL_TIMEZONE)."""
    if value is None:
        return "—"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(LOCAL_TZ).strftime("%Y-%m-%d %H:%M")


# ======================================================================
# SIGN-IN, ADMIN KEY AND ATTEMPT LIMITING
# ======================================================================

FAILED_LOGINS = defaultdict(list)   # kept in memory; resets on restart
MAX_ATTEMPTS = 5
LOCK_SECONDS = 15 * 60


class AuthError(Exception):
    """code: 'locked', 'login', 'pending' or 'admin'."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


class InputError(Exception):
    """A user-facing validation message (already translated). errors maps the
    field names to their messages when more than one field was checked."""

    def __init__(self, message, errors=None):
        super().__init__(message)
        self.errors = errors or {}


def login_locked(key):
    now = time.time()
    FAILED_LOGINS[key] = [x for x in FAILED_LOGINS[key] if now - x < LOCK_SECONDS]
    return len(FAILED_LOGINS[key]) >= MAX_ATTEMPTS


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), 310000)
    return salt + ":" + digest.hex()


def password_matches(password, stored):
    try:
        salt, digest = stored.split(":", 1)
        return hmac.compare_digest(hash_password(password, salt).split(":", 1)[1], digest)
    except (ValueError, AttributeError):
        return False


def check_admin(key):
    """Raises AuthError unless the admin key is right (and not locked out)."""
    if login_locked("__admin__"):
        raise AuthError("locked")
    # ADMIN_KEY is the admin's own key. REGISTRATION_KEY is still accepted
    # only when ADMIN_KEY is not set, so older setups keep working.
    expected = os.getenv("ADMIN_KEY") or os.getenv("REGISTRATION_KEY")
    if not expected or not hmac.compare_digest((key or "").encode("utf-8"), expected.encode("utf-8")):
        FAILED_LOGINS["__admin__"].append(time.time())
        raise AuthError("admin")


def verify_org(email, password):
    """Check an organization login; returns {'id','name','kind'} or raises."""
    email = (email or "").strip().lower()
    if login_locked(email):
        raise AuthError("locked")
    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id,name,password_hash,approved,kind FROM organizations WHERE email=%s",
                (email,)
            )
            record = cur.fetchone()
    if not record or not password_matches(password or "", record[2]):
        FAILED_LOGINS[email].append(time.time())
        raise AuthError("login")
    FAILED_LOGINS.pop(email, None)
    if not record[3]:
        raise AuthError("pending")
    return {"id": record[0], "name": record[1], "kind": record[4] or "other"}


def auth_message(code, lang):
    return t(lang, {
        "locked": "err_too_many", "login": "err_login",
        "pending": "err_not_approved", "admin": "err_admin_key",
    }[code])


def require_admin_key(key, lang):
    try:
        check_admin(key)
    except AuthError as error:
        raise gr.Error(auth_message(error.code, lang))


def require_session(session, lang):
    """The signed-in organization, re-checked against the database."""
    if not session:
        raise gr.Error(t(lang, "err_sign_in"))
    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT name,kind,approved FROM organizations WHERE id=%s", (session["id"],))
            row = cur.fetchone()
    if not row or not row[2]:
        raise gr.Error(t(lang, "err_not_approved"))
    return {"id": session["id"], "name": row[0], "kind": row[1] or "other"}


# ======================================================================
# VALIDATION (shared by the form, the CSV upload and the admin correction)
# ======================================================================

def parse_number(raw, label, lang, *, positive=False, minimum=None,
                 maximum=None, optional=False):
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if optional:
            return None
        raise InputError(t(lang, "err_required", label=label))
    if isinstance(raw, str):
        try:
            value = float(raw.strip().replace(",", "."))
        except ValueError:
            raise InputError(t(lang, "err_number", field=label))
    elif isinstance(raw, (int, float)) and not isinstance(raw, bool):
        value = float(raw)
    else:
        raise InputError(t(lang, "err_number", field=label))
    if not math.isfinite(value):
        raise InputError(t(lang, "err_number", field=label))
    if positive and value <= 0:
        raise InputError(t(lang, "err_positive", label=label))
    if (minimum is not None and value < minimum) or (
            maximum is not None and value > maximum):
        raise InputError(t(lang, "err_range", label=label,
                           lo=fmt_number(minimum if minimum is not None else 0),
                           hi=fmt_number(maximum)))
    return value


# column -> rules for numeric columns
NUMERIC_RULES = {
    "weight": dict(positive=True, maximum=100000),
    "capacity": dict(positive=True, maximum=100000000),
    "voltage": dict(positive=True, maximum=2000, optional=True),
    "carbon_footprint": dict(minimum=0, maximum=10000, optional=True),
    "recycled_content_pct": dict(minimum=0, maximum=100, optional=True),
    "state_of_health_pct": dict(minimum=0, maximum=100, optional=True),
}
TEXT_LIMITS = {
    "company": 200, "country": 100, "model_id": 100, "batch_number": 100,
    "serial_number": 100, "manufacturer_address": 300,
    "name": 150, "brand": 100, "factory_code": 100,
}
DATE_PATTERN = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
DAY_PATTERN = re.compile(r"\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])")


def clean_text(raw, column, lang, *, required=False):
    value = (raw or "").strip() if isinstance(raw, str) or raw is None else str(raw).strip()
    label = field_label(lang, column)
    if required and not value:
        raise InputError(t(lang, "err_required", label=label))
    if len(value) > TEXT_LIMITS.get(column, 200):
        raise InputError(t(lang, "err_too_long", label=label, n=TEXT_LIMITS.get(column, 200)))
    return value


def clean_ean(raw, lang):
    """EAN-8, UPC-12, EAN-13 or GTIN-14 with a correct check digit, or None."""
    value = re.sub(r"[\s-]", "", str(raw or ""))
    if not value:
        return None
    if not re.fullmatch(r"[0-9]{8}|[0-9]{12,14}", value):
        raise InputError(t(lang, "err_ean"))
    total = sum(int(digit) * (3 if place % 2 == 0 else 1)
                for place, digit in enumerate(reversed(value[:-1])))
    if (10 - total % 10) % 10 != int(value[-1]):
        raise InputError(t(lang, "err_ean"))
    return value


# What people write when there is no serial number. Stored as it is, such a
# word would look like a real serial number and block the next battery.
NOT_A_SERIAL = {"-", "--", "?", "n/a", "na", "none", "no", "unknown", "missing",
                "no serial", "no serial number", "байхгүй", "тодорхойгүй", "үгүй",
                "není", "neznámé"}


def clean_serial(raw, lang):
    value = clean_text(raw, "serial_number", lang)
    return "" if value.lower().strip(" .") in NOT_A_SERIAL else value


def clean_quantity(raw, lang):
    """How many batteries a model or batch record covers, or None."""
    try:
        value = parse_number(raw, field_label(lang, "quantity"), lang,
                             minimum=1, maximum=10_000_000, optional=True)
    except InputError:
        raise InputError(t(lang, "err_quantity"))
    if value is None:
        return None
    if value != int(value):
        raise InputError(t(lang, "err_quantity"))
    return int(value)


def shop_today():
    """Today for the shop: Ulaanbaatar is hours ahead of the server's zone."""
    return max(datetime.now(SHOP_TZ).date(), datetime.now(LOCAL_TZ).date())


def clean_day(raw, column, lang):
    """A past or present day as YYYY-MM-DD, or None when empty."""
    value = str(raw or "").strip()
    if not value:
        return None
    try:
        if not DAY_PATTERN.fullmatch(value):
            raise ValueError
        if datetime.strptime(value, "%Y-%m-%d").date() > shop_today():
            raise ValueError
    except ValueError:
        raise InputError(t(lang, "err_day", label=field_label(lang, column)))
    return value


def clean_sale(data, lang):
    """The sale and take-back fields as (values, {field: message}). The shop
    is never read from here; it comes from the signed-in organization."""
    values, errors = {}, {}
    for column in ("sold_on", "returned_on"):
        try:
            values[column] = clean_day(data.get(column), column, lang)
        except InputError as error:
            values[column], errors[column] = None, str(error)
    for column, options in (("buyer_type", BUYER_TYPES), ("return_terms", RETURN_TERMS),
                            ("returned_to", RETURNED_TO),
                            ("returned_battery", RETURNED_BATTERY)):
        values[column] = data.get(column) or None
        if values[column] and values[column] not in options:
            errors[column] = t(lang, "err_allowed", field=field_label(lang, column),
                               values=", ".join(options))
    sold, returned = values["sold_on"], values["returned_on"]
    made = data.get("manufacture_date") or ""
    if values["buyer_type"] and not sold:
        errors.setdefault("sold_on", t(lang, "err_sale_day_first"))
    if sold and DATE_PATTERN.fullmatch(made) and sold[:7] < made:
        errors["sold_on"] = t(lang, "err_sold_before_made")
    if bool(returned) != bool(values["returned_to"]) or (
            values["returned_battery"] and not returned):
        errors.setdefault("returned_to" if returned else "returned_on",
                          t(lang, "err_return_pair"))
    if returned and not values["returned_battery"]:
        # A new battery stays with the buyer; the old one came back for it
        values["returned_battery"] = ("exchange" if data.get("status") == "original"
                                      else "self")
    if returned and sold and values["returned_battery"] == "self" and returned < sold:
        errors["returned_on"] = t(lang, "err_return_before_sale")
    if data.get("granularity") != "Unit" and any(values.values()):
        first = next(c for c in values if values[c])
        errors[first] = t(lang, "err_unit_only")
    return values, errors


def compute_kwh(capacity, unit, voltage):
    """Energy in kWh: Wh / 1000, or Ah x V / 1000. None if it cannot be known."""
    if capacity is None:
        return None
    if unit == "Wh":
        return round(capacity / 1000.0, 4)
    if unit == "Ah" and voltage:
        return round(capacity * voltage / 1000.0, 4)
    return None


def passport_required(category, kwh):
    """Simplified EU rule: EV and light transport batteries, and industrial /
    stationary batteries above 2 kWh, need a battery passport from
    18 Feb 2027. Returns True, False, or None when it depends on a missing
    capacity. Check the current regulation before relying on this."""
    if category in ("EV", "LMT"):
        return True
    if category in ("Industrial", "Stationary"):
        return None if kwh is None else kwh > 2
    return False


def passport_text(lang, value):
    if value is None:
        return t(lang, "passport_unknown")
    return t(lang, "passport_yes" if value else "passport_no")


def clean_battery(data, lang):
    """Validate one battery (form row, CSV row or corrected record). Every
    field is checked; raises InputError with one message per wrong field."""
    errors = {}

    def grab(field, check, fallback=None):
        try:
            return check()
        except InputError as error:
            errors[field] = str(error)
            return fallback

    def choice(field, options, default=None):
        value = data.get(field) or default
        label = field_label(lang, field)
        if not value:
            raise InputError(t(lang, "err_required", label=label))
        if value not in options:
            raise InputError(t(lang, "err_allowed", field=label,
                               values=", ".join(options)))
        return value

    category = grab("category", lambda: choice("category", CATEGORIES))
    chemistry = grab("chemistry", lambda: choice("chemistry", CHEMISTRIES))
    granularity = grab("granularity", lambda: choice("granularity", LEVELS))
    status = grab("status", lambda: choice("status", STATUSES, "original"))
    unit = grab("capacity_unit",
                lambda: choice("capacity_unit", CAPACITY_UNITS, "Wh"))
    numbers = {
        column: grab(column, lambda column=column: parse_number(
            data.get(column), field_label(lang, column), lang,
            **NUMERIC_RULES[column]))
        for column in NUMERIC_RULES
    }
    # An unknown weight stays empty; it is never filled with a guess
    weight_source = None
    if data.get("weight_source") or data.get("from_form"):
        weight_source = grab("weight_source",
                             lambda: choice("weight_source", WEIGHT_SOURCES))
    if weight_source == "unknown":
        errors.pop("weight", None)
        if data.get("weight") not in (None, ""):
            errors["weight"] = t(lang, "err_weight_unknown")
    if unit == "Ah" and numbers["voltage"] is None and "voltage" not in errors:
        errors["voltage"] = t(lang, "err_voltage_required")

    texts = {
        column: grab(column, lambda column=column: clean_text(
            data.get(column), column, lang), "")
        for column in ("model_id", "batch_number",
                       "manufacturer_address", "name", "brand", "factory_code")
    }
    texts["serial_number"] = "" if data.get("no_serial") else grab(
        "serial_number", lambda: clean_serial(data.get("serial_number"), lang), "")
    # Batteries in use and waste batteries often have no readable origin or
    # date. These may then be left empty; the country is stored as "Unknown"
    # rather than guessed.
    origin_optional = status in ORIGIN_OPTIONAL
    country = grab("country", lambda: clean_text(
        data.get("country"), "country", lang, required=not origin_optional)) or "Unknown"
    manufacture_date = (data.get("manufacture_date") or "").strip()
    if not manufacture_date and not origin_optional:
        errors["manufacture_date"] = t(lang, "err_required",
                                       label=t(lang, "mfg_date"))
    elif manufacture_date and not DATE_PATTERN.fullmatch(manufacture_date):
        errors["manufacture_date"] = t(lang, "err_date")

    # Drop identification values that this level does not use
    fields = LEVEL_FIELDS.get(granularity, {})
    for column in ("batch_number", "serial_number"):
        if column not in fields:
            texts[column] = ""
    if granularity == "SKU" and not texts["model_id"]:
        errors.setdefault("model_id", t(lang, "err_need_model"))
    if granularity == "Batch" and not texts["batch_number"]:
        errors.setdefault("batch_number", t(lang, "err_need_batch"))
    # A single battery without a serial number is identified by the Battery
    # ID and QR label the portal issues. No serial number is ever made up.
    ean = grab("ean", lambda: clean_ean(data.get("ean"), lang))
    # One record of a single battery is always one battery
    quantity = None if granularity == "Unit" else grab(
        "quantity", lambda: clean_quantity(data.get("quantity"), lang))

    sale, sale_errors = clean_sale(dict(data, granularity=granularity, status=status,
                                        manufacture_date=manufacture_date), lang)
    errors.update(sale_errors)

    if errors:
        raise InputError(" ".join(errors.values()), errors)
    return {
        **sale,
        "category": category, "chemistry": chemistry,
        "weight": numbers["weight"], "capacity": numbers["capacity"],
        "capacity_unit": unit, "voltage": numbers["voltage"],
        "capacity_kwh": compute_kwh(numbers["capacity"], unit, numbers["voltage"]),
        "granularity": granularity, "model_id": texts["model_id"],
        "batch_number": texts["batch_number"],
        "serial_number": texts["serial_number"],
        "country": country, "manufacture_date": manufacture_date,
        "status": status,
        "carbon_footprint": numbers["carbon_footprint"],
        "recycled_content_pct": numbers["recycled_content_pct"],
        "state_of_health_pct": numbers["state_of_health_pct"],
        "manufacturer_address": texts["manufacturer_address"] or None,
        "name": texts["name"] or None, "brand": texts["brand"] or None,
        "ean": ean, "quantity": quantity,
        "factory_code": texts["factory_code"] or None,
        "weight_source": weight_source,
    }


def required_text(value, label, lang):
    value = (value or "").strip()
    if not value:
        raise gr.Error(t(lang, "err_required", label=label))
    return value


# Which identification fields each registration level uses:
# field -> required?  Fields not listed are hidden and left empty.
LEVEL_FIELDS = {
    "SKU": {"model_id": True},
    "Batch": {"model_id": False, "batch_number": True},
    "Unit": {"model_id": False, "batch_number": False, "serial_number": False},
}
ID_KEYS = {
    "model_id": "id_model",
    "batch_number": "id_batch",
    "serial_number": "id_serial",
}


def id_label(lang, field, level):
    """Label of an identification field; marks it optional when it is."""
    required = LEVEL_FIELDS.get(level, {}).get(field, True)
    return t(lang, ID_KEYS[field]) + (" *" if required else t(lang, "optional_suffix"))


def level_hint(lang, level):
    return t(lang, f"level_hint_{level}" if level in LEVELS else "level_hint_none")


def id_field_updates(level, lang):
    """Show only the identification fields the chosen level needs."""
    fields = LEVEL_FIELDS.get(level, {})
    updates = []
    for name in ID_KEYS:
        if name in fields:
            updates.append(gr.update(visible=True, label=id_label(lang, name, level)))
        else:
            updates.append(gr.update(visible=False, value=""))
    updates.append(level_hint(lang, level))
    # One battery is one battery; only a model or a batch has a quantity
    updates.append(gr.update(visible=True) if level in ("SKU", "Batch")
                   else gr.update(visible=False, value=None))
    updates.append(gr.update(visible=level == "Unit", value=False))
    return updates


# ======================================================================
# DATABASE
# ======================================================================

BATTERY_COLUMNS = (
    "id", "company", "category", "chemistry", "weight", "capacity",
    "capacity_unit", "voltage", "capacity_kwh", "granularity", "model_id",
    "batch_number", "serial_number", "country", "manufacture_date", "status",
    "carbon_footprint", "recycled_content_pct", "state_of_health_pct",
    "manufacturer_address", "name", "brand", "ean", "quantity",
    "factory_code", "weight_source", *SALE_COLUMNS, "organization_id",
)


def init_database():
    """Creates the tables and adds any new columns. Never deletes data."""
    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn:
            with conn.cursor() as cur:
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS batteries (
                        id TEXT PRIMARY KEY,
                        company TEXT,
                        category TEXT,
                        chemistry TEXT,
                        weight DOUBLE PRECISION,
                        capacity DOUBLE PRECISION,
                        granularity TEXT,
                        model_id TEXT,
                        batch_number TEXT,
                        serial_number TEXT,
                        country TEXT,
                        manufacture_date TEXT,
                        status TEXT,
                        registered_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS battery_events (
                        id BIGSERIAL PRIMARY KEY,
                        battery_id TEXT NOT NULL REFERENCES batteries(id),
                        event_type TEXT NOT NULL,
                        old_value TEXT,
                        new_value TEXT,
                        reason TEXT,
                        occurred_at TIMESTAMPTZ NOT NULL
                            DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS organizations (
                        id BIGSERIAL PRIMARY KEY,
                        name TEXT NOT NULL,
                        email TEXT NOT NULL UNIQUE,
                        password_hash TEXT NOT NULL,
                        approved BOOLEAN NOT NULL DEFAULT FALSE,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS market_reports (
                        id BIGSERIAL PRIMARY KEY,
                        organization_id BIGINT NOT NULL REFERENCES organizations(id),
                        year INTEGER NOT NULL,
                        category TEXT NOT NULL,
                        units BIGINT NOT NULL,
                        weight_kg DOUBLE PRECISION NOT NULL,
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE (organization_id, year, category)
                    )
                """)
                # Columns added after the first versions
                for statement in (
                    "ALTER TABLE batteries ADD COLUMN IF NOT EXISTS organization_id BIGINT REFERENCES organizations(id)",
                    "ALTER TABLE batteries ADD COLUMN IF NOT EXISTS capacity_unit TEXT",
                    "ALTER TABLE batteries ADD COLUMN IF NOT EXISTS voltage DOUBLE PRECISION",
                    "ALTER TABLE batteries ADD COLUMN IF NOT EXISTS capacity_kwh DOUBLE PRECISION",
                    "ALTER TABLE batteries ADD COLUMN IF NOT EXISTS carbon_footprint DOUBLE PRECISION",
                    "ALTER TABLE batteries ADD COLUMN IF NOT EXISTS recycled_content_pct DOUBLE PRECISION",
                    "ALTER TABLE batteries ADD COLUMN IF NOT EXISTS state_of_health_pct DOUBLE PRECISION",
                    "ALTER TABLE batteries ADD COLUMN IF NOT EXISTS manufacturer_address TEXT",
                    "ALTER TABLE battery_events ADD COLUMN IF NOT EXISTS reason TEXT",
                    "ALTER TABLE organizations ADD COLUMN IF NOT EXISTS kind TEXT",
                    "ALTER TABLE organizations ADD COLUMN IF NOT EXISTS country TEXT",
                    "ALTER TABLE organizations ADD COLUMN IF NOT EXISTS terms_accepted_at TIMESTAMPTZ",
                    "ALTER TABLE organizations ADD COLUMN IF NOT EXISTS terms_version TEXT",
                    "ALTER TABLE organizations ADD COLUMN IF NOT EXISTS operator_id_scheme TEXT",
                    "ALTER TABLE organizations ADD COLUMN IF NOT EXISTS operator_id TEXT",
                    "CREATE INDEX IF NOT EXISTS batteries_org_idx ON batteries (organization_id)",
                ):
                    cur.execute(statement)
                # Second-life marketplace: a battery owner offers a tested
                # battery; other approved organizations can ask for it.
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS second_life_offers (
                        battery_id TEXT PRIMARY KEY REFERENCES batteries(id),
                        organization_id BIGINT NOT NULL REFERENCES organizations(id),
                        soh_pct DOUBLE PRECISION NOT NULL,
                        test_method TEXT NOT NULL,
                        tested_on TEXT NOT NULL,
                        price_note TEXT,
                        note TEXT,
                        active BOOLEAN NOT NULL DEFAULT TRUE,
                        listed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS second_life_interest (
                        id BIGSERIAL PRIMARY KEY,
                        battery_id TEXT NOT NULL REFERENCES batteries(id),
                        buyer_org_id BIGINT NOT NULL REFERENCES organizations(id),
                        message TEXT,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE (battery_id, buyer_org_id)
                    )
                """)
                # Older records stored in Wh get their kWh value filled in
                cur.execute("""
                    UPDATE batteries SET capacity_kwh = capacity / 1000.0
                    WHERE capacity_kwh IS NULL AND capacity_unit = 'Wh'
                      AND capacity IS NOT NULL
                """)


def fetch_battery(cur, battery_id, lock=False):
    """One battery as a dict (or None)."""
    cur.execute(
        "SELECT " + ", ".join(BATTERY_COLUMNS)
        + ", registered_at::timestamptz FROM batteries WHERE id = %s"
        + (" FOR UPDATE" if lock else ""),
        (battery_id,)
    )
    row = cur.fetchone()
    if row is None:
        return None
    return dict(zip(BATTERY_COLUMNS + ("registered_at",), row))


SAMPLE_BATTERY = dict(
    dict.fromkeys(BATTERY_COLUMNS), id=SAMPLE_ID, company="MCBI",
    name="ЖИШЭЭ / SAMPLE", category="SLI", chemistry="Lead-acid", weight=15.0,
    weight_source="estimated", capacity=60.0, capacity_unit="Ah", voltage=12.0,
    capacity_kwh=0.72, granularity="Unit", country="Unknown", status="original",
    registered_at=datetime(2026, 12, 25, 12, tzinfo=timezone.utc),
)


def look_up(cur, battery_id):
    """For showing a passport: a registered battery or the sample."""
    if battery_id == SAMPLE_ID:
        return dict(SAMPLE_BATTERY)
    return fetch_battery(cur, battery_id)


def existing_serials(cur, org_id, serials):
    """Serial numbers (lower case) this organization has already registered,
    mapped to their Battery ID."""
    wanted = sorted({x.strip().lower() for x in serials if x and x.strip()})
    if not wanted:
        return {}
    cur.execute(
        "SELECT lower(serial_number), id FROM batteries "
        "WHERE organization_id = %s AND lower(serial_number) = ANY(%s)",
        (org_id, wanted)
    )
    return dict(cur.fetchall())


def log_event(cur, battery_id, kind, old=None, new=None, reason=None, org=None):
    """One line of history. org is the organization that acted; without it
    the change was made by an administrator."""
    cur.execute("""
        INSERT INTO battery_events (battery_id, event_type, old_value,
                                    new_value, reason, actor_type, actor_org_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
    """, (battery_id, kind, old, new, reason,
          "organization" if org else "admin", org["id"] if org else None))


SOLD_FIELDS = ("sold_on", "buyer_type", "return_terms")
RETURNED_FIELDS = ("returned_on", "returned_to", "returned_battery")


def joined(values, columns):
    """How a sale or a return is written in the history."""
    return " · ".join(values[c] for c in columns if values[c])


def insert_battery(cur, org, c):
    """Insert one validated battery and its first history event."""
    battery_id = "MCBI-" + uuid.uuid4().hex[:16].upper()
    row = dict(c, id=battery_id, company=org["name"], organization_id=org["id"],
               shop=org["name"] if c["sold_on"] else None)
    cur.execute(
        f"INSERT INTO batteries ({', '.join(BATTERY_COLUMNS)}) "
        f"VALUES ({', '.join(['%s'] * len(BATTERY_COLUMNS))})",
        [row[column] for column in BATTERY_COLUMNS])
    log_event(cur, battery_id, "registered", new=c["status"], org=org)
    if c["sold_on"]:
        log_event(cur, battery_id, "sold", new=joined(c, SOLD_FIELDS), org=org)
    if c["returned_on"]:
        log_event(cur, battery_id, "old_returned", new=joined(c, RETURNED_FIELDS), org=org)
    return battery_id


# ======================================================================
# LINKS, QR CODES AND ACCESS LEVELS
# ======================================================================

def record_link(battery_id):
    """The permanent address printed in the QR code."""
    return f"{PORTAL_URL}/b/{quote(battery_id, safe='')}"


def json_link(battery_id):
    return f"{PORTAL_URL}/api/v1/batteries/{quote(battery_id, safe='')}"


# Data carrier (QR). Aligned with EN 18220 / ISO/IEC 18004 basics:
# a 4-module quiet zone (the QR minimum), error correction level Q (about
# 25 % of the code can be damaged or dirty and it still reads), and a
# human-readable ID printed next to the code on the label.
QR_ERROR_CORRECTION = qrcode.constants.ERROR_CORRECT_Q
QR_QUIET_ZONE = 4


def make_qr(battery_id, box_size=10):
    code = qrcode.QRCode(error_correction=QR_ERROR_CORRECTION,
                         box_size=box_size, border=QR_QUIET_ZONE)
    code.add_data(record_link(battery_id))
    code.make(fit=True)
    return code.make_image(fill_color="black", back_color="white").convert("RGB")


def make_label(battery_id):
    """Printable label: QR code, the ID in plain text, and a passport marker,
    so the battery can still be identified if the code cannot be scanned."""
    from PIL import Image, ImageDraw, ImageFont
    qr = make_qr(battery_id, box_size=12)
    width = qr.width
    try:
        id_font = ImageFont.load_default(size=max(18, width // 18))
        mark_font = ImageFont.load_default(size=max(14, width // 26))
    except TypeError:  # very old Pillow
        id_font = mark_font = ImageFont.load_default()
    pad = width // 24
    text_h = id_font.size + mark_font.size + 3 * pad if hasattr(id_font, "size") else 60
    label = Image.new("RGB", (width, qr.height + text_h), "white")
    label.paste(qr, (0, 0))
    draw = ImageDraw.Draw(label)
    y = qr.height - pad
    draw.text((width // 2, y), battery_id, fill="black", font=id_font, anchor="mt")
    y += (id_font.size if hasattr(id_font, "size") else 20) + pad
    draw.text((width // 2, y), "DPP · BATTERY PASSPORT · " + PORTAL_URL.split("//")[-1],
              fill="black", font=mark_font, anchor="mt")
    draw.rectangle((0, 0, width - 1, label.height - 1), outline="black", width=2)
    return label


def image_data_uri(image):
    """Embed a PIL image in HTML as a PNG data URI."""
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(
        buffer.getvalue()
    ).decode("ascii")


QR_DIR = os.path.join(tempfile.gettempdir(), "mcbi_qr")


def save_qr_file(battery_id, image):
    """Save the QR image as a PNG so it can be downloaded by name."""
    os.makedirs(QR_DIR, exist_ok=True)
    path = os.path.join(QR_DIR, f"{battery_id}.png")
    image.save(path, format="PNG")
    return path


# Access levels, after the EU Battery Regulation:
#   public    - anyone who scans the QR code
#   interest  - approved recyclers and repair / second-life operators
#   owner     - the organization that registered the battery; the sale is
#               shown to nobody else except MCBI
#   authority - MCBI administrators / authorities; needs the admin key
# PROVISIONAL: the EU implementing act that names the "persons with a
# legitimate interest" and the exact Annex XIII split is still being settled.
# To change what a level sees, edit this table only.
FIELD_ACCESS = {
    "id": "public", "category": "public", "chemistry": "public",
    "status": "public", "registered_at": "public",
    "passport_required": "public", "capacity_kwh": "public",
    "carbon_footprint": "public", "recycled_content_pct": "public",
    "company": "interest", "manufacturer_address": "interest",
    "granularity": "interest", "model_id": "interest",
    "batch_number": "interest", "serial_number": "interest",
    "country": "interest", "manufacture_date": "interest",
    "weight": "interest", "capacity": "interest", "capacity_unit": "interest",
    "voltage": "interest", "state_of_health_pct": "interest",
    "name": "interest", "brand": "interest", "ean": "interest",
    "quantity": "interest", "factory_code": "interest",
    "weight_source": "interest",
    "return_terms": "interest", "returned_on": "interest",
    "returned_to": "interest", "returned_battery": "interest",
    # Never public: the sale and the type of buyer
    "sold_on": "owner", "shop": "owner", "buyer_type": "owner",
}
LEVEL_RANK = {"public": 0, "interest": 1, "owner": 2, "authority": 3}

# JSON layout: the group names follow the Battery Pass data model categories
JSON_GROUPS = {
    "generalProductInformation": (
        "id", "category", "chemistry", "status", "registered_at",
        "passport_required", "company", "manufacturer_address",
        "granularity", "model_id", "batch_number", "serial_number",
        "country", "manufacture_date", "name", "brand", "ean", "quantity",
        "factory_code",
    ),
    "carbonFootprint": ("carbon_footprint",),
    "circularity": ("recycled_content_pct",),
    "performanceAndDurability": (
        "capacity", "capacity_unit", "capacity_kwh", "voltage", "weight",
        "weight_source",
        "state_of_health_pct",
    ),
    "saleAndTakeBack": SALE_COLUMNS,
}
JSON_NAMES = {
    # The organization that registered the record is not always the maker.
    "id": "batteryId", "company": "registeredBy", "ean": "gtin",
    "registered_at": "registeredAt", "passport_required": "passportRequired",
    "manufacturer_address": "manufacturerAddress", "model_id": "modelId",
    "batch_number": "batchNumber", "serial_number": "serialNumber",
    "manufacture_date": "manufactureDate", "carbon_footprint": "carbonFootprintKgCo2ePerKwh",
    "recycled_content_pct": "recycledContentPercent",
    "capacity_kwh": "energyKwh", "capacity_unit": "capacityUnit",
    "state_of_health_pct": "stateOfHealthPercent", "voltage": "nominalVoltageV",
    "granularity": "registrationLevel", "weight": "weightKg",
    "weight_source": "weightSource", "factory_code": "factoryCode",
    "sold_on": "soldOn", "buyer_type": "buyerType", "return_terms": "takeBackTerms",
    "returned_on": "returnedOn", "returned_to": "returnedTo",
    "returned_battery": "returnedBattery",
}


def json_name(column):
    return JSON_NAMES.get(column, column)


def battery_json(b, level, history=None, operator=None):
    """The record as JSON, limited to what the access level may see."""
    rank = LEVEL_RANK[level]
    data = dict(b)
    data["passport_required"] = passport_required(b["category"], b["capacity_kwh"])
    if data["registered_at"] is not None:
        data["registered_at"] = data["registered_at"].astimezone(timezone.utc).isoformat()
    groups = {}
    for group, columns in JSON_GROUPS.items():
        groups[group] = {
            json_name(column): data[column]
            for column in columns
            if LEVEL_RANK[FIELD_ACCESS[column]] <= rank
        }
    identifiers = {
        "product": {
            "id": b["id"],
            "uri": record_link(b["id"]),
            "granularity": {"SKU": "model", "Batch": "batch", "Unit": "item"}.get(
                b["granularity"], b["granularity"]),
            "issuingSystem": "self-issued (MCBI passport registry, " + PORTAL_URL + ")",
        },
    }
    if rank >= LEVEL_RANK["interest"] and operator and operator.get("id"):
        identifiers["economicOperator"] = {
            "scheme": operator["scheme"], "id": operator["id"],
        }
    result = {
        "identifiers": identifiers,
        "schema": "MCBI battery record v0.1 (field groups follow the Battery Pass data model categories; access classification is provisional)",
        "accessLevel": level,
        **{name: fields for name, fields in groups.items() if fields},
        "links": {"record": record_link(b["id"]), "json": json_link(b["id"])},
    }
    if b["id"] == SAMPLE_ID:
        result["sample"] = True
    if level == "authority" and history is not None:
        result["history"] = history
    return result


# ======================================================================
# HTML BUILDING BLOCKS (all user text is escaped)
# ======================================================================

def esc(value):
    if value is None or value == "":
        return "—"
    return html.escape(str(value))


def fmt_number(value):
    if value is None:
        return "—"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


def lifecycle_html(status, lang):
    stage = {
        "original": 0, "re-used": 1, "repurposed": 1,
        "remanufactured": 1, "waste": 2,
    }.get(status, 0)
    steps = (t(lang, "life_1"), t(lang, "life_2"), t(lang, "life_3"))
    items = []
    for index, text in enumerate(steps):
        state = (
            "done" if index < stage
            else "current" if index == stage
            else "todo"
        )
        items.append(f'<li class="mcbi-step-{state}"><span></span>{text}</li>')
    return '<ol class="mcbi-life">' + "".join(items) + "</ol>"


def waste_note(lang):
    return f"""
<div class="mcbi-note">
  <svg width="26" height="30" viewBox="0 0 30 34" aria-hidden="true">
    <path d="M8 9h14l-1.5 19h-11z" fill="none" stroke="currentColor"
          stroke-width="2" stroke-linejoin="round"/>
    <path d="M6 9h18M12 9V6h6v3" fill="none" stroke="currentColor"
          stroke-width="2" stroke-linecap="round"/>
    <path d="M3 4l24 27M27 4L3 31" stroke="currentColor" stroke-width="2"
          stroke-linecap="round"/>
  </svg>
  <div><strong>{t(lang, "waste_title")}</strong>
  {t(lang, "waste_text")}</div>
</div>
"""


def detail_cells(rows):
    """<dl> grid from (label, value) pairs; empty values are skipped."""
    cells = "".join(
        f'<div><dt>{label}</dt><dd>{esc(value)}</dd></div>'
        for label, value in rows if value not in (None, "")
    )
    return f'<dl class="mcbi-grid">{cells}</dl>' if cells else ""


def public_rows(b, lang):
    kwh = b["capacity_kwh"]
    rows = [
        (t(lang, "energy_word"), f"{fmt_number(kwh)} kWh" if kwh is not None else None),
        (t(lang, "passport_word"), passport_text(lang, passport_required(b["category"], kwh))),
    ]
    if b["carbon_footprint"] is not None:
        rows.append((t(lang, "carbon_word"), f"{fmt_number(b['carbon_footprint'])} kg CO₂e/kWh"))
    if b["recycled_content_pct"] is not None:
        rows.append((t(lang, "recycled_word"), f"{fmt_number(b['recycled_content_pct'])} %"))
    return rows


def public_card(b, lang):
    battery_id = b["id"]
    qr = image_data_uri(make_qr(battery_id))
    registered = local_time(b["registered_at"])
    sample = (f'<div class="mcbi-sample"><strong>ЖИШЭЭ / SAMPLE</strong> '
              f'{t(lang, "sample_note")}</div>' if battery_id == SAMPLE_ID else "")
    return f"""{sample}
<div class="mcbi-passport">
  <div class="mcbi-passport-dark">
    <span class="mcbi-eyebrow">{t(lang, "pp_eyebrow")}</span>
    <span class="mcbi-big">{esc(chemistry_name(lang, b["chemistry"]))} {t(lang, "battery_word")}</span>
    <span class="mcbi-muted-light">{esc(category_name(lang, b["category"]))}</span>
    <span class="mcbi-id">{esc(battery_id)}</span>
    <img class="mcbi-qr" src="{qr}" alt="{t(lang, "qr_alt")}">
  </div>
  <div class="mcbi-passport-body">
    <div class="mcbi-row">
      <span class="mcbi-label">{t(lang, "lifecycle")}</span>
      <span class="mcbi-chip">{esc(status_name(lang, b["status"]))}</span>
    </div>
    {lifecycle_html(b["status"], lang)}
    {detail_cells(public_rows(b, lang))}
    <span class="mcbi-small">{t(lang, "registered")}: {esc(registered)} ·
      <a href="{html.escape(json_link(battery_id))}" target="_blank" rel="noopener">{t(lang, "json_word")}</a></span>
    {waste_note(lang)}
    <p class="mcbi-small">{t(lang, "public_note")}</p>
  </div>
</div>
"""


def weight_text(weight, source, lang):
    if weight is None:
        return weight_source_name(lang, "unknown")
    return (f"{fmt_number(weight)} {t(lang, 'kg')}"
            + (f" ({weight_source_name(lang, source).lower()})" if source else ""))


def private_card(values, qr_image, lang, fresh=True):
    qr = image_data_uri(qr_image)
    kwh = values.get("capacity_kwh")
    rows = [
        (t(lang, "company"), values["company"]),
        (field_label(lang, "name"), values.get("name")),
        (field_label(lang, "brand"), values.get("brand")),
        (field_label(lang, "ean"), values.get("ean")),
        (field_label(lang, "quantity"), values.get("quantity")),
        (field_label(lang, "factory_code"), values.get("factory_code")),
        (t(lang, "serial"), values["serial_number"] or (
            t(lang, "serial_missing") if values["granularity"] == "Unit" else None)),
        (t(lang, "model"), values["model_id"]),
        (t(lang, "batch"), values["batch_number"]),
        (t(lang, "weight_word"), weight_text(
            values["weight"], values.get("weight_source"), lang)),
        (t(lang, "voltage_word"), f"{fmt_number(values['voltage'])} V" if values.get("voltage") else None),
        (t(lang, "energy_word"), f"{fmt_number(kwh)} kWh" if kwh is not None else None),
        (t(lang, "passport_word"), passport_text(lang, passport_required(values["category"], kwh))),
        (t(lang, "carbon_word"), f"{fmt_number(values['carbon_footprint'])} kg CO₂e/kWh" if values.get("carbon_footprint") is not None else None),
        (t(lang, "recycled_word"), f"{fmt_number(values['recycled_content_pct'])} %" if values.get("recycled_content_pct") is not None else None),
        (field_label(lang, "state_of_health_pct"), f"{fmt_number(values['state_of_health_pct'])} %" if values.get("state_of_health_pct") is not None else None),
        (t(lang, "made"), f"{values['country']} · {values['manufacture_date'] or '—'}"),
        (t(lang, "level"), level_name(lang, values["granularity"])),
        (t(lang, "registered"), values["registered"]),
        *((field_label(lang, c), code_name(lang, c, values.get(c)))
          for c in SALE_COLUMNS),
    ]
    success = f"""
<div class="mcbi-success">
  <span class="mcbi-tick" aria-hidden="true">✓</span>
  <div><strong>{t(lang, "success_title")}</strong>
  {t(lang, "success_text")}</div>
</div>""" if fresh else ""
    return f"""{success}
<div class="mcbi-passport">
  <div class="mcbi-passport-dark">
    <img class="mcbi-qr" src="{qr}" alt="{t(lang, "qr_alt")}">
    <span class="mcbi-eyebrow">{t(lang, "battery_id_caps")}</span>
    <span class="mcbi-id">{esc(values['battery_id'])}</span>
  </div>
  <div class="mcbi-passport-body">
    <div class="mcbi-row">
      <span class="mcbi-eyebrow-dark">{t(lang, "pp_eyebrow")}</span>
      <span class="mcbi-chip">{esc(status_name(lang, values['status']))}</span>
    </div>
    <span class="mcbi-big-dark">{esc(values['chemistry'])} ·
      {esc(fmt_number(values['capacity']))} {esc(values['capacity_unit'])}</span>
    <span class="mcbi-muted">{esc(category_name(lang, values['category']))}</span>
    {detail_cells(rows)}
    <p class="mcbi-small">{t(lang, "private_note")}</p>
  </div>
</div>
"""


def message_card(text):
    return f'<div class="mcbi-empty">{text}</div>'


def lookup_empty(lang):
    return message_card(t(lang, "lookup_empty"))


def md_table(headers, rows):
    def cell(value):
        return str(value).replace("|", "/").replace("\n", " ")
    lines = ["| " + " | ".join(headers) + " |",
             "|" + "|".join("---" for _ in headers) + "|"]
    lines += ["| " + " | ".join(cell(v) for v in row) + " |" for row in rows]
    return "\n".join(lines)


# ======================================================================
# ACTIONS: ORGANIZATIONS AND SIGN-IN
# ======================================================================

def clean_operator_id(scheme, value, lang):
    """(scheme, value) normalized, or (None, None) when left empty."""
    value = re.sub(r"\s+", "", value or "").upper()
    if not scheme:
        return None, None
    if scheme not in OPERATOR_ID_SCHEMES:
        raise gr.Error(t(lang, "err_operator_id", scheme=scheme))
    if not value:
        raise gr.Error(t(lang, "err_org_id_missing"))
    if not re.fullmatch(OPERATOR_ID_SCHEMES[scheme], value):
        raise gr.Error(t(lang, "err_operator_id", scheme=scheme))
    return scheme, value


def create_organization(name, email, password, kind, country, id_scheme,
                        id_value, accepted, lang):
    name = required_text(name, t(lang, "org_name"), lang)
    email = required_text(email, t(lang, "org_email"), lang).lower()
    country = required_text(country, t(lang, "org_country"), lang)
    if kind not in ORG_KINDS:
        raise gr.Error(t(lang, "err_select_kind"))
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise gr.Error(t(lang, "err_email"))
    if len(password or "") < 12:
        raise gr.Error(t(lang, "err_password_short"))
    id_scheme, id_value = clean_operator_id(id_scheme, id_value, lang)
    if not accepted:
        raise gr.Error(t(lang, "err_accept_terms"))
    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM organizations WHERE email=%s", (email,))
                if cur.fetchone():
                    raise gr.Error(t(lang, "err_org_exists"))
                cur.execute(
                    "INSERT INTO organizations (name,email,password_hash,kind,country,"
                    "operator_id_scheme,operator_id,terms_accepted_at,terms_version) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,CURRENT_TIMESTAMP,%s)",
                    (name[:200], email, hash_password(password), kind,
                     country[:100], id_scheme, id_value, LEGAL_VERSION)
                )
    return t(lang, "msg_org_submitted")


def account_views(session, lang):
    """(login box, account bar, account text) for the signed-in state."""
    if session:
        return (
            gr.update(visible=False),
            gr.update(visible=True),
            t(lang, "signed_in_as", name=session["name"],
              kind=kind_name(lang, session["kind"])),
        )
    return gr.update(visible=True), gr.update(visible=False), ""


def login_msg_html(text):
    return f'<div class="mcbi-login-msg">{text}</div>' if text else ""


def sign_in(email, password, lang):
    """Returns session, views, password box, inline message, header button.
    Errors are shown under the form instead of a pop-up."""
    if not (email or "").strip() or not (password or ""):
        return (None, gr.update(), gr.update(), gr.update(), gr.update(),
                login_msg_html(t(lang, "err_login_empty")), gr.update())
    try:
        org = verify_org(email, password)
    except AuthError as error:
        return (None, gr.update(), gr.update(), gr.update(), gr.update(value=""),
                login_msg_html(auth_message(error.code, lang)), gr.update())
    return (org, *account_views(org, lang), gr.update(value=""), "",
            gr.update(visible=False))


def sign_out(lang):
    return (None, gr.update(visible=False), gr.update(visible=False), "",
            gr.update(visible=True))


def toggle_signin(currently_open):
    opened = not currently_open
    return opened, gr.update(visible=opened), ""


def list_organizations(admin_key, lang):
    require_admin_key(admin_key, lang)
    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id,name,email,approved,kind,country,operator_id_scheme,operator_id FROM organizations ORDER BY id DESC LIMIT 100")
            rows = cur.fetchall()
    approved_word = t(lang, "org_approved_word")
    pending_word = t(lang, "org_pending_word")
    return "\n".join(
        f"ID {i} | {name} | {email} | {kind_name(lang, kind) if kind else '—'} | "
        f"{country or '—'} | {f'{scheme} {op_id}' if op_id else '—'} | "
        f"{approved_word if approved else pending_word}"
        for i, name, email, approved, kind, country, scheme, op_id in rows
    ) or t(lang, "msg_no_orgs")


def approve_organization(org_id, admin_key, lang):
    require_admin_key(admin_key, lang)
    try:
        org_id = int(org_id)
    except (ValueError, TypeError):
        raise gr.Error(t(lang, "err_org_id"))
    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE organizations SET approved=TRUE WHERE id=%s RETURNING name", (org_id,))
                row = cur.fetchone()
                if not row:
                    raise gr.Error(t(lang, "err_org_missing"))
    return t(lang, "msg_org_approved", name=row[0])


# ======================================================================
# ACTIONS: REGISTERING BATTERIES
# ======================================================================

def register_battery(
    session, category, chemistry, weight, capacity, capacity_unit, voltage,
    granularity, model_id, batch_number, serial_number, country,
    manufacture_date, status, carbon, recycled, soh, address,
    name, brand, ean, quantity, factory_code, weight_source, no_serial,
    sold_on, buyer_type, return_terms, lang
):
    """Returns the result card, the form boxes, the form message and one
    message per field. Problems are shown in the form, not in a pop-up."""
    try:
        org = require_session(session, lang)
    except gr.Error as error:
        return register_problem(error.message)
    try:
        c = clean_battery({
            "category": category, "chemistry": chemistry, "weight": weight,
            "capacity": capacity, "capacity_unit": capacity_unit,
            "voltage": voltage, "granularity": granularity,
            "model_id": model_id, "batch_number": batch_number,
            "serial_number": serial_number, "country": country,
            "manufacture_date": manufacture_date, "status": status,
            "carbon_footprint": carbon, "recycled_content_pct": recycled,
            "state_of_health_pct": soh, "manufacturer_address": address,
            "name": name, "brand": brand, "ean": ean, "quantity": quantity,
            "factory_code": factory_code, "weight_source": weight_source,
            "no_serial": no_serial, "from_form": True,
            "sold_on": sold_on, "buyer_type": buyer_type, "return_terms": return_terms,
        }, lang)
    except InputError as error:
        return register_problem(t(lang, "err_form"), error.errors)

    serial = c["serial_number"]

    def duplicate(cur):
        found = existing_serials(cur, org["id"], [serial])
        if found:
            return register_problem(t(lang, "err_form"), {"serial_number": t(
                lang, "err_duplicate_serial", serial=serial,
                id=found[serial.strip().lower()])})

    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        try:
            with conn, conn.cursor() as cur:
                problem = duplicate(cur)
                if problem:
                    return problem
                battery_id = insert_battery(cur, org, c)
        except psycopg2.errors.UniqueViolation:
            # The same serial number was saved a moment ago
            with conn, conn.cursor() as cur:
                return duplicate(cur)

    qr = make_qr(battery_id)
    values = dict(c, battery_id=battery_id, company=org["name"],
                  shop=org["name"] if c["sold_on"] else None,
                  registered=datetime.now(LOCAL_TZ).strftime("%Y-%m-%d %H:%M"))
    return (
        gr.update(visible=True),
        private_card(values, qr, lang),
        battery_id,
        record_link(battery_id),
        gr.update(value=save_qr_file(battery_id, make_label(battery_id))),
        values,  # kept so the card can be redrawn if the language changes
        # The boxes are emptied so the same battery is not registered twice
        *clear_battery_fields(), "", *([""] * len(ERROR_FIELDS)),
    )


# Fields of the registration form with a place for a message below them
ERROR_FIELDS = (
    "category", "chemistry", "weight", "capacity", "voltage", "granularity",
    "model_id", "batch_number", "serial_number", "name", "brand", "ean",
    "quantity", "country", "manufacture_date", "carbon_footprint",
    "recycled_content_pct", "state_of_health_pct", "manufacturer_address",
    "factory_code", "weight_source", "sold_on", "buyer_type", "return_terms",
)


def error_html(text):
    return f'<p class="mcbi-err-text" role="alert">{esc(text)}</p>' if text else ""


def ok_html(text):
    return f'<p class="mcbi-ok-text" role="status">{esc(text)}</p>' if text else ""


def register_problem(message, errors=None):
    errors = errors or {}
    keep = [gr.update()] * (6 + len(clear_battery_fields()))
    return (*keep, error_html(message),
            *(error_html(errors.get(field)) for field in ERROR_FIELDS))


def reset_registration_results():
    """Hide the previous result so the next battery starts clean."""
    return gr.update(visible=False), "", "", "", gr.update(value=None), {}


def clear_battery_fields():
    # order: category, chemistry, weight, capacity, unit, voltage, level,
    # model, batch, serial, country, date, status, carbon, recycled, soh,
    # address, name, brand, ean, quantity,
    # factory code, source of the weight, "no serial number",
    # sale date, buyer type, take-back terms
    return (
        None, None, None, None, "Wh", None,
        None, "", "", "",
        "", "", "original", None, None, None, "",
        "", "", "", None,
        "", None, False,
        None, None, None
    )


# ======================================================================
# ACTIONS: CSV (template, bulk upload, exports)
# ======================================================================

CSV_COLUMNS = (
    "category", "chemistry", "weight_kg", "capacity", "capacity_unit",
    "voltage_v", "level", "model_id", "batch_number", "serial_number",
    "country", "manufacture_date", "status", "carbon_footprint",
    "recycled_content_pct", "state_of_health_pct", "manufacturer_address",
    "name", "brand", "ean", "quantity",
    "factory_code", "weight_source",
    "sold_on", "buyer_type", "return_terms", "returned_on", "returned_to",
)
CSV_TO_FIELD = {
    "weight_kg": "weight", "voltage_v": "voltage", "level": "granularity",
}
CSV_ALIASES = {  # other header names that are accepted
    "weight": "weight_kg", "voltage": "voltage_v", "granularity": "level",
    "registration_level": "level", "unit": "capacity_unit",
}
CSV_REQUIRED = ("category", "chemistry", "weight_kg", "capacity", "level",
                "country", "manufacture_date")
CSV_EXAMPLE = (
    "EV", "NMC", "450", "75000", "Wh", "", "Unit", "Model-X", "",
    "SN-0001", "Czech Republic", "2026-09", "original", "", "", "", "",
    "", "", "", "", "", "manufacturer", "", "", "", "", "",
)


def temp_file(name):
    folder = tempfile.mkdtemp(prefix="mcbi_")
    return os.path.join(folder, name)


def csv_safe(value):
    """Stops spreadsheet programs from running text that starts with = + - @."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        for row in rows:
            writer.writerow([csv_safe(v) if v is not None else "" for v in row])


def csv_template(lang):
    path = temp_file("mcbi_battery_template.csv")
    write_csv(path, CSV_COLUMNS, [CSV_EXAMPLE])
    return path


def read_csv_rows(file_path, lang):
    """Rows of the uploaded CSV as dicts keyed by our column names."""
    if not file_path:
        raise gr.Error(t(lang, "err_no_file"))
    try:
        if os.path.getsize(file_path) > MAX_CSV_BYTES:
            raise gr.Error(t(lang, "err_csv_read"))
        raw = open(file_path, "rb").read()
    except OSError:
        raise gr.Error(t(lang, "err_csv_read"))
    for encoding in ("utf-8-sig", "cp1250"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            text = None
    if text is None:
        raise gr.Error(t(lang, "err_csv_read"))
    first_line = text.splitlines()[0] if text.strip() else ""
    delimiter = ";" if first_line.count(";") > first_line.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    try:
        header = next(reader)
    except StopIteration:
        raise gr.Error(t(lang, "err_csv_empty"))
    names = []
    for name in header:
        name = name.strip().lower().replace(" ", "_")
        names.append(CSV_ALIASES.get(name, name))
    missing = [c for c in CSV_REQUIRED if c not in names]
    if missing:
        raise gr.Error(t(lang, "err_csv_cols", cols=", ".join(missing)))
    rows = []
    for number, values in enumerate(reader, start=2):
        if not any(v.strip() for v in values):
            continue
        rows.append((number, dict(zip(names, values))))
    if not rows:
        raise gr.Error(t(lang, "err_csv_empty"))
    if len(rows) > MAX_CSV_ROWS:
        raise gr.Error(t(lang, "err_csv_too_many", n=len(rows), max=MAX_CSV_ROWS))
    return rows


def bulk_register(session, file_path, lang):
    org = require_session(session, lang)
    rows = read_csv_rows(file_path, lang)

    cleaned, problems = [], []
    for number, raw in rows:
        data = {CSV_TO_FIELD.get(k, k): (v or "").strip() for k, v in raw.items()}
        data["status"] = data.get("status") or "original"
        data["capacity_unit"] = data.get("capacity_unit") or "Wh"
        # accept "ev", "lfp", "unit" ... in any letter case
        for field, options in (
            ("category", CATEGORIES), ("chemistry", CHEMISTRIES),
            ("granularity", LEVELS), ("capacity_unit", CAPACITY_UNITS),
            ("status", STATUSES), ("weight_source", WEIGHT_SOURCES),
            ("buyer_type", BUYER_TYPES), ("return_terms", RETURN_TERMS),
            ("returned_to", RETURNED_TO),
        ):
            given = data.get(field, "")
            data[field] = next(
                (o for o in options if o.lower() == given.lower()), given)
        try:
            cleaned.append((number, clean_battery(data, lang)))
        except InputError as error:
            problems.append(t(lang, "msg_csv_row", n=number, msg=str(error)))
    seen = set()
    for number, c in cleaned:
        key = (c["serial_number"] or "").strip().lower()
        if key and key in seen:
            problems.append(t(lang, "err_csv_dup_in_file", n=number,
                              serial=c["serial_number"]))
        seen.add(key)
    if not problems:
        with closing(psycopg2.connect(DATABASE_URL)) as conn:
            with conn.cursor() as cur:
                found = existing_serials(
                    cur, org["id"], [c["serial_number"] for _n, c in cleaned])
        for number, c in cleaned:
            key = (c["serial_number"] or "").strip().lower()
            if key in found:
                problems.append(t(lang, "msg_csv_row", n=number, msg=t(
                    lang, "err_duplicate_serial", serial=c["serial_number"],
                    id=found[key])))
    if problems:
        return "\n".join([t(lang, "msg_csv_errors")] + problems[:100]), None

    created = []
    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn:
            with conn.cursor() as cur:
                try:
                    for number, c in cleaned:
                        created.append((number, insert_battery(cur, org, c), c))
                except psycopg2.errors.UniqueViolation:
                    raise gr.Error(t(lang, "msg_csv_row", n=number, msg=t(
                        lang, "err_duplicate_serial",
                        serial=c["serial_number"], id="?")))

    path = temp_file(f"mcbi_registered_{datetime.now(LOCAL_TZ):%Y%m%d_%H%M%S}.zip")
    table = io.StringIO()
    writer = csv.writer(table)
    writer.writerow(["row", "battery_id", "link", "model_id", "batch_number", "serial_number"])
    for number, battery_id, c in created:
        writer.writerow([number, battery_id, record_link(battery_id),
                         csv_safe(c["model_id"]), csv_safe(c["batch_number"]),
                         csv_safe(c["serial_number"])])
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("registered.csv", "﻿" + table.getvalue())
        for _number, battery_id, _c in created:
            image = io.BytesIO()
            make_label(battery_id).save(image, format="PNG")
            archive.writestr(f"qr/{battery_id}.png", image.getvalue())
    return t(lang, "msg_csv_done", n=len(created)), path


EXPORT_HEADER = (
    "battery_id", "company", "category", "chemistry", "weight_kg", "capacity",
    "capacity_unit", "voltage_v", "energy_kwh", "level", "model_id",
    "batch_number", "serial_number", "country", "manufacture_date", "status",
    "carbon_footprint", "recycled_content_pct", "state_of_health_pct",
    "manufacturer_address", "name", "brand", "ean", "quantity",
    "factory_code", "weight_source", *SALE_COLUMNS,
    "registered_at", "link",
)


def export_rows(where, params):
    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id FROM batteries " + where + " ORDER BY registered_at, id",
                params
            )
            ids = [row[0] for row in cur.fetchall()]
            records = [fetch_battery(cur, i) for i in ids]
    return [
        (b["id"], b["company"], b["category"], b["chemistry"], b["weight"],
         b["capacity"], b["capacity_unit"], b["voltage"], b["capacity_kwh"],
         b["granularity"], b["model_id"], b["batch_number"],
         b["serial_number"], b["country"], b["manufacture_date"], b["status"],
         b["carbon_footprint"], b["recycled_content_pct"],
         b["state_of_health_pct"], b["manufacturer_address"],
         b["name"], b["brand"], b["ean"], b["quantity"],
         b["factory_code"], b["weight_source"], *(b[c] for c in SALE_COLUMNS),
         local_time(b["registered_at"]), record_link(b["id"]))
        for b in records if b
    ]


def export_mine(session, lang):
    org = require_session(session, lang)
    path = temp_file(f"mcbi_my_batteries_{datetime.now(LOCAL_TZ):%Y%m%d}.csv")
    write_csv(path, EXPORT_HEADER,
              export_rows("WHERE organization_id = %s", (org["id"],)))
    return path


def export_all(admin_key, lang):
    require_admin_key(admin_key, lang)
    path = temp_file(f"mcbi_all_batteries_{datetime.now(LOCAL_TZ):%Y%m%d}.csv")
    write_csv(path, EXPORT_HEADER, export_rows("", ()))
    return path


# ======================================================================
# ACTIONS: EPR MARKET REPORTS
# ======================================================================

def reports_table(org_id, lang):
    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT year, category, units, weight_kg FROM market_reports
                WHERE organization_id = %s ORDER BY year DESC, category
            """, (org_id,))
            rows = cur.fetchall()
    if not rows:
        return t(lang, "msg_no_reports")
    body = [(y, category_name(lang, c), u, fmt_number(w)) for y, c, u, w in rows]
    body.append((t(lang, "th_total"), "", sum(r[2] for r in rows),
                 fmt_number(sum(r[3] for r in rows))))
    return md_table((t(lang, "th_year"), t(lang, "th_category"),
                     t(lang, "th_units"), t(lang, "th_weight")), body)


def whole_number(raw, label, lang):
    value = parse_number(raw, label, lang, minimum=0)
    if value != int(value):
        raise InputError(t(lang, "err_int", label=label))
    return int(value)


def save_report(session, year, category, units, weight, lang):
    org = require_session(session, lang)
    try:
        year = whole_number(year, t(lang, "epr_year"), lang)
        if not 2020 <= year <= 2100:
            raise InputError(t(lang, "err_year"))
        if category not in CATEGORIES:
            raise InputError(t(lang, "err_select_main"))
        units = whole_number(units, t(lang, "epr_units"), lang)
        weight = parse_number(weight, t(lang, "epr_weight"), lang, minimum=0,
                              maximum=1e9)
    except InputError as error:
        raise gr.Error(str(error))
    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn:
            with conn.cursor() as cur:
                cur.execute("""
                    INSERT INTO market_reports (organization_id, year, category, units, weight_kg)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (organization_id, year, category)
                    DO UPDATE SET units = EXCLUDED.units,
                                  weight_kg = EXCLUDED.weight_kg,
                                  updated_at = CURRENT_TIMESTAMP
                """, (org["id"], year, category, units, weight))
    saved = t(lang, "msg_report_saved", year=year,
              category=category_name(lang, category), units=units,
              weight=fmt_number(weight))
    return saved, reports_table(org["id"], lang)


def show_reports(session, lang):
    org = require_session(session, lang)
    return reports_table(org["id"], lang)


def market_summary(admin_key, lang):
    require_admin_key(admin_key, lang)
    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT year, category, SUM(units), SUM(weight_kg),
                       COUNT(DISTINCT organization_id)
                FROM market_reports GROUP BY year, category
                ORDER BY year DESC, category
            """)
            rows = cur.fetchall()
    if not rows:
        return t(lang, "msg_no_reports")
    body = [(y, category_name(lang, c), int(u), fmt_number(float(w)), n)
            for y, c, u, w, n in rows]
    return md_table((t(lang, "th_year"), t(lang, "th_category"),
                     t(lang, "th_units"), t(lang, "th_weight"),
                     t(lang, "th_orgs")), body)


# ======================================================================
# ACTIONS: LOOKUP AND ADMIN
# ======================================================================

# ======================================================================
# DASHBOARD (aggregate counts only; no company names or serial numbers)
# ======================================================================

def dash_bars(title, rows, label):
    """A titled list of horizontal bars. rows: [(code, count), ...]"""
    top = max((n for _c, n in rows), default=0) or 1
    items = "".join(
        f'<div class="mcbi-bar"><span class="mcbi-bar-label">{esc(label(code))}</span>'
        f'<span class="mcbi-bar-track"><span style="width:{max(2, round(100 * n / top))}%">'
        f'</span></span><span class="mcbi-bar-n">{n}</span></div>'
        for code, n in rows
    )
    return f'<div class="mcbi-dash-box"><h4>{esc(title)}</h4>{items}</div>'


# One fixed colour per value, so a colour always means the same thing.
CHART_COLORS = ("#008A17", "#6A4CE2", "#F2A600", "#257DE0", "#F47230",
                "#00B894", "#EC4647")
MINE_ROWS = 8   # batteries listed in "My latest batteries"


def dash_donut(title, rows, codes, label):
    """A ring chart with a legend that also gives the numbers."""
    counts = {}
    for code, n in rows:
        code = code if code in codes else None
        counts[code] = counts.get(code, 0) + n
    total = sum(counts.values()) or 1
    rings, legend, start = "", "", 0.0
    for index, code in enumerate((*codes, None)):
        n = counts.get(code, 0)
        if not n:
            continue
        color = CHART_COLORS[index] if code else "#98A2B3"
        share = 100 * n / total
        gap = 0.8 if len(counts) > 1 else 0
        name = esc(label(code))
        rings += (f'<circle cx="21" cy="21" r="15.9155" fill="none" '
                  f'stroke="{color}" stroke-width="7" '
                  f'stroke-dasharray="{max(share - gap, 0.4):.2f} 100" '
                  f'stroke-dashoffset="{-start:.2f}">'
                  f'<title>{name}: {n} ({share:.0f}%)</title></circle>')
        legend += (f'<li><i style="background:{color}"></i><span>{name}</span>'
                   f'<b>{n}</b><em>{share:.0f}%</em></li>')
        start += share
    return (f'<div class="mcbi-dash-box"><h4>{esc(title)}</h4>'
            f'<div class="mcbi-donut"><svg viewBox="0 0 42 42" role="img" '
            f'aria-label="{esc(title)}"><g transform="rotate(-90 21 21)">{rings}</g>'
            f'</svg><ul>{legend}</ul></div></div>')


def my_batteries_html(cur, org, lang):
    """The signed-in organization's own newest batteries."""
    title = f'<h4>{t(lang, "dash_mine_title")}</h4>'
    if not org:
        return (f'<div class="mcbi-dash-box mcbi-mine">{title}'
                f'<p class="mcbi-small">{t(lang, "dash_mine_signin")}</p></div>')
    cur.execute("""
        SELECT id, model_id, category, chemistry, weight, capacity_kwh,
               registered_at, status
        FROM batteries WHERE organization_id = %s
        ORDER BY registered_at DESC, id LIMIT %s
    """, (org["id"], MINE_ROWS))
    rows = cur.fetchall()
    if not rows:
        return (f'<div class="mcbi-dash-box mcbi-mine">{title}'
                f'<p class="mcbi-small">{t(lang, "dash_mine_empty")}</p></div>')
    head = "".join(f"<th>{text}</th>" for text in (
        t(lang, "th_battery"), t(lang, "th_category"), t(lang, "chemistry"),
        t(lang, "weight_word"), t(lang, "th_energy"), t(lang, "th_registered"),
        t(lang, "th_status")))
    body = ""
    for bid, model, category, chemistry, weight, kwh, when, status in rows:
        link = html.escape(f"/?battery_id={bid}&lang={lang}")
        body += (
            f'<tr><td><a href="{link}" target="_blank" rel="noopener"><strong>{esc(model or bid)}</strong></a>'
            + (f'<small>{esc(bid)}</small>' if model else "")
            + f'</td><td>{esc(category_name(lang, category) if category else None)}</td>'
            f'<td>{esc(chemistry_name(lang, chemistry) if chemistry else None)}</td>'
            f'<td>{fmt_number(weight) + " " + t(lang, "kg") if weight is not None else "—"}</td>'
            f'<td>{fmt_number(kwh) + " kWh" if kwh is not None else "—"}</td>'
            f'<td>{esc(str(local_time(when))[:10])}</td>'
            f'<td><span class="mcbi-chip mcbi-chip-{esc(status)}">'
            f'{esc(status_name(lang, status) if status else None)}</span></td></tr>')
    return (f'<div class="mcbi-dash-box mcbi-mine">{title}'
            f'<p class="mcbi-small">{t(lang, "dash_mine_note")}</p>'
            f'<div class="mcbi-table"><table><thead><tr>{head}</tr></thead>'
            f'<tbody>{body}</tbody></table></div></div>')


def dashboard_html(org, lang):
    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn.cursor() as cur:
            # A model or batch record can stand for many batteries
            cur.execute("SELECT COALESCE(SUM(COALESCE(quantity,1)),0), "
                        "COALESCE(SUM(capacity_kwh*COALESCE(quantity,1)),0), "
                        "COALESCE(SUM(weight*COALESCE(quantity,1)),0) FROM batteries")
            total, kwh, kg = cur.fetchone()
            cur.execute("""
                SELECT
                    COALESCE(SUM(CASE WHEN sold_on IS NOT NULL
                                      THEN COALESCE(quantity,1) ELSE 0 END),0),
                    COALESCE(SUM(CASE WHEN status = 'original'
                                           AND sold_on IS NULL
                                           AND returned_on IS NULL
                                      THEN COALESCE(quantity,1) ELSE 0 END),0),
                    COALESCE(SUM(CASE WHEN returned_on IS NOT NULL
                                      THEN COALESCE(quantity,1) ELSE 0 END),0)
                FROM batteries
            """)
            sold, in_stock, returned = cur.fetchone()
            cur.execute("SELECT COUNT(*) FROM organizations WHERE approved")
            orgs = cur.fetchone()[0]
            cur.execute("SELECT COALESCE(SUM(COALESCE(quantity,1)),0) FROM batteries "
                        "WHERE weight IS NULL")
            no_weight = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM second_life_offers WHERE active")
            offers = cur.fetchone()[0]
            groups = {}
            for column in ("category", "status", "chemistry"):
                cur.execute(f"SELECT {column}, SUM(COALESCE(quantity,1)) FROM batteries "
                            f"GROUP BY {column} ORDER BY 2 DESC")
                groups[column] = cur.fetchall()
            cur.execute("""
                SELECT to_char(date_trunc('month', registered_at), 'YYYY-MM'),
                       SUM(COALESCE(quantity,1))
                FROM batteries
                WHERE registered_at >= date_trunc('month', CURRENT_DATE)
                                       - INTERVAL '11 months'
                GROUP BY 1 ORDER BY 1
            """)
            months = cur.fetchall()
            mine = my_batteries_html(cur, org, lang)

    updated = t(lang, "dash_updated",
                time=datetime.now(LOCAL_TZ).strftime("%Y-%m-%d %H:%M"),
                tz=LOCAL_TZ.key)

    def tile(key, value):
        return (f'<div class="mcbi-tile"><span>{t(lang, key)}</span>'
                f'<strong>{value}</strong></div>')

    sales_tiles = (tile("dash_sold", f"{sold:,}")
                   + tile("dash_in_stock", f"{in_stock:,}")
                   + tile("dash_returned", f"{returned:,}"))
    if not total:
        return (f'<div class="mcbi-tiles">{sales_tiles}</div>'
                f'<div class="mcbi-empty"><strong>{t(lang, "dash_empty")}</strong>'
                f'<br><span>{updated}</span></div>')

    def known(name_fn):
        return lambda code: name_fn(lang, code) if code else "—"

    def amount(x):
        return f"{x:,.2f}".rstrip("0").rstrip(".")

    tiles = (tile("dash_total", f"{total:,}") + sales_tiles
             + tile("dash_orgs", orgs)
             + tile("dash_energy", f"{amount(kwh)} kWh")
             + tile("dash_weight", f"{amount(kg)} kg")
             + tile("dash_offers", f"{offers:,}"))
    boxes = (
        dash_donut(t(lang, "dash_by_chemistry"), groups["chemistry"],
                   CHEMISTRIES, known(chemistry_name))
        + dash_donut(t(lang, "dash_by_category"), groups["category"],
                     CATEGORIES, known(category_name))
        + dash_bars(t(lang, "dash_by_status"), groups["status"], known(status_name))
        + dash_bars(t(lang, "dash_by_month"), months, lambda m: m)
    )
    return (f'<div class="mcbi-tiles">{tiles}</div>'
            f'<div class="mcbi-dash">{boxes}</div>{mine}'
            + (f'<p class="mcbi-small">{t(lang, "dash_no_weight", n=no_weight)}</p>'
               if no_weight else "")
            + f'<p class="mcbi-small">{updated}</p>')


# ======================================================================
# SECOND LIFE: offer tested batteries, let recyclers / repurposers ask
# ======================================================================
#
# A battery owner records a state-of-health (SoH) test and offers the
# battery. Any approved organization can browse the offers (the seller's
# name is hidden) and send a request. The seller then sees the buyer's
# organization name and email and contacts them directly. The portal does
# not handle payment or contracts.

TEST_METHODS = ("BMS", "capacity_test", "impedance", "other")
SL_NOTE_MAX = 300
SL_PRICE_MAX = 80
TESTED_ON_PATTERN = re.compile(r"\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])")

TEST_METHOD_NAMES = {
    "en": {"BMS": "BMS reading", "capacity_test": "Full capacity test",
           "impedance": "Impedance / rapid test", "other": "Other"},
    "mn": {"BMS": "BMS-ийн заалт", "capacity_test": "Бүрэн багтаамжийн тест",
           "impedance": "Эсэргүүцлийн / хурдан тест", "other": "Бусад"},
}

SL_TEXT = {
    "en": {
        "tab_second": "Second life",
        "sl_title": "Second life",
        "sl_intro": ("A used battery can still be worth something. Record a health test "
                     "and offer the battery, so a recycler or a solar / storage installer "
                     "can find it instead of it being thrown away."),
        "sl_offer_title": "Offer one of your batteries",
        "sl_offer_hint": "Only batteries registered by your organization can be offered.",
        "sl_soh": "Measured state of health (%)",
        "sl_method": "How was it tested?",
        "sl_tested_on": "Test date",
        "sl_tested_on_info": "Format YYYY-MM-DD",
        "sl_price": "Asking price (optional)",
        "sl_price_ph": "e.g. 250 EUR, or 'negotiable'",
        "sl_note": "Note for buyers (optional)",
        "sl_note_ph": "Condition, quantity, where it can be collected …",
        "btn_offer": "Offer for second life",
        "btn_withdraw": "Withdraw offer",
        "sl_mine_title": "My offers and requests",
        "btn_my_offers": "Show my offers",
        "sl_market_title": "Available batteries",
        "sl_market_hint": "Seller names are hidden. When you send a request, the seller sees your organization name and email so they can contact you.",
        "sl_min_soh": "Minimum state of health (%)",
        "sl_any": "Any",
        "btn_browse": "Search",
        "sl_ask_title": "Ask for a battery",
        "sl_message": "Message to the seller (optional)",
        "btn_ask": "Send request",
        "sl_grade_note": "Grade is a rough guide from the SoH value only, not a certification. A: 80 % or more · B: 60–79 % · C: below 60 %.",
        "grade_A": "A · suitable for second life",
        "grade_B": "B · limited second life",
        "grade_C": "C · send to recycling",
        "col_id": "Battery ID", "col_cat": "Category", "col_chem": "Chemistry",
        "col_kwh": "kWh", "col_soh": "SoH %", "col_grade": "Grade",
        "col_country": "Seller country", "col_org_country": "Country", "col_price": "Price", "col_note": "Note",
        "col_listed": "Listed", "col_status": "Offer", "col_requests": "Requests",
        "col_buyer": "Organization", "col_kind": "Type", "col_email": "Email",
        "col_message": "Message", "col_date": "Date", "col_method": "Test",
        "sl_active": "open", "sl_closed": "withdrawn",
        "sl_requests_title": "Requests from buyers",
        "sl_no_offers": "You have not offered any batteries yet.",
        "sl_no_requests": "No requests yet.",
        "sl_market_empty": "No batteries match. Try a lower minimum SoH or another category.",
        "msg_offered": "{id} is now offered for second life (SoH {soh} %, grade {grade}).",
        "msg_withdrawn": "Offer for {id} withdrawn.",
        "msg_asked": "Request sent for {id}. The seller will contact you by email.",
        "msg_asked_again": "Request for {id} updated.",
        "err_not_owner": "This battery was not registered by your organization.",
        "err_no_offer": "This battery is not offered for second life.",
        "err_own_battery": "This is your own battery.",
        "err_waste": "A battery marked as waste cannot be offered.",
        "err_method": "Choose how the battery was tested.",
        "err_tested_on": "Test date must be a real date in the format YYYY-MM-DD, not in the future.",
        "dash_offers": "Offered for second life",
        "ev_soh_tested": "state of health tested",
        "ev_offered": "offered for second life",
        "ev_withdrawn": "second-life offer withdrawn",
    },
    "mn": {
        "tab_second": "Хоёр дахь амьдрал",
        "sl_title": "Хоёр дахь амьдрал",
        "sl_intro": ("Ашигласан батарей үнэ цэнээ хадгалсан байж болно. Төлөвийн тестээ "
                     "бүртгээд батарейгаа санал болгоорой. Ингэснээр дахин боловсруулагч "
                     "эсвэл нарны / хадгалалтын систем суурилуулагч түүнийг хаягдахаас "
                     "өмнө олж авна."),
        "sl_offer_title": "Өөрийн батарейг санал болгох",
        "sl_offer_hint": "Зөвхөн танай байгууллагын бүртгэсэн батарейг санал болгох боломжтой.",
        "sl_soh": "Хэмжсэн эрүүл мэндийн төлөв SoH (%)",
        "sl_method": "Ямар аргаар тестэлсэн бэ?",
        "sl_tested_on": "Тестийн огноо",
        "sl_tested_on_info": "Хэлбэр: ЖЖЖЖ-СС-ӨӨ",
        "sl_price": "Үнэ (заавал биш)",
        "sl_price_ph": "ж: 250 EUR, эсвэл 'тохиролцоно'",
        "sl_note": "Худалдан авагчид тэмдэглэл (заавал биш)",
        "sl_note_ph": "Төлөв байдал, тоо ширхэг, хаанаас авах …",
        "btn_offer": "Хоёр дахь амьдралд санал болгох",
        "btn_withdraw": "Саналыг цуцлах",
        "sl_mine_title": "Миний саналууд ба хүсэлтүүд",
        "btn_my_offers": "Миний саналуудыг харах",
        "sl_market_title": "Санал болгож буй батарейнууд",
        "sl_market_hint": "Худалдагчийн нэр харагдахгүй. Та хүсэлт илгээхэд худалдагч танай байгууллагын нэр, имэйлийг харж, тантай холбогдоно.",
        "sl_min_soh": "Хамгийн бага SoH (%)",
        "sl_any": "Бүгд",
        "btn_browse": "Хайх",
        "sl_ask_title": "Батарей авах хүсэлт",
        "sl_message": "Худалдагчид илгээх зурвас (заавал биш)",
        "btn_ask": "Хүсэлт илгээх",
        "sl_grade_note": "Зэрэглэл нь зөвхөн SoH утгаас гаргасан ойролцоо чиглэл бөгөөд гэрчилгээ биш. A: 80 %-иас дээш · B: 60–79 % · C: 60 %-иас доош.",
        "grade_A": "A · хоёр дахь амьдралд тохиромжтой",
        "grade_B": "B · хязгаарлагдмал хэрэглээ",
        "grade_C": "C · дахин боловсруулалтад",
        "col_id": "Батарейн ID", "col_cat": "Ангилал", "col_chem": "Химийн төрөл",
        "col_kwh": "кВт·цаг", "col_soh": "SoH %", "col_grade": "Зэрэглэл",
        "col_country": "Худалдагчийн улс", "col_org_country": "Улс", "col_price": "Үнэ", "col_note": "Тэмдэглэл",
        "col_listed": "Нийтэлсэн", "col_status": "Санал", "col_requests": "Хүсэлт",
        "col_buyer": "Байгууллага", "col_kind": "Төрөл", "col_email": "Имэйл",
        "col_message": "Зурвас", "col_date": "Огноо", "col_method": "Тест",
        "sl_active": "нээлттэй", "sl_closed": "цуцалсан",
        "sl_requests_title": "Худалдан авагчдын хүсэлт",
        "sl_no_offers": "Та одоогоор батарей санал болгоогүй байна.",
        "sl_no_requests": "Хүсэлт ирээгүй байна.",
        "sl_market_empty": "Тохирох батарей алга. SoH-ийн доод хязгаарыг багасгах эсвэл өөр ангилал сонгоно уу.",
        "msg_offered": "{id} хоёр дахь амьдралд санал болгогдлоо (SoH {soh} %, зэрэглэл {grade}).",
        "msg_withdrawn": "{id}-ийн саналыг цуцаллаа.",
        "msg_asked": "{id}-д хүсэлт илгээлээ. Худалдагч тантай имэйлээр холбогдоно.",
        "msg_asked_again": "{id}-ийн хүсэлтийг шинэчиллээ.",
        "err_not_owner": "Энэ батарейг танай байгууллага бүртгээгүй байна.",
        "err_no_offer": "Энэ батарей хоёр дахь амьдралд санал болгогдоогүй байна.",
        "err_own_battery": "Энэ бол танай өөрийн батарей.",
        "err_waste": "Хаягдал гэж тэмдэглэсэн батарейг санал болгох боломжгүй.",
        "err_method": "Тестийн аргыг сонгоно уу.",
        "err_tested_on": "Тестийн огноо ЖЖЖЖ-СС-ӨӨ хэлбэртэй бодит огноо байх ба ирээдүйн огноо байж болохгүй.",
        "dash_offers": "Хоёр дахь амьдралд санал болгосон",
        "ev_soh_tested": "төлөвийг тестэлсэн",
        "ev_offered": "хоёр дахь амьдралд санал болгосон",
        "ev_withdrawn": "хоёр дахь амьдралын саналыг цуцалсан",
    },
}
for _code, _texts in SL_TEXT.items():
    TEXT[_code].update(_texts)


def method_name(lang, code):
    return TEST_METHOD_NAMES.get(lang, TEST_METHOD_NAMES["en"]).get(code, code)


def method_choices(lang):
    return [(method_name(lang, code), code) for code in TEST_METHODS]


def soh_grade(soh):
    """A rough grade from the state of health alone (not a certification)."""
    if soh is None:
        return None
    if soh >= 80:
        return "A"
    if soh >= 60:
        return "B"
    return "C"


def grade_label(lang, soh):
    grade = soh_grade(soh)
    return t(lang, "grade_" + grade) if grade else "—"


def short_text(raw, limit):
    value = " ".join((raw or "").split())
    return value[:limit] or None


def clean_battery_id(raw, lang):
    battery_id = (raw or "").strip().upper()
    if not battery_id:
        raise gr.Error(t(lang, "err_enter_id"))
    return battery_id


def clean_tested_on(raw, lang):
    value = (raw or "").strip()
    try:
        if not TESTED_ON_PATTERN.fullmatch(value):
            raise ValueError
        day = datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise gr.Error(t(lang, "err_tested_on"))
    if day > datetime.now(LOCAL_TZ).date():
        raise gr.Error(t(lang, "err_tested_on"))
    return value


def offer_second_life(session, battery_id, soh, method, tested_on, price,
                      note, lang):
    org = require_session(session, lang)
    battery_id = clean_battery_id(battery_id, lang)
    try:
        soh = parse_number(soh, t(lang, "sl_soh"), lang, minimum=0, maximum=100)
    except InputError as error:
        raise gr.Error(str(error))
    if method not in TEST_METHODS:
        raise gr.Error(t(lang, "err_method"))
    tested_on = clean_tested_on(tested_on, lang)
    price = short_text(price, SL_PRICE_MAX)
    note = short_text(note, SL_NOTE_MAX)

    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn:
            with conn.cursor() as cur:
                b = fetch_battery(cur, battery_id, lock=True)
                if b is None:
                    raise gr.Error(t(lang, "err_battery_missing"))
                if b["organization_id"] != org["id"]:
                    raise gr.Error(t(lang, "err_not_owner"))
                if b["status"] == "waste":
                    raise gr.Error(t(lang, "err_waste"))

                old_soh = b["state_of_health_pct"]
                if old_soh != soh:
                    cur.execute(
                        "UPDATE batteries SET state_of_health_pct = %s WHERE id = %s",
                        (soh, battery_id))
                    log_event(cur, battery_id, "soh_tested",
                              None if old_soh is None else fmt_number(old_soh),
                              fmt_number(soh), f"{method} {tested_on}", org=org)

                cur.execute("""
                    INSERT INTO second_life_offers
                        (battery_id, organization_id, soh_pct, test_method,
                         tested_on, price_note, note)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (battery_id) DO UPDATE SET
                        soh_pct = EXCLUDED.soh_pct,
                        test_method = EXCLUDED.test_method,
                        tested_on = EXCLUDED.tested_on,
                        price_note = EXCLUDED.price_note,
                        note = EXCLUDED.note,
                        active = TRUE,
                        updated_at = CURRENT_TIMESTAMP
                """, (battery_id, org["id"], soh, method, tested_on, price, note))
                log_event(cur, battery_id, "offered_second_life",
                          new=soh_grade(soh), org=org)

    message = t(lang, "msg_offered", id=battery_id, soh=fmt_number(soh),
                grade=soh_grade(soh))
    return message, my_offers_md(org["id"], lang)


def withdraw_offer(session, battery_id, lang):
    org = require_session(session, lang)
    battery_id = clean_battery_id(battery_id, lang)
    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn:
            with conn.cursor() as cur:
                cur.execute("""
                    UPDATE second_life_offers SET active = FALSE,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE battery_id = %s AND organization_id = %s AND active
                """, (battery_id, org["id"]))
                if cur.rowcount == 0:
                    raise gr.Error(t(lang, "err_no_offer"))
                log_event(cur, battery_id, "offer_withdrawn", org=org)
    return t(lang, "msg_withdrawn", id=battery_id), my_offers_md(org["id"], lang)


def my_offers_md(org_id, lang):
    """The seller's own offers, and the requests buyers sent for them."""
    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT o.battery_id, b.category, o.soh_pct, o.test_method,
                       o.tested_on, o.price_note, o.active,
                       (SELECT COUNT(*) FROM second_life_interest i
                        WHERE i.battery_id = o.battery_id)
                FROM second_life_offers o JOIN batteries b ON b.id = o.battery_id
                WHERE o.organization_id = %s
                ORDER BY o.active DESC, o.updated_at DESC
            """, (org_id,))
            offers = cur.fetchall()
            cur.execute("""
                SELECT i.battery_id, g.name, g.kind, g.email, g.country,
                       i.message, i.created_at
                FROM second_life_interest i
                JOIN second_life_offers o ON o.battery_id = i.battery_id
                JOIN organizations g ON g.id = i.buyer_org_id
                WHERE o.organization_id = %s
                ORDER BY i.created_at DESC
            """, (org_id,))
            requests = cur.fetchall()

    if not offers:
        return t(lang, "sl_no_offers")
    parts = [md_table(
        [t(lang, k) for k in ("col_id", "col_cat", "col_soh", "col_grade",
                              "col_method", "col_price", "col_status",
                              "col_requests")],
        [(bid, category_name(lang, cat) if cat else "—", fmt_number(soh),
          soh_grade(soh), f"{method_name(lang, method)} ({tested})",
          price or "—", t(lang, "sl_active" if active else "sl_closed"), n)
         for bid, cat, soh, method, tested, price, active, n in offers])]
    parts.append(f"\n**{t(lang, 'sl_requests_title')}**\n")
    if requests:
        parts.append(md_table(
            [t(lang, k) for k in ("col_id", "col_buyer", "col_kind",
                                  "col_email", "col_org_country", "col_message",
                                  "col_date")],
            [(bid, name, kind_name(lang, kind) if kind else "—", email,
              country or "—", message or "—", local_time(created))
             for bid, name, kind, email, country, message, created in requests]))
    else:
        parts.append(t(lang, "sl_no_requests"))
    return "\n".join(parts)


def show_my_offers(session, lang):
    org = require_session(session, lang)
    return my_offers_md(org["id"], lang)


def browse_offers(session, category, chemistry, min_soh, lang):
    require_session(session, lang)
    where = ["o.active", "COALESCE(b.status, '') <> 'waste'"]
    params = []
    if category in CATEGORIES:
        where.append("b.category = %s")
        params.append(category)
    if chemistry in CHEMISTRIES:
        where.append("b.chemistry = %s")
        params.append(chemistry)
    if min_soh not in (None, ""):
        try:
            min_soh = parse_number(min_soh, t(lang, "sl_min_soh"), lang,
                                   minimum=0, maximum=100)
        except InputError as error:
            raise gr.Error(str(error))
        where.append("o.soh_pct >= %s")
        params.append(min_soh)

    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn.cursor() as cur:
            cur.execute(f"""
                SELECT o.battery_id, b.category, b.chemistry, b.capacity_kwh,
                       o.soh_pct, g.country, o.price_note, o.note, o.listed_at
                FROM second_life_offers o
                JOIN batteries b ON b.id = o.battery_id
                JOIN organizations g ON g.id = o.organization_id
                WHERE {' AND '.join(where)}
                ORDER BY o.soh_pct DESC, o.listed_at DESC
                LIMIT 100
            """, params)
            rows = cur.fetchall()

    if not rows:
        return t(lang, "sl_market_empty")
    return md_table(
        [t(lang, k) for k in ("col_id", "col_cat", "col_chem", "col_kwh",
                              "col_soh", "col_grade", "col_country",
                              "col_price", "col_note", "col_listed")],
        [(bid, category_name(lang, cat) if cat else "—",
          chemistry_name(lang, chem) if chem else "—",
          fmt_number(kwh) if kwh is not None else "—", fmt_number(soh),
          grade_label(lang, soh), country or "—", price or "—", note or "—",
          local_time(listed)[:10])
         for bid, cat, chem, kwh, soh, country, price, note, listed in rows])


def ask_for_battery(session, battery_id, message, lang):
    org = require_session(session, lang)
    battery_id = clean_battery_id(battery_id, lang)
    message = short_text(message, SL_NOTE_MAX)
    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT organization_id FROM second_life_offers
                    WHERE battery_id = %s AND active
                """, (battery_id,))
                row = cur.fetchone()
                if row is None:
                    raise gr.Error(t(lang, "err_no_offer"))
                if row[0] == org["id"]:
                    raise gr.Error(t(lang, "err_own_battery"))
                cur.execute("""
                    INSERT INTO second_life_interest (battery_id, buyer_org_id, message)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (battery_id, buyer_org_id)
                    DO UPDATE SET message = EXCLUDED.message,
                                  created_at = CURRENT_TIMESTAMP
                    RETURNING (xmax = 0)
                """, (battery_id, org["id"], message))
                created = cur.fetchone()[0]
    return t(lang, "msg_asked" if created else "msg_asked_again", id=battery_id)


def find_battery(battery_id, lang):
    battery_id = (battery_id or "").strip().upper()

    if not battery_id:
        return lookup_empty(lang), gr.update(value="", visible=False)

    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn.cursor() as cur:
            b = look_up(cur, battery_id)

    if b is None:
        return (
            message_card(t(lang, "lookup_notfound")),
            gr.update(value="", visible=False),
        )

    return public_card(b, lang), gr.update(
        value=record_link(b["id"]), visible=True
    )


def admin_find_battery(battery_id, admin_key, lang):
    require_admin_key(admin_key, lang)
    battery_id = (battery_id or "").strip().upper()

    if not battery_id:
        return t(lang, "err_enter_id")

    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn.cursor() as cur:
            b = fetch_battery(cur, battery_id)

    if b is None:
        return t(lang, "err_battery_missing")

    b["passport_required"] = passport_text(
        lang, passport_required(b["category"], b["capacity_kwh"]))
    b["registered_at"] = local_time(b["registered_at"])
    return "\n".join(
        f"{field_label(lang, column)}: "
        f"{code_name(lang, column, b[column]) if b[column] is not None else '—'}"
        for column in ADMIN_ORDER
    )


def admin_list_batteries(admin_key, lang):
    require_admin_key(admin_key, lang)

    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM batteries")
            total = cur.fetchone()[0]

            cur.execute("""
                SELECT id, company, category, model_id, status,
                       registered_at::timestamptz
                FROM batteries
                ORDER BY registered_at DESC, id DESC
                LIMIT 50
            """)
            records = cur.fetchall()

    if not records:
        return t(lang, "msg_no_batteries")

    rows = [t(lang, "list_header", total=total, n=len(records))]

    rows.extend(
        f"{battery_id} | {company or '—'} | "
        f"{category or '—'} | {model_id or '—'} | "
        f"{status or '—'} | {local_time(registered_at)}"
        for battery_id, company, category, model_id, status, registered_at
        in records
    )

    return "\n".join(rows)


def change_status(battery_id, new_status, reason, admin_key, lang):
    require_admin_key(admin_key, lang)
    battery_id = (battery_id or "").strip().upper()

    if not battery_id or new_status not in STATUSES:
        raise gr.Error(t(lang, "err_status_inputs"))

    reason = required_text(reason, t(lang, "reason"), lang)

    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT status
                    FROM batteries
                    WHERE id = %s
                    FOR UPDATE
                """, (battery_id,))
                row = cur.fetchone()

                if row is None:
                    raise gr.Error(t(lang, "err_battery_missing"))

                old_status = row[0]

                if old_status == new_status:
                    return t(lang, "msg_status_same")

                cur.execute("""
                    UPDATE batteries
                    SET status = %s
                    WHERE id = %s
                """, (new_status, battery_id))

                log_event(cur, battery_id, "status_changed", old_status,
                          new_status, reason)

    return t(lang, "msg_status_updated", old=old_status, new=new_status)


def battery_history(cur, battery_id):
    """(event, old, new, reason, time, author) oldest first. The author is an
    organization name, "admin", or None for events from before v0.65."""
    cur.execute("""
        SELECT e.event_type, e.old_value, e.new_value, e.reason, e.occurred_at,
               CASE WHEN e.actor_type = 'admin' THEN 'admin' ELSE g.name END
        FROM battery_events e
        LEFT JOIN organizations g ON g.id = e.actor_org_id
        WHERE e.battery_id = %s ORDER BY e.id
    """, (battery_id,))
    return cur.fetchall()


def event_text(event, lang):
    """One history line as (time, event name, old, new, reason, author)."""
    kind, old, new, reason, when, author = event

    def nice(value):
        if value is None:
            return "—"
        if kind == "edited" and ": " in value:
            column, _, rest = value.partition(": ")
            rest = code_name(lang, column, rest)
            return f"{field_label(lang, column)}: {rest}" if column in FIELD_LABELS else value
        if kind in ("sold", "old_returned"):
            columns = SOLD_FIELDS if kind == "sold" else RETURNED_FIELDS
            return " · ".join(code_name(lang, next((
                c for c in columns if part in CODE_NAMES.get(c, {"en": ()})["en"]), ""),
                part) for part in value.split(" · "))
        if value in STATUSES:
            return status_name(lang, value)
        return value

    return (local_time(when),
            t(lang, EVENT_KEYS[kind]) if kind in EVENT_KEYS else kind,
            nice(old), nice(new), reason,
            t(lang, "actor_admin") if author == "admin" else author)


def admin_history(battery_id, admin_key, lang):
    require_admin_key(admin_key, lang)
    battery_id = (battery_id or "").strip().upper()

    if not battery_id:
        return t(lang, "err_enter_id")

    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn.cursor() as cur:
            events = battery_history(cur, battery_id)

    if not events:
        return t(lang, "msg_no_history")

    return "\n".join(
        f"{when}: {name} ({old} → {new})"
        + (f" — {reason}" if reason else "") + (f" [{author}]" if author else "")
        for when, name, old, new, reason, author
        in (event_text(e, lang) for e in events)
    )


ENUM_FIELDS = {
    "category": CATEGORIES,
    "chemistry": CHEMISTRIES,
    "granularity": LEVELS,
    "capacity_unit": CAPACITY_UNITS,
    "weight_source": WEIGHT_SOURCES,
    "buyer_type": BUYER_TYPES, "return_terms": RETURN_TERMS,
    "returned_to": RETURNED_TO, "returned_battery": RETURNED_BATTERY,
}


def clean_column(column, raw, lang):
    """Validate one corrected value; returns what to store (None clears)."""
    label = field_label(lang, column)
    raw = (raw or "").strip()
    if column in NUMERIC_RULES:
        return parse_number(raw, label, lang, **NUMERIC_RULES[column])
    if column in ENUM_FIELDS:
        if raw not in ENUM_FIELDS[column]:
            raise InputError(t(lang, "err_allowed", field=label,
                               values=", ".join(ENUM_FIELDS[column])))
        return raw
    if column == "manufacture_date":
        if not DATE_PATTERN.fullmatch(raw):
            raise InputError(t(lang, "err_date"))
        return raw
    if column in ("sold_on", "returned_on"):
        return clean_day(raw, column, lang)
    if column == "ean":
        return clean_ean(raw, lang)
    if column == "serial_number":
        return clean_serial(raw, lang)
    if column == "quantity":
        return clean_quantity(raw, lang)
    if column in ("manufacturer_address", "name", "brand", "factory_code"):
        return clean_text(raw, column, lang) or None
    return clean_text(raw, column, lang, required=column in ("company", "country"))


def edit_event_values(column, old, new):
    return (f"{column}: {old if old is not None else '—'}",
            f"{column}: {new if new is not None else '—'}")


def linked_changes(b, column, value, lang):
    """What must change together with column, as {column: value}: a weight and
    its source agree, and an erased sale or return leaves nothing behind."""
    for day, others in (("sold_on", ("shop", "buyer_type")),
                        ("returned_on", ("returned_to", "returned_battery"))):
        if column in (day, *others):
            if b[day] is None:
                raise InputError(t(lang, "err_not_recorded"))
            if column == day and value is None:
                return {c: None for c in others if b[c] is not None}
    if column == "weight_source":
        if value == "unknown":
            return {"weight": None} if b["weight"] is not None else {}
        if b["weight"] is None:
            raise InputError(t(lang, "err_weight_first"))
    if column == "weight" and b["weight_source"] == "unknown":
        return {"weight_source": None}
    return {}


def save_change(cur, b, column, value, reason, lang, org=None):
    """Store a correction, what must follow from it, and their history."""
    changes = {**linked_changes(b, column, value, lang), column: value}
    for name, new in changes.items():
        save_column(cur, b, name, new, lang)
        log_event(cur, b["id"], "edited", *edit_event_values(name, b[name], new),
                  reason, org=org)


def save_column(cur, b, column, value, lang):
    """Store one corrected value. column always comes from a fixed list."""
    if column not in EDITABLE_COLUMNS and column != "shop":
        raise ValueError(column)
    if column == "serial_number" and value:
        found = existing_serials(cur, b["organization_id"], [value])
        if found.get(value.strip().lower(), b["id"]) != b["id"]:
            raise gr.Error(t(lang, "err_duplicate_serial", serial=value,
                             id=found[value.strip().lower()]))
    cur.execute(f"UPDATE batteries SET {column} = %s WHERE id = %s",
                (value, b["id"]))
    if column in ("capacity", "capacity_unit", "voltage"):
        b = dict(b, **{column: value})
        cur.execute(
            "UPDATE batteries SET capacity_kwh = %s WHERE id = %s",
            (compute_kwh(b["capacity"], b["capacity_unit"], b["voltage"]), b["id"]))


def edit_battery(battery_id, column, new_value, reason, admin_key, lang):
    require_admin_key(admin_key, lang)
    battery_id = (battery_id or "").strip().upper()

    if not battery_id:
        raise gr.Error(t(lang, "err_enter_id"))
    if column not in EDITABLE_COLUMNS:
        raise gr.Error(t(lang, "err_select_field"))

    reason = required_text(reason, t(lang, "reason"), lang)
    try:
        new_value = clean_column(column, new_value, lang)
    except InputError as error:
        raise gr.Error(str(error))

    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn:
            with conn.cursor() as cur:
                # column comes from the fixed EDITABLE_COLUMNS whitelist
                b = fetch_battery(cur, battery_id, lock=True)
                if b is None:
                    raise gr.Error(t(lang, "err_battery_missing"))
                old_value = b[column]

                if old_value == new_value or str(old_value) == str(new_value):
                    return t(lang, "msg_no_change")

                try:
                    if column in SALE_COLUMNS:
                        changed = {**linked_changes(b, column, new_value, lang),
                                   column: new_value}
                        errors = clean_sale(dict(b, **changed), lang)[1]
                        if errors:
                            raise InputError(" ".join(errors.values()))
                    save_change(cur, b, column, new_value, reason, lang)
                except InputError as error:
                    raise gr.Error(str(error))

    return t(lang, "msg_edited", column=field_label(lang, column),
             old=old_value if old_value is not None else "—",
             new=new_value if new_value is not None else "—")


# ======================================================================
# MY BATTERIES (list, search, details, corrections, status requests)
# ======================================================================

PAGE_SIZE = 20
SEARCH_COLUMNS = ("id", "name", "brand", "model_id", "serial_number",
                  "batch_number", "ean", "factory_code")


def search_where(org_id, text, chemistry, status):
    """WHERE clause and values. Every word must match at least one column, or
    the name of a chemistry, category or status in either language."""
    where, params = ["organization_id = %s"], [org_id]
    for word in (text or "").split()[:8]:
        escaped = re.sub(r"([\\\\%_])", r"\\\1", word)
        parts = [f"{column} ILIKE %s" for column in SEARCH_COLUMNS]
        params += [f"%{escaped}%"] * len(SEARCH_COLUMNS)
        for column, names in (("chemistry", CHEMISTRY_NAMES),
                              ("category", CATEGORY_NAMES),
                              ("status", STATUS_NAMES)):
            codes = [code for code in names["en"] if any(
                word.lower() in f"{code} {names[code_lang].get(code, "")}".lower()
                for code_lang in names)]
            parts.append(f"{column} = ANY(%s)")
            params.append(codes)
        where.append("(" + " OR ".join(parts) + ")")
    for column, value in (("chemistry", chemistry), ("status", status)):
        if value:
            where.append(f"{column} = %s")
            params.append(value)
    return " AND ".join(where), params


def mine_list(session, text, chemistry, status, page, lang):
    """The list as (html, page, previous button, next button)."""
    off = gr.update(interactive=False)
    if not session:
        return error_html(t(lang, "err_sign_in")), 0, off, off
    try:
        org = require_session(session, lang)
    except gr.Error as error:
        return error_html(error.message), 0, off, off
    where, params = search_where(org["id"], text, chemistry, status)
    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM batteries WHERE {where}", params)
            total = cur.fetchone()[0]
            pages = max(1, -(-total // PAGE_SIZE))
            page = min(max(int(page or 0), 0), pages - 1)
            cur.execute(f"""
                SELECT id, name, brand, model_id, category, chemistry, weight,
                       capacity_kwh, quantity, registered_at::timestamptz, status,
                       sold_on
                FROM batteries WHERE {where}
                ORDER BY registered_at DESC, id LIMIT %s OFFSET %s
            """, params + [PAGE_SIZE, page * PAGE_SIZE])
            rows = cur.fetchall()
    if not rows:
        return (f'<div class="mcbi-empty">{t(lang, "mine_none")}</div>', 0, off, off)
    head = "".join(f'<th class="{css}">{label}</th>' for css, label in (
        ("", t(lang, "th_battery")), ("mcbi-wide", t(lang, "th_category")),
        ("mcbi-wide", t(lang, "chemistry")), ("mcbi-wide", t(lang, "weight_word")),
        ("mcbi-wide", t(lang, "th_energy")), ("mcbi-wide", t(lang, "th_registered")),
        ("", t(lang, "th_status")), ("", "")))
    body = ""
    for (bid, name, brand, model, category, chem, weight, kwh, quantity, when,
         state, sold_on) in rows:
        title = " ".join(x for x in (brand, name or model) if x) or bid
        body += (
            f'<tr><td><strong>{esc(title)}</strong><small>{esc(bid)}</small></td>'
            f'<td class="mcbi-wide">{esc(category_name(lang, category) if category else None)}</td>'
            f'<td class="mcbi-wide">{esc(chemistry_name(lang, chem) if chem else None)}</td>'
            f'<td class="mcbi-wide">{fmt_number(weight) + " " + t(lang, "kg") if weight is not None else "—"}'
            + (f' × {quantity}' if quantity and quantity > 1 else "") + '</td>'
            f'<td class="mcbi-wide">{fmt_number(kwh) + " kWh" if kwh is not None else "—"}</td>'
            f'<td class="mcbi-wide">{esc(str(local_time(when))[:10])}</td>'
            f'<td><span class="mcbi-chip mcbi-chip-{esc(state)}">'
            f'{esc(status_name(lang, state) if state else None)}</span>'
            + (f'<small>{t(lang, "sold_word")} {esc(sold_on)}</small>' if sold_on else "")
            + f'</td><td><button type="button" class="mcbi-open" data-open="{esc(bid)}" '
            f'aria-label="{t(lang, "mine_open")} {esc(bid)}">{t(lang, "mine_open")}</button></td></tr>')
    first = page * PAGE_SIZE + 1
    count = t(lang, "mine_range", a=first, b=first + len(rows) - 1, n=total)
    return (f'<p class="mcbi-small">{count}</p><div class="mcbi-table mcbi-list">'
            f'<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>',
            page, gr.update(interactive=page > 0),
            gr.update(interactive=page < pages - 1))


def own_battery(cur, org, battery_id, lang, lock=False):
    """The record, only if this organization registered it."""
    b = fetch_battery(cur, battery_id, lock=lock) if battery_id else None
    if b is None:
        raise InputError(t(lang, "err_open_first" if not battery_id
                           else "err_battery_missing"))
    if b["organization_id"] != org["id"]:
        raise InputError(t(lang, "err_not_owner"))
    return b


def detail_html(cur, b, lang):
    values = dict(b, battery_id=b["id"], registered=local_time(b["registered_at"]),
                  capacity_unit=b["capacity_unit"] or "")
    items = ""
    for event in reversed(battery_history(cur, b["id"])):
        when, name, old, new, reason, author = event_text(event, lang)
        items += (f'<li><strong>{esc(name)}</strong> <span>{esc(when)}'
                  f'{" · " + esc(author) if author else ""}</span>'
                  f'<div>{esc(old)} → {esc(new)}</div>'
                  + (f'<div class="mcbi-small">{t(lang, "reason")}: {esc(reason)}</div>'
                     if reason else "") + '</li>')
    return (private_card(values, make_qr(b["id"]), lang, fresh=False)
            + f'<div class="mcbi-dash-box mcbi-history"><h4>{t(lang, "history")}</h4>'
              f'<ul>{items or t(lang, "msg_no_history")}</ul></div>')


def mine_field_choices(b, lang):
    level = LEVEL_FIELDS.get(b["granularity"], {})
    skip = {c for c in ID_KEYS if c not in level}
    if b["granularity"] == "Unit":
        skip.add("quantity")
    else:
        skip.update(SALE_COLUMNS)
    # A sale or a return is first recorded with its own form, then corrected
    if not b["sold_on"]:
        skip.update(("sold_on", "buyer_type"))
    if not b["returned_on"]:
        skip.update(RETURNED_FIELDS)
    return [(field_label(lang, c), c) for c in ORG_EDITABLE if c not in skip]


def show_mine(session, battery_id, lang):
    """(selected id, details, edit panel, field list)"""
    try:
        org = require_session(session, lang)
        with closing(psycopg2.connect(DATABASE_URL)) as conn:
            with conn.cursor() as cur:
                b = own_battery(cur, org, battery_id, lang)
                return (battery_id, detail_html(cur, b, lang), gr.update(visible=True),
                        gr.update(choices=mine_field_choices(b, lang), value=None))
    except InputError as error:
        message = str(error)
    except gr.Error as error:
        message = error.message
    return ("", error_html(message) if battery_id else "",
            gr.update(visible=False), gr.update())


def field_editor(session, battery_id, column, lang):
    """Shows the present value in a text box, or a list for fixed choices."""
    hidden = gr.update(visible=False, value=None)
    if not column:
        return hidden, hidden, ""
    try:
        org = require_session(session, lang)
        with closing(psycopg2.connect(DATABASE_URL)) as conn:
            with conn.cursor() as cur:
                value = own_battery(cur, org, battery_id, lang).get(column)
    except (InputError, gr.Error) as error:
        return hidden, hidden, error_html(getattr(error, "message", None) or str(error))
    if column in ENUM_FIELDS:
        choices = {"category": category_choices, "chemistry": chemistry_choices,
                   **{c: code_choices(c) for c in CODE_NAMES}}.get(column)
        return hidden, gr.update(
            visible=True, value=value, label=field_label(lang, column),
            choices=choices(lang) if choices else list(ENUM_FIELDS[column])), ""
    if isinstance(value, float):
        value = repr(value).removesuffix(".0")
    return gr.update(visible=True, label=field_label(lang, column),
                     value="" if value is None else str(value)), hidden, ""


def save_mine(session, battery_id, column, text, picked, reason, lang):
    """An organization corrects one detail of its own battery.
    Returns the message, the details and the emptied reason box."""
    keep = gr.update()
    try:
        org = require_session(session, lang)
        if column not in ORG_EDITABLE:
            raise InputError(t(lang, "err_select_field"))
        reason = (reason or "").strip()
        if not reason:
            raise InputError(t(lang, "err_required", label=t(lang, "reason")))
        with closing(psycopg2.connect(DATABASE_URL)) as conn:
            with conn, conn.cursor() as cur:
                b = own_battery(cur, org, battery_id, lang, lock=True)
                if column not in [c for _label, c in mine_field_choices(b, lang)]:
                    raise InputError(t(lang, "err_select_field"))
                value = clean_column(
                    column, picked if column in ENUM_FIELDS else text, lang)
                old = b[column]
                if old == value or (old in (None, "") and value in (None, "")):
                    return ok_html(t(lang, "msg_no_change")), keep, keep
                # The whole record must still be valid after the correction
                changed = {**linked_changes(b, column, value, lang), column: value}
                try:
                    clean_battery(dict(b, **changed), lang)
                except InputError as error:
                    raise InputError(error.errors.get(column) or str(error))
                save_change(cur, b, column, value, reason[:500], lang, org=org)
                details = detail_html(cur, fetch_battery(cur, battery_id), lang)
    except psycopg2.errors.UniqueViolation:
        return error_html(t(lang, "err_duplicate_serial", serial=text, id="?")), keep, keep
    except InputError as error:
        return error_html(str(error)), keep, keep
    except gr.Error as error:
        return error_html(error.message), keep, keep
    return (ok_html(t(lang, "msg_edited", column=field_label(lang, column),
                      old=code_name(lang, column, old) if old not in (None, "") else "—",
                      new=code_name(lang, column, value) if value not in (None, "") else "—")),
            details, "")


def sale_panel(b, lang):
    """The sale panel for one battery: (panel, summary, sale form, its three
    boxes, return form, its three boxes)."""
    if b is None:
        return (gr.update(visible=False), "", *[gr.update()] * 8)
    unit = b["granularity"] == "Unit"
    lines = []
    if not unit:
        lines.append(t(lang, "err_unit_only"))
    if b["sold_on"]:
        lines.append(t(lang, "sale_done", day=b["sold_on"], shop=b["shop"] or "—",
                       buyer=code_name(lang, "buyer_type", b["buyer_type"]) or "—",
                       terms=code_name(lang, "return_terms", b["return_terms"]) or "—"))
    if b["returned_on"]:
        lines.append(t(lang, "return_done", day=b["returned_on"],
                       what=code_name(lang, "returned_battery", b["returned_battery"]),
                       to=code_name(lang, "returned_to", b["returned_to"])))
    if len(lines) and unit:
        lines.append(t(lang, "sale_fix"))
    title = " ".join(x for x in (b["brand"], b["name"] or b["model_id"]) if x)
    summary = (f'<h3 class="mcbi-step-title">{t(lang, "sale_title")}</h3>'
               f'<p class="mcbi-small">{esc(title) + " · " if title else ""}{esc(b["id"])}</p>'
               + "".join(f'<p class="mcbi-sale-line">{esc(x)}</p>' for x in lines))
    today = shop_today().isoformat()
    return (gr.update(visible=True), summary,
            gr.update(visible=unit and not b["sold_on"]),
            today, None, b["return_terms"],
            gr.update(visible=unit and not b["returned_on"]),
            today, None, "exchange" if b["status"] == "original" else "self")


def show_sale(session, battery_id, lang):
    try:
        org = require_session(session, lang)
        with closing(psycopg2.connect(DATABASE_URL)) as conn:
            with conn.cursor() as cur:
                return sale_panel(own_battery(cur, org, battery_id, lang), lang)
    except (InputError, gr.Error):
        return sale_panel(None, lang)


def record_on_battery(session, battery_id, given, recorded, event, done, lang):
    """Saves a sale or a return. given: {column: value}, all of them needed.
    Returns (message, battery details, *sale panel)."""
    keep = [gr.update()] * 11
    try:
        org = require_session(session, lang)
        for column, value in given.items():
            if not value:
                raise InputError(t(lang, "err_required", label=field_label(lang, column)))
        with closing(psycopg2.connect(DATABASE_URL)) as conn:
            with conn, conn.cursor() as cur:
                b = own_battery(cur, org, battery_id, lang, lock=True)
                if b[next(iter(given))]:
                    raise InputError(t(lang, recorded))
                values, errors = clean_sale(dict(b, **given), lang)
                if errors:
                    raise InputError(" ".join(errors.values()))
                changes = {column: values[column] for column in given}
                if "sold_on" in given:
                    changes["shop"] = org["name"]
                cur.execute("UPDATE batteries SET "
                            + ", ".join(f"{column} = %s" for column in changes)
                            + " WHERE id = %s", [*changes.values(), battery_id])
                log_event(cur, battery_id, event, new=joined(values, tuple(given)), org=org)
                b = fetch_battery(cur, battery_id)
                details = detail_html(cur, b, lang)
    except InputError as error:
        return (error_html(str(error)), *keep)
    except gr.Error as error:
        return (error_html(error.message), *keep)
    return (ok_html(t(lang, done)), details, *sale_panel(b, lang))


def save_sale(session, battery_id, sold_on, buyer_type, return_terms, lang):
    return record_on_battery(
        session, battery_id, {"sold_on": sold_on, "buyer_type": buyer_type,
                              "return_terms": return_terms},
        "err_sale_exists", "sold", "msg_sale_saved", lang)


def save_return(session, battery_id, returned_on, returned_to, which, lang):
    return record_on_battery(
        session, battery_id, {"returned_on": returned_on, "returned_to": returned_to,
                              "returned_battery": which},
        "err_return_exists", "old_returned", "msg_return_saved", lang)


def request_status(session, battery_id, status, reason, lang):
    """An organization asks for a status change. Nothing changes until an
    administrator approves it."""
    keep = gr.update()
    try:
        org = require_session(session, lang)
        if status not in STATUSES:
            raise InputError(t(lang, "err_required", label=t(lang, "new_status")))
        reason = (reason or "").strip()[:500]
        if not reason:
            raise InputError(t(lang, "err_required", label=t(lang, "reason")))
        with closing(psycopg2.connect(DATABASE_URL)) as conn:
            with conn, conn.cursor() as cur:
                b = own_battery(cur, org, battery_id, lang, lock=True)
                if b["status"] == status:
                    raise InputError(t(lang, "err_request_same"))
                cur.execute("""
                    INSERT INTO status_requests
                        (battery_id, organization_id, requested_status, reason)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (battery_id) WHERE state = 'pending' DO NOTHING
                    RETURNING id
                """, (battery_id, org["id"], status, reason))
                row = cur.fetchone()
                if row is None:
                    raise InputError(t(lang, "err_request_pending"))
                log_event(cur, battery_id, "status_requested", b["status"],
                          status, reason, org=org)
                details = detail_html(cur, b, lang)
    except InputError as error:
        return error_html(str(error)), keep, keep, keep
    except gr.Error as error:
        return error_html(error.message), keep, keep, keep
    return ok_html(t(lang, "msg_request_sent", id=row[0])), details, None, ""


def list_status_requests(admin_key, lang):
    require_admin_key(admin_key, lang)
    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT r.id, r.battery_id, g.name, b.status, r.requested_status,
                       r.reason, r.created_at
                FROM status_requests r
                JOIN batteries b ON b.id = r.battery_id
                JOIN organizations g ON g.id = r.organization_id
                WHERE r.state = 'pending' ORDER BY r.id LIMIT 200
            """)
            rows = cur.fetchall()
    return "\n".join(
        f"{number} | {bid} | {org} | {status_name(lang, old) if old else '—'} → "
        f"{status_name(lang, new)} | {reason} | {local_time(when)}"
        for number, bid, org, old, new, reason, when in rows
    ) or t(lang, "msg_no_requests")


def decide_request(number, note, approve, admin_key, lang):
    """Approve or reject one open request; both are kept in the history."""
    require_admin_key(admin_key, lang)
    note = (note or "").strip()[:500]
    if not approve and not note:
        raise gr.Error(t(lang, "err_required", label=t(lang, "reason")))
    try:
        number = int(number)
    except (TypeError, ValueError):
        raise gr.Error(t(lang, "err_request_missing"))
    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn, conn.cursor() as cur:
            cur.execute("""
                UPDATE status_requests SET state = %s, admin_note = %s,
                       decided_at = CURRENT_TIMESTAMP
                WHERE id = %s AND state = 'pending'
                RETURNING battery_id, requested_status, reason
            """, ("approved" if approve else "rejected", note or None, number))
            row = cur.fetchone()
            if row is None:
                raise gr.Error(t(lang, "err_request_missing"))
            battery_id, status, reason = row
            old = fetch_battery(cur, battery_id, lock=True)["status"]
            text = f"#{number}: " + " / ".join(x for x in (reason, note) if x)
            if approve:
                cur.execute("UPDATE batteries SET status = %s WHERE id = %s",
                            (status, battery_id))
                log_event(cur, battery_id, "status_changed", old, status, text)
            else:
                log_event(cur, battery_id, "status_request_rejected", old, status, text)
    if approve:
        return t(lang, "msg_request_approved", id=number, status=status_name(lang, status))
    return t(lang, "msg_request_rejected", id=number)


def load_battery_from_url(request: gr.Request):
    """Runs when the page opens: picks the language and any ?battery_id=."""
    lang = detect_lang(request)
    battery_id = (
        dict(request.query_params).get("battery_id", "")
        if request else ""
    )
    battery_id = battery_id.strip().upper()

    if not battery_id:
        return (lang, SAMPLE_ID, message_card(t(lang, "lookup_sample")),
                gr.update(value="", visible=False), gr.update())

    card, link = find_battery(battery_id, lang)
    return lang, battery_id, card, link, gr.Tabs(selected="find")


# Runs in the browser after a search: puts ?battery_id=... in the address
# bar so the page link always matches the record on screen.
SYNC_URL_JS = """
(batteryId, link) => {
    const url = new URL(window.location.href);
    const id = (batteryId || "").trim().toUpperCase();
    if (link && id) {
        url.searchParams.set("battery_id", id);
    } else {
        url.searchParams.delete("battery_id");
    }
    window.history.replaceState(null, "", url);
    return [];
}
"""

# Keeps ?lang=... in the address bar so a shared link opens in that language.
LANG_URL_JS = """
(lang) => {
    const url = new URL(window.location.href);
    url.searchParams.set("lang", lang);
    window.history.replaceState(null, "", url);
    return [];
}
"""

SHOW_ERROR_JS = """() => { const e = document.querySelector('.mcbi-err-text');
  if (e) e.scrollIntoView({block: 'center', behavior: 'smooth'}); }"""
SCROLL_TOP_JS = "() => { window.scrollTo({top: 0, behavior: 'smooth'}); return []; }"


# ======================================================================
# WEB ADDRESSES FOR QR CODES AND MACHINES
#   /b/<ID>                  permanent address printed in the QR code
#   /api/v1/batteries/<ID>   the record as JSON (3 access levels)
#   /healthz                 for the hosting platform's health check
# ======================================================================

api = FastAPI(title="MCBI EPR Portal", docs_url=None, redoc_url=None)


@api.get("/healthz")
def healthz():
    return {"status": "ok", "version": VERSION}


def legal_lang(request):
    asked = (request.query_params.get("lang") or "").lower()
    if asked in ("en", "mn"):
        return asked
    accept = (request.headers.get("accept-language") or "").lower()
    return "mn" if accept.startswith("mn") else "en"


def legal_response(page, request):
    lang = legal_lang(request)
    columns = {"public": [], "interest": [], "owner": []}
    for column, level in FIELD_ACCESS.items():
        columns[level].append(field_label(lang, column))
    return HTMLResponse(render_page(page, lang, columns),
                        headers={"Cache-Control": "public, max-age=300"})


#   /privacy  /terms  /impressum   legal pages (?lang=en or ?lang=mn)
@api.get("/privacy", response_class=HTMLResponse)
def privacy_page(request: Request):
    return legal_response("privacy", request)


@api.get("/terms", response_class=HTMLResponse)
def terms_page(request: Request):
    return legal_response("terms", request)


@api.get("/impressum", response_class=HTMLResponse)
def impressum_page(request: Request):
    return legal_response("impressum", request)


@api.get("/b/{battery_id}")
def resolve_battery(battery_id: str, request: Request):
    """Browsers get the portal page, machines asking for JSON get the data."""
    battery_id = battery_id.strip().upper()
    if "application/json" in (request.headers.get("accept") or ""):
        return RedirectResponse(f"/api/v1/batteries/{quote(battery_id, safe='')}", status_code=302)
    target = f"/?battery_id={quote(battery_id, safe='')}"
    asked = request.query_params.get("lang", "").lower()
    if asked in TEXT:
        target += f"&lang={asked}"
    return RedirectResponse(target, status_code=302)


def api_error(status, message):
    return JSONResponse({"error": message}, status_code=status,
                        headers={"Cache-Control": "no-store"})


@api.get("/api/v1/batteries/{battery_id}")
def api_battery(battery_id: str, request: Request):
    battery_id = battery_id.strip().upper()
    with closing(psycopg2.connect(DATABASE_URL)) as conn:
        with conn.cursor() as cur:
            b = look_up(cur, battery_id)
            history = None
            operator = None
            if b is not None and b["organization_id"] is not None:
                cur.execute("SELECT operator_id_scheme, operator_id FROM organizations WHERE id=%s",
                            (b["organization_id"],))
                row = cur.fetchone()
                if row:
                    operator = {"scheme": row[0], "id": row[1]}
            if b is not None:
                history = [
                    {"time": when.astimezone(timezone.utc).isoformat(),
                     "event": kind, "from": old, "to": new, "reason": reason,
                     "by": author}
                    for kind, old, new, reason, when, author in battery_history(cur, battery_id)
                ]
    if b is None:
        return api_error(404, "battery not found")

    level = "public"
    admin_key = request.headers.get("x-admin-key")
    authorization = request.headers.get("authorization") or ""
    try:
        if admin_key:
            check_admin(admin_key)
            level = "authority"
        elif authorization.lower().startswith("basic "):
            try:
                email, _, password = base64.b64decode(
                    authorization[6:]).decode("utf-8").partition(":")
            except Exception:
                return api_error(401, "invalid Authorization header")
            org = verify_org(email, password)
            if org["id"] == b["organization_id"]:
                level = "owner"
            elif org["kind"] in INTEREST_KINDS:
                level = "interest"
    except AuthError as error:
        status = {"locked": 429, "login": 401, "admin": 401, "pending": 403}[error.code]
        return api_error(status, {
            "locked": "too many failed attempts, try again later",
            "login": "incorrect email or password",
            "admin": "incorrect admin key",
            "pending": "organization is awaiting approval",
        }[error.code])

    headers = {"Cache-Control": "public, max-age=60" if level == "public" else "no-store"}
    return JSONResponse(battery_json(b, level, history, operator), headers=headers)


init_database()
migrate.run(DATABASE_URL)


# ---------- Look and feel ----------

GREEN = gr.themes.Color(
    c50="#F0F9F2", c100="#E3F4E7", c200="#BFE5C8", c300="#8FD09E",
    c400="#57B26C", c500="#2F8F46", c600="#24783A", c700="#1C6230",
    c800="#174F28", c900="#123F20", c950="#0A2613",
)

THEME = gr.themes.Base(
    primary_hue=GREEN,
    neutral_hue=gr.themes.colors.gray,
    radius_size=gr.themes.sizes.radius_md,
    font=["system-ui", "-apple-system", "Segoe UI", "Roboto", "sans-serif"],
    font_mono=["ui-monospace", "SFMono-Regular", "Consolas", "monospace"],
).set(
    body_background_fill="#F8F9FB",
    body_text_color="#101828",
    block_background_fill="#FFFFFF",
    block_border_color="#E4E7EC",
    block_title_text_color="#101828",
    block_title_text_weight="600",
    block_title_background_fill="none",
    block_label_background_fill="none",
    block_label_text_color="#526070",
    input_border_color="#D0D5DD",
    input_border_color_focus="#24783A",
    button_primary_background_fill="#24783A",
    button_primary_background_fill_hover="#1C6230",
    button_primary_text_color="#FFFFFF",
    button_secondary_background_fill="#FFFFFF",
    button_secondary_border_color="#D0D5DD",
    button_secondary_text_color="#101828",
    button_large_radius="10px",
)

# The MCBI logo, embedded in the page. Leave empty to show no logo.
LOGO_URI = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAGAAAABgBAMAAAAQtmoLAAABWGlDQ1BJQ0MgUHJvZmlsZQAAeJx9kLFLw1AQxr9WpaB1EB0cHDKJQ5SSCro4tBVEcQhVweqUvqapkMZHkiIFN/+Bgv+BCs5uFoc6OjgIopPo5uSk4KLleS+JpCJ6j+N+fO+74zggOW5wbvcDqDu+W1zKK5ulLSX1jAS9IAzm8Zyur0r+rj/j/T703k7LWb///43Biukxqp+UGcZdH0ioxPqezyXvE4+5tBRxS7IV8onkcsjngWe9WCC+JlZYzagQvxCr5R7d6uG63WDRDnL7tOlsrMk5lBNYxA48cNgw0IQCHdk//LOBv4BdcjfhUp+FGnzqyZEiJ5jEy3DAMAOVWEOGUpN3ju53F91PjbWDJ2ChI4S4iLWVDnA2Rydrx9rUPDAyBFy1ueEagdRHmaxWgddTYLgEjN5Qz7ZXzWrh9uk8MPAoxNskkDoEui0hPo6E6B5T8wNw6XwBA6diE8HYWhMAAAAwUExURQ0hUvT09gAAAZObsGBtjTZHb7G3xgMMYEdWenqFngAFOwkcTrzBzgofUAADNwAGOwGJW2AAAAAQdFJOU/7+AP7+/v4M/v7+n/5aX5QJ5Z3iAAAKhklEQVR42oWYe3BU1R3HP/e12XWTcA8baBA1y6qjFiS7JRXEAotofQThhjQVlWmTYh07o06KY+uMzriUPrTVEnzXacdYoUVRudqm1Vp1M/hoRXExgFF5rBJehrBrEswm+7j949yFbAC7/9y995zf+/y+v9/vKCFKf0YWmjzNuwmNtG8Ayx6zrowhsGxumHu5+/LqGfUY2a8laNrQdLGFPi1hLHv5AOB/r37f5JIdain/DdfdZ2lV6w+y0M40oz9+9IJHJhslWzRRos8rTUDZV3sHfZN6ypPjXvNm1j1nG4VTSGiyXzh3VQCVN/KE60+zNP8KDRb01jedyoYXwj4vzuD4LKnIuC/3fFn1u5+mlDeiFRNOLsG6LkzGSetKPgpmF5C9EdosBh4xTkZgvforiFqami38E2tTIRlGz6vEwnDVBuMkBB2r9EmYHWvhhkzKzqVScT1v5n3Ewbq4/iReei66eOes1/V9h7561/1SyNXuzJd/hX7oy23+sRIMf3hpE4kREtMAll522ZUWuXeI6pCHAdsa4yVr7vcq6rYUUt47Y+iztktm33oVvUI7HFkdxX9GtkQlY89DuucgtWZPnDXv9PrPXNH/k3Ef7fdfsSPnfeKvj0P2SW/3aAnWXAsRTPbPiRvTkuCkAcUE/zlxlMBhvLM2uyJcG16xINpjPxY3liUBq7h0dGsUFqL7Pj76uxIbfm+BPv5IjkgS4J5WQK8AMGbb6BWoff5vjJLgt4Dc5IU0JAGIA+QAyL4Jr5HOc9Q+LsEqtMlk83ml3BQAndKVi9sbKxNOgorTs4AOGB0fS2acnxxtWEI+XrSe9/jnJRiox3bX9GJQku6T44oB/0FTbSBaZFa/zl0x3afUnmL+D8dyKsANHdIGg49dxkWCxe0yqJXuu94rnyuwUUdpVNyvtTd5tHBzU76/VCJRKcH6QbiEoXa4TWld8vmneqps2P3kpAGoOD2LCobcz9zi/vCqVsIOuenDZcUTJx8DFqjwD/eAu148HOuZTlOcJg7MLQwGZWbE5NoNoIQoJEebXHPnzZF4U5+Fsm293rf47xWjdSqbjA62VKktBqDeWT0lfunuPVsIjj9n5/iGkaHEKJ08oAlr3HoA/gvAWQ//Y/eCrX3OktzuAzUt7+kbesoAnAwAIxMLqtFhjbJLba3qXb0t35i6YtvqbyVePrRx5felFa5j6i0l5JP5qHxjDmRt5jvbztQ363Xvtd2iBaZuMg+DYTFttTTipVZCrZI2Mlue0PVVK6tAmagEoKF6/tWdUv4kuassxAqXwIWbcrNBAIpoCAAtE4rHxV2uOE+1o/K4SGxT6iL9DgBJgA1O9aAEVktGopBVZf6iSkjXto7bkgaY+rkGDOZnVkyV9PLoHrVUFzWzOQCjJbNJumtI5kT6s5pNFkA8WUQ+j3sQbUk27shCAFpyzwN4exoCNoDfZdzMVNdJYQAv84VVUqHEJJlovir5/lIRW8NBgOGJzqtS2caA/B7sbUkA5I7BfNGrURc5XU5CSH8qQsZYd/1adoywCyDyyIDMLp/6kDwS1EhZF46Bey8FE1hyQYXUaMRYJkWrnz10LlCepGhbwpUoRBQsPG66Vq2Vf3wmhlyWkasYVRS7oFP4myXj/APS8VlFlEuF4idU0UI1qcGoG8dw0jVWT6WKiCsJzhFCCOmCYS5aVkS7H6bkv1xOLHeZCyGEuFQv6STyM4ISw4w/1L3n+jGS+Jrm5H0X03G6d8k4OIXU+6cmiLU8UO2qq6Zdw84aniiVcPsHtRfvZRYNEq5TX2SKHjDdwO37ICUTZCMq4KhwXk87Em3TfxO/cQHFH5aioreKqZLAYEpjGag6nd0L3DAmfbWXuL3RUFwWo8SzA23y0wjjP8hgqnNQeYNnJZPBtwPRNlelK2UYlJao5aZkZfB8niEowmKNMCNCCBFYP5FO6R335CiCyG8jQghRpYhv4xNlBIUQk4Q5341fJCyD6JWCWrSAG7EJDWK+aBFokxd8ctu/De92L8D5h3J7Xk4cBJzNXwG+z/S0qegAeSW909OtPqPqiXynD7cOJLX0+Mv3cqxQzhqZck9YejqYZFwaJao6prK9Nl2QPvHl7r/Qf1v4WDPV1dD1UDxaNCo/z1LShJQASoOwpKJc+ZR5i4iBVg2GuEU5/T4UIYQQujAhYq4gWC6E8rCY3SKEEM0gNLPzjBhPT2g3WoQSFuARQoiAJGtWVbUPtayVHUEXH2vmDiweWVP3Ys3T5aRre/qhAJC3+DmQCqrWNPLL5uALurU/0VUYWKzuem3XlmCoNnnrtW7RvT7Jc6kgrxuEEHUiIIRXCBEAiAUUz8N1M2YseNg0I16AiBDCEhMik5SJhAjVrhHVhiKe6BRiAoARv0lRFsy4uM40byq3ZLhF4GnRLISo6g9xXkgRUTFLmIoQzW5HsEZZtqAubgbcJsUjhKmIJp8Q5ooVatZ6iYlk0P7s1gRIr4qtiyqWPt1xcwNmx8lde5Rgh00otE+ExXIhYuL4ZLBA0cJm3XFEnrhWCCFmiIpQiFCIlipFNApTOUZgYXhjo1BcmIqY9V0hAoRCKkwP5s2N0/H8FdeGlZ112UzMvq+zuthptJp4R1KoH4ISYtGjfn+fFy4o2/4FQLHxA2oSAJG9q2/D+d6eLTUfTUYFdQ/D99LPJ8uzzQBLj+uyH0BLXnSEsKd9C7uCoELH1UHHrvm9nf9L+EVg5ajJLVsN/EC7PoaT/SXaunq3hfvETGmiz/Su/ol2eJRCsuVd2XbxUKJm78BpivMj2cJl6w8QqJxmknkwnf/x0tI579eNbfoPE+rPCt+cwjUdtmx0Dd2T1PpMML6IJBn7M76IJBcntxp3rdods+U4oBWS2tKdQMH8ZccJBDN3ZrShnSlPfNF/6ZbYmq3fxrOtaP0M35sZu7/mehMnkZ8Hz3fYRTC2F0XzvzAu0+Cz+f1j9t9xK8aReXyM81b2OHoPPk1l3XDWifLOnIHR+2vvuB9v/RXbWzPUW6NHmrVTDlYNTanoe2r9oYvuPLLf3d749kH/f1Tn3dPmPVim3SVnGrc+DPyNRCL4wcEYbH38zdSsc23/klWp7zT6bNS7nWB7JTMtu2TKqhif0J35GzqtS97C+MXNANzXbaOelUw/dtfcuPbHFWOG164zcHw3t2nzDycAmtgAEOy5O3b7/StjXP3OmEnRaD/gUZyhg4XaDk8sDjt2AGrtUKDQ/baSTG+8fP2YGpcdfDeIA8En79Imb5wx9dygOlP90tm/2UYPJtVrmk4sitduopDg7Gpz4WPL3hw6/cMLe7kmmDUhn2TWj7MnEtTP7gfyZ9rPNBwd3h2vzCQLG69CDwM1j3WcZNrdlbm1cjf7l9sj/zIyXpTyuuldn4iR5XG0tqWLuk864r9+y1ug5Wv295qOsvhFbl99xARtpOoUtw5Ndzxb+TYOg4UrkijdrT6nywvayI0X7jjFJYL1wuabX3dtK6hnfwrQeP2NJZcnJa2DvWTmzgF3JqHwKeCvXVS6v/QihG7rw8mdvqpjFp6997Wl+/z/7zKn/IE/9Q48yhNd424/L8qYq5kTCORtT3n8fWYMRjnJddH/AIeKnxqbB9+FAAAAAElFTkSuQmCC"

_LOGO_TAG = (
    f'<img src="{LOGO_URI}" alt="MCBI" width="52" height="52">'
    if LOGO_URI else ""
)


def header_html(lang):
    return f"""
<header class="mcbi-header">
  {_LOGO_TAG}
  <div class="mcbi-brand">
    <span class="mcbi-title">MCBI EPR</span>
    <span class="mcbi-sub">{t(lang, "brand_sub")}</span>
  </div>
  <span class="mcbi-badge">{t(lang, "badge")}</span>
</header>
"""


def intro_html(title_key, text_key):
    def build(lang):
        return (
            f'<div class="mcbi-intro"><h2>{t(lang, title_key)}</h2>'
            f'<p>{t(lang, text_key)}</p></div>'
        )
    return build


# ---------- "How it works" guide shown at the top for first-time visitors ----------
GUIDE = {
    "en": {
        "title": "New here? How the portal works",
        "steps": [
            ("Look up a battery",
             "Anyone can use the <b>Find</b> tab: type a Battery ID or scan its QR code. No account needed."),
            ("Sign up your organization",
             "Battery importers and sellers open the <b>Organization signup</b> tab and fill in the form. "
             "MCBI checks and approves it."),
            ("Sign in",
             "After approval, press <b>Sign in</b> in the top right corner and enter your email and password."),
            ("Register batteries",
             "Open the <b>Register</b> tab. Add batteries one by one, or upload a file with many at once. "
             "Each battery gets an ID and a QR code."),
            ("Send your yearly report",
             "In the <b>EPR report</b> tab, enter how many batteries you placed on the market each year."),
        ],
        "note": "This is a voluntary pilot. Data is used for testing only.",
    },
    "mn": {
        "title": "Анх удаа орж байна уу? Портал хэрхэн ажилладаг вэ",
        "steps": [
            ("Батарей хайх",
             "<b>Хайх</b> хэсгийг хэн ч ашиглаж болно: батарейн ID-г бичих эсвэл QR кодыг уншуулна. Бүртгэл шаардлагагүй."),
            ("Байгууллагаа бүртгүүлэх",
             "Батарей импортлогч, худалдагч <b>Байгууллага бүртгүүлэх</b> хэсэгт маягтаа бөглөнө. "
             "MCBI шалгаад зөвшөөрнө."),
            ("Нэвтрэх",
             "Зөвшөөрөгдсөний дараа баруун дээд буланд байрлах <b>Нэвтрэх</b> товчийг дараад имэйл, нууц үгээ оруулна."),
            ("Батарей бүртгэх",
             "<b>Бүртгэх</b> хэсэгт батарейгаа нэг нэгээр нь эсвэл файлаар олноор нь нэмнэ. "
             "Батарей бүр ID болон QR код авна."),
            ("Жилийн тайлан илгээх",
             "<b>EPR тайлан</b> хэсэгт жил бүр зах зээлд хэдэн батарей нийлүүлснээ оруулна."),
        ],
        "note": "Энэ бол сайн дурын туршилт. Өгөгдлийг зөвхөн туршилтад ашиглана.",
    },
}


def guide_html(lang):
    g = GUIDE.get(lang, GUIDE["en"])
    items = "".join(
        f'<li><span class="mcbi-guide-num">{i}</span>'
        f'<div><b>{title}</b><br><span>{text}</span></div></li>'
        for i, (title, text) in enumerate(g["steps"], 1)
    )
    return (f'<details class="mcbi-guide" open><summary>{g["title"]}</summary>'
            f'<ol>{items}</ol><p class="mcbi-guide-note">{g["note"]}</p></details>')


def sample_html(lang):
    """The demo passport on the homepage: QR code and link, open to anyone."""
    link = f"/b/{SAMPLE_ID}?lang={lang}"
    return (f'<div class="mcbi-dash-box mcbi-sample-card"><a href="{link}" target="_blank" '
            f'rel="noopener"><img class="mcbi-qr" src="{SAMPLE_QR}" '
            f'alt="{t(lang, "qr_alt")} {SAMPLE_ID}"></a>'
            f'<div><span class="mcbi-sample-tag">ЖИШЭЭ / SAMPLE</span>'
            f'<h4>{t(lang, "sample_title")}</h4><p>{t(lang, "sample_text")}</p>'
            f'<a class="mcbi-sample-link" href="{link}" target="_blank" rel="noopener">'
            f'{t(lang, "sample_open")} →</a></div></div>')


SAMPLE_QR = image_data_uri(make_qr(SAMPLE_ID))


def step_html(number, key):
    def build(lang):
        return (f'<h3 class="mcbi-step-title"><span>{number}</span>'
                f'{t(lang, key)}</h3>')
    return build


def plain_title_html(key):
    def build(lang):
        return f'<h3 class="mcbi-step-title">{t(lang, key)}</h3>'
    return build


def small_title_html(key):
    return lambda lang: f'<h4 class="mcbi-form-title">{t(lang, key)}</h4>'


def edit_header_html(lang):
    return (f'<h3 class="mcbi-step-title">{t(lang, "edit_title")}</h3>'
            f'<p class="mcbi-small">{t(lang, "edit_note")}</p>')


def footer_md(lang):
    return (f"---\n**MCBI EPR Pilot — N-064** · {t(lang, 'footer')} · v{VERSION}\n\n"
            f"{t(lang, 'footer_links')}")


CSS = """
.gradio-container { max-width: 100% !important; width: 100% !important;
  margin: 0  !important; box-sizing: border-box; }
@media (max-width: 640px) {
  .gradio-container .main { width: 100% !important; box-sizing: border-box;
    padding-left: 12px !important; padding-right: 12px !important; }
  .mcbi-card { padding: 14px !important; }
}
.mcbi-header { display: flex; align-items: center; gap: 14px; flex-wrap: wrap;
  padding: 8px 0 4px; }
.mcbi-brand { display: flex; flex-direction: column; flex: 1; min-width: 180px; }
.mcbi-title { font-size: 22px; font-weight: 700; letter-spacing: .02em;
  color: #24783A; }
.mcbi-sub { font-size: 13px; color: #526070; }
.mcbi-badge { font-size: 12px; font-weight: 600; letter-spacing: .08em;
  color: #8A5300; background: #FBF0DC; padding: 6px 10px; border-radius: 999px; }
.mcbi-guide { background: #F3FAF5; border: 1px solid #D5E8DA; border-radius: 12px;
  padding: 12px 16px; margin: 6px 0 10px; }
.mcbi-guide summary { cursor: pointer; font-weight: 700; font-size: 16px; color: #24783A; }
.mcbi-guide ol { list-style: none; padding: 0; margin: 12px 0 4px;
  display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px; }
.mcbi-guide li { display: flex; gap: 10px; align-items: flex-start; font-size: 14px;
  color: #344054; }
.mcbi-guide-num { flex: 0 0 26px; height: 26px; border-radius: 50%; background: #24783A;
  color: #fff; font-weight: 700; display: flex; align-items: center; justify-content: center; }
.mcbi-guide-note { font-size: 12px; color: #526070; margin: 8px 0 0; }
.mcbi-intro h2 { margin: 8px 0 4px; font-size: 26px; color: #101828; }
.mcbi-intro p { margin: 0 0 4px; color: #526070; }
.mcbi-card { background: #FFFFFF; border: 1px solid #E4E7EC !important;
  border-radius: 14px !important; padding: 22px !important; }
.mcbi-card-active { border: 2px solid #24783A !important; }
.mcbi-step-title { display: flex; align-items: center; gap: 10px; margin: 0;
  font-size: 17px; font-weight: 600; color: #101828; }
.mcbi-step-title span { width: 28px; height: 28px; border-radius: 50%;
  background: #24783A; color: #FFFFFF; display: inline-flex;
  align-items: center; justify-content: center; font-size: 14px; }
.mcbi-success { display: flex; gap: 14px; align-items: center;
  background: #E8F5EB; border: 1px solid #BFE5C8; border-radius: 14px;
  padding: 16px 20px; margin-bottom: 14px; color: #1C4D2B; }
.mcbi-success strong { display: block; font-size: 17px; color: #1C6230; }
.mcbi-tick { width: 40px; height: 40px; flex-shrink: 0; border-radius: 50%;
  background: #24783A; color: #FFFFFF; display: flex; align-items: center;
  justify-content: center; font-size: 20px; font-weight: 700; }
.mcbi-passport { display: flex; flex-wrap: wrap; background: #FFFFFF;
  border: 1px solid #E4E7EC; border-radius: 16px; overflow: hidden; }
.mcbi-passport-dark { background: #174F28; color: #F8F9FB; padding: 24px;
  display: flex; flex-direction: column; gap: 8px; flex: 1 1 260px;
  align-items: flex-start; }
.mcbi-passport-body { padding: 24px; display: flex; flex-direction: column;
  gap: 12px; flex: 2 1 320px; }
.mcbi-qr { width: 190px; height: 190px; background: #FFFFFF; padding: 8px;
  border-radius: 10px; image-rendering: pixelated; }
.mcbi-eyebrow { font-size: 11px; font-weight: 600; letter-spacing: .12em;
  color: #F5D08A; }
.mcbi-eyebrow-dark { font-size: 11px; font-weight: 600; letter-spacing: .12em;
  color: #8A5300; }
.mcbi-big { font-size: 24px; font-weight: 700; line-height: 1.2;
  color: #FFFFFF !important; }
.mcbi-note svg { flex-shrink: 0; width: 26px; height: 30px; }
button.secondary { border: 1px solid #D0D5DD !important;
  background: #FFFFFF !important; }
button.secondary:hover { background: #F8F9FB !important; }
.mcbi-big-dark { font-size: 24px; font-weight: 700; color: #101828; }
.mcbi-muted-light { font-size: 14px; color: #D5EBDA; }
.mcbi-muted { font-size: 14px; color: #526070; }
.mcbi-id { font-family: 'IBM Plex Mono', monospace; font-size: 13px;
  background: #1C6230; color: #FFFFFF; border-radius: 8px; padding: 8px 10px;
  word-break: break-all; }
.mcbi-row { display: flex; justify-content: space-between; align-items: center;
  gap: 12px; flex-wrap: wrap; }
.mcbi-label { font-size: 15px; font-weight: 600; }
.mcbi-chip { font-size: 13px; font-weight: 600; color: #24783A;
  background: #E8F5EB; padding: 5px 12px; border-radius: 999px; }
.mcbi-grid { margin: 0; display: grid;
  grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: 14px 20px;
  border-top: 1px solid #E4E7EC; padding-top: 16px; }
.mcbi-grid dt { font-size: 12px; color: #526070; }
.mcbi-grid dd { margin: 2px 0 0; font-size: 14px; font-weight: 500;
  word-break: break-word; }
.mcbi-small { margin: 0; font-size: 12px; line-height: 1.5; color: #526070; }
.mcbi-life { list-style: none; margin: 0; padding: 0; display: flex;
  flex-direction: column; gap: 10px; }
.mcbi-life li { display: flex; align-items: center; gap: 10px; font-size: 14px;
  color: #526070; }
.mcbi-life li span { width: 16px; height: 16px; border-radius: 50%;
  border: 2px solid #C3C9D2; box-sizing: border-box; flex-shrink: 0; }
.mcbi-life .mcbi-step-current { color: #101828; font-weight: 600; }
.mcbi-life .mcbi-step-current span { background: #24783A; border: 3px solid #BFE5C8; }
.mcbi-life .mcbi-step-done span { background: #8FD09E; border-color: #8FD09E; }
.mcbi-note { display: flex; gap: 12px; align-items: flex-start;
  background: #FBF0DC; border: 1px solid #EFD5A6; border-radius: 12px;
  padding: 12px 14px; color: #5E3900; font-size: 13px; line-height: 1.45; }
.mcbi-note strong { display: block; font-size: 14px; }
.mcbi-empty { background: #FFFFFF; border: 1.5px dashed #C3C9D2;
  border-radius: 14px; padding: 28px; text-align: center; color: #101828; }
.mcbi-empty span { color: #526070; font-size: 14px; }
#mcbi-lang { min-width: 190px; }
#mcbi-footer { opacity: 0.8; font-size: 0.9em; }
"""




CSS += """
.mcbi-tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 12px; margin-bottom: 14px; }
.mcbi-tile { background: #FFFFFF; border: 1px solid #E4E7EC; border-radius: 14px;
  padding: 14px 16px; display: flex; flex-direction: column; gap: 4px; }
.mcbi-tile span { color: #526070; font-size: 13px; }
.mcbi-tile strong { color: #24783A; font-size: 26px; font-variant-numeric: tabular-nums; }
.mcbi-dash { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
  gap: 12px; }
.mcbi-dash-box { background: #FFFFFF; border: 1px solid #E4E7EC; border-radius: 14px;
  padding: 14px 16px; }
.mcbi-dash-box h4 { margin: 0 0 10px; font-size: 14px; color: #101828; }
.mcbi-bar { display: grid; grid-template-columns: minmax(100px, 48%) 1fr 36px;
  align-items: center; gap: 8px; font-size: 13px; margin: 7px 0; color: #101828; }
.mcbi-bar-label { line-height: 1.3; overflow-wrap: anywhere; }
.mcbi-bar-track { background: #EDF1EE; border-radius: 6px; height: 10px; overflow: hidden; }
.mcbi-bar-track span { display: block; height: 100%; background: #2F8F46; border-radius: 6px; }
.mcbi-bar-n { text-align: right; font-variant-numeric: tabular-nums; color: #526070; }
.mcbi-account { background: #FFFFFF; border: 1px solid #E4E7EC !important;
  border-radius: 14px !important; padding: 10px 16px !important;
  margin: 4px 0 10px; align-items: end; }
.mcbi-account p { margin: 0; }
.mcbi-login-msg { color: #A3261B; background: #FCEDEA; border: 1px solid #F2C6BF;
  border-radius: 8px; padding: 8px 12px; font-size: 14px; margin-top: 6px; }
#mcbi-open-signin { align-self: center; }
"""

# ---------- Dashboard layout: menu on the left on wide screens ----------
CSS += """
#mcbi-dash-head { align-items: center; margin-bottom: 4px; }
#mcbi-dash-head button { align-self: center; }
.mcbi-tiles { grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); }
.mcbi-tile, .mcbi-dash-box, .mcbi-card { box-shadow: 0 1px 2px rgba(16,24,40,.05); }
.mcbi-tile strong { color: #101828; font-size: 28px; }
.mcbi-dash-box h4 { font-size: 15px; font-weight: 600; }
.mcbi-donut { display: flex; align-items: center; gap: 20px; flex-wrap: wrap; }
.mcbi-donut svg { width: 150px; height: 150px; flex: 0 0 150px; }
.mcbi-donut circle:hover { stroke-width: 8; }
.mcbi-donut ul { list-style: none; margin: 0; padding: 0; flex: 1 1 190px; }
.mcbi-donut li { display: grid; grid-template-columns: 10px 1fr auto 38px; gap: 8px;
  align-items: center; font-size: 13px; color: #344054; margin: 6px 0; line-height: 1.3; }
.mcbi-donut i { width: 10px; height: 10px; border-radius: 50%; }
.mcbi-donut b, .mcbi-donut em { font-style: normal; text-align: right;
  font-variant-numeric: tabular-nums; }
.mcbi-donut b { color: #101828; font-weight: 600; }
.mcbi-donut em { color: #526070; }
.mcbi-mine { margin: 12px 0; }
.mcbi-mine h4 { margin-bottom: 2px !important; }
.mcbi-table { overflow-x: auto; margin-top: 10px; }
.mcbi-table table { border: 0 !important; width: 100%; border-collapse: collapse; font-size: 13px; min-width: 760px; }
.mcbi-table th, .mcbi-table td, .mcbi-table tr { border: 0 !important; }
.mcbi-table tbody tr { border-top: 1px solid #E4E7EC !important; }
.mcbi-table th { text-align: left; font-weight: 500; font-size: 12px; color: #526070;
  background: #F8F9FB; padding: 9px 10px; }
.mcbi-table td { padding: 10px; color: #344054;
  vertical-align: middle; }
.mcbi-table a { padding: 0 !important; margin: 0; color: #101828 !important; text-decoration: none; }
.mcbi-table a:hover { text-decoration: underline; }
.mcbi-table small { display: block; color: #526070; font-size: 11px; }
.mcbi-table .mcbi-chip { font-size: 12px; padding: 3px 10px; white-space: nowrap; }
.mcbi-chip-waste { background: #FBF0DC; color: #8A5300; }
.mcbi-field { gap: 4px !important; }
.mcbi-ids { gap: 10px !important; }
.mcbi-err:not(:has(p)) { display: none !important; }
.mcbi-err { padding: 0 !important; border: 0 !important; background: none !important; }
p.mcbi-err-text, p.mcbi-ok-text { margin: 0 !important; font-size: 13px; line-height: 1.4;
  font-weight: 500; }
p.mcbi-err-text { color: #B42318; }
p.mcbi-err-text::before { content: "⚠ "; }
p.mcbi-ok-text { color: #1C6230; }
p.mcbi-ok-text::before { content: "✓ "; }
.mcbi-field:has(.mcbi-err-text) .form { border-color: #D92D20 !important;
  box-shadow: 0 0 0 1px #D92D20 !important; }
.mcbi-open { background: #FFFFFF; border: 1px solid #D0D5DD; border-radius: 8px;
  padding: 8px 14px; font-size: 13px; font-weight: 500; color: #1C6230; cursor: pointer; }
.mcbi-open:hover { background: #E8F5EB; }
.mcbi-history ul { list-style: none; margin: 0; padding: 0; }
.mcbi-history li { border-top: 1px solid #E4E7EC; padding: 10px 0; margin: 0;
  font-size: 13px; color: #344054; overflow-wrap: anywhere; }
.mcbi-history li > span { color: #526070; }
@media (max-width: 640px) {
  .mcbi-list table { min-width: 0; }
  .mcbi-list .mcbi-wide { display: none; }
  .mcbi-list td { padding: 10px 6px; overflow-wrap: anywhere; }
  .mcbi-list td .mcbi-chip, .mcbi-open { white-space: nowrap; overflow-wrap: normal; }
  .mcbi-open { padding: 8px 10px; }
  .mcbi-list th { white-space: nowrap; }
}
#mcbi-pilot { align-items: stretch; margin-bottom: 8px; }
#mcbi-pilot > * { min-width: min(300px, 100%); }
#mcbi-sample-box { flex: 2 1 300px; padding: 0 !important; }
#mcbi-sample-box .mcbi-sample-card { height: 100%; box-sizing: border-box; }
.mcbi-sample-card { display: flex; gap: 14px; align-items: center; }
.mcbi-sample-card > a { flex: 0 0 132px; padding: 0 !important; margin: 0 !important; }
.mcbi-sample-card .mcbi-qr { width: 132px; height: 132px; max-width: none; padding: 0;
  margin: 0; display: block; }
.mcbi-sample-card div a { padding: 0 !important; margin: 0 !important; }
.mcbi-sample-card h4 { margin: 8px 0 4px; }
.mcbi-sample-card p { margin: 0 0 8px; font-size: 13px; color: #526070; }
.mcbi-sample-link { font-weight: 600; font-size: 14px; color: #1C6230 !important; }
.mcbi-sample-tag { font-size: 12px; font-weight: 700; letter-spacing: .06em;
  color: #8A5300; background: #FBF0DC; padding: 4px 10px; border-radius: 999px; }
.mcbi-sample { background: #FBF0DC; border: 1px solid #EFD5A6; border-radius: 12px;
  padding: 12px 14px; margin-bottom: 12px; color: #5E3900; font-size: 14px; }
.mcbi-sample strong { margin-right: 6px; }
.mcbi-form-title { margin: 4px 0; font-size: 15px; font-weight: 600; color: #101828; }
p.mcbi-sale-line { margin: 6px 0 0; font-size: 14px; color: #344054; }
#mcbi-lang .wrap { flex-wrap: nowrap; }
#mcbi-lang label { padding: 7px 10px; }

@media (max-width: 640px) {
  #mcbi-topbar { gap: 8px; }
  #mcbi-brandbox { flex: 1 1 100%; min-width: 100% !important; padding: 0 !important; }
  .mcbi-header { flex-wrap: nowrap; gap: 10px; }
  .mcbi-header img { width: 42px; height: 42px; }
  .mcbi-brand { min-width: 0; }
  .mcbi-sub { font-size: 11px; line-height: 1.3; }
  .mcbi-badge { font-size: 10px; padding: 4px 8px; white-space: nowrap; }
  #mcbi-topbar { gap: 6px !important; }
  #mcbi-lang { min-width: 0 !important; width: max-content !important; flex: 0 0 auto !important; }
  #mcbi-lang .wrap { gap: 6px; }
  #mcbi-lang label { padding: 7px 8px; }
  #mcbi-topbar > #mcbi-voice { order: 1; margin-left: auto; }
  #mcbi-open-signin { order: 2; min-width: 0 !important; width: max-content !important;
    flex: 0 0 auto !important; padding: 8px 12px; }
  #mcbi-dash-head > :first-child { flex: 1 1 100%; min-width: 100% !important; }
  #mcbi-dash-head button { flex: 1 1 auto; }
  .mcbi-intro h2 { font-size: 22px; }
  .mcbi-tiles { grid-template-columns: 1fr 1fr; gap: 10px; }
  .mcbi-tile strong { font-size: 19px; margin-top: auto; white-space: nowrap; }
  .mcbi-dash { grid-template-columns: 1fr; }
  .mcbi-donut { justify-content: center; }
  .mcbi-donut ul { flex-basis: 100%; }
}
@media (min-width: 1000px) {
  .mcbi-dash { grid-template-columns: 1fr 1fr; }
  #mcbi-topbar { justify-content: flex-end; }
  #mcbi-brandbox { position: fixed; left: 0; top: 0; width: 256px; z-index: 61;
    pointer-events: none;
    padding: 0 !important; background: none; border: 0; }
  .mcbi-header { padding: 20px 20px 0; gap: 10px; }
  .mcbi-header img { width: 44px; height: 44px; }
  .mcbi-brand { flex: 1 1 calc(100% - 60px); max-width: calc(100% - 54px); min-width: 0; }
  .mcbi-title { font-size: 19px; }
  .mcbi-sub { font-size: 11px; line-height: 1.35; }
  .mcbi-badge { font-size: 11px; padding: 4px 10px; }
  #mcbi-tabs > .tab-wrapper { position: fixed; left: 0; top: 0; width: 256px;
    height: 100vh; box-sizing: border-box; padding: 188px 14px 16px; background: #FFFFFF;
    border-right: 1px solid #E4E7EC; z-index: 60; margin: 0; display: block; overflow-y: auto; }
  #mcbi-tabs .tab-container { flex-direction: column; align-items: stretch; width: 100%;
    height: auto; overflow: visible; gap: 4px; }
  #mcbi-tabs .tab-container::after { display: none; }
  /* Gradio measures this hidden copy to decide what goes behind "..." */
  #mcbi-tabs .tab-container.visually-hidden button { width: 1px; padding: 0; }
  #mcbi-tabs [role=tab] { display: flex; align-items: center; gap: 12px; height: auto;
    min-height: 42px; padding: 9px 12px; border-radius: 8px; border: 0; text-align: left;
    white-space: normal; font-size: 14px; font-weight: 500; color: #344054; line-height: 1.3; }
  #mcbi-tabs [role=tab]::after { display: none; }
  #mcbi-tabs [role=tab]:hover { background: #F3F5F7; }
  #mcbi-tabs [role=tab].selected { background: #E8F5EB; color: #1C6230; font-weight: 600; }
  #mcbi-tabs [role=tab]::before { content: ""; width: 20px; height: 20px; flex: 0 0 20px;
    background: currentColor; -webkit-mask: var(--icon) center / contain no-repeat;
    mask: var(--icon) center / contain no-repeat; }
  #mcbi-tabs [role=tab][data-tab-id=dashboard]::before { --icon: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M3 11l9-8 9 8M5 9.5V21h5v-6h4v6h5V9.5'/%3E%3C/svg%3E\"); }
  #mcbi-tabs [role=tab][data-tab-id=find]::before { --icon: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14M16 16l5 5'/%3E%3C/svg%3E\"); }
  #mcbi-tabs [role=tab][data-tab-id=register]::before { --icon: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M4 8h14v10H4zM18 11h3v4h-3M11 10.5v5M8.5 13h5'/%3E%3C/svg%3E\"); }
  #mcbi-tabs [role=tab][data-tab-id=mine]::before { --icon: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01'/%3E%3C/svg%3E\"); }
  #mcbi-tabs [role=tab][data-tab-id=epr]::before { --icon: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M4 20V10M10 20V4M16 20v-7M21 20H3'/%3E%3C/svg%3E\"); }
  #mcbi-tabs [role=tab][data-tab-id=second-life]::before { --icon: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M4 12a8 8 0 0 1 14-5l2 2M20 4v5h-5M20 12a8 8 0 0 1-14 5l-2-2M4 20v-5h5'/%3E%3C/svg%3E\"); }
  #mcbi-tabs [role=tab][data-tab-id=organization]::before { --icon: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M4 21V4h10v17M14 9h6v12M3 21h18M8 8h2M8 12h2M8 16h2'/%3E%3C/svg%3E\"); }
  #mcbi-tabs [role=tab][data-tab-id=admin]::before { --icon: url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6zM9 12l2 2 4-4'/%3E%3C/svg%3E\"); }
}
"""

# Room for the left menu. Gradio rewrites the selectors in CSS so that they only
# match inside the page container; rules for the container itself go in <head>.
LAYOUT_HEAD = """<style>
@media (min-width: 1000px) {
  /* nothing is wider than the page; no empty sideways scroll bar */
  html, body { overflow-x: clip; }
  body .gradio-container { padding-left: 256px !important; box-sizing: border-box !important; }
  body .gradio-container .main.app { max-width: 1280px !important; margin: 0 auto !important;
    padding: 16px 28px 24px !important; box-sizing: border-box !important; }
}
@media (max-width: 640px) {
  body .gradio-container .main.app { padding: 12px 12px 24px !important; }
}
</style>"""

# An old error pop-up closes by itself as soon as the user tries again.
TOAST_HEAD = """<script>document.addEventListener('click', (e) => {
  if (!e.isTrusted || !e.target.closest('button') || e.target.closest('.toast-wrap')) return;
  document.querySelectorAll('.toast-close').forEach((b) => b.click());
}, true);</script>"""

# Always use the light design. The colours are made for a light page; in a
# browser set to dark mode Gradio would turn the text white on light boxes.
FORCE_LIGHT_HEAD = """<script>
(function () {
  function light() { if (document.body) document.body.classList.remove('dark'); }
  function watch() {
    light();
    new MutationObserver(light).observe(document.body,
      {attributes: true, attributeFilter: ['class']});
  }
  // Gradio may add this script after the page has loaded.
  if (document.body) watch();
  else document.addEventListener('DOMContentLoaded', watch);
})();
</script>
<meta name="color-scheme" content="light">"""


# Words that Gradio itself puts on the page. It has no Mongolian and follows the
# browser, not the switch on this page: {English: Mongolian}.
BUILT_IN_WORDS = {
    "More tabs": "Бусад цэс", "Settings": "Тохиргоо",
    "Built with Gradio": "Gradio дээр бүтээв", "Radio": "Сонголт",
    "Gradio footer navigation": "Доод цэс", "Empty value": "Хоосон",
    "Drop File Here": "Файлаа энд чирж оруулна уу", "- or -": "- эсвэл -",
    "or": "эсвэл", "Click to Upload": "Дарж файл сонгоно уу",
    "Error": "Алдаа", "Warning": "Анхааруулга", "Info": "Мэдээлэл",
    "Copy": "Хуулах", "Copied": "Хуулсан", "Clear": "Арилгах", "Close": "Хаах",
    "Cancel": "Болих", "Download": "Татах", "Remove this file": "Файлыг хасах",
    "Remove file": "Файлыг хасах", "Upload file": "Файл оруулах",
    "Dismiss": "Хаах", "Loading...": "Ачаалж байна...", "Use via API": "API",
    "Stop Recording": "Бичлэг зогсоох", "logo": "лого",
    "Click to upload or drop files": "Дарж эсвэл чирж файл оруулна уу",
    "Open calendar": "Хуанли нээх", "YYYY-MM-DD": "ОООО-СС-ӨӨ", "Connection lost": "Холболт тасарсан",
}
WORDS_HEAD = "<script>(function () { var MN = " + json.dumps(
    BUILT_IN_WORDS, ensure_ascii=False) + """, EN = {};
  Object.keys(MN).forEach(function (k) { EN[MN[k]] = EN[MN[k]] || k; });
  var names = ['aria-label', 'title', 'placeholder', 'alt'], waiting = false;
  function own(e) { return e && e.closest('.mcbi-passport, .mcbi-table, #mcbi-voice, script, style'); }
  function run() {
    waiting = false;
    var r = document.querySelector('#mcbi-lang input:checked');
    if (!r) return;
    var mn = r.value === 'mn', words = mn ? MN : EN;
    document.documentElement.lang = mn ? 'mn' : 'en';
    function change(old) {
      var word = old.trim();
      if (word === 'common.complete') return mn ? 'Бэлэн' : 'Done';
      return Object.prototype.hasOwnProperty.call(words, word) ? old.replace(word, words[word]) : old;
    }
    var walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT), n, v;
    while ((n = walk.nextNode())) {
      v = change(n.data);
      if (v !== n.data && !own(n.parentElement)) n.data = v;
    }
    document.querySelectorAll('[aria-label],[title],[placeholder],[alt]').forEach(function (e) {
      names.forEach(function (a) {
        var old = e.getAttribute(a);
        if (old && (v = change(old)) !== old && !own(e)) e.setAttribute(a, v);
      });
    });
  }
  function soon() { if (!waiting) { waiting = true; setTimeout(run, 60); } }
  function watch() {
    new MutationObserver(soon).observe(document.body, {childList: true, subtree: true,
      characterData: true, attributes: true, attributeFilter: names});
    document.addEventListener('change', soon, true); soon();
  }
  if (document.body) watch(); else document.addEventListener('DOMContentLoaded', watch);
})();</script>"""


# ---------- Language-aware components ----------
# Every component whose text depends on the language is created with mk().
# mk() fills in the starting text and remembers how to re-translate the
# component, so switching language needs no extra code per component.

L0 = DEFAULT_LANG
TRANSLATABLE = []   # (component, {property: text key or function(lang)})


def mk(component_class, spec, **kwargs):
    initial = {
        prop: (source(L0) if callable(source) else t(L0, source))
        for prop, source in spec.items()
    }
    component = component_class(**initial, **kwargs)
    TRANSLATABLE.append((component, spec))
    return component


def translation_updates(lang):
    updates = []
    for _component, spec in TRANSLATABLE:
        updates.append(gr.update(**{
            prop: (source(lang) if callable(source) else t(lang, source))
            for prop, source in spec.items()
        }))
    return updates


def required(key):
    """Label of a field that must be filled in."""
    return lambda lang: t(lang, key) + " *"


ERROR_SLOTS = {}


def edited(box):
    """The event for "the user changed this box". Gradio 6.34 misses the first
    input event of a text box, so text boxes use the change event."""
    return box.change if isinstance(box, (gr.Textbox, gr.DateTime)) else box.input


@contextmanager
def field_box(field, **column):
    """A form field with room for its message below."""
    with gr.Column(min_width=160, elem_classes="mcbi-field", **column):
        yield
        ERROR_SLOTS[field] = gr.HTML("", elem_classes="mcbi-err")


def bulk_intro_text(lang):
    return t(lang, "bulk_intro", max=MAX_CSV_ROWS)


with gr.Blocks(title="MCBI EPR Portal") as demo:
    session = gr.State(None)      # the signed-in organization (per browser tab)
    signin_open = gr.State(False)  # is the sign-in panel unfolded?

    with gr.Row(equal_height=True, elem_id="mcbi-topbar"):
        mk(gr.HTML, {"value": header_html}, elem_id="mcbi-brandbox")
        lang = gr.Radio(
            list(LANGUAGES), value=L0, show_label=False, container=False,
            elem_id="mcbi-lang", scale=0, min_width=200
        )
        # Sign-in lives in the top right corner; the form opens on click.
        open_signin_button = mk(gr.Button, {"value": "btn_open_signin"},
                                variant="primary", size="sm", scale=0,
                                min_width=110, elem_id="mcbi-open-signin")

    # ---------- Sign in once; every tab below uses it ----------
    with gr.Column(elem_classes="mcbi-account", visible=False) as login_box:
        mk(gr.Markdown, {"value": "signin_hint"})
        with gr.Row():
            acct_email = mk(gr.Textbox, {"label": "acct_email"},
                elem_id="mv-acct-email")
            acct_password = mk(gr.Textbox, {"label": "acct_password"},
                               type="password")
            signin_button = mk(gr.Button, {"value": "btn_signin"},
                               variant="primary", scale=0, min_width=140,
                elem_id="mv-signin-button")
        login_msg = gr.HTML("")
        with gr.Row(equal_height=True):
            mk(gr.Markdown, {"value": "no_account"})
            go_signup_button = mk(gr.Button, {"value": "btn_go_signup"},
                                  variant="secondary", size="sm", scale=0,
                                  min_width=200)
    with gr.Row(visible=False, elem_classes="mcbi-account") as account_bar:
        account_md = gr.Markdown("")
        signout_button = mk(gr.Button, {"value": "btn_signout"},
                            variant="secondary", scale=0, min_width=140,
            elem_id="mv-signout-button")

    with gr.Tabs(selected="dashboard", elem_id="mcbi-tabs") as main_tabs:

        # ---------- Dashboard (opens first; public counts + own batteries) ----------
        with mk(gr.Tab, {"label": "tab_dash"}, id="dashboard") as dash_tab:
            # What the pilot is, for a shop, and a passport anyone can try
            with gr.Row(elem_id="mcbi-pilot"):
                with gr.Column(scale=3, min_width=300, elem_classes="mcbi-card"):
                    mk(gr.HTML, {"value": intro_html("pilot_title", "pilot_text")})
                    join_button = mk(gr.Button, {"value": "btn_join"},
                                     variant="primary", size="lg",
                                     elem_id="mv-join-button")
                mk(gr.HTML, {"value": sample_html}, elem_id="mcbi-sample-box")
            join_button.click(fn=lambda: gr.Tabs(selected="organization"),
                              inputs=[], outputs=main_tabs
                              ).then(fn=None, js=SCROLL_TOP_JS)
            with gr.Row(equal_height=True, elem_id="mcbi-dash-head"):
                mk(gr.HTML, {"value": intro_html("dash_title", "dash_intro")})
                dash_button = mk(gr.Button, {"value": "btn_dash"},
                                 variant="secondary", scale=0, min_width=120,
                                 elem_id="mv-dash-button")
                add_new_button = mk(gr.Button, {"value": "btn_add_new"},
                                    variant="primary", scale=0, min_width=190)
            dash_out = gr.HTML("")
            dash_button.click(fn=dashboard_html, inputs=[session, lang],
                              outputs=dash_out)
            dash_tab.select(fn=dashboard_html, inputs=[session, lang],
                            outputs=dash_out)
            all_mine_button = mk(gr.Button, {"value": "btn_all_mine"},
                                 variant="secondary", elem_id="mv-all-mine")
            add_new_button.click(fn=lambda: gr.Tabs(selected="register"),
                                 inputs=[], outputs=main_tabs)

        # ---------- 1. Public lookup (QR links open here) ----------
        with mk(gr.Tab, {"label": "tab_find"}, id="find") as find_tab:
            mk(gr.HTML, {"value": intro_html("find_title", "find_intro")})
            with gr.Row(equal_height=True):
                lookup_id = mk(
                    gr.Textbox, {"label": "battery_id"},
                    placeholder="MCBI-8B675499...", scale=4,
                    elem_id="mv-lookup-id"
                )
                lookup_button = mk(
                    gr.Button, {"value": "btn_find"}, variant="primary",
                    scale=1, size="lg",
                    elem_id="mv-lookup-button"
                )
            lookup_card = gr.HTML(message_card(t(L0, "lookup_sample")))
            lookup_link = mk(
                gr.Textbox,
                {"label": "public_link", "info": "public_link_info"},
                interactive=False, buttons=["copy"], visible=False
            )

            for trigger in (lookup_button.click, lookup_id.submit):
                trigger(
                    fn=find_battery,
                    inputs=[lookup_id, lang],
                    outputs=[lookup_card, lookup_link]
                ).then(
                    fn=None,
                    inputs=[lookup_id, lookup_link],
                    js=SYNC_URL_JS
                )

        # ---------- 2. Registration (needs sign-in) ----------
        with mk(gr.Tab, {"label": "tab_register"}, id="register") as register_tab:
            mk(gr.HTML, {"value": intro_html("reg_title", "reg_intro")})

            with gr.Column(elem_classes="mcbi-card"):
                mk(gr.HTML, {"value": step_html(1, "step1")})
                mk(gr.Markdown, {"value": "company_note"})
                mk(gr.Markdown, {"value": "required_note"})
                with gr.Row():
                    with field_box("category"):
                        category = mk(
                            gr.Dropdown,
                            {"choices": category_choices, "label": required("category")},
                            value=None,
                            elem_id="mv-category"
                        )
                with gr.Row():
                    with field_box("chemistry"):
                        chemistry = mk(
                            gr.Dropdown,
                            {"choices": chemistry_choices, "label": required("chemistry")},
                            value=None,
                            elem_id="mv-chemistry"
                        )
                    with field_box("weight"):
                        weight = mk(gr.Number, {"label": required("weight_kg")},
                                    value=None,
                            elem_id="mv-weight")
                with field_box("weight_source"):
                    weight_source = mk(
                        gr.Radio, {"label": required("weight_source"),
                                   "info": "weight_source_info",
                                   "choices": weight_source_choices},
                        value=None, elem_id="mv-weight-source")
                weight_source.change(
                    fn=lambda source: gr.update(interactive=False, value=None)
                    if source == "unknown" else gr.update(interactive=True),
                    inputs=weight_source, outputs=weight)
                with gr.Row():
                    with field_box("capacity"):
                        capacity = mk(gr.Number, {"label": required("capacity")},
                                      value=None,
                            elem_id="mv-capacity")
                    capacity_unit = mk(
                        gr.Radio, {"label": "unit"},
                        choices=list(CAPACITY_UNITS), value="Wh",
                        elem_id="mv-capacity-unit"
                    )
                    with field_box("voltage"):
                        voltage = mk(
                            gr.Number,
                            {"label": "voltage", "info": "voltage_info"},
                            value=None,
                            elem_id="mv-voltage"
                        )

            with gr.Column(elem_classes="mcbi-card"):
                mk(gr.HTML, {"value": step_html(2, "step2")})
                with field_box("granularity"):
                    granularity = mk(
                        gr.Radio,
                        {"choices": level_choices, "label": required("reg_level")},
                        value=None,
                        elem_id="mv-granularity"
                    )
                level_hint_box = gr.Markdown(level_hint(L0, None))
                with gr.Column(elem_classes="mcbi-ids"):
                    with field_box("model_id"):
                        model_id = gr.Textbox(
                            label=id_label(L0, "model_id", None), visible=False,
                            elem_id="mv-model-id"
                        )
                    with field_box("batch_number"):
                        batch_number = gr.Textbox(
                            label=id_label(L0, "batch_number", None), visible=False,
                            elem_id="mv-batch-number"
                        )
                    with field_box("serial_number"):
                        serial_number = gr.Textbox(
                            label=id_label(L0, "serial_number", None), visible=False,
                            elem_id="mv-serial-number"
                        )
                    no_serial = mk(
                        gr.Checkbox, {"label": "no_serial", "info": "no_serial_info"},
                        value=False, visible=False, elem_id="mv-no-serial")
                    no_serial.change(
                        fn=lambda missing: gr.update(interactive=False, value="")
                        if missing else gr.update(interactive=True),
                        inputs=no_serial, outputs=serial_number)

                with gr.Row():
                    with field_box("name"):
                        name = mk(gr.Textbox, {"label": "name"}, elem_id="mv-name")
                    with field_box("brand"):
                        brand = mk(gr.Textbox, {"label": "brand"}, elem_id="mv-brand")
                with gr.Row():
                    with field_box("ean"):
                        ean = mk(gr.Textbox, {"label": "ean", "info": "ean_info"},
                                 elem_id="mv-ean")
                    with field_box("factory_code"):
                        factory_code = mk(
                            gr.Textbox, {"label": "factory_code",
                                         "info": "factory_code_info"},
                            elem_id="mv-factory-code")
                with gr.Row():
                    with field_box("quantity"):
                        quantity = mk(
                            gr.Number, {"label": "quantity", "info": "quantity_info"},
                            value=None, visible=False, elem_id="mv-quantity")

                granularity.change(
                    fn=id_field_updates,
                    inputs=[granularity, lang],
                    outputs=[model_id, batch_number, serial_number,
                             level_hint_box, quantity, no_serial]
                )

            with gr.Column(elem_classes="mcbi-card"):
                mk(gr.HTML, {"value": step_html(3, "step3")})
                with gr.Row():
                    with field_box("country"):
                        country = mk(
                            gr.Textbox,
                            {"label": required("country"), "placeholder": "country_ph",
                             "info": "country_info"},
                            elem_id="mv-country"
                        )
                    with field_box("manufacture_date"):
                        manufacture_date = mk(
                            gr.Textbox,
                            {"label": required("mfg_date"), "info": "mfg_date_info"},
                            placeholder="2026-09",
                            elem_id="mv-manufacture-date"
                        )
                    status = mk(
                        gr.Dropdown,
                        {"choices": status_choices, "label": "lifecycle_status"},
                        value="original",
                        elem_id="mv-status"
                    )
                with mk(gr.Accordion, {"label": "passport_acc"}, open=False):
                    with gr.Row():
                        with field_box("carbon_footprint"):
                            carbon = mk(gr.Number, {"label": "carbon"},
                                        value=None)
                        with field_box("recycled_content_pct"):
                            recycled = mk(gr.Number, {"label": "recycled"},
                                          value=None)
                        with field_box("state_of_health_pct"):
                            soh = mk(gr.Number, {"label": "soh"},
                                     value=None)
                    with field_box("manufacturer_address"):
                        address = mk(gr.Textbox, {"label": "mfr_address"})

                with mk(gr.Accordion, {"label": "sale_acc"}, open=False,
                        elem_id="mv-sale-acc"):
                    mk(gr.Markdown, {"value": "sale_note"})
                    with gr.Row():
                        with field_box("sold_on"):
                            sold_on = mk(
                                gr.DateTime, {"label": label_of("sold_on")},
                                include_time=False, type="string", elem_id="mv-sold-on")
                        with field_box("buyer_type"):
                            buyer_type = mk(
                                gr.Dropdown, {"label": label_of("buyer_type"),
                                              "info": "buyer_info",
                                              "choices": code_choices("buyer_type", empty=True)},
                                value=None, elem_id="mv-buyer-type")
                        with field_box("return_terms"):
                            return_terms = mk(
                                gr.Dropdown, {"label": label_of("return_terms"),
                                              "choices": code_choices("return_terms", empty=True)},
                                value=None, elem_id="mv-return-terms")

            with gr.Column(elem_classes="mcbi-card"):
                mk(gr.HTML, {"value": step_html(4, "step4")})
                form_message = gr.HTML("", elem_classes="mcbi-err")
                with gr.Row():
                    register_button = mk(
                        gr.Button, {"value": "btn_register"},
                        variant="primary", size="lg", scale=3,
                        elem_id="mv-register-button"
                    )
                    clear_button = mk(
                        gr.Button, {"value": "btn_clear"},
                        variant="secondary", size="lg", scale=1,
                        elem_id="mv-clear-button"
                    )

            last_result = gr.State({})
            with gr.Column(visible=False) as result_group:
                result_card = gr.HTML()
                with gr.Row():
                    battery_id_output = mk(
                        gr.Textbox, {"label": "battery_id"},
                        interactive=False, buttons=["copy"]
                    )
                    register_link = mk(
                        gr.Textbox, {"label": "public_link"},
                        interactive=False, buttons=["copy"]
                    )
                with gr.Row():
                    qr_download = mk(
                        gr.DownloadButton, {"label": "btn_download_qr"},
                        variant="primary", size="lg"
                    )
                    register_another = mk(
                        gr.Button, {"value": "btn_register_another"},
                        variant="secondary", size="lg",
                        elem_id="mv-register-another"
                    )

            battery_fields = [
                category, chemistry, weight, capacity, capacity_unit, voltage,
                granularity, model_id, batch_number, serial_number,
                country, manufacture_date, status, carbon, recycled, soh,
                address, name, brand, ean, quantity,
                factory_code, weight_source, no_serial,
                sold_on, buyer_type, return_terms
            ]
            error_slots = [form_message] + [ERROR_SLOTS[f] for f in ERROR_FIELDS]
            field_of = dict(zip(ERROR_FIELDS, [
                category, chemistry, weight, capacity, voltage, granularity,
                model_id, batch_number, serial_number, name, brand, ean,
                quantity, country, manufacture_date, carbon, recycled, soh,
                address, factory_code, weight_source, sold_on, buyer_type,
                return_terms]))
            # A message disappears as soon as its field is corrected
            for field, box in field_of.items():
                edited(box)(fn=None, js="() => ['', '']",
                            outputs=[ERROR_SLOTS[field], form_message])

            def clear_form():
                return (*clear_battery_fields(), *([""] * len(error_slots)))
            result_outputs = [
                result_group, result_card, battery_id_output, register_link,
                qr_download, last_result
            ]

            register_button.click(
                fn=register_battery,
                inputs=[session] + battery_fields + [lang],
                outputs=result_outputs + battery_fields + error_slots
            ).then(fn=None, js=SHOW_ERROR_JS)

            # "Register another": hide the last result and go back to the top
            register_another.click(
                fn=reset_registration_results,
                inputs=[],
                outputs=result_outputs
            ).then(
                fn=clear_form,
                inputs=[],
                outputs=battery_fields + error_slots
            ).then(fn=None, js=SCROLL_TOP_JS)

            clear_button.click(
                fn=clear_form,
                inputs=[],
                outputs=battery_fields + error_slots
            )

            # ----- many batteries at once -----
            with mk(gr.Accordion, {"label": "bulk_title"}, open=False):
                mk(gr.Markdown, {"value": bulk_intro_text})
                template_button = mk(
                    gr.Button, {"value": "btn_template"}, variant="secondary"
                )
                template_file = mk(
                    gr.File, {"label": "file_word"}, interactive=False
                )
                bulk_input = mk(
                    gr.File, {"label": "bulk_file"},
                    file_types=[".csv"], type="filepath"
                )
                bulk_button = mk(
                    gr.Button, {"value": "btn_bulk"}, variant="primary"
                )
                bulk_result = mk(
                    gr.Textbox, {"label": "bulk_result"},
                    lines=6, interactive=False
                )
                bulk_zip = mk(
                    gr.File, {"label": "bulk_zip"}, interactive=False
                )
                export_mine_button = mk(
                    gr.Button, {"value": "btn_export_mine"},
                    variant="secondary"
                )
                export_mine_file = mk(
                    gr.File, {"label": "file_word"}, interactive=False
                )

                template_button.click(
                    fn=csv_template, inputs=lang, outputs=template_file
                )
                bulk_button.click(
                    fn=bulk_register,
                    inputs=[session, bulk_input, lang],
                    outputs=[bulk_result, bulk_zip]
                )
                export_mine_button.click(
                    fn=export_mine,
                    inputs=[session, lang],
                    outputs=export_mine_file
                )

        # ---------- My batteries (needs sign-in) ----------
        with mk(gr.Tab, {"label": "tab_mine"}, id="mine") as mine_tab:
            mk(gr.HTML, {"value": intro_html("mine_title", "mine_intro")})
            mine_page = gr.State(0)
            mine_id = gr.State("")
            with gr.Column(elem_classes="mcbi-card"):
                with gr.Row(equal_height=True):
                    mine_text = mk(
                        gr.Textbox, {"label": "mine_search", "placeholder": "mine_search_ph"},
                        scale=3, min_width=280, lines=1, max_lines=1,
                        elem_id="mv-mine-search")
                    mine_chem = mk(
                        gr.Dropdown, {"label": "chemistry", "choices": lambda lang: [
                            (t(lang, "mine_all"), "")] + chemistry_choices(lang)},
                        value="", min_width=140)
                    mine_state = mk(
                        gr.Dropdown, {"label": "th_status", "choices": lambda lang: [
                            (t(lang, "mine_all"), "")] + status_choices(lang)},
                        value="", min_width=140)
                mine_button = mk(gr.Button, {"value": "btn_search"}, variant="primary",
                                 elem_id="mv-mine-button")
                mine_table = gr.HTML(
                    "", elem_id="mcbi-mine-table",
                    js_on_load="""element.addEventListener('click', (e) => {
                        const b = e.target.closest('[data-open]');
                        if (b) trigger('click', {id: b.dataset.open}); });""")
                with gr.Row():
                    prev_button = mk(gr.Button, {"value": "btn_prev"}, size="sm",
                                     interactive=False, elem_id="mv-mine-prev")
                    next_button = mk(gr.Button, {"value": "btn_next"}, size="sm",
                                     interactive=False, elem_id="mv-mine-next")
            with gr.Column(visible=False, elem_classes="mcbi-card",
                           elem_id="mcbi-sale") as sale_box:
                sale_summary = gr.HTML("")
                sale_message = gr.HTML("", elem_classes="mcbi-err")
                with gr.Row():
                    with gr.Column(min_width=280) as sale_form:
                        mk(gr.HTML, {"value": small_title_html("sale_form")})
                        sale_day = mk(gr.DateTime, {"label": label_of("sold_on", " *")},
                                      include_time=False, type="string",
                                      elem_id="mv-sale-day")
                        sale_buyer = mk(gr.Radio, {
                            "label": label_of("buyer_type", " *"), "info": "buyer_info",
                            "choices": code_choices("buyer_type")},
                            value=None, elem_id="mv-sale-buyer")
                        sale_terms = mk(gr.Radio, {
                            "label": label_of("return_terms", " *"),
                            "choices": code_choices("return_terms")},
                            value=None, elem_id="mv-sale-terms")
                        sale_button = mk(gr.Button, {"value": "btn_save_sale"},
                                         variant="primary", elem_id="mv-sale-save")
                    with gr.Column(min_width=280) as return_form:
                        mk(gr.HTML, {"value": small_title_html("return_form")})
                        return_day = mk(gr.DateTime, {"label": label_of("returned_on", " *")},
                                        include_time=False, type="string",
                                        elem_id="mv-return-day")
                        return_to = mk(gr.Radio, {
                            "label": label_of("returned_to", " *"),
                            "choices": code_choices("returned_to")},
                            value=None, elem_id="mv-return-to")
                        return_what = mk(gr.Radio, {
                            "label": label_of("returned_battery", " *"),
                            "choices": code_choices("returned_battery")},
                            value="exchange", elem_id="mv-return-what")
                        return_button = mk(gr.Button, {"value": "btn_save_return"},
                                           variant="primary", elem_id="mv-return-save")
            sale_outputs = [sale_box, sale_summary, sale_form, sale_day, sale_buyer,
                            sale_terms, return_form, return_day, return_to, return_what]
            mine_detail = gr.HTML("", elem_id="mcbi-mine-detail")
            with gr.Column(visible=False) as mine_tools:
                with mk(gr.Accordion, {"label": "mine_edit"}, open=False,
                        elem_id="mcbi-mine-edit"):
                    mk(gr.Markdown, {"value": "mine_edit_note"})
                    mine_field = mk(gr.Dropdown, {"label": "edit_field"},
                                    choices=[], value=None)
                    mine_value = gr.Textbox(visible=False, elem_id="mv-mine-value")
                    mine_pick = gr.Dropdown(visible=False, choices=[],
                                            elem_id="mv-mine-pick")
                    mine_reason = mk(gr.Textbox, {
                        "label": required("reason"), "placeholder": "edit_reason_ph"},
                        elem_id="mv-mine-reason")
                    mine_message = gr.HTML("", elem_classes="mcbi-err")
                    mine_save = mk(gr.Button, {"value": "btn_save_edit"},
                                   variant="primary", elem_id="mv-mine-save")
                with mk(gr.Accordion, {"label": "mine_status"}, open=False,
                        elem_id="mcbi-mine-status"):
                    mk(gr.Markdown, {"value": "mine_status_note"})
                    ask_status = mk(gr.Dropdown, {
                        "label": required("new_status"), "choices": status_choices},
                        value=None)
                    ask_reason = mk(gr.Textbox, {"label": required("reason")},
                                    elem_id="mv-ask-reason")
                    ask_message = gr.HTML("", elem_classes="mcbi-err")
                    ask_button = mk(gr.Button, {"value": "btn_send_request"},
                                    variant="primary", elem_id="mv-ask-button")

            all_mine_button.click(fn=lambda: gr.Tabs(selected="mine"),
                                  inputs=[], outputs=main_tabs)
            mine_filters = [mine_text, mine_chem, mine_state]
            mine_list_outputs = [mine_table, mine_page, prev_button, next_button]
            mine_detail_outputs = [mine_id, mine_detail, mine_tools, mine_field]

            def mine_first(session, text, chem, state, lang):
                return mine_list(session, text, chem, state, 0, lang)

            for trigger in (mine_button.click, mine_text.submit, mine_chem.input,
                            mine_state.input, mine_tab.select):
                trigger(fn=mine_first, inputs=[session] + mine_filters + [lang],
                        outputs=mine_list_outputs)
            for button, step in ((prev_button, -1), (next_button, 1)):
                button.click(
                    fn=lambda se, q, c, st, page, la, step=step: mine_list(
                        se, q, c, st, page + step, la),
                    inputs=[session] + mine_filters + [mine_page, lang],
                    outputs=mine_list_outputs)

            def open_mine(session, lang, event: gr.EventData):
                battery_id = str(event._data["id"])
                return (*show_mine(session, battery_id, lang), "", "", "", "", "",
                        *show_sale(session, battery_id, lang))

            mine_table.click(
                fn=open_mine, inputs=[session, lang],
                outputs=mine_detail_outputs + [mine_message, ask_message,
                                               mine_reason, ask_reason,
                                               sale_message] + sale_outputs
            ).then(fn=None, js="""() => document.getElementById('mcbi-sale')
                ?.scrollIntoView({block: 'start', behavior: 'smooth'})""")
            for button, save, boxes in (
                    (sale_button, save_sale, [sale_day, sale_buyer, sale_terms]),
                    (return_button, save_return, [return_day, return_to, return_what])):
                button.click(
                    fn=save, inputs=[session, mine_id] + boxes + [lang],
                    outputs=[sale_message, mine_detail] + sale_outputs
                ).then(fn=mine_list, inputs=[session] + mine_filters + [mine_page, lang],
                       outputs=mine_list_outputs
                ).then(fn=show_mine, inputs=[session, mine_id, lang],
                       outputs=mine_detail_outputs)
            mine_field.change(fn=field_editor, inputs=[session, mine_id, mine_field, lang],
                              outputs=[mine_value, mine_pick, mine_message])
            # Typing removes the old message; emptying the box after a
            # successful save does not remove the confirmation.
            messages = [mine_message, ask_message]
            for box in (mine_value, mine_pick, mine_reason, ask_status, ask_reason):
                edited(box)(fn=None, inputs=[box] + messages, outputs=messages,
                            js="(value, a, b) => value ? ['', ''] : [a, b]")
            mine_save.click(
                fn=save_mine, inputs=[session, mine_id, mine_field, mine_value,
                                      mine_pick, mine_reason, lang],
                outputs=[mine_message, mine_detail, mine_reason]
            ).then(fn=mine_list, inputs=[session] + mine_filters + [mine_page, lang],
                   outputs=mine_list_outputs
            ).then(fn=show_sale, inputs=[session, mine_id, lang], outputs=sale_outputs)
            ask_button.click(
                fn=request_status, inputs=[session, mine_id, ask_status, ask_reason, lang],
                outputs=[ask_message, mine_detail, ask_status, ask_reason])

        # ---------- 3. EPR market report (needs sign-in) ----------
        with mk(gr.Tab, {"label": "tab_epr"}, id="epr") as epr_tab:
            mk(gr.HTML, {"value": intro_html("epr_title", "epr_intro")})
            with gr.Column(elem_classes="mcbi-card"):
                with gr.Row():
                    epr_year = mk(
                        gr.Number, {"label": "epr_year"},
                        value=datetime.now(LOCAL_TZ).year, precision=0,
                        elem_id="mv-epr-year"
                    )
                    epr_category = mk(
                        gr.Dropdown,
                        {"choices": category_choices, "label": "category"},
                        value=None,
                        elem_id="mv-epr-category"
                    )
                with gr.Row():
                    epr_units = mk(
                        gr.Number, {"label": "epr_units"},
                        value=None, precision=0,
                        elem_id="mv-epr-units"
                    )
                    epr_weight = mk(
                        gr.Number, {"label": "epr_weight"},
                        value=None,
                        elem_id="mv-epr-weight"
                    )
                with gr.Row():
                    save_report_button = mk(
                        gr.Button, {"value": "btn_save_report"},
                        variant="primary", size="lg", scale=3,
                        elem_id="mv-save-report-button"
                    )
                    show_reports_button = mk(
                        gr.Button, {"value": "btn_show_reports"},
                        variant="secondary", size="lg", scale=1,
                        elem_id="mv-show-reports-button"
                    )
                epr_result = mk(
                    gr.Textbox, {"label": "result"}, interactive=False
                )
                epr_table = gr.Markdown("")

            save_report_button.click(
                fn=save_report,
                inputs=[session, epr_year, epr_category, epr_units,
                        epr_weight, lang],
                outputs=[epr_result, epr_table]
            )
            show_reports_button.click(
                fn=show_reports,
                inputs=[session, lang],
                outputs=epr_table
            )

        # ---------- Second life (needs sign-in) ----------
        with mk(gr.Tab, {"label": "tab_second"}, id="second-life") as sl_tab:
            mk(gr.HTML, {"value": intro_html("sl_title", "sl_intro")})

            with gr.Column(elem_classes="mcbi-card"):
                mk(gr.HTML, {"value": plain_title_html("sl_market_title")})
                mk(gr.Markdown, {"value": "sl_market_hint"})
                with gr.Row():
                    sl_category = gr.Dropdown(
                        choices=[(t(L0, "sl_any"), "")] + category_choices(L0),
                        value="", label=t(L0, "category"))
                    TRANSLATABLE.append((sl_category, {
                        "label": "category",
                        "choices": lambda lg: [(t(lg, "sl_any"), "")] + category_choices(lg)}))
                    sl_chemistry = gr.Dropdown(
                        choices=[(t(L0, "sl_any"), "")] + chemistry_choices(L0),
                        value="", label=t(L0, "chemistry"))
                    TRANSLATABLE.append((sl_chemistry, {
                        "label": "chemistry",
                        "choices": lambda lg: [(t(lg, "sl_any"), "")] + chemistry_choices(lg)}))
                    sl_min_soh = mk(gr.Number, {"label": "sl_min_soh"}, value=None)
                sl_browse_button = mk(gr.Button, {"value": "btn_browse"},
                                      variant="primary")
                sl_market = gr.Markdown("")
                mk(gr.HTML, {"value": lambda lg: (
                    f'<p class="mcbi-small">{t(lg, "sl_grade_note")}</p>')})
                mk(gr.HTML, {"value": plain_title_html("sl_ask_title")})
                with gr.Row():
                    sl_ask_id = mk(gr.Textbox, {"label": "battery_id"})
                    sl_message = mk(gr.Textbox, {"label": "sl_message"})
                sl_ask_button = mk(gr.Button, {"value": "btn_ask"})
                sl_ask_result = mk(gr.Textbox, {"label": "result"},
                                   interactive=False)

            with gr.Column(elem_classes="mcbi-card"):
                mk(gr.HTML, {"value": plain_title_html("sl_offer_title")})
                mk(gr.Markdown, {"value": "sl_offer_hint"})
                with gr.Row():
                    sl_battery_id = mk(gr.Textbox, {"label": "battery_id"})
                    sl_soh = mk(gr.Number, {"label": "sl_soh"}, value=None)
                with gr.Row():
                    sl_method = mk(
                        gr.Dropdown,
                        {"choices": method_choices, "label": "sl_method"},
                        value=None)
                    sl_tested_on = mk(
                        gr.Textbox,
                        {"label": "sl_tested_on", "info": "sl_tested_on_info"},
                        placeholder=datetime.now(LOCAL_TZ).strftime("%Y-%m-%d"))
                with gr.Row():
                    sl_price = mk(gr.Textbox,
                                  {"label": "sl_price", "placeholder": "sl_price_ph"})
                    sl_note = mk(gr.Textbox,
                                 {"label": "sl_note", "placeholder": "sl_note_ph"})
                with gr.Row():
                    sl_offer_button = mk(gr.Button, {"value": "btn_offer"},
                                         variant="primary", scale=3)
                    sl_withdraw_button = mk(gr.Button, {"value": "btn_withdraw"},
                                            variant="secondary", scale=1)
                sl_offer_result = mk(gr.Textbox, {"label": "result"},
                                     interactive=False)

            with gr.Column(elem_classes="mcbi-card"):
                mk(gr.HTML, {"value": plain_title_html("sl_mine_title")})
                sl_mine_button = mk(gr.Button, {"value": "btn_my_offers"},
                                    variant="secondary")
                sl_mine = gr.Markdown("")

            sl_browse_button.click(
                fn=browse_offers,
                inputs=[session, sl_category, sl_chemistry, sl_min_soh, lang],
                outputs=sl_market)
            sl_ask_button.click(
                fn=ask_for_battery,
                inputs=[session, sl_ask_id, sl_message, lang],
                outputs=sl_ask_result)
            sl_offer_button.click(
                fn=offer_second_life,
                inputs=[session, sl_battery_id, sl_soh, sl_method,
                        sl_tested_on, sl_price, sl_note, lang],
                outputs=[sl_offer_result, sl_mine])
            sl_withdraw_button.click(
                fn=withdraw_offer,
                inputs=[session, sl_battery_id, lang],
                outputs=[sl_offer_result, sl_mine])
            sl_mine_button.click(
                fn=show_my_offers, inputs=[session, lang], outputs=sl_mine)

        # ---------- Organization onboarding ----------
        with mk(gr.Tab, {"label": "tab_org"}, id="organization") as org_tab:
            mk(gr.HTML, {"value": intro_html("org_title", "org_intro")})
            mk(gr.Markdown, {"value": "required_note"})
            org_name_input = mk(gr.Textbox, {"label": required("org_name")})
            org_email_input = mk(gr.Textbox, {"label": required("org_email")})
            org_password_input = mk(
                gr.Textbox, {"label": required("org_password_new")}, type="password"
            )
            with gr.Row():
                org_kind_input = mk(
                    gr.Dropdown,
                    {"choices": kind_choices, "label": required("org_kind")},
                    value=None
                )
                org_country_input = mk(gr.Textbox, {"label": required("org_country")})
            with gr.Row():
                org_id_scheme_input = gr.Dropdown(
                    choices=[("—", "")] + [(x, x) for x in OPERATOR_ID_SCHEMES],
                    value="", label=t(L0, "org_id_scheme"))
                TRANSLATABLE.append((org_id_scheme_input, {"label": "org_id_scheme"}))
                org_id_value_input = mk(
                    gr.Textbox, {"label": "org_id_value", "info": "org_id_info"})
            mk(gr.HTML, {"value": lambda lang: (
                f'<p class="mcbi-small">{t(lang, "org_legal_links")}</p>')})
            org_accept_input = mk(
                gr.Checkbox, {"label": required("org_accept")}, value=False
            )
            org_signup_result = mk(
                gr.Textbox, {"label": "result"}, interactive=False
            )
            org_submit = mk(gr.Button, {"value": "btn_org_submit"},
                            variant="primary")
            org_submit.click(
                fn=create_organization,
                inputs=[org_name_input, org_email_input, org_password_input,
                        org_kind_input, org_country_input,
                        org_id_scheme_input, org_id_value_input,
                        org_accept_input, lang],
                outputs=org_signup_result
            )

        # ---------- 4. Admin ----------
        with mk(gr.Tab, {"label": "tab_admin"}, id="admin"):
            mk(gr.HTML, {"value": intro_html("admin_title", "admin_intro")})
            with gr.Column(elem_classes="mcbi-card"):
                admin_key = mk(
                    gr.Textbox, {"label": "admin_key"}, type="password"
                )
                admin_lock_button = mk(
                    gr.Button, {"value": "btn_admin_lock"},
                    variant="secondary", size="sm"
                )

                recent_records = mk(
                    gr.Textbox, {"label": "recent_regs"},
                    lines=10, interactive=False
                )
                show_regs = mk(gr.Button, {"value": "btn_show_regs"})
                show_regs.click(
                    fn=admin_list_batteries,
                    inputs=[admin_key, lang],
                    outputs=recent_records
                )
                export_all_button = mk(
                    gr.Button, {"value": "btn_export_all"},
                    variant="secondary"
                )
                export_all_file = mk(
                    gr.File, {"label": "file_word"}, interactive=False
                )
                export_all_button.click(
                    fn=export_all,
                    inputs=[admin_key, lang],
                    outputs=export_all_file
                )

            with gr.Column(elem_classes="mcbi-card"):
                mk(gr.Markdown, {"value": "org_section"})
                organizations_result = mk(
                    gr.Textbox, {"label": "organizations"},
                    lines=8, interactive=False
                )
                show_orgs = mk(gr.Button, {"value": "btn_show_orgs"})
                show_orgs.click(
                    fn=list_organizations,
                    inputs=[admin_key, lang],
                    outputs=organizations_result
                )
                approve_org_id = mk(
                    gr.Number, {"label": "approve_id"}, precision=0
                )
                approve_org_result = mk(
                    gr.Textbox, {"label": "approve_result"}, interactive=False
                )
                approve_button = mk(
                    gr.Button, {"value": "btn_approve"}, variant="primary"
                )
                approve_button.click(
                    fn=approve_organization,
                    inputs=[approve_org_id, admin_key, lang],
                    outputs=approve_org_result
                )

            with gr.Column(elem_classes="mcbi-card"):
                market_button = mk(gr.Button, {"value": "btn_market"})
                market_table = gr.Markdown("")
                market_button.click(
                    fn=market_summary,
                    inputs=[admin_key, lang],
                    outputs=market_table
                )

            with gr.Column(elem_classes="mcbi-card"):
                admin_id = mk(gr.Textbox, {"label": "battery_id"})

                with gr.Row():
                    view_button = mk(gr.Button, {"value": "btn_private"})
                    history_button = mk(gr.Button, {"value": "btn_history"})
                admin_result = mk(
                    gr.Textbox, {"label": "private_record"},
                    lines=16, interactive=False
                )
                history_result = mk(
                    gr.Textbox, {"label": "history"},
                    lines=8, interactive=False
                )
                view_button.click(
                    fn=admin_find_battery,
                    inputs=[admin_id, admin_key, lang],
                    outputs=admin_result
                )
                history_button.click(
                    fn=admin_history,
                    inputs=[admin_id, admin_key, lang],
                    outputs=history_result
                )

            with gr.Column(elem_classes="mcbi-card"):
                mk(gr.HTML, {"value": plain_title_html("status_title")})
                with gr.Row():
                    new_status = mk(
                        gr.Dropdown,
                        {"choices": status_choices, "label": "new_status"}
                    )
                    status_reason = mk(gr.Textbox, {"label": "reason"})
                status_result = mk(
                    gr.Textbox, {"label": "result"}, interactive=False
                )
                update_status_button = mk(
                    gr.Button, {"value": "btn_update_status"}
                )
                update_status_button.click(
                    fn=change_status,
                    inputs=[admin_id, new_status, status_reason,
                            admin_key, lang],
                    outputs=status_result
                )

            with gr.Column(elem_classes="mcbi-card"):
                mk(gr.HTML, {"value": plain_title_html("requests_title")})
                requests_button = mk(gr.Button, {"value": "btn_show_requests"})
                requests_box = mk(gr.Textbox, {"label": "requests_title"},
                                  lines=5, interactive=False)
                with gr.Row():
                    request_no = mk(gr.Number, {"label": "request_no"}, precision=0,
                                    value=None)
                    request_note = mk(gr.Textbox, {"label": "request_note"})
                with gr.Row():
                    approve_request = mk(gr.Button, {"value": "btn_approve_request"},
                                         variant="primary")
                    reject_request = mk(gr.Button, {"value": "btn_reject_request"})
                request_result = mk(gr.Textbox, {"label": "result"}, interactive=False)
                requests_button.click(fn=list_status_requests,
                                      inputs=[admin_key, lang], outputs=requests_box)
                for button, decision in ((approve_request, True), (reject_request, False)):
                    button.click(
                        fn=lambda no, note, key, la, decision=decision: decide_request(
                            no, note, decision, key, la),
                        inputs=[request_no, request_note, admin_key, lang],
                        outputs=request_result
                    ).success(fn=list_status_requests, inputs=[admin_key, lang],
                              outputs=requests_box)

            with gr.Column(elem_classes="mcbi-card"):
                mk(gr.HTML, {"value": edit_header_html})
                with gr.Row():
                    edit_field = mk(
                        gr.Dropdown,
                        {"choices": field_choices, "label": "edit_field"}
                    )
                    edit_value = mk(gr.Textbox, {"label": "edit_value"})
                edit_reason = mk(
                    gr.Textbox,
                    {"label": "reason", "placeholder": "edit_reason_ph"}
                )
                edit_result = mk(
                    gr.Textbox, {"label": "result"}, interactive=False
                )
                save_edit_button = mk(gr.Button, {"value": "btn_save_edit"})
                save_edit_button.click(
                    fn=edit_battery,
                    inputs=[admin_id, edit_field, edit_value, edit_reason,
                            admin_key, lang],
                    outputs=edit_result
                )

            # The admin key and everything it revealed are wiped when the
            # admin locks the page, signs out, or switches to another tab,
            # so nothing stays on screen on a shared computer.
            admin_wipe = [
                admin_key, recent_records, export_all_file,
                organizations_result, approve_org_id, approve_org_result,
                market_table, admin_id, admin_result, history_result,
                new_status, status_reason, status_result,
                edit_field, edit_value, edit_reason, edit_result,
                requests_box, request_no, request_note, request_result,
            ]

            def wipe_admin():
                return ("", "", None, "", None, "", "", "", "", "",
                        None, "", "", None, "", "", "", "", None, "", "")

            admin_lock_button.click(fn=wipe_admin, inputs=[],
                                    outputs=admin_wipe)
            for other_tab in (find_tab, dash_tab, register_tab, mine_tab, epr_tab,
                              sl_tab, org_tab):
                other_tab.select(fn=wipe_admin, inputs=[], outputs=admin_wipe)

    mk(gr.Markdown, {"value": footer_md}, elem_id="mcbi-footer")

    # ---------- Signing in and out ----------
    sign_in_outputs = [session, login_box, account_bar, account_md,
                       acct_password, login_msg, open_signin_button]
    # "No account yet?" -> close the sign-in panel, open the signup tab.
    go_signup_button.click(
        fn=lambda: (False, gr.update(visible=False), gr.Tabs(selected="organization")),
        inputs=[], outputs=[signin_open, login_box, main_tabs])
    open_signin_button.click(fn=toggle_signin, inputs=signin_open,
                             outputs=[signin_open, login_box, login_msg])
    for trigger in (signin_button.click, acct_password.submit):
        trigger(
            fn=sign_in,
            inputs=[acct_email, acct_password, lang],
            outputs=sign_in_outputs
        ).then(fn=dashboard_html, inputs=[session, lang], outputs=dash_out
        ).then(fn=mine_first, inputs=[session] + mine_filters + [lang],
               outputs=mine_list_outputs)
    mine_wipe = mine_detail_outputs + [mine_message, ask_message, sale_message,
                                       sale_box, sale_summary]
    signout_button.click(
        fn=sign_out,
        inputs=lang,
        outputs=[session, login_box, account_bar, account_md,
                 open_signin_button]
    ).then(fn=lambda: False, inputs=[], outputs=signin_open).then(fn=wipe_admin, inputs=[], outputs=admin_wipe).then(
        fn=lambda: ("", "", "", ""), inputs=[],
        outputs=[sl_market, sl_mine, sl_offer_result, sl_ask_result]).then(
        # nothing about the organization's batteries stays on screen
        fn=lambda: ("", "", gr.update(visible=False), gr.update(choices=[], value=None),
                    "", "", "", gr.update(visible=False), ""),
        inputs=[], outputs=mine_wipe).then(
        fn=mine_first, inputs=[session] + mine_filters + [lang],
        outputs=mine_list_outputs).then(
        fn=dashboard_html, inputs=[session, lang], outputs=dash_out)

    # ---------- Changing the language ----------
    # Besides the components registered with mk(), a few things depend on
    # what is currently on screen and are redrawn here: the level hint, the
    # three identification labels, the looked-up record, the result card and
    # the "signed in as" line.

    def switch_language(chosen, lookup_value, shown_link, level, last, org):
        # The sample ID waits in the box; its passport opens only after "Find"
        if lookup_value == SAMPLE_ID and not shown_link:
            card = message_card(t(chosen, "lookup_sample"))
        else:
            card, _link = find_battery(lookup_value, chosen)
        result_html = ""
        if last:
            result_html = private_card(
                last, make_qr(last["battery_id"]), chosen
            )
        return translation_updates(chosen) + [
            level_hint(chosen, level),
            gr.update(label=id_label(chosen, "model_id", level)),
            gr.update(label=id_label(chosen, "batch_number", level)),
            gr.update(label=id_label(chosen, "serial_number", level)),
            card,
            result_html,
            account_views(org, chosen)[2],
        ]

    lang.change(
        fn=switch_language,
        inputs=[lang, lookup_id, lookup_link, granularity, last_result, session],
        outputs=[component for component, _spec in TRANSLATABLE] + [
            level_hint_box, model_id, batch_number, serial_number,
            lookup_card, result_card, account_md
        ],
    ).then(fn=None, inputs=lang, js=LANG_URL_JS).then(
        fn=dashboard_html, inputs=[session, lang], outputs=dash_out).then(
        fn=lambda: [""] * (len(error_slots) + 3), inputs=[],
        outputs=error_slots + [mine_message, ask_message, sale_message]).then(
        fn=mine_list, inputs=[session] + mine_filters + [mine_page, lang],
        outputs=mine_list_outputs).then(
        fn=show_mine, inputs=[session, mine_id, lang], outputs=mine_detail_outputs).then(
        fn=show_sale, inputs=[session, mine_id, lang], outputs=sale_outputs)

    demo.load(
        fn=load_battery_from_url,
        inputs=[],
        outputs=[lang, lookup_id, lookup_card, lookup_link, main_tabs]
    ).then(fn=dashboard_html, inputs=[session, lang], outputs=dash_out)
    # Gradio shows an untouched number box as 0 unless it is reset on load;
    # without this an empty optional field (state of health, carbon ...)
    # would be saved as 0.
    number_boxes = [weight, capacity, voltage, carbon, recycled, soh, quantity,
                    epr_units, epr_weight, sl_soh, sl_min_soh]
    demo.load(fn=lambda: (None,) * len(number_boxes), inputs=[],
              outputs=number_boxes)


# Voice control (voice.py) opens tabs by the names shown on them.
VOICE_TABS = {"find": "tab_find", "dashboard": "tab_dash",
              "register": "tab_register", "mine": "tab_mine", "epr": "tab_epr",
              "second-life": "tab_second", "organization": "tab_org"}
VOICE_HEAD = voice_head({
    code: {tab: t(code, key) for tab, key in VOICE_TABS.items()}
    for _name, code in LANGUAGES
})

port = int(os.getenv("PORT", "10000"))

# The portal page and the QR / JSON addresses run together in one server.
app = gr.mount_gradio_app(
    api, demo, path="/",
    ssr_mode=False, pwa=True, css=CSS, theme=THEME,
    # Gradio would otherwise keep lists, sales and admin results in the
    # browser after sign-out; shops may share a computer.
    run_history=False,
    head=LAYOUT_HEAD + TOAST_HEAD + FORCE_LIGHT_HEAD + WORDS_HEAD + VOICE_HEAD
)

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=port)
