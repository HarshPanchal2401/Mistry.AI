r"""Checks the customer, approval, procurement, worker and undo tools, and the customer message.

    .venv\Scripts\python.exe tests\test_tools.py

Creates a test customer, project, workers and orders, and deletes all of it at the end (stock levels are
put back too). Do not run two test files at the same time: the undo checks look at the latest action.
"""

import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend import db, estimation as est  # noqa: E402
from backend.tools import (ALL_TOOLS, approvals as ap, check_gate, warm_up, procurement as pr, projects as pj,  # noqa: E402
                           quotation as qt, undo, workers as wk)

MADE = {"customers": [], "projects": [], "workers": [], "pos": [], "stock": {}, "start": None}  # what to clean up
CTX: dict = {}


def track_stock(material_id):
    if material_id not in MADE["stock"]:
        MADE["stock"][material_id] = db.fetch_one("select current_stock from inventory where material_id = %s",
                                                  (material_id,))["current_stock"]


# ---------- Furniture, customers, projects, measurements ----------

def test_find_furniture():
    before = db.round_trips()
    assert pj.find_furniture("wardrobe")["matches"][0]["furniture_id"] == "FRN-001"
    r = pj.find_furniture("L shape sofa")
    assert r["ok"] and r["matches"][0]["name"] == "Sofa" and r["matches"][0]["status"] == "draft", r
    assert pj.find_furniture("spaceship")["error"] == "not_found"
    king = pj.find_furniture("king size bed")["matches"][0]
    assert king["furniture_id"] == "FRN-004" and king["required_dimensions"] == [], king
    assert king["size_from_words"]["width_ft"] == 6 and king["size_from_words"]["depth_ft"] == 6.25, king
    assert pj.find_furniture("bed")["matches"][0]["required_dimensions"] == ["width_ft", "depth_ft"]
    bed = est.get_furniture("FRN-004")
    assert est.apply_standard_size(bed, "queen bed")[:3] == (5, None, 6.25)
    assert est.apply_standard_size(bed, "king", 6.5)[0] == 6.5, "a size the owner gave must win"
    assert est.apply_standard_size(bed, "king", choices={"mattress": "with mattress"})[3] == {"mattress": "king_foam"}
    assert db.round_trips() == before, "find_furniture must not touch the database"
    print("ok  find_furniture matches the owner's words (aliases too) with no database call; "
          "'king size bed' fills 6 x 6.25 ft without asking")


def test_customers_and_projects():
    r = pj.find_customer("Rahul")
    assert r["ok"] and r["count"] >= 2 and any(c["projects"] for c in r["customers"]), r
    assert pj.find_customer("a")["error"] == "too_short"
    assert pj.create_customer("", "9876543210", "Bopal", "2BHK")["error"] == "missing_details"
    assert pj.create_customer("Test Person", "12345", "Bopal", "2BHK")["error"] == "invalid_phone"
    dup = pj.create_customer("Someone Else", "+91 98251 10234", "Bopal", "2BHK")
    assert dup["error"] == "duplicate_customer" and dup["customer_id"] == "CUST-001", dup
    c = pj.create_customer("Test Customer Zed", "+91 90000 00077", "Test Area", "3BHK")
    assert c["ok"]
    MADE["customers"].append(c["customer_id"])
    p = pj.create_project(c["customer_id"], "Flat 1, Test Tower")
    assert p["ok"] and p["status"] == "enquiry", p
    MADE["projects"].append(p["project_id"])
    assert pj.create_project("CUST-999", "x")["error"] == "customer_not_found"
    assert pj.create_project(c["customer_id"], " ")["error"] == "missing_details"
    pid = p["project_id"]
    assert any(x["project_id"] == pid for x in pj.list_projects(status="enquiry", limit=100)["projects"])
    assert pj.list_projects(status="flying")["error"] == "invalid_status"
    s = pj.update_project_status(pid, "cancelled")
    assert s["ok"] and s["was"] == "enquiry", s
    assert any(x["project_id"] == pid for x in pj.list_projects(status="cancelled", limit=100)["projects"])
    assert pj.update_project_status(pid, "cancelled")["error"] == "no_change"
    assert pj.update_project_status(pid, "flying")["error"] == "invalid_status"
    assert pj.update_project_status("PRJ-999", "completed")["error"] == "not_found"
    assert pj.update_project_status(pid, "enquiry")["ok"]
    CTX.update(customer=c["customer_id"], project=pid)
    print(f"ok  customer {c['customer_id']} and project {pid} created, listed, status changed and back; "
          "duplicates and gaps refused")


def test_measurements():
    pid = CTX["project"]
    bad = pj.add_measurement(pid, "wardrobe", 8, None, 2)
    assert bad["error"] == "invalid_dimensions" and "height_ft" in bad["missing"], bad
    assert pj.add_measurement(pid, "wardrobe", 8, 6, 2, choices={"finish_sheet": "unobtainium"})["error"] == "invalid_choice"
    assert pj.add_measurement(pid, "spaceship", 8, 6, 2)["error"] == "unknown_furniture"
    assert pj.add_measurement("PRJ-999", "wardrobe", 8, 6, 2)["error"] == "project_not_found"
    sofa = pj.add_measurement(pid, "L shape sofa", 7, None, 3, room="Hall")
    assert sofa["ok"] and "warning" in sofa, sofa
    r = qt.create_quotation(pid)
    assert r["error"] == "rules_not_approved", r  # a drafted type cannot be quoted
    assert pj.remove_measurement(sofa["measurement_id"])["ok"]
    m = pj.add_measurement(pid, "wardrobe", 8, 6, 2, room="Master Bedroom")
    assert m["ok"], m
    u = pj.update_measurement(m["measurement_id"], height_ft=7)
    assert u["ok"] and float(u["height_ft"]) == 7, u
    assert pj.update_measurement(m["measurement_id"], height_ft=50)["error"] == "invalid_dimensions"
    assert pj.update_measurement(m["measurement_id"], height_ft=6)["ok"]
    g = pj.get_project(pid)
    assert g["status"] == "measured" and len(g["measurements"]) == 1 and g["customer"]["name"] == "Test Customer Zed", g
    CTX["measurement"] = m["measurement_id"]
    print("ok  measurements: sizes and choices checked, drafted type warned, update and remove work, project is 'measured'")


# ---------- Quote, customer message, approval ----------

def test_quote_and_message():
    q = qt.create_quotation(CTX["project"])
    assert q["ok"] and q["total_inr"] == 102377.43, q
    CTX["quote"] = q["quote_id"]
    m = qt.quotation_message(q["quote_id"], "english")
    text = m["message"]
    assert "Test Customer Zed" in text and "Wardrobe 8 x 6 x 2 ft" in text and "₹1,02,377.43" in text, text
    assert "margin" not in text.lower() and "overhead" not in text.lower() and "Material" not in text, text
    assert "On-site Fixing" in text and "₹3,500" not in text  # the work is named; the internal rate is not shown
    hi, gu = qt.quotation_message(q["quote_id"], "hindi")["message"], qt.quotation_message(q["quote_id"], "gu")["message"]
    assert "कोटेशन" in hi and "कुल" in hi and "ક્વોટેશન" in gu and "કુલ" in gu and "₹1,02,377.43" in gu
    assert qt.quotation_message(q["quote_id"], "french")["error"] == "unknown_language"
    assert qt.quotation_message("QT-999")["error"] == "not_found"
    assert qt.inr(1234567.5) == "₹12,34,567.50" and qt.inr(999) == "₹999" and qt.inr(100000) == "₹1,00,000"
    print("ok  customer message in English, Hindi and Gujarati: items, work, amount, GST, total; no cost or margin shown")


def test_approval_flow():
    qid = CTX["quote"]
    assert ap.request_approval("quotation", qid)["error"] == "no_approval_needed"
    d = qt.apply_discount(qid, 10)
    assert d["needs_approval"] and d["status"] == "pending_approval"
    assert qt.send_quotation(qid)["error"] == "approval_required"
    pending = ap.list_pending_approvals()
    assert any(x["quote_id"] == qid for x in pending["quotations"]), pending
    r = ap.request_approval("quotation", qid)
    assert r["ok"] and "needs your approval" in r["ask_owner"] and qid in r["ask_owner"], r
    # the agent may not decide for the owner; only the app, after the owner confirms, lets it through
    assert check_gate("record_owner_decision", {}, {})["error"] == "owner_only"
    assert check_gate("approve_rules", {}, {"owner_verified": False})["error"] == "owner_only"
    assert check_gate("record_owner_decision", {}, {"owner_verified": True}) is None
    assert check_gate("create_quotation", {}, {}) is None
    assert ap.record_owner_decision("quotation", qid, "approved", "")["error"] == "approver_required"
    assert ap.record_owner_decision("quotation", qid, "maybe", "Ronak")["error"] == "invalid_decision"
    no = ap.record_owner_decision("quotation", qid, "rejected", "Ronak")
    assert no["ok"] and "apply_discount" in no["next"]
    assert qt.send_quotation(qid)["error"] == "approval_required"  # still blocked after a 'no'
    yes = ap.record_owner_decision("quotation", qid, "approved", "Ronak", note="ok for a regular customer")
    assert yes["ok"] and yes["approved_by"] == "Ronak"
    row = db.fetch_one("select approved_by, approved_at from quotations where quote_id = %s", (qid,))
    assert row["approved_by"] == "Ronak" and row["approved_at"] is not None
    assert db.fetch_one("select 1 as x from action_log where entity_id = %s and action = 'record_owner_decision' "
                        "and actor = 'owner' and after_data->>'approved_by' = 'Ronak' and status = 'approved'", (qid,))
    assert ap.record_owner_decision("quotation", qid, "approved", "Ronak")["error"] == "already_approved"
    s = qt.send_quotation(qid)
    assert s["ok"] and s["status"] == "sent"
    assert ap.request_approval("quotation", qid)["error"] == "not_editable"
    print("ok  approval: asked, blocked, a 'no' keeps it blocked, a named 'yes' lets it go, owner-only tools gated")


def test_customer_answer():
    qid = CTX["quote"]
    a = qt.accept_quotation(qid)
    assert a["ok"] and a["status"] == "accepted"
    assert pj.get_project(CTX["project"])["status"] == "approved"
    assert qt.accept_quotation(qid)["error"] == "not_sent"
    v2 = qt.revise_quote(qid, discount_pct=0)
    assert v2["ok"] and qt.reject_quotation(v2["quote_id"])["error"] == "not_sent"  # a draft has not been sent yet
    assert qt.send_quotation(v2["quote_id"])["ok"]
    r = qt.reject_quotation(v2["quote_id"])
    assert r["ok"] and r["status"] == "rejected"
    CTX["quote"] = v2["quote_id"]
    print("ok  customer accepts (project -> approved) or rejects a sent quote; a draft cannot be answered")


# ---------- Procurement ----------

def test_materials_and_stock():
    assert pr.find_material("MAT-001")["exact"]
    many = pr.find_material("plywood")
    assert many["ok"] and many["count"] > 1 and not many["exact"], many
    assert pr.find_material("zzzzzz")["error"] == "not_found"
    before = db.round_trips()
    c = pr.compare_suppliers("MAT-001", 10)
    assert db.round_trips() == before, "compare_suppliers must not touch the database"
    assert c["ok"] and len(c["offers"]) >= 2 and c["cheapest"] and c["fastest"], c
    rates = [o["rate_inr"] for o in c["offers"] if o["can_order"]]
    assert rates == sorted(rates) and c["cheapest"]["rate_inr"] == rates[0]
    assert Decimal(str(c["cheapest"]["total_inr"])) == Decimal(str(rates[0])) * 10
    assert pr.compare_suppliers("MAT-001", 0)["error"] == "invalid_quantity"
    ambiguous = pr.check_stock("plywood")
    assert ambiguous["error"] == "unknown_material" and "matches" in ambiguous["message"], ambiguous
    s = pr.check_stock("MAT-001")
    assert s["ok"] and s["available"] == s["current_stock"] - s["reserved_stock"], s
    both = pr.check_stock("MAT-001", CTX["quote"])
    assert both["error"] == "one_of"
    q = pr.check_stock(quote_id=CTX["quote"])
    assert q["ok"] and len(q["lines"]) >= 5, q
    low = pr.get_reorder_list(limit=5)
    assert low["ok"] and low["shown"] <= 5 and all("suggested_qty" in i for i in low["items"]), low
    print(f"ok  stock and suppliers: material search, stock vs quote, cheapest/fastest supplier, "
          f"{low['total_below_reorder_level']} materials below reorder level")


def test_purchase_order_flow():
    track_stock("MAT-001")
    track_stock("MAT-015")
    supplier = pr.compare_suppliers("MAT-001", 5)["cheapest"]["supplier_id"]
    assert pr.create_draft_po("SUP-999", [{"material": "MAT-001", "qty": 1}])["error"] == "unknown_supplier"
    assert pr.create_draft_po(supplier, [])["error"] == "no_items"
    bad = pr.create_draft_po(supplier, [{"material": "MAT-007", "qty": 2}])  # MAT-007 has no price on purpose
    assert bad["error"] == "cannot_order", bad
    po = pr.create_draft_po(supplier, [{"material": "MAT-001", "qty": 5}, {"material": "MAT-015", "qty": 3}],
                            project_id=CTX["project"])
    assert po["ok"] and po["status"] == "draft", po
    MADE["pos"].append(po["po_id"])
    expect = sum(Decimal(str(i["qty"])) * Decimal(str(i["rate"])) for i in po["items"])
    assert Decimal(str(po["total_inr"])) == expect
    pid = po["po_id"]
    assert pr.send_purchase_order(pid)["error"] == "approval_required"
    assert pr.receive_purchase_order(pid)["error"] == "not_receivable"
    r = ap.request_approval("purchase_order", pid)
    assert r["ok"] and "needs your approval" in r["ask_owner"]
    assert pr.send_purchase_order(pid)["error"] == "approval_required"  # asking is not approving
    assert ap.record_owner_decision("purchase_order", pid, "approved", "Ronak")["ok"]
    assert pr.get_purchase_order(pid)["approved_by"] == "Ronak"
    assert pr.send_purchase_order(pid)["ok"]
    assert pr.send_purchase_order(pid)["error"] == "not_sendable"
    before = db.fetch_one("select current_stock from inventory where material_id = 'MAT-001'")["current_stock"]
    rec = pr.receive_purchase_order(pid)
    assert rec["ok"] and rec["status"] == "received"
    after = db.fetch_one("select current_stock from inventory where material_id = 'MAT-001'")["current_stock"]
    assert after - before == 5, (before, after)
    assert any(x["po_id"] == pid for x in pr.list_purchase_orders("received")["purchase_orders"])
    # an owner 'no' cancels an order
    po2 = pr.create_draft_po(supplier, [{"material": "MAT-001", "qty": 1}])
    MADE["pos"].append(po2["po_id"])
    assert ap.record_owner_decision("purchase_order", po2["po_id"], "rejected", "Ronak")["ok"]
    assert pr.get_purchase_order(po2["po_id"])["status"] == "cancelled"
    print("ok  purchase order: draft -> blocked until approved -> sent -> received adds stock; an owner 'no' cancels")


def test_plan_purchase():
    quote = pr.check_stock(quote_id=CTX["quote"])
    first = quote["lines"][0]
    track_stock(first["material_id"])
    db.execute("update inventory set current_stock = 0, reserved_stock = 0 where material_id = %s", (first["material_id"],))
    plan = pr.plan_purchase(CTX["quote"])
    assert plan["ok"] and plan["orders"], plan
    for o in plan["orders"]:
        MADE["pos"].append(o["po_id"])
    ordered = {i["material_id"]: i for o in plan["orders"] for i in o["items"]}
    assert first["material_id"] in ordered and Decimal(str(ordered[first["material_id"]]["qty"])) >= Decimal(str(first["needed"])) - 1
    assert all(pr.get_purchase_order(o["po_id"])["status"] == "draft" for o in plan["orders"])
    print(f"ok  plan_purchase drafted {len(plan['orders'])} order(s) for what the quote is short of; nothing sent")


# ---------- Workers ----------

def test_workers():
    assert wk.list_workers()["count"] >= 25
    w = wk.add_worker("Test Karigar Zed", "+91 90000 00088", 1000, skills="test")
    assert w["ok"]
    wid = w["worker_id"]
    MADE["workers"].append(wid)
    assert wk.add_worker("x", "123", 1000)["error"] == "invalid_phone"
    assert wk.add_worker("", "9825110234", 1000)["error"] == "missing_details"
    assert wk.add_worker("Test Karigar Two", "+91 90000 00089", -5)["error"] == "invalid_salary"
    a = wk.assign_worker("Test Karigar Zed", CTX["project"])
    assert a["ok"] and a["project_id"] == CTX["project"] and a["worker_id"] == wid, a
    assert wk.assign_worker("nobody at all", CTX["project"])["error"] == "unknown_worker"
    assert wk.assign_worker("Test Karigar Zed", "PRJ-999")["error"] == "project_not_found"
    assert wk.list_workers(CTX["project"])["count"] == 1
    today = date.today()
    first = wk.mark_attendance("Test Karigar Zed", "present", advance_inr=200)
    assert first["ok"] and not first["corrected"] and first["project_id" if False else "work_date"] == today.isoformat(), first
    fix = wk.mark_attendance(wid, "half", advance_inr=300)
    assert fix["ok"] and fix["corrected"] and fix["attendance_id"] == first["attendance_id"], fix
    assert wk.mark_attendance(wid, "sleeping")["error"] == "invalid_status"
    assert wk.mark_attendance(wid, "present", work_date="2999-01-01")["error"] == "future_date"
    assert wk.mark_attendance(wid, "present", work_date="not a date")["error"] == "invalid_value"
    att = wk.get_attendance(worker=wid)
    assert att["count"] == 1 and att["records"][0]["status"] == "half", att
    pay = wk.payroll_summary(worker=wid)
    row = pay["workers"][0]
    assert row["days_worked"] == 0.5 and row["gross_inr"] == 500 and row["advances_inr"] == 300 and row["net_inr"] == 200, row
    assert wk.payroll_summary(from_date="2000-01-01", to_date="2000-01-31")["workers"] == []
    print("ok  workers: added, assigned by name, attendance corrected the same day, payroll 0.5 day = 500 - 300 advance = 200")


# ---------- Undo ----------

def test_undo():
    pid = CTX["project"]
    base = qt.create_quotation(pid, discount_pct=0)
    q1 = base["quote_id"]
    # discount
    d = qt.apply_discount(q1, 12)
    assert d["status"] == "pending_approval"
    u = undo.undo_last_action()
    assert u["ok"] and u["undone_action"] == "apply_quotation_discount", u
    back = qt.get_quotation(q1)
    assert float(back["discount_pct"]) == 0 and back["status"] == "draft" and back["total_inr"] == base["total_inr"], back
    # a new version
    v2 = qt.create_quotation(pid, discount_pct=3)
    assert qt.get_quotation(q1)["status"] == "revised"
    u = undo.undo_last_action()
    assert u["ok"] and u["undone_action"] == "create_quotation" and u["entity_id"] == v2["quote_id"], u
    assert qt.get_quotation(v2["quote_id"])["error"] == "not_found" and qt.get_quotation(q1)["status"] == "draft"
    # the same action is never undone twice: the next undo takes back the discount-free creation of q1
    again = undo.undo_last_action()
    assert again["ok"] and again["undone_action"] == "create_quotation" and again["entity_id"] == q1, again
    # measurement
    m = pj.add_measurement(pid, "tv unit", 6, 4, 1.5)
    assert m["ok"], m
    assert undo.undo_last_action()["undone_action"] == "add_room_measurement"
    assert db.fetch_one("select 1 as x from rooms_measurements where measurement_id = %s", (m["measurement_id"],)) is None
    removed = pj.remove_measurement(CTX["measurement"])
    assert removed["ok"] and undo.undo_last_action()["undone_action"] == "remove_measurement"
    assert pj.get_project(pid)["measurements"], "the removed measurement must be back"
    # attendance
    wid = MADE["workers"][0]
    before = wk.get_attendance(worker=wid)["records"][0]
    wk.mark_attendance(wid, "present", advance_inr=0)
    assert undo.undo_last_action()["undone_action"] == "mark_attendance"
    after = wk.get_attendance(worker=wid)["records"][0]
    assert after["status"] == before["status"] and after["advance_inr"] == before["advance_inr"], (before, after)
    # a draft purchase order
    sup = pr.compare_suppliers("MAT-001", 1)["cheapest"]["supplier_id"]
    po = pr.create_draft_po(sup, [{"material": "MAT-001", "qty": 1}])
    MADE["pos"].append(po["po_id"])
    assert undo.undo_last_action()["undone_action"] == "create_draft_po"
    assert pr.get_purchase_order(po["po_id"])["status"] == "cancelled"
    # something already sent cannot be taken back, and nothing changes
    q = qt.create_quotation(pid)
    assert qt.send_quotation(q["quote_id"])["ok"]
    blocked = undo.undo_last_action()
    assert blocked["error"] == "not_undoable" and "sent" in blocked["message"], blocked
    assert qt.get_quotation(q["quote_id"])["status"] == "sent"
    assert undo.undo_last_action(entity_id="QT-NOPE")["error"] == "nothing_to_undo"
    print("ok  undo: discount, new version (older one restored), measurement, attendance, draft order undone; "
          "a sent quote is refused; never undone twice")


# ---------- Registry ----------

def test_registry():
    for name in ("create_quotation", "send_quotation", "quotation_message", "record_owner_decision", "check_stock",
                 "compare_suppliers", "create_draft_po", "mark_attendance", "undo_last_action", "find_furniture"):
        assert name in ALL_TOOLS and callable(ALL_TOOLS[name]), name
    print(f"ok  {len(ALL_TOOLS)} tools registered for the agent")


def cleanup():
    pids, cids, wids, pos = MADE["projects"], MADE["customers"], MADE["workers"], MADE["pos"]
    quotes = [r["quote_id"] for r in db.fetch_all("select quote_id from quotations where project_id = any(%s)", (pids,))]
    meas = [r["measurement_id"] for r in db.fetch_all(
        "select measurement_id from rooms_measurements where project_id = any(%s)", (pids,))]
    atts = [r["attendance_id"] for r in db.fetch_all("select attendance_id from attendance where worker_id = any(%s)", (wids,))]
    ids = pids + cids + wids + pos + quotes + meas + atts
    # every log row written since the test started belongs to the test (it runs alone)
    for r in db.fetch_all("select entity_id from action_log where created_at >= %s", (MADE["start"],)):
        ids.append(r["entity_id"])
    db.execute("delete from action_log where entity_id = any(%s) or after_data->>'project_id' = any(%s) "
               "or after_data->>'from_quote' = any(%s)", (ids, pids, quotes or [""]))
    db.execute("delete from attendance where worker_id = any(%s)", (wids,))
    db.execute("delete from workers where worker_id = any(%s)", (wids,))
    db.execute("delete from purchase_orders where po_id = any(%s) or project_id = any(%s)", (pos, pids))
    db.execute("delete from quotations where project_id = any(%s)", (pids,))
    db.execute("delete from rooms_measurements where project_id = any(%s)", (pids,))
    db.execute("delete from projects where project_id = any(%s)", (pids,))
    db.execute("delete from customers where customer_id = any(%s)", (cids,))
    for material_id, stock in MADE["stock"].items():
        db.execute("update inventory set current_stock = %s, reserved_stock = 0 where material_id = %s", (stock, material_id))


if __name__ == "__main__":
    print("warm-up:", warm_up())
    MADE["start"] = db.fetch_one("select now() as t")["t"]
    try:
        test_registry()
        test_find_furniture()
        test_customers_and_projects()
        test_measurements()
        test_quote_and_message()
        test_approval_flow()
        test_customer_answer()
        test_materials_and_stock()
        test_purchase_order_flow()
        test_plan_purchase()
        test_workers()
        test_undo()
        print("\nAll tool checks passed.")
    finally:
        cleanup()
        db.close_pool()
