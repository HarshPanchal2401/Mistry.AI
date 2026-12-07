"""Checks the hydraulic double bed worked example (consumables, mattress, cushioned headboard).

    .venv\\Scripts\\python.exe tests\\test_bed.py

Uses a temporary project (PRJ-TEST4) and deletes everything it created at the end.
"""

import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import db, estimation as est  # noqa: E402
from backend.tools import quotation as qt  # noqa: E402

BED = {"furniture_id": "FRN-004", "width_ft": 6, "depth_ft": 6}
PROJECT = "PRJ-TEST4"
CONSUMABLES = {"MAT-569": 2, "MAT-568": 2, "MAT-561": 1, "MAT-562": 1, "MAT-541": 1, "MAT-535": 1}
HEADBOARD_ONLY = {"MAT-506", "MAT-502", "MAT-518", "MAT-516", "MAT-517", "MAT-523"}


def qty(q):
    return {l["material_id"]: l["quantity"] for l in q["boq_items"]}


def services(q):
    return {s["name"]: s for s in q["service_items"]}


def test_default_bed_has_consumables_only():
    q = est.calculate_quote([BED])
    got = qty(q)
    for mid, n in CONSUMABLES.items():
        assert got[mid] == n, (mid, got.get(mid))
    assert "MAT-528" not in got and not (HEADBOARD_ONLY & set(got)), got
    assert "Headboard Padding and Stitching" not in services(q)
    print(f"ok  plain bed: boards, lifter and the 6 consumable lines, no mattress or headboard (total {q['total_inr']})")


def test_mattress():
    base = est.calculate_quote([BED])
    for said, mid in (("king mattress", "MAT-528"), ("queen_foam", "MAT-527"), ("Orthopedic mattress", "MAT-530")):
        q = est.calculate_quote([{**BED, "choices": {"mattress": said}}])
        assert qty(q)[mid] == 1 and q["material_cost"] > base["material_cost"], (said, qty(q))
    none = est.calculate_quote([{**BED, "choices": {"mattress": "none"}}])
    assert none["total_inr"] == base["total_inr"] and "MAT-528" not in qty(none)
    print("ok  mattress: king/queen/orthopaedic become one line each; 'none' leaves the bed as it was")


def test_headboard():
    q = est.calculate_quote([{**BED, "choices": {"headboard_fabric": "velvet"}}])
    got = qty(q)
    assert got["MAT-506"] == Decimal("2.64"), got["MAT-506"]  # 6 ft x 0.40 x 1.10 wastage
    assert got["MAT-502"] == 2, got["MAT-502"]  # 6 x 0.18 x 1.05 = 1.13 sheets of 2 in foam -> 2
    assert all(m in got for m in HEADBOARD_ONLY), got
    stitch = services(q)["Headboard Padding and Stitching"]
    assert stitch["quantity"] == Decimal("21.00") and stitch["amount_inr"] == Decimal("2940.00"), stitch
    leather = est.calculate_quote([{**BED, "choices": {"headboard_fabric": "rexine"}}])
    assert "MAT-510" in qty(leather) and "MAT-506" not in qty(leather)
    print("ok  cushioned headboard: 2.64 m velvet, 2 foam sheets, staples, thread, needles, glue, stitching 21 sqft = 2940")


def test_refusals():
    for choices, expect in (({"body_board": "none"}, "cannot be left out"),
                            ({"mattress": "feather bed"}, "Valid options")):
        try:
            est.calculate_quote([{**BED, "choices": choices}])
        except ValueError as e:
            assert expect in str(e), e
        else:
            raise AssertionError(f"{choices} should have been refused")
    print("ok  a required part cannot be removed; an unknown mattress lists the valid ones")


def test_list_slots():
    slots = {s["slot"]: s for s in est.list_slots("FRN-004")}
    assert slots["mattress"]["optional"] and slots["headboard_fabric"]["optional"], slots
    assert not slots["body_board"]["optional"]
    assert all(o["rate_inr"] for o in slots["mattress"]["options"] + slots["headboard_fabric"]["options"])
    print(f"ok  owner can choose: {list(slots)}; mattress and headboard_fabric are optional")


def setup():
    cleanup()
    db.execute("insert into projects (project_id, customer_id, site, status) values (%s, 'CUST-001', 'Test site', 'enquiry')",
               (PROJECT,))
    db.execute("insert into rooms_measurements (measurement_id, project_id, room, furniture_id, width_ft, depth_ft, finish, "
               "options) values ('MSR-TEST4', %s, 'Bedroom', 'FRN-004', 6, 6, 'Matte Laminate', "
               "'{\"choices\": {\"mattress\": \"queen mattress\", \"headboard_fabric\": \"chenille\"}}')", (PROJECT,))


def cleanup():
    qids = [r["quote_id"] for r in db.fetch_all("select quote_id from quotations where project_id = %s", (PROJECT,))]
    if qids:
        db.execute("delete from action_log where entity_id = any(%s)", (qids,))
        db.execute("delete from quotations where project_id = %s", (PROJECT,))
    db.execute("delete from rooms_measurements where project_id = %s", (PROJECT,))
    db.execute("delete from projects where project_id = %s", (PROJECT,))


def test_quote_tool():
    setup()
    r = qt.create_quotation(PROJECT)
    assert r["ok"], r
    used = {m["slot"]: m["material_id"] for m in r["materials_used"]}
    assert used["mattress"] == "MAT-527" and used["headboard_fabric"] == "MAT-507", used
    saved = qt.get_quotation(r["quote_id"])
    assert any(s["name"] == "Headboard Padding and Stitching" for s in saved["service_items"])
    d = qt.apply_discount(r["quote_id"], 3)
    assert d["ok"] and d["total_inr"] < r["total_inr"]
    print(f"ok  quote from saved bed choices: queen mattress + chenille headboard + stitching, total {r['total_inr']}")


if __name__ == "__main__":
    try:
        test_default_bed_has_consumables_only()
        test_mattress()
        test_headboard()
        test_refusals()
        test_list_slots()
        test_quote_tool()
        print("\nAll bed checks passed.")
    finally:
        cleanup()
        db.close_pool()
