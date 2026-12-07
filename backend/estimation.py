"""Deterministic estimation engine for Mistry.AI.

No AI here. Every quantity and price comes from the database rules, so the agent can
never guess a number. The formulas match the seeded quote QT-001:

    cost         = material + labour + services + transport
    overhead     = overhead_pct  x cost
    base         = cost + overhead
    margin       = margin_pct    x base
    pre_discount = base + margin
    discount     = discount_pct  x pre_discount       (discount comes off before GST)
    gst          = gst_rate_pct  x (pre_discount - discount)
    total        = (pre_discount - discount) + gst
"""

import re
import sys
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import refdata  # noqa: E402

DISCRETE_UNITS = {"sheet", "piece", "pair", "set", "box"}  # bought whole, rounded up
LIMITS = {"width_ft": 30, "height_ft": 12, "depth_ft": 10}  # same limits as the DB CHECKs
# Used only for a size the furniture type does not require (for example the kitchen needs
# only its width, but its rules also use height). Matches the seeded kitchen measurements.
DEFAULT_OPTIONAL_DIMS = {"height_ft": 7, "depth_ft": 2}
NO_CHOICE = {"none", "no", "without", "skip", "not needed"}  # said for an optional part to leave it out


def D(x) -> Decimal:
    return x if isinstance(x, Decimal) else Decimal(str(x))


def money(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# ---------- Reference data ----------

def get_settings() -> dict:
    return refdata.get()["settings"]


def get_furniture(furniture_id: str) -> dict | None:
    return refdata.get()["furniture"].get(furniture_id)


def required_dims(furniture: dict) -> list[str]:
    return [d.strip() for d in (furniture["required_dimensions"] or "").split(",") if d.strip()]


# ---------- Input checks (used by the agent to ask, not guess) ----------

def check_dimensions(furniture: dict, width=None, height=None, depth=None) -> dict:
    """Return which required sizes are missing and which look unrealistic."""
    given = {"width_ft": width, "height_ft": height, "depth_ft": depth}
    missing = [d for d in required_dims(furniture) if given.get(d) in (None, 0)]
    unrealistic = [
        f"{d} {v} ft is outside 0-{LIMITS[d]} ft"
        for d, v in given.items()
        if v is not None and not (0 < D(v) <= LIMITS[d])
    ]
    return {"missing": missing, "unrealistic": unrealistic, "ok": not missing and not unrealistic}


# ---------- Standard sizes ('king size bed' needs no measuring) ----------

GENERIC_MATTRESS = {"yes", "with", "mattress", "with mattress", "foam", "foam mattress", "standard"}


def standard_size(furniture: dict, text) -> dict | None:
    """The standard size named in the owner's words ('king size bed', 'queen') for this type, or None.

    Returns {"size": "king", "width_ft": 6, "depth_ft": 6.25, ...} from furniture_types.standard_sizes.
    """
    sizes = furniture.get("standard_sizes") or {}
    said = f" {' '.join(re.sub(r'[^a-z0-9.]+', ' ', str(text or '').lower()).split())} "
    best = None
    for key, spec in sizes.items():
        words = [key, *(w.strip().lower() for w in (spec.get("words") or "").split(",") if w.strip())]
        hit = max((len(w) for w in words if f" {w} " in said), default=0)
        if hit and (best is None or hit > best[0]):
            best = (hit, key, spec)
    if best is None:
        return None
    _, key, spec = best
    return {"size": key, **{d: spec[d] for d in ("width_ft", "height_ft", "depth_ft") if spec.get(d)},
            **({"mattress": spec["mattress"]} if spec.get("mattress") else {})}


def apply_standard_size(furniture: dict, text, width=None, height=None, depth=None, choices: dict | None = None):
    """Fill sizes the owner did not give from a standard size in text. Sizes the owner gave always win.

    Also turns a plain "with mattress" into the mattress that fits that size.
    Returns (width, height, depth, choices, size_used or None).
    """
    std = standard_size(furniture, text)
    if std is None:
        return width, height, depth, choices, None
    width = width or std.get("width_ft")
    height = height or std.get("height_ft")
    depth = depth or std.get("depth_ft")
    if choices and std.get("mattress") and _norm(choices.get("mattress", "")) in GENERIC_MATTRESS:
        choices = {**choices, "mattress": std["mattress"]}
    return width, height, depth, choices, std


# ---------- Quantity maths ----------

def basis_value(basis: str, width, height, depth) -> Decimal:
    w, h, d = D(width or 0), D(height or 0), D(depth or 0)
    if basis == "FRONT_AREA":
        return w * h
    if basis == "TOP_AREA":
        return w * d
    if basis == "PERIMETER":
        return 2 * (w + h)
    if basis == "WIDTH":
        return w
    if basis == "FIXED":
        return Decimal(1)  # qty_factor is already the count
    raise ValueError(f"Unknown calc_basis: {basis}")


def resolve_dims(furniture: dict, width, height, depth) -> tuple:
    """Fill sizes the type does not require with defaults. Returns (w, h, d, assumed)."""
    req = required_dims(furniture)
    vals = {"width_ft": width, "height_ft": height, "depth_ft": depth}
    assumed = {}
    for key, default in DEFAULT_OPTIONAL_DIMS.items():
        if vals[key] in (None, 0) and key not in req:
            vals[key] = default
            assumed[key] = default
    return vals["width_ft"], vals["height_ft"], vals["depth_ft"], assumed


def labour_area(furniture: dict, width, height, depth) -> Decimal:
    """Square feet that labour is charged on."""
    req = required_dims(furniture)
    if "height_ft" in req or "depth_ft" not in req:
        return D(width) * D(height)  # front area
    return D(width) * D(depth)  # top area (for example a bed)


# ---------- Choosable slots (owner picks the material) ----------

def _norm(text) -> str:
    return " ".join(str(text).strip().lower().replace("_", " ").split())


def get_slot_options(slot: str) -> list[dict]:
    return refdata.get()["slot_options"].get(slot, [])


def find_option(slot: str, text, options: list[dict] | None = None) -> dict:
    """Match what the owner said (key, label or alias) to one option. Raises ValueError with the valid ones."""
    options = get_slot_options(slot) if options is None else options
    want = _norm(text)
    hits = [o for o in options
            if want in {_norm(o["option_key"]), _norm(o["label"]),
                        *(_norm(a) for a in (o["aliases"] or "").split(",") if a.strip())}]
    valid = ", ".join(f"{o['option_key']} ({o['label']})" for o in options)
    if not hits:
        raise ValueError(f"Unknown option '{text}' for {slot}. Valid options: {valid}")
    if len(hits) > 1:
        raise ValueError(f"'{text}' matches more than one option for {slot}: "
                         + ", ".join(o["option_key"] for o in hits))
    return hits[0]


def choices_from_finish(furniture_id: str, finish: str | None) -> dict:
    """Turn a saved finish text (for example 'Natural Walnut Veneer') into a finish_sheet choice.

    Returns {} when the type has no finish slot or the text is not a known finish.
    """
    if not finish or not any(r["slot"] == "finish_sheet" for r in refdata.get()["rules"].get(furniture_id, [])):
        return {}
    try:
        return {"finish_sheet": find_option("finish_sheet", finish)["option_key"]}
    except ValueError:
        return {}


def list_slots(furniture_id: str) -> list[dict]:
    """The parts of a furniture type the owner can choose: default material plus the options with a price."""
    ref = refdata.get()
    rules = [{"slot": r["slot"], "material_id": r["material_id"], "name_en": ref["materials"][r["material_id"]]["name_en"],
              "optional": r["only_if_slot"] == r["slot"]}
             for r in ref["rules"].get(furniture_id, []) if r["slot"] is not None]
    options = {s: get_slot_options(s) for s in {r["slot"] for r in rules}}
    rates = {mid: p["rate_inr"] for mid, p in ref["best_price"].items()}
    return [{
        "slot": r["slot"],
        "optional": bool(r["optional"]),  # left out unless the owner picks one (say "none" to leave it out)
        "default": {"material_id": r["material_id"], "name": r["name_en"], "rate_inr": rates.get(r["material_id"])},
        "options": [{"option_key": o["option_key"], "label": o["label"], "material_id": o["material_id"],
                     "rate_inr": rates.get(o["material_id"])} for o in options[r["slot"]]],
    } for r in rules]


# ---------- BOQ ----------

class RulesNotApproved(ValueError):
    """The furniture type only has drafted rules. The owner must approve them before it can be quoted."""


def generate_boq(items: list[dict], include_drafts: bool = False) -> dict:
    """items: [{furniture_id, width_ft, height_ft, depth_ft, choices?}]. Returns priced BOQ lines.

    choices is {slot: option} (for example {"finish_sheet": "Natural Walnut Veneer"}). A slot the owner
    did not choose keeps the rule's default material, so quantities and prices stay as before.
    Raw quantities are summed across items before rounding up, so two wardrobes share sheets.
    """
    raw: dict[str, Decimal] = {}
    labour = Decimal(0)
    area_total = Decimal(0)
    assumptions: list[str] = []
    slot_materials: list[dict] = []

    item_facts: list[dict] = []

    for index, it in enumerate(items):
        furniture = get_furniture(it["furniture_id"])
        if furniture is None:
            raise ValueError(f"Unknown furniture_id {it['furniture_id']}")
        if furniture["status"] == "draft" and not include_drafts:
            raise RulesNotApproved(f"{furniture['name_en']} has drafted rules that the owner has not approved yet")
        w, h, d = it.get("width_ft"), it.get("height_ft"), it.get("depth_ft")
        problems = check_dimensions(furniture, w, h, d)
        if not problems["ok"]:
            raise ValueError(f"{furniture['name_en']}: {problems}")
        w, h, d, assumed = resolve_dims(furniture, w, h, d)
        for key, value in assumed.items():
            assumptions.append(f"assumed {key.replace('_ft', '')} {value} ft for {furniture['name_en']}")

        area = labour_area(furniture, w, h, d)
        item_facts.append({"furniture_id": it["furniture_id"], "width": w, "height": h, "depth": d, "area": area})
        area_total += area
        labour += area * D(furniture["labour_rate_per_sqft"])

        rules = [r for r in refdata.get()["rules"].get(it["furniture_id"], [])
                 if r["status"] == "approved" or include_drafts]
        choices = it.get("choices") or {}
        slots_here = sorted({r["slot"] for r in rules if r["slot"]})
        unknown = [s for s in choices if s not in slots_here]
        if unknown:
            raise ValueError(f"{furniture['name_en']} has no choosable part {unknown}. Choosable parts: {slots_here}")
        optional_slots = {r["slot"] for r in rules if r["slot"] and r["only_if_slot"] == r["slot"]}
        picked = {}
        for slot, text in choices.items():
            if _norm(text) in NO_CHOICE:
                if slot not in optional_slots:
                    raise ValueError(f"{slot} cannot be left out of {furniture['name_en']}")
                continue  # the owner does not want this optional part
            picked[slot] = find_option(slot, text)

        for r in rules:
            if r["only_if_slot"] and r["only_if_slot"] not in picked:
                continue  # an optional part (mattress, cushioned headboard) the owner did not ask for
            qty = basis_value(r["calc_basis"], w, h, d) * D(r["qty_factor"])
            qty *= 1 + D(r["wastage_pct"]) / 100
            material_id = r["material_id"]
            option = picked.get(r["slot"]) if r["slot"] else None
            if option:
                if option["unit"] != r["unit"]:
                    raise ValueError(f"{option['option_key']} is sold per {option['unit']}, but {furniture['name_en']} "
                                     f"needs it per {r['unit']}")
                if r["unit"] == "sheet" and D(option["coverage_sqft"]) != D(r["coverage_sqft"]):
                    qty *= D(r["coverage_sqft"]) / D(option["coverage_sqft"])  # a bigger sheet covers more
                material_id = option["material_id"]
            if r["slot"]:
                slot_materials.append({"item_index": index, "furniture_id": it["furniture_id"], "slot": r["slot"],
                                       "material_id": material_id,
                                       "option": option["option_key"] if option else "default"})
            raw[material_id] = raw.get(material_id, Decimal(0)) + qty

    ref = refdata.get()
    mats = ref["materials"]
    prices = ref["best_price"]

    lines, missing_prices = [], []
    for mid in sorted(raw):
        unit = mats[mid]["unit"]
        if unit in DISCRETE_UNITS:
            qty = raw[mid].to_integral_value(rounding=ROUND_CEILING)
        else:
            qty = raw[mid].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        line = {"material_id": mid, "name": mats[mid]["name_en"], "unit": unit, "quantity": qty}
        price = prices.get(mid)
        if price is None:
            line.update(supplier_id=None, rate_inr=None, amount_inr=None, availability=None)
            missing_prices.append(mid)
        else:
            line.update(supplier_id=price["supplier_id"], rate_inr=D(price["rate_inr"]),
                        amount_inr=money(qty * D(price["rate_inr"])), availability=price["availability"])
        lines.append(line)

    for sm in slot_materials:
        sm["material"] = mats[sm["material_id"]]["name_en"]

    material_cost = sum((l["amount_inr"] for l in lines if l["amount_inr"] is not None), Decimal(0))
    return {
        "lines": lines,
        "slot_materials": slot_materials,
        "item_facts": item_facts,
        "material_cost": money(material_cost),
        "labour_cost": money(labour),
        "labour_area_sqft": area_total,
        "missing_prices": missing_prices,
        "limited_stock": [l["material_id"] for l in lines if l["availability"] == "limited"],
        "assumptions": assumptions,
    }


# ---------- Services (fixing, polish, stitching, glass cutting ...) ----------

WHOLE_SERVICE_UNITS = {"piece", "job"}  # a job or a piece is not split


def find_service(text) -> dict:
    """Match what the owner said (ID, name or alias) to one service. Raises ValueError with the candidates."""
    services = refdata.get()["services"]
    want = _norm(text)
    hits = [s for s in services
            if want in {_norm(s["service_id"]), _norm(s["name_en"]),
                        *(_norm(a) for a in (s["aliases"] or "").split(",") if a.strip())}]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise ValueError(f"Unknown service '{text}'. Services: " + ", ".join(s["name_en"] for s in services))
    raise ValueError(f"'{text}' matches more than one service: "
                     + "; ".join(f"{s['service_id']} {s['name_en']}" for s in hits))


def generate_services(item_facts: list[dict], slot_materials: list[dict], extra: list[dict] | None = None,
                      include_drafts: bool = False) -> dict:
    """Service lines for a quote.

    Rules add services a furniture type needs, or that a chosen option needs (a veneer finish needs
    pressing and polish). extra is what the owner asked for: [{"service": "glass cutting", "quantity": 20}].
    The same service across items is summed first, then the minimum charge applies once.
    """
    totals: dict[str, dict] = {}

    def add(service: dict, qty: Decimal, extra_qty: Decimal = Decimal(0)) -> None:
        entry = totals.setdefault(service["service_id"], {"service": service, "qty": Decimal(0), "extra": Decimal(0)})
        entry["qty"] += qty
        entry["extra"] += extra_qty

    furniture_ids = sorted({f["furniture_id"] for f in item_facts})
    rules = [r for r in refdata.get()["service_rules"]
             if (r["furniture_id"] in furniture_ids or r["furniture_id"] is None)
             and (r["status"] == "approved" or include_drafts)]
    for index, fact in enumerate(item_facts):
        chosen = {sm["slot"]: sm["option"] for sm in slot_materials if sm["item_index"] == index}
        for r in rules:
            if r["furniture_id"] not in (None, fact["furniture_id"]):
                continue
            if r["when_slot"] and (r["when_slot"] not in chosen if r["when_option"] is None
                                   else chosen.get(r["when_slot"]) != r["when_option"]):
                continue  # empty when_option means any option of that slot
            basis = fact["area"] if r["calc_basis"] == "AREA" else basis_value(
                r["calc_basis"], fact["width"], fact["height"], fact["depth"])
            add(r, basis * D(r["qty_factor"]))

    for e in extra or []:
        qty = D(e["quantity"])
        if qty <= 0:
            raise ValueError(f"Quantity for '{e['service']}' must be more than zero")
        add(find_service(e["service"]), qty, qty)

    lines = []
    for sid in sorted(totals):
        entry = totals[sid]
        s = entry["service"]
        qty = entry["qty"]
        qty = qty.to_integral_value(rounding=ROUND_CEILING) if s["unit"] in WHOLE_SERVICE_UNITS \
            else qty.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        amount = money(qty * D(s["rate_inr"]))
        minimum = D(s["min_charge_inr"])
        lines.append({"service_id": sid, "name": s["name_en"], "unit": s["unit"], "quantity": qty,
                      "rate_inr": D(s["rate_inr"]), "amount_inr": max(amount, minimum),
                      "min_charge_applied": amount < minimum, "extra_quantity": entry["extra"]})
    return {"lines": lines, "cost": money(sum((l["amount_inr"] for l in lines), Decimal(0)))}


# ---------- Quote totals ----------

def calculate_totals(material: Decimal, labour: Decimal, settings: dict,
                     margin_pct=None, discount_pct=0, labour_only=False, service=0) -> dict:
    """service is the cost of service lines. It counts like labour: it stays in a labour-only quote."""
    material, labour, service = D(material), D(labour), D(service)
    if labour_only:
        material = Decimal(0)
    transport = Decimal(0) if labour_only else D(settings["transport_flat_fee"])
    margin_pct = D(settings["default_margin_pct"] if margin_pct is None else margin_pct)
    discount_pct = D(discount_pct)

    cost = material + labour + service + transport
    overhead = money(cost * D(settings["overhead_pct"]) / 100)
    base = cost + overhead
    margin_amount = money(base * margin_pct / 100)
    pre_discount = base + margin_amount
    discount_amount = money(pre_discount * discount_pct / 100)
    taxable = pre_discount - discount_amount
    gst = money(taxable * D(settings["gst_rate_pct"]) / 100)
    total = money(taxable + gst)
    effective_margin = money((taxable - base) / base * 100) if base else Decimal(0)

    reasons = []
    if discount_pct > D(settings["max_discount_without_approval_pct"]):
        reasons.append(f"discount {discount_pct}% is above the {settings['max_discount_without_approval_pct']}% limit")
    if effective_margin < D(settings["min_allowed_margin_pct"]):
        reasons.append(f"margin {effective_margin}% is below the {settings['min_allowed_margin_pct']}% minimum")

    return {
        "material_cost": money(material), "labour_cost": money(labour), "service_cost": money(service),
        "transport": transport,
        "overhead": overhead, "margin_pct": margin_pct, "margin_amount": margin_amount,
        "discount_pct": discount_pct, "discount_amount": discount_amount,
        "effective_margin_pct": effective_margin, "gst": gst, "total_inr": total,
        "needs_approval": bool(reasons), "approval_reasons": "; ".join(reasons) or None,
    }


def calculate_quote(items: list[dict], discount_pct=0, labour_only=False, services: list[dict] | None = None,
                    include_drafts: bool = False) -> dict:
    """Full quote for a list of furniture items: BOQ, service lines, totals and warnings.

    services: extra services the owner asked for, [{"service": "glass cutting", "quantity": 20}].
    include_drafts: only for previewing drafted rules in a review sheet. Real quotes never set it.
    """
    settings = get_settings()
    boq = generate_boq(items, include_drafts)
    svc = generate_services(boq["item_facts"], boq["slot_materials"], services, include_drafts)
    totals = calculate_totals(boq["material_cost"], boq["labour_cost"], settings, discount_pct=discount_pct,
                              labour_only=labour_only, service=svc["cost"])
    warnings = list(boq["assumptions"])
    if boq["missing_prices"] and not labour_only:
        warnings.append(f"no supplier price for {len(boq['missing_prices'])} material(s): "
                        + ", ".join(boq["missing_prices"]) + ". Material cost is understated.")
    if boq["limited_stock"] and not labour_only:
        warnings.append("limited supplier stock for: " + ", ".join(boq["limited_stock"]))
    return {**totals, "boq_items": boq["lines"], "service_items": svc["lines"],
            "slot_materials": [{k: v for k, v in sm.items() if k != "item_index"} for sm in boq["slot_materials"]],
            "labour_area_sqft": boq["labour_area_sqft"],
            "complete": not (boq["missing_prices"] and not labour_only), "warnings": warnings}
