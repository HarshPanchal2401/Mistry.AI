"""Checks the quotation tools against the database.

    .venv\\Scripts\\python.exe tests\\test_quotation.py

Works on a temporary project (PRJ-TEST) and deletes everything it created at the end.
"""

import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import db, estimation, refdata  # noqa: E402
from backend.tools import quotation as qt  # noqa: E402

PROJECT = "PRJ-TEST"


def setup():
    cleanup()
    db.execute("insert into projects (project_id, customer_id, site, status) values (%s, 'CUST-001', 'Test site', 'enquiry')",
               (PROJECT,))
    db.execute("insert into rooms_measurements (measurement_id, project_id, room, furniture_id, width_ft, height_ft, "
               "depth_ft, finish) values ('MSR-TEST', %s, 'Bedroom', 'FRN-001', 8, 6, 2, 'Matte Laminate')", (PROJECT,))


def cleanup():
    ids = [r["quote_id"] for r in db.fetch_all("select quote_id from quotations where project_id = %s", (PROJECT,))]
    if ids:
        db.execute("delete from action_log where entity_id = any(%s)", (ids,))
        db.execute("delete from quotations where project_id = %s", (PROJECT,))
    db.execute("delete from rooms_measurements where project_id = %s", (PROJECT,))
    db.execute("delete from projects where project_id = %s", (PROJECT,))


def status_of(quote_id):
    return db.fetch_one("select status from quotations where quote_id = %s", (quote_id,))["status"]


def run():
    setup()

    r = qt.create_quotation(PROJECT)  # sizes come from saved measurements
    assert r["ok"] and r["version"] == 1 and r["status"] == "draft", r
    # material 40128.75 + labour 21600 + fixing service 3500 + transport 2500, then overhead, margin, GST
    assert r["total_inr"] == 102377.43, r["total_inr"]
    q1 = r["quote_id"]
    assert db.fetch_one("select status from projects where project_id=%s", (PROJECT,))["status"] == "quoted"
    print(f"ok  create_quotation {q1}: v1 draft, total {r['total_inr']}, project moved to 'quoted'")

    r = qt.apply_discount(q1, 3)
    assert r["ok"] and r["status"] == "draft" and not r["needs_approval"], r
    r = qt.apply_discount(q1, 10)
    assert r["status"] == "pending_approval" and r["needs_approval"], r
    print(f"ok  discount 3% stays draft; 10% needs approval -> {r['approval_reasons']}")

    r = qt.send_quotation(q1)
    assert not r["ok"] and r["error"] == "approval_required", r
    assert status_of(q1) == "pending_approval"
    assert db.fetch_one("select 1 as x from action_log where entity_id=%s and action='send_quotation_blocked'", (q1,))
    print("ok  send blocked until the owner approves (and the block is logged)")

    db.execute("update quotations set approved_by='owner', approved_at=now() where quote_id=%s", (q1,))
    r = qt.send_quotation(q1)
    assert r["ok"] and status_of(q1) == "sent", r
    print("ok  send works after approval")

    r = qt.apply_discount(q1, 2)
    assert not r["ok"] and r["error"] == "not_editable", r
    print("ok  a sent quote cannot be changed in place")

    r = qt.revise_quote(q1, discount_pct=3)
    assert r["ok"] and r["version"] == 2 and r["status"] == "draft" and r["superseded"] == [q1], r
    assert status_of(q1) == "revised"
    print(f"ok  revise_quote {r['quote_id']}: v2 draft, {q1} is now 'revised'")

    lab = qt.revise_quote(r["quote_id"], labour_only=True)
    assert lab["ok"] and lab["material_cost"] == 0 and lab["total_inr"] < r["total_inr"], lab
    print(f"ok  labour-only revision {lab['total_inr']} < full {r['total_inr']}")

    r = qt.create_quotation(PROJECT, items=[{"furniture_id": "FRN-001", "width_ft": 45, "height_ft": 6, "depth_ft": 2}])
    assert not r["ok"] and r["error"] == "invalid_dimensions", r
    r = qt.create_quotation(PROJECT, items=[{"furniture_id": "FRN-001", "width_ft": 8, "height_ft": None, "depth_ft": 2}])
    assert not r["ok"] and r["problems"][0]["missing"] == ["height_ft"], r
    print("ok  unrealistic and missing sizes refused")

    items = [{"furniture_id": "FRN-001", "width_ft": 8, "height_ft": 6, "depth_ft": 2}]
    priced = estimation.calculate_quote(items)
    assert priced["complete"] and priced["boq_items"], priced
    material_id = priced["boq_items"][0]["material_id"]
    reference = refdata.get()
    prices = reference["best_price"].copy()
    del prices[material_id]
    with patch.object(refdata, "get", return_value={**reference, "best_price": prices}):
        r = qt.create_quotation(PROJECT, items=items)
    assert not r["ok"] and r["error"] == "missing_supplier_price", r
    assert [line["material_id"] for line in r["materials"]] == [material_id], r
    n = db.fetch_one("select count(*) as n from quotations where project_id=%s", (PROJECT,))["n"]
    assert n == 3, n  # the refused quote was not saved
    print(f"ok  unpriced material refused, nothing saved: {[m['material_id'] for m in r['materials']]}")

    assert qt.create_quotation("PRJ-NOPE")["error"] == "project_not_found"
    assert qt.apply_discount("QT-NOPE", 1)["error"] == "not_found"
    assert qt.apply_discount(lab["quote_id"], 150)["error"] == "invalid_discount"
    print("ok  unknown project, unknown quote and bad discount handled")

    logs = db.fetch_one("select count(*) as n, max(latency_ms) as ms from action_log where entity_id = any(%s)",
                        ([q1, r.get("quote_id", q1), lab["quote_id"]],))
    assert logs["n"] >= 5, logs
    print(f"ok  action_log has {logs['n']} rows with latency (max {logs['ms']} ms)")


if __name__ == "__main__":
    try:
        run()
        print("\nAll quotation checks passed.")
    finally:
        cleanup()
        db.close_pool()
