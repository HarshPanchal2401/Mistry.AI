"""Checks the LLM-drafted furniture rules and the owner approval step.

    .venv\\Scripts\\python.exe tests\\test_drafts.py

Uses a temporary project (PRJ-TEST5). The approval test turns one drafted type live and puts it back to draft
at the end; everything it created is deleted.
"""

import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "data"))

from backend import db, estimation as est  # noqa: E402
from backend.tools import quotation as qt, rules as rt  # noqa: E402
import export_review_sheet as review  # noqa: E402

PROJECT = "PRJ-TEST5"
SHEET = None  # built once, used by several checks


def fid(name):
    return db.fetch_one("select furniture_id from furniture_types where name_en = %s", (name,))["furniture_id"]


def sheet():
    global SHEET
    if SHEET is None:
        SHEET = review.build_sheet()
    return SHEET


def test_drafts_exist_and_are_not_live():
    drafts = rt.list_draft_rules()
    assert drafts["count"] >= 35, drafts["count"]
    assert all(d["material_rules"] >= 5 for d in drafts["drafts"]), [d["name_en"] for d in drafts["drafts"] if d["material_rules"] < 5]
    live = db.fetch_one("select count(*) as n from furniture_types where status = 'approved'")["n"]
    assert live == 6, live  # only the original six are live
    stray = db.fetch_one("select count(*) as n from estimation_rules r join furniture_types f using (furniture_id) "
                         "where f.status = 'draft' and r.status = 'approved'")["n"]
    assert stray == 0, stray
    print(f"ok  {drafts['count']} drafted types waiting for review; only the original 6 are live")


def test_every_draft_prices_cleanly():
    results, _ = sheet()
    bad = [(r["name"], r["preview"].get("message")) for r in results if not r["preview"]["ok"]]
    assert not bad, bad
    unpriced = [(r["name"], [l["name"] for l in r["preview"]["boq_items"] if l["rate_inr"] is None]) for r in results
                if any(l["rate_inr"] is None for l in r["preview"]["boq_items"])]
    assert not unpriced, unpriced
    odd = [(r["name"], r["preview"]["total_inr"]) for r in results if not (1500 <= r["preview"]["total_inr"] <= 600000)]
    assert not odd, f"totals outside Rs 1,500 - 6,00,000 at the sample size: {odd}"
    assert all(r["preview"]["material_cost"] > 0 and r["preview"]["labour_cost"] > 0 for r in results)
    lo = min(results, key=lambda r: r["preview"]["total_inr"])
    hi = max(results, key=lambda r: r["preview"]["total_inr"])
    print(f"ok  all {len(results)} drafts price with every material priced; totals range "
          f"{lo['preview']['total_inr']:,.0f} ({lo['name']}) to {hi['preview']['total_inr']:,.0f} ({hi['name']})")


def test_drafts_cannot_be_quoted():
    f = fid("Bookshelf")
    try:
        est.calculate_quote([{"furniture_id": f, "width_ft": 4, "height_ft": 6}])
    except est.RulesNotApproved:
        pass
    else:
        raise AssertionError("a drafted type must not be quoted")
    setup()
    r = qt.create_quotation(PROJECT, items=[{"furniture_id": f, "width_ft": 4, "height_ft": 6}])
    assert not r["ok"] and r["error"] == "rules_not_approved", r
    assert db.fetch_one("select count(*) as n from quotations where project_id = %s", (PROJECT,))["n"] == 0
    print("ok  a drafted type is refused by the engine and by create_quotation, nothing saved")


def test_new_choices():
    def ids(q):
        return {l["material_id"]: l["quantity"] for l in q["boq_items"]}

    def q(name, choices=None, **dims):
        return est.calculate_quote([{"furniture_id": fid(name), **dims, **({"choices": choices} if choices else {})}],
                                   include_drafts=True)

    base = q("Sofa", width_ft=7, depth_ft=3)
    leather = q("Sofa", {"upholstery_fabric": "rexine"}, width_ft=7, depth_ft=3)
    assert "MAT-510" in ids(leather) and "MAT-506" not in ids(leather)
    seats = next(s for s in base["service_items"] if s["name"].startswith("Sofa Upholstery"))
    assert seats["quantity"] == 3, seats  # 7 ft x 0.4 = 2.8 -> 3 seats

    plain = q("Counter", width_ft=6, height_ft=3.5, depth_ft=2)
    stone = q("Counter", {"stone_top": "granite"}, width_ft=6, depth_ft=2, height_ft=3.5)
    assert "MAT-580" not in ids(plain) and ids(stone)["MAT-580"] == Decimal("12.60"), ids(stone)  # 12 sq ft + 5%

    felt = q("Acoustic Panel", width_ft=8, height_ft=4)
    mdf = q("Acoustic Panel", {"acoustic_face": "slotted mdf"}, width_ft=8, depth_ft=None, height_ft=4)
    assert "MAT-599" in ids(felt) and "MAT-042" in ids(mdf), (ids(felt), ids(mdf))

    pull = q("Kitchen Pull-out Rack", {"pullout": "magic corner"}, width_ft=1, height_ft=2.5)
    assert "MAT-121" in ids(pull) and "MAT-120" not in ids(pull)

    head = q("Headboard Panel", {"headboard_fabric": "velvet", "mattress": "queen mattress"}, width_ft=6, height_ft=3.5)
    assert "MAT-527" in ids(head) and "MAT-506" in ids(head)
    assert any(s["name"] == "Headboard Padding and Stitching" and s["quantity"] == Decimal("21.00") for s in head["service_items"])
    print("ok  new choices work: sofa fabric, stone counter top, acoustic face, pull-out type, headboard + mattress")


def test_update_and_approve():
    f = fid("Bookshelf")
    rule = db.fetch_one("select rule_id, qty_factor from estimation_rules where furniture_id = %s and material_id = 'MAT-001'", (f,))
    before = rt.preview_draft_rules(f, 4, 6)["material_cost"]
    try:
        r = rt.update_draft_rule(rule["rule_id"], qty_factor=float(rule["qty_factor"]) * 2)
        assert r["ok"], r
        assert rt.preview_draft_rules(f, 4, 6)["material_cost"] > before
        live = db.fetch_one("select rule_id from estimation_rules where furniture_id = 'FRN-001' limit 1")["rule_id"]
        assert rt.update_draft_rule(live, qty_factor=1)["error"] == "not_draft"  # a live rule is protected
        assert rt.update_draft_rule(rule["rule_id"], qty_factor=-1)["error"] == "invalid_value"
    finally:
        db.execute("update estimation_rules set qty_factor = %s where rule_id = %s", (rule["qty_factor"], rule["rule_id"]))
    print("ok  owner can correct a draft quantity; live rules are protected; bad values refused")

    assert rt.approve_rules(f, "")["error"] == "approver_required"
    assert rt.approve_rules("FRN-001", "owner")["error"] == "not_draft"
    r = rt.approve_rules(f, "Ronak")
    assert r["ok"] and r["approved_material_rules"] >= 5 and r["approved_by"] == "Ronak", r
    assert rt.approve_rules(f, "Ronak")["error"] == "not_draft"
    assert db.fetch_one("select 1 as x from action_log where entity_id = %s and action = 'approve_rules' and actor = 'owner' "
                        "and status = 'approved' and after_data->>'approved_by' = 'Ronak'", (f,))
    print(f"ok  approve_rules needs a named approver, goes live ({r['approved_material_rules']} rules), is logged")

    setup()
    q = qt.create_quotation(PROJECT, items=[{"furniture_id": f, "width_ft": 4, "height_ft": 6}])
    assert q["ok"] and q["total_inr"] > 0, q
    saved = qt.get_quotation(q["quote_id"])
    assert any(s["name"].startswith("On-site Fixing") for s in saved["service_items"])
    print(f"ok  after approval the bookshelf quotes normally: total {q['total_inr']}")


def setup():
    cleanup()
    db.execute("insert into projects (project_id, customer_id, site, status) values (%s, 'CUST-001', 'Test site', 'enquiry')",
               (PROJECT,))


def cleanup():
    qids = [r["quote_id"] for r in db.fetch_all("select quote_id from quotations where project_id = %s", (PROJECT,))]
    if qids:
        db.execute("delete from action_log where entity_id = any(%s)", (qids,))
        db.execute("delete from quotations where project_id = %s", (PROJECT,))
    db.execute("delete from rooms_measurements where project_id = %s", (PROJECT,))
    db.execute("delete from projects where project_id = %s", (PROJECT,))


def put_back_to_draft():
    f = fid("Bookshelf")
    db.execute("update estimation_rules set status = 'draft' where furniture_id = %s", (f,))
    db.execute("update service_rules set status = 'draft' where furniture_id = %s", (f,))
    db.execute("update furniture_types set status = 'draft' where furniture_id = %s", (f,))
    db.execute("delete from action_log where entity_id = %s and action in ('approve_rules','update_draft_rule')", (f,))
    db.execute("delete from action_log where action = 'update_draft_rule' and entity_id in "
               "(select rule_id from estimation_rules where furniture_id = %s)", (f,))


if __name__ == "__main__":
    try:
        test_drafts_exist_and_are_not_live()
        test_drafts_cannot_be_quoted()
        test_new_choices()
        test_every_draft_prices_cleanly()
        test_update_and_approve()
        print("\nAll draft-rule checks passed.")
    finally:
        cleanup()
        put_back_to_draft()
        db.close_pool()
