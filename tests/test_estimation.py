"""Checks the estimation engine against the database.

    .venv\\Scripts\\python.exe tests\\test_estimation.py
"""

import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import db, estimation as est  # noqa: E402


def test_matches_seeded_quote_qt001():
    """QT-001 in the database: material 78500, labour 24000 -> total 158715.90."""
    t = est.calculate_totals(Decimal("78500"), Decimal("24000"), est.get_settings())
    assert t["transport"] == Decimal("2500.00"), t
    assert t["overhead"] == Decimal("5250.00"), t
    assert t["margin_amount"] == Decimal("24255.00"), t
    assert t["gst"] == Decimal("24210.90"), t
    assert t["total_inr"] == Decimal("158715.90"), t
    assert not t["needs_approval"], t
    print("ok  totals match seeded quote QT-001 (158715.90)")


def test_wardrobe_quote():
    q = est.calculate_quote([{"furniture_id": "FRN-001", "width_ft": 8, "height_ft": 6, "depth_ft": 2}])
    assert q["boq_items"] and q["total_inr"] > 0
    assert q["labour_area_sqft"] == Decimal(48)
    assert q["labour_cost"] == Decimal("21600.00"), q["labour_cost"]  # 48 sqft x 450
    for l in q["boq_items"]:
        if l["unit"] in est.DISCRETE_UNITS:
            assert l["quantity"] == l["quantity"].to_integral_value(), l  # whole units only
    print(f"ok  wardrobe 8x6x2: {len(q['boq_items'])} BOQ lines, material {q['material_cost']}, "
          f"labour {q['labour_cost']}, total {q['total_inr']}, complete={q['complete']}")
    for w in q["warnings"]:
        print("    warning:", w)
    return q


def test_discount_needs_approval():
    item = [{"furniture_id": "FRN-001", "width_ft": 8, "height_ft": 6, "depth_ft": 2}]
    small = est.calculate_quote(item, discount_pct=3)
    big = est.calculate_quote(item, discount_pct=10)
    assert not small["needs_approval"], small["approval_reasons"]
    assert big["needs_approval"], "a 10% discount must need approval"
    print(f"ok  3% discount needs no approval; 10% does -> {big['approval_reasons']}")


def test_labour_only():
    item = [{"furniture_id": "FRN-001", "width_ft": 8, "height_ft": 6, "depth_ft": 2}]
    full = est.calculate_quote(item)
    lab = est.calculate_quote(item, labour_only=True)
    assert lab["material_cost"] == 0 and lab["transport"] == 0
    assert lab["total_inr"] < full["total_inr"]
    print(f"ok  labour-only {lab['total_inr']} is less than full {full['total_inr']}")


def test_missing_and_unrealistic_sizes():
    wardrobe = est.get_furniture("FRN-001")
    r = est.check_dimensions(wardrobe, width=8, height=None, depth=2)
    assert r["missing"] == ["height_ft"], r
    r = est.check_dimensions(wardrobe, width=45, height=6, depth=2)
    assert r["unrealistic"] and not r["ok"], r
    print("ok  missing and unrealistic sizes are caught")


def test_all_furniture_types_quote():
    """Every furniture type should produce a quote with its required sizes only."""
    sample = {"width_ft": 6, "height_ft": 6, "depth_ft": 2}
    for f in db.fetch_all("select furniture_id, name_en, required_dimensions from furniture_types where status = 'approved' order by 1"):
        req = est.required_dims(f)
        item = {"furniture_id": f["furniture_id"], **{k: v for k, v in sample.items() if k in req}}
        q = est.calculate_quote([item])
        assert q["total_inr"] > 0, f
        print(f"ok  {f['furniture_id']} {f['name_en']:16s} total {q['total_inr']:>12}  complete={q['complete']}")


def test_kitchen_uses_default_height():
    """Kitchen needs only width, but its rules use height: it must not quietly price to zero."""
    q = est.calculate_quote([{"furniture_id": "FRN-002", "width_ft": 10}])
    assert q["material_cost"] > 0 and q["labour_area_sqft"] == Decimal(70), q["labour_area_sqft"]
    assert any("assumed height" in w for w in q["warnings"]), q["warnings"]
    print(f"ok  kitchen 10 ft: height assumed 7 ft, material {q['material_cost']}, total {q['total_inr']}")


if __name__ == "__main__":
    try:
        test_matches_seeded_quote_qt001()
        test_wardrobe_quote()
        test_discount_needs_approval()
        test_labour_only()
        test_missing_and_unrealistic_sizes()
        test_kitchen_uses_default_height()
        test_all_furniture_types_quote()
        print("\nAll estimation checks passed.")
    finally:
        db.close_pool()
