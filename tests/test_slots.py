"""Checks the choosable slots (owner picks the material) against the database.

    .venv\\Scripts\\python.exe tests\\test_slots.py

Uses a temporary project (PRJ-TEST2) and deletes everything it created at the end.
"""

import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import db, estimation as est  # noqa: E402
from backend.tools import quotation as qt  # noqa: E402

WARDROBE = {"furniture_id": "FRN-001", "width_ft": 8, "height_ft": 6, "depth_ft": 2}
PROJECT = "PRJ-TEST2"


def ids(q):
    return {l["material_id"] for l in q["boq_items"]}


def test_defaults_unchanged():
    q = est.calculate_quote([WARDROBE])
    assert q["total_inr"] == Decimal("102377.43"), q["total_inr"]  # includes the wardrobe fixing service
    assert q["slot_materials"] and all(s["option"] == "default" for s in q["slot_materials"])
    bed = est.calculate_quote([{"furniture_id": "FRN-004", "width_ft": 6, "depth_ft": 6}])
    assert bed["total_inr"] == Decimal("71051.74"), bed["total_inr"]  # includes the bed's consumables
    print("ok  without choices, prices are unchanged (wardrobe 102377.43 with fixing, bed 71051.74 with consumables)")


def test_list_slots():
    slots = est.list_slots("FRN-001")
    assert {s["slot"] for s in slots} == {"body_board", "back_board", "finish_sheet", "handle"}, slots
    finish = next(s for s in slots if s["slot"] == "finish_sheet")
    assert finish["default"]["material_id"] == "MAT-006" and len(finish["options"]) >= 10
    assert all(o["rate_inr"] for o in finish["options"]), "every option should have a usable price"
    print(f"ok  wardrobe parts the owner can choose: {[s['slot'] for s in slots]}")


def test_choose_finish():
    base = est.calculate_quote([WARDROBE])
    q = est.calculate_quote([{**WARDROBE, "choices": {"finish_sheet": "Natural Walnut Veneer"}}])
    assert "MAT-056" in ids(q) and "MAT-006" not in ids(q), ids(q)
    assert q["material_cost"] != base["material_cost"]
    pick = next(s for s in q["slot_materials"] if s["slot"] == "finish_sheet")
    assert pick["option"] == "veneer_walnut" and "Walnut" in pick["material"], pick
    print(f"ok  walnut veneer swaps the finish: material {base['material_cost']} -> {q['material_cost']}")


def test_choose_cheaper_board():
    base = est.calculate_quote([WARDROBE])
    for said in ("commercial_12", "commercial 12", "12mm commercial ply", "Commercial plywood 12mm"):
        q = est.calculate_quote([{**WARDROBE, "choices": {"body_board": said}}])
        assert "MAT-002" in ids(q) and "MAT-001" not in ids(q), (said, ids(q))
        assert q["material_cost"] < base["material_cost"], said
    print(f"ok  commercial ply for the body is cheaper ({base['material_cost']} -> {q['material_cost']}); key, label and alias all match")


def test_bad_choices():
    for choices, expect in (({"finish_sheet": "unobtainium"}, "Valid options"),
                            ({"nonsense_slot": "x"}, "no choosable part")):
        try:
            est.calculate_quote([{**WARDROBE, "choices": choices}])
        except ValueError as e:
            assert expect in str(e), e
        else:
            raise AssertionError(f"{choices} should have been refused")
    print("ok  unknown option and unknown part are refused with the valid choices listed")


def test_bigger_sheet_needs_fewer():
    real = est.find_option
    est.find_option = lambda slot, text, options=None: {**real(slot, text, options), "coverage_sqft": Decimal(64)}
    try:
        q = est.calculate_quote([{**WARDROBE, "choices": {"body_board": "commercial_12"}}])
    finally:
        est.find_option = real
    qty = next(l["quantity"] for l in q["boq_items"] if l["material_id"] == "MAT-002")
    assert qty == 3, qty  # 4.49 sheets of 32 sq ft = 2.2 sheets of 64 sq ft, rounded up
    print("ok  a sheet that covers twice the area needs half as many (5 -> 3)")


def setup():
    cleanup()
    db.execute("insert into projects (project_id, customer_id, site, status) values (%s, 'CUST-001', 'Test site', 'enquiry')",
               (PROJECT,))
    db.execute("insert into rooms_measurements (measurement_id, project_id, room, furniture_id, width_ft, height_ft, "
               "depth_ft, finish) values ('MSR-TEST1', %s, 'Kitchen', 'FRN-002', 10, null, null, 'High-Gloss Acrylic')",
               (PROJECT,))
    db.execute("insert into rooms_measurements (measurement_id, project_id, room, furniture_id, width_ft, height_ft, "
               "depth_ft, finish, options) values ('MSR-TEST2', %s, 'Bedroom', 'FRN-001', 8, 6, 2, 'Matte Laminate', "
               "'{\"choices\": {\"body_board\": \"commercial_12\"}}')", (PROJECT,))


def cleanup():
    qids = [r["quote_id"] for r in db.fetch_all("select quote_id from quotations where project_id = %s", (PROJECT,))]
    if qids:
        db.execute("delete from action_log where entity_id = any(%s)", (qids,))
        db.execute("delete from quotations where project_id = %s", (PROJECT,))
    db.execute("delete from rooms_measurements where project_id = %s", (PROJECT,))
    db.execute("delete from projects where project_id = %s", (PROJECT,))


def test_quote_from_measurements():
    setup()
    r = qt.create_quotation(PROJECT)
    assert r["ok"], r  # the kitchen's own acrylic has no price, but the saved finish picks a priced one
    used = {(m["furniture_id"], m["slot"]): m for m in r["materials_used"]}
    assert used[("FRN-002", "finish_sheet")]["material_id"] == "MAT-186", used
    assert used[("FRN-001", "body_board")]["material_id"] == "MAT-002", used
    print(f"ok  quote from measurements uses the saved finish and choices: total {r['total_inr']}")

    db.execute("update rooms_measurements set options = '{\"choices\": {\"body_board\": \"unobtainium\"}}' "
               "where measurement_id = 'MSR-TEST2'")
    r = qt.create_quotation(PROJECT)
    assert not r["ok"] and r["error"] == "invalid_choice" and "Valid options" in r["message"], r
    print("ok  a bad saved choice is refused with the valid options, nothing saved")


if __name__ == "__main__":
    try:
        test_defaults_unchanged()
        test_list_slots()
        test_choose_finish()
        test_choose_cheaper_board()
        test_bad_choices()
        test_bigger_sheet_needs_fewer()
        test_quote_from_measurements()
        print("\nAll slot checks passed.")
    finally:
        cleanup()
        db.close_pool()
