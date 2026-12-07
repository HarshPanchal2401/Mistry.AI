"""Checks service lines in quotes against the database.

    .venv\\Scripts\\python.exe tests\\test_services.py

Uses a temporary project (PRJ-TEST3) and deletes everything it created at the end.
"""

import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import db, estimation as est  # noqa: E402
from backend.tools import quotation as qt  # noqa: E402

WARDROBE = {"furniture_id": "FRN-001", "width_ft": 8, "height_ft": 6, "depth_ft": 2}
PROJECT = "PRJ-TEST3"


def by_name(q):
    return {s["name"]: s for s in q["service_items"]}


def test_wardrobe_has_fixing_job():
    q = est.calculate_quote([WARDROBE])
    s = by_name(q)
    assert list(s) == ["On-site Fixing and Hanging (wardrobe / units)"], list(s)
    assert q["service_cost"] == Decimal("3500.00") and s[list(s)[0]]["unit"] == "job"
    print(f"ok  wardrobe adds its fixing job: service cost {q['service_cost']}, total {q['total_inr']}")


def test_kitchen_installation():
    q = est.calculate_quote([{"furniture_id": "FRN-002", "width_ft": 10, "choices": {"finish_sheet": "high_gloss_acrylic"}}])
    assert by_name(q)["Modular Kitchen Installation"]["amount_inr"] == Decimal("15000.00"), q["service_items"]
    print("ok  kitchen adds its installation job (15000)")


def test_minimum_charge():
    q = est.calculate_quote([{"furniture_id": "FRN-003", "width_ft": 6, "height_ft": 5}])
    led = by_name(q)["LED Profile Wiring and Fitting"]
    assert led["quantity"] == Decimal("2.20") and led["min_charge_applied"] and led["amount_inr"] == Decimal("600.00"), led
    assert q["service_cost"] == Decimal("4100.00"), q["service_cost"]  # fixing 3500 + LED minimum 600
    print("ok  2.2 rft of LED wiring costs the 600 minimum, not 132")


def test_veneer_adds_pressing_and_polish():
    plain = est.calculate_quote([WARDROBE])
    q = est.calculate_quote([{**WARDROBE, "choices": {"finish_sheet": "Natural Walnut Veneer"}}])
    s = by_name(q)
    assert s["Veneer Pressing"]["amount_inr"] == Decimal("1440.00"), s["Veneer Pressing"]  # 48 sqft x 30
    assert s["PU Polish"]["amount_inr"] == Decimal("2640.00"), s["PU Polish"]  # 48 sqft x 55
    assert q["service_cost"] == Decimal("7580.00"), q["service_cost"]
    acrylic = est.calculate_quote([{**WARDROBE, "choices": {"finish_sheet": "high_gloss_acrylic"}}])
    assert "Veneer Pressing" not in by_name(acrylic) and acrylic["service_cost"] == plain["service_cost"]
    print("ok  a veneer finish adds pressing (1440) and polish (2640); acrylic adds nothing")


def test_same_service_is_summed():
    q = est.calculate_quote([WARDROBE, WARDROBE])
    fixing = by_name(q)["On-site Fixing and Hanging (wardrobe / units)"]
    assert fixing["quantity"] == 2 and fixing["amount_inr"] == Decimal("7000.00"), fixing
    print("ok  two wardrobes -> two fixing jobs (7000)")


def test_extra_services():
    q = est.calculate_quote([WARDROBE], services=[{"service": "glass cutting", "quantity": 20}])
    assert by_name(q)["Glass Cutting to Size"]["amount_inr"] == Decimal("240.00")  # 20 sqft x 12
    q = est.calculate_quote([WARDROBE], services=[{"service": "Glass Cutting to Size", "quantity": 5}])
    glass = by_name(q)["Glass Cutting to Size"]
    assert glass["min_charge_applied"] and glass["amount_inr"] == Decimal("150.00"), glass  # 60 < minimum 150
    print("ok  extra service by alias: 20 sqft glass cutting = 240, 5 sqft = the 150 minimum")


def test_bad_services():
    assert est.find_service("pop")["service_id"] == "SRV-001"  # "pop" is the plain ceiling's own alias
    for svc, expect in (({"service": "teleportation", "quantity": 1}, "Unknown service"),
                        ({"service": "glass cutting", "quantity": 0}, "more than zero")):
        try:
            est.calculate_quote([WARDROBE], services=[svc])
        except ValueError as e:
            assert expect in str(e), e
        else:
            raise AssertionError(f"{svc} should have been refused")
    print("ok  unknown and zero-quantity services are refused with a clear message")


def test_labour_only_keeps_services():
    full = est.calculate_quote([WARDROBE])
    lab = est.calculate_quote([WARDROBE], labour_only=True)
    assert lab["service_cost"] == full["service_cost"] == Decimal("3500.00")
    assert lab["total_inr"] < full["total_inr"]
    print("ok  labour-only quote still charges the fixing job")


def setup():
    cleanup()
    db.execute("insert into projects (project_id, customer_id, site, status) values (%s, 'CUST-001', 'Test site', 'enquiry')",
               (PROJECT,))
    db.execute("insert into rooms_measurements (measurement_id, project_id, room, furniture_id, width_ft, height_ft, "
               "depth_ft, finish) values ('MSR-TEST3', %s, 'Bedroom', 'FRN-001', 8, 6, 2, 'Matte Laminate')", (PROJECT,))


def cleanup():
    qids = [r["quote_id"] for r in db.fetch_all("select quote_id from quotations where project_id = %s", (PROJECT,))]
    if qids:
        db.execute("delete from action_log where entity_id = any(%s)", (qids,))
        db.execute("delete from quotations where project_id = %s", (PROJECT,))
    db.execute("delete from rooms_measurements where project_id = %s", (PROJECT,))
    db.execute("delete from projects where project_id = %s", (PROJECT,))


def test_quote_tools():
    setup()
    r = qt.create_quotation(PROJECT, services=[{"service": "glass cutting", "quantity": 20}])
    assert r["ok"] and r["service_cost"] == 3740.0, r  # fixing 3500 + glass 240
    saved = qt.get_quotation(r["quote_id"])
    assert saved["service_cost"] == 3740.0 and len(saved["service_items"]) == 2, saved
    print(f"ok  create_quotation saves the service lines: service cost {r['service_cost']}, total {r['total_inr']}")

    d = qt.apply_discount(r["quote_id"], 3)
    expect = est.calculate_quote([WARDROBE], discount_pct=3, services=[{"service": "glass cutting", "quantity": 20}])
    assert d["total_inr"] == float(expect["total_inr"]), (d["total_inr"], expect["total_inr"])
    print(f"ok  apply_discount keeps the service cost in the total ({d['total_inr']})")

    a = qt.add_service(r["quote_id"], "powder coating", 10)
    assert a["ok"] and a["version"] == 2 and a["service_cost"] == 4240.0, a  # 3500 + 240 + powder coating minimum 500
    assert {s["service_id"] for s in a["services"]} == {s["service_id"] for s in saved["service_items"]} | {
        est.find_service("powder coating")["service_id"]}
    print("ok  add_service makes v2 with the new service, keeping the earlier extra (powder coating hits its 500 minimum)")

    v = qt.revise_quote(a["quote_id"], discount_pct=2)
    assert v["ok"] and v["service_cost"] == a["service_cost"], v
    c = qt.revise_quote(v["quote_id"], services=[])
    assert c["ok"] and c["service_cost"] == 3500.0, c
    print("ok  revise keeps the extra services; services=[] removes them (only the fixing job is left)")


if __name__ == "__main__":
    try:
        test_wardrobe_has_fixing_job()
        test_kitchen_installation()
        test_minimum_charge()
        test_veneer_adds_pressing_and_polish()
        test_same_service_is_summed()
        test_extra_services()
        test_bad_services()
        test_labour_only_keeps_services()
        test_quote_tools()
        print("\nAll service checks passed.")
    finally:
        cleanup()
        db.close_pool()
