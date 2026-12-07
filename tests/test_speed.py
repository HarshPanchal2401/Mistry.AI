r"""Checks that the tools stay fast: how many database round trips each one makes.

    .venv\Scripts\python.exe tests\test_speed.py

The database is far away (a round trip costs about a second), so speed = number of round trips.
The limits below are what each tool needs at most: one read, one write. Uses a temporary project.
"""

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend import db, estimation as est, refdata  # noqa: E402
from backend.tools import (approvals, procurement as pr, projects as pj, quotation as qt, undo, warm_up,  # noqa: E402
                           workers as wk)

PROJECT = "PRJ-TEST7"
RESULTS = []


def timed(label, limit, fn):
    trips, start = db.round_trips(), time.perf_counter()
    out = fn()
    used, secs = db.round_trips() - trips, time.perf_counter() - start
    RESULTS.append((label, used, limit, secs))
    assert used <= limit, f"{label} made {used} round trips, limit {limit}"
    return out


def setup():
    cleanup()
    db.execute("insert into projects (project_id, customer_id, site, status) values (%s, 'CUST-001', 'Test site', 'enquiry')",
               (PROJECT,))
    db.execute("insert into rooms_measurements (measurement_id, project_id, room, furniture_id, width_ft, height_ft, depth_ft, "
               "finish) values ('MSR-T7', %s, 'Room', 'FRN-001', 8, 6, 2, 'Matte Laminate')", (PROJECT,))


def cleanup():
    ids = [r["quote_id"] for r in db.fetch_all("select quote_id from quotations where project_id = %s", (PROJECT,))]
    ids += ["MSR-T7"]
    db.execute("delete from action_log where entity_id = any(%s)", (ids,))
    db.execute("delete from quotations where project_id = %s", (PROJECT,))
    db.execute("delete from rooms_measurements where project_id = %s", (PROJECT,))
    db.execute("delete from projects where project_id = %s", (PROJECT,))


def main():
    print("warm-up:", warm_up())
    rtt_start = time.perf_counter()
    db.fetch_one("select 1")
    rtt = time.perf_counter() - rtt_start
    print(f"one round trip right now: {rtt:.2f} s")

    # pure calculation: no database at all
    timed("calculate_quote (wardrobe)", 0, lambda: est.calculate_quote([{"furniture_id": "FRN-001", "width_ft": 8,
                                                                         "height_ft": 6, "depth_ft": 2}]))
    timed("find_furniture", 0, lambda: pj.find_furniture("wardrobe"))
    timed("compare_suppliers", 0, lambda: pr.compare_suppliers("MAT-001", 10))
    timed("list_slots", 0, lambda: est.list_slots("FRN-001"))

    setup()
    q = timed("create_quotation", 2, lambda: qt.create_quotation(PROJECT))
    assert q["ok"] and q["total_inr"] == 102377.43, q
    qid = q["quote_id"]
    timed("get_quotation", 1, lambda: qt.get_quotation(qid))
    timed("quotation_message", 1, lambda: qt.quotation_message(qid, "gujarati"))
    timed("apply_discount", 2, lambda: qt.apply_discount(qid, 3))
    timed("revise_quote", 3, lambda: qt.revise_quote(qid, discount_pct=0))
    latest = qt.get_latest_quotation(PROJECT)["quote_id"]
    timed("send_quotation", 2, lambda: qt.send_quotation(latest))
    timed("accept_quotation", 2, lambda: qt.accept_quotation(latest))
    timed("get_project", 1, lambda: pj.get_project(PROJECT))
    timed("find_customer", 1, lambda: pj.find_customer("Rahul"))
    timed("check_stock (material)", 1, lambda: pr.check_stock("MAT-001"))
    timed("check_stock (quote)", 1, lambda: pr.check_stock(quote_id=latest))
    timed("get_reorder_list", 1, lambda: pr.get_reorder_list())
    timed("list_pending_approvals", 1, lambda: approvals.list_pending_approvals())
    timed("list_workers", 1, lambda: wk.list_workers())
    timed("payroll_summary", 1, lambda: wk.payroll_summary())
    timed("undo_last_action (refused: sent)", 1, lambda: undo.undo_last_action(entity_id=latest))

    print(f"\n{'tool':36s} trips  limit  seconds")
    for label, used, limit, secs in RESULTS:
        print(f"{label:36s} {used:5d}  {limit:5d}  {secs:7.2f}")
    slowest = max(RESULTS, key=lambda r: r[3])
    print(f"\nAll speed checks passed. Slowest: {slowest[0]} at {slowest[3]:.1f} s (one round trip is {rtt:.1f} s).")


if __name__ == "__main__":
    try:
        main()
    finally:
        cleanup()
        db.close_pool()
