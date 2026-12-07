"""Reference data held in memory: settings, furniture types, rules, materials, prices, services.

Why: the database is far away, so a quote that asked it 15 separate questions took 6-15 seconds.
Everything a quote calculation needs is read here in ONE round trip, then every calculation runs
in memory. A quote then needs the database only to save itself.

Freshness: the data is re-read after TTL seconds (default 300) and whenever a tool that changes
rules, prices or services calls invalidate(). Stock levels, projects and quotes are NOT cached.
Set MISTRY_REF_TTL=0 to re-read every time.
"""

import os
import threading
import time
from decimal import Decimal

from backend import db

TTL = float(os.getenv("MISTRY_REF_TTL", "300"))
STOCK_STATUSES = ("in_stock", "limited")  # a supplier counts only if the material is available

_lock = threading.Lock()
_data: dict | None = None
_loaded_at = 0.0

_QUERIES = {
    "settings": "select * from business_settings order by setting_id limit 1",
    "furniture": "select * from furniture_types",
    "rules": "select r.rule_id, r.furniture_id, r.material_id, r.slot, r.only_if_slot, r.calc_basis, r.qty_factor, "
             "r.wastage_pct, r.status, m.unit, m.coverage_sqft "
             "from estimation_rules r join materials_catalog m using (material_id) order by r.rule_id",
    "slot_options": "select o.slot, o.option_key, o.label, o.aliases, o.material_id, m.name_en, m.unit, m.coverage_sqft "
                    "from slot_options o join materials_catalog m using (material_id) order by o.slot, o.option_key",
    "materials": "select material_id, name_en, unit, category, size, grade, aliases, coverage_sqft from materials_catalog",
    "prices": "select supplier_id, material_id, rate_inr, availability from supplier_prices",
    "suppliers": "select * from suppliers order by supplier_id",
    "services": "select service_id, name_en, category, unit, rate_inr, min_charge_inr, aliases, vendor, lead_days "
                "from services_catalog order by service_id",
    "service_rules": "select r.rule_id, r.furniture_id, r.calc_basis, r.qty_factor, r.when_slot, r.when_option, r.status, "
                     "s.service_id, s.name_en, s.unit, s.rate_inr, s.min_charge_inr "
                     "from service_rules r join services_catalog s using (service_id) order by r.rule_id",
}


def _build() -> dict:
    keys = list(_QUERIES)
    rows = dict(zip(keys, db.fetch_many([(_QUERIES[k], None) for k in keys])))
    prices_by_material: dict[str, list[dict]] = {}
    for p in rows["prices"]:
        prices_by_material.setdefault(p["material_id"], []).append(p)
    best: dict[str, dict] = {}  # cheapest available supplier per material
    for mid, plist in prices_by_material.items():
        usable = [p for p in plist if p["rate_inr"] is not None and p["availability"] in STOCK_STATUSES]
        if usable:
            best[mid] = min(usable, key=lambda p: (p["rate_inr"], p["supplier_id"]))
    rules_by_furniture: dict[str, list[dict]] = {}
    for r in rows["rules"]:
        rules_by_furniture.setdefault(r["furniture_id"], []).append(r)
    options_by_slot: dict[str, list[dict]] = {}
    for o in rows["slot_options"]:
        options_by_slot.setdefault(o["slot"], []).append(o)
    return {
        "settings": rows["settings"][0],
        "furniture": {f["furniture_id"]: f for f in rows["furniture"]},
        "rules": rules_by_furniture,
        "slot_options": options_by_slot,
        "materials": {m["material_id"]: m for m in rows["materials"]},
        "prices": prices_by_material,
        "best_price": best,
        "suppliers": {s["supplier_id"]: s for s in rows["suppliers"]},
        "services": rows["services"],
        "service_rules": rows["service_rules"],
    }


def get() -> dict:
    """The reference data, re-read from the database when it is older than the TTL."""
    global _data, _loaded_at
    with _lock:
        if _data is None or time.monotonic() - _loaded_at >= TTL:
            _data = _build()
            _loaded_at = time.monotonic()
        return _data


def invalidate() -> None:
    """Forget the cached data. Call after changing rules, prices, services or settings."""
    global _data
    with _lock:
        _data = None


def warm_up() -> float:
    """Load everything now (at startup), so the first quote is fast. Returns seconds taken."""
    start = time.perf_counter()
    invalidate()
    get()
    return time.perf_counter() - start


def age_seconds() -> float | None:
    return None if _data is None else time.monotonic() - _loaded_at


def cheapest(material_id: str) -> dict | None:
    """Cheapest available supplier price for a material, or None when no supplier has a price."""
    return get()["best_price"].get(material_id)


def D(x) -> Decimal:
    return x if isinstance(x, Decimal) else Decimal(str(x))
