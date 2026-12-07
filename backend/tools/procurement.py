"""Procurement tools: what is in stock, which supplier is cheapest, what to order.

Tools:
    find_material(text)                          match the owner's words to materials (no database call)
    check_stock(material | quote_id)             stock against reorder level, or against a quote's needs
    compare_suppliers(material, quantity)        every supplier's price, delivery and rating (no database call)
    get_reorder_list()                           what is running low and where to buy it cheapest
    create_draft_po(supplier_id, items, project_id)
    plan_purchase(quote_id)                      draft purchase orders for what a quote is short of
    get_purchase_order(po_id) / list_purchase_orders(status)
    send_purchase_order(po_id)                   only after the owner approved it
    receive_purchase_order(po_id)                goods arrived: stock goes up

A purchase order is never sent without the owner's approval (see approvals.py).
"""

import math
import time
from decimal import ROUND_CEILING, Decimal

import psycopg

from backend import db, estimation as est, refdata
from backend.tools.common import (create_row, error, jsonable, log_statement, ms_since, next_number_query, make_id)

D = est.D


def _whole(unit: str, qty) -> Decimal:
    """Discrete units are bought whole."""
    qty = D(qty)
    return qty.to_integral_value(rounding=ROUND_CEILING) if unit in est.DISCRETE_UNITS else qty.quantize(Decimal("0.01"))


# ---------- Materials ----------

def find_material(text: str, limit: int = 8) -> dict:
    """Match a material ID or what the owner said ('18mm marine ply', 'fevicol') to materials."""
    want = est._norm(text)
    if not want:
        return error("empty", "Say which material.")
    mats = refdata.get()["materials"]
    if text.strip().upper() in mats:
        hits = [mats[text.strip().upper()]]
    else:
        words = want.split()
        scored = []
        for m in mats.values():
            hay = est._norm(" ".join([m["name_en"], m["aliases"] or "", m["size"] or "", m["category"] or ""]))
            if all(w in hay for w in words):
                scored.append((0 if est._norm(m["name_en"]) == want else 1, len(m["name_en"]), m))
        hits = [m for _, _, m in sorted(scored, key=lambda t: (t[0], t[1], t[2]["material_id"]))]
    if not hits:
        return error("not_found", f"No material matches '{text}'.")
    return jsonable({"ok": True, "count": len(hits), "exact": len(hits) == 1,
                     "materials": [{"material_id": m["material_id"], "name": m["name_en"], "unit": m["unit"],
                                    "size": m["size"], "grade": m["grade"]} for m in hits[:limit]]})


def _resolve_material(text) -> tuple[dict | None, str | None]:
    found = find_material(str(text))
    if not found["ok"]:
        return None, found["message"]
    if found["exact"]:
        return refdata.get()["materials"][found["materials"][0]["material_id"]], None
    names = "; ".join(f"{m['material_id']} {m['name']}" for m in found["materials"][:5])
    return None, f"'{text}' matches {found['count']} materials: {names}. Ask which one."


# ---------- Stock ----------

def _stock_line(inv: dict, mat: dict) -> dict:
    available = D(inv["current_stock"]) - D(inv["reserved_stock"])
    return {"material_id": inv["material_id"], "name": mat["name_en"], "unit": inv["unit"] or mat["unit"],
            "current_stock": inv["current_stock"], "reserved_stock": inv["reserved_stock"], "available": available,
            "reorder_level": inv["reorder_level"], "below_reorder_level": available <= D(inv["reorder_level"]),
            "location": inv["location"]}


def check_stock(material: str | None = None, quote_id: str | None = None) -> dict:
    """Stock of one material, or whether the workshop has enough for a whole quote."""
    mats = refdata.get()["materials"]
    if (material is None) == (quote_id is None):
        return error("one_of", "Give either a material or a quote_id.")
    if material is not None:
        m, problem = _resolve_material(material)
        if m is None:
            return error("unknown_material", problem)
        inv = db.fetch_one("select * from inventory where material_id = %s", (m["material_id"],))
        if inv is None:
            return error("no_inventory_row", f"{m['name_en']} is not tracked in stock.")
        return jsonable({"ok": True, **_stock_line(inv, m)})

    quote, inventory = db.fetch_many([
        ("select quote_id, boq_items from quotations where quote_id = %s", (quote_id,)),
        ("select * from inventory where material_id in (select e->>'material_id' from quotations q, "
         "jsonb_array_elements(q.boq_items) e where q.quote_id = %s)", (quote_id,)),
    ])
    if not quote:
        return error("not_found", f"No quotation {quote_id}")
    stock = {i["material_id"]: i for i in inventory}
    lines, short = [], []
    for item in quote[0]["boq_items"]:
        mid, need = item["material_id"], D(item["quantity"])
        inv = stock.get(mid)
        available = D(inv["current_stock"]) - D(inv["reserved_stock"]) if inv else Decimal(0)
        shortfall = max(need - available, Decimal(0))
        line = {"material_id": mid, "name": mats[mid]["name_en"], "unit": item["unit"], "needed": need,
                "available": available, "shortfall": shortfall}
        lines.append(line)
        if shortfall > 0:
            short.append(line)
    return jsonable({"ok": True, "quote_id": quote_id, "enough_for_all": not short, "short": short, "lines": lines})


def get_reorder_list(limit: int = 50) -> dict:
    """Materials at or below their reorder level, the quantity to buy and the cheapest supplier."""
    rows = db.fetch_all("select * from inventory where current_stock - reserved_stock <= reorder_level "
                        "order by (current_stock - reserved_stock) / nullif(reorder_level, 0), material_id")
    ref = refdata.get()
    out = []
    for inv in rows:
        mat = ref["materials"][inv["material_id"]]
        available = D(inv["current_stock"]) - D(inv["reserved_stock"])
        qty = _whole(mat["unit"], max(D(inv["reorder_level"]) * 2 - available, D(inv["reorder_level"])))
        best = ref["best_price"].get(inv["material_id"])
        supplier = ref["suppliers"][best["supplier_id"]] if best else None
        out.append({"material_id": inv["material_id"], "name": mat["name_en"], "unit": mat["unit"],
                    "available": available, "reorder_level": inv["reorder_level"], "suggested_qty": qty,
                    "supplier_id": best["supplier_id"] if best else None,
                    "supplier": supplier["name"] if supplier else None,
                    "rate_inr": best["rate_inr"] if best else None,
                    "amount_inr": est.money(qty * D(best["rate_inr"])) if best else None})
    return jsonable({"ok": True, "total_below_reorder_level": len(out), "shown": min(len(out), limit),
                     "items": out[:max(1, int(limit))],
                     "no_supplier": [i["material_id"] for i in out if i["supplier_id"] is None]})


# ---------- Suppliers ----------

def compare_suppliers(material: str, quantity=1) -> dict:
    """Every supplier's price for a material, with delivery days, rating and the total for the quantity."""
    m, problem = _resolve_material(material)
    if m is None:
        return error("unknown_material", problem)
    try:
        qty = _whole(m["unit"], quantity)
    except Exception:
        return error("invalid_quantity", f"{quantity!r} is not a number")
    if qty <= 0:
        return error("invalid_quantity", "Quantity must be more than zero")
    ref = refdata.get()
    offers = []
    for p in ref["prices"].get(m["material_id"], []):
        s = ref["suppliers"][p["supplier_id"]]
        usable = p["rate_inr"] is not None and p["availability"] in refdata.STOCK_STATUSES
        offers.append({"supplier_id": s["supplier_id"], "supplier": s["name"], "rate_inr": p["rate_inr"],
                       "availability": p["availability"], "delivery_days": s["delivery_days"], "rating": s["rating"],
                       "total_inr": est.money(qty * D(p["rate_inr"])) if p["rate_inr"] is not None else None,
                       "can_order": usable})
    offers.sort(key=lambda o: (not o["can_order"], o["rate_inr"] is None, o["rate_inr"] or 0, o["delivery_days"]))
    orderable = [o for o in offers if o["can_order"]]
    return jsonable({"ok": True, "material_id": m["material_id"], "name": m["name_en"], "unit": m["unit"],
                     "quantity": qty, "offers": offers,
                     "cheapest": orderable[0] if orderable else None,
                     "fastest": min(orderable, key=lambda o: (o["delivery_days"], o["rate_inr"])) if orderable else None})


# ---------- Purchase orders ----------

def _po_lines(supplier_id: str, items: list[dict]) -> tuple[list[dict] | None, dict | None]:
    """Priced PO lines from this supplier, or (None, error)."""
    ref = refdata.get()
    lines, problems = [], []
    for it in items:
        m, problem = _resolve_material(it.get("material"))
        if m is None:
            problems.append(problem)
            continue
        try:
            qty = _whole(m["unit"], it.get("qty"))
        except Exception:
            problems.append(f"{m['name_en']}: quantity {it.get('qty')!r} is not a number")
            continue
        if qty <= 0:
            problems.append(f"{m['name_en']}: quantity must be more than zero")
            continue
        price = next((p for p in ref["prices"].get(m["material_id"], []) if p["supplier_id"] == supplier_id), None)
        if price is None or price["rate_inr"] is None or price["availability"] not in refdata.STOCK_STATUSES:
            problems.append(f"{m['name_en']}: {ref['suppliers'][supplier_id]['name']} has no available price")
            continue
        lines.append({"material_id": m["material_id"], "qty": qty, "rate": price["rate_inr"]})
    if problems:
        return None, error("cannot_order", "Some items cannot go on this order.", problems=problems)
    if not lines:
        return None, error("no_items", "Give at least one item.")
    return lines, None


def _total(lines: list[dict]) -> Decimal:
    return est.money(sum((D(l["qty"]) * D(l["rate"]) for l in lines), Decimal(0)))


def create_draft_po(supplier_id: str, items: list[dict], project_id: str | None = None, actor: str = "agent") -> dict:
    """Draft a purchase order. items: [{"material": "MAT-001" or a name, "qty": 12}]. Rates are the supplier's today.

    The order is a draft: it must be approved by the owner (approvals.py) before send_purchase_order.
    """
    start = time.perf_counter()
    if supplier_id not in refdata.get()["suppliers"]:
        return error("unknown_supplier", f"No supplier {supplier_id}")
    lines, bad = _po_lines(supplier_id, items or [])
    if bad:
        return bad
    reads = [next_number_query("purchase_orders", "po_id", "PO")]
    if project_id:
        reads.append(("select project_id from projects where project_id = %s", (project_id,)))
    got = db.fetch_many(reads)
    if project_id and not got[1]:
        return error("project_not_found", f"No project {project_id}")
    total = _total(lines)
    po_id, _ = create_row("PO", "purchase_orders", "po_id", got[0][0]["n"], lambda pid: [
        ("insert into purchase_orders (po_id, project_id, supplier_id, items, total_inr, status, updated_at) "
         "values (%s,%s,%s,%s,%s,'draft', now())", (pid, project_id, supplier_id, _json(lines), total)),
        log_statement(actor, "create_draft_po", "purchase_order", pid,
                      after={"supplier_id": supplier_id, "total_inr": total, "items": lines, "project_id": project_id},
                      latency_ms=ms_since(start)),
    ])
    return jsonable({"ok": True, "po_id": po_id, "supplier_id": supplier_id, "status": "draft", "total_inr": total,
                     "items": lines, "next": "Ask the owner to approve it before it is sent."})


def _json(obj):
    from psycopg.types.json import Jsonb
    from backend.tools.common import _dumps
    return Jsonb(obj, dumps=_dumps)


def plan_purchase(quote_id: str, actor: str = "agent") -> dict:
    """Draft purchase orders for everything a quote needs that the workshop is short of.

    One draft order per supplier, each material from its cheapest available supplier. Nothing is sent.
    """
    start = time.perf_counter()
    stock = check_stock(quote_id=quote_id)
    if not stock["ok"]:
        return stock
    if stock["enough_for_all"]:
        return jsonable({"ok": True, "quote_id": quote_id, "orders": [], "message": "Stock covers this quote. Nothing to order."})
    project = db.fetch_one("select project_id from quotations where quote_id = %s", (quote_id,))["project_id"]
    ref = refdata.get()
    by_supplier: dict[str, list[dict]] = {}
    no_supplier = []
    for line in stock["short"]:
        mat = ref["materials"][line["material_id"]]
        best = ref["best_price"].get(line["material_id"])
        if best is None:
            no_supplier.append({"material_id": line["material_id"], "name": line["name"]})
            continue
        by_supplier.setdefault(best["supplier_id"], []).append(
            {"material_id": line["material_id"], "qty": _whole(mat["unit"], line["shortfall"]), "rate": best["rate_inr"]})
    if not by_supplier:
        return error("no_supplier", "No supplier has a price for what is missing.", materials=no_supplier)

    number = db.fetch_one(*next_number_query("purchase_orders", "po_id", "PO"))["n"]
    for attempt in (1, 2):
        orders = []
        statements = []
        for i, (supplier_id, lines) in enumerate(sorted(by_supplier.items())):
            po_id, total = make_id("PO", number + i), _total(lines)
            orders.append({"po_id": po_id, "supplier_id": supplier_id, "supplier": ref["suppliers"][supplier_id]["name"],
                           "total_inr": total, "items": lines})
            statements += [
                ("insert into purchase_orders (po_id, project_id, supplier_id, items, total_inr, status, updated_at) "
                 "values (%s,%s,%s,%s,%s,'draft', now())", (po_id, project, supplier_id, _json(lines), total)),
                log_statement(actor, "create_draft_po", "purchase_order", po_id,
                              after={"supplier_id": supplier_id, "total_inr": total, "items": lines,
                                     "project_id": project, "from_quote": quote_id}, latency_ms=ms_since(start))]
        try:
            db.batch(statements)
            break
        except psycopg.errors.UniqueViolation:
            if attempt == 2:
                raise
            number = db.fetch_one(*next_number_query("purchase_orders", "po_id", "PO"))["n"]
    return jsonable({"ok": True, "quote_id": quote_id, "orders": orders, "no_supplier": no_supplier,
                     "next": "Ask the owner to approve each order before it is sent."})


def get_purchase_order(po_id: str) -> dict:
    row = db.fetch_one("select p.*, s.name as supplier from purchase_orders p join suppliers s using (supplier_id) "
                       "where p.po_id = %s", (po_id,))
    if row is None:
        return error("not_found", f"No purchase order {po_id}")
    return jsonable({"ok": True, **{k: row[k] for k in ("po_id", "project_id", "supplier_id", "supplier", "items",
                                                       "total_inr", "status", "approved_by", "approved_at",
                                                       "received_at")}})


def list_purchase_orders(status: str | None = None) -> dict:
    rows = db.fetch_all("select p.po_id, p.project_id, s.name as supplier, p.total_inr, p.status, p.approved_by "
                        "from purchase_orders p join suppliers s using (supplier_id) "
                        "where (%s::text is null or p.status = %s) order by p.po_id", (status, status))
    return jsonable({"ok": True, "count": len(rows), "purchase_orders": rows})


def send_purchase_order(po_id: str, actor: str = "agent") -> dict:
    """Mark an approved purchase order as sent to the supplier. Refused unless the owner approved it."""
    start = time.perf_counter()
    row = db.fetch_one("select * from purchase_orders where po_id = %s", (po_id,))
    if row is None:
        return error("not_found", f"No purchase order {po_id}")
    if row["status"] in ("sent", "received", "cancelled"):
        return error("not_sendable", f"{po_id} is already {row['status']}")
    if row["status"] != "approved" or row["approved_at"] is None or not row["approved_by"]:
        db.batch([log_statement(actor, "send_po_blocked", "purchase_order", po_id, after={"status": row["status"]},
                                status="needs_approval", latency_ms=ms_since(start))])
        return error("approval_required", "A purchase order needs the owner's approval before it is sent.")
    db.batch([
        ("update purchase_orders set status = 'sent', updated_at = now() where po_id = %s", (po_id,)),
        log_statement(actor, "send_purchase_order", "purchase_order", po_id, before={"status": "approved"},
                      after={"status": "sent", "total_inr": row["total_inr"]}, latency_ms=ms_since(start)),
    ])
    return jsonable({"ok": True, "po_id": po_id, "status": "sent", "total_inr": row["total_inr"]})


def receive_purchase_order(po_id: str, actor: str = "agent") -> dict:
    """The goods arrived: mark the order received and add its items to stock."""
    start = time.perf_counter()
    row = db.fetch_one("select * from purchase_orders where po_id = %s", (po_id,))
    if row is None:
        return error("not_found", f"No purchase order {po_id}")
    if row["status"] != "sent":
        return error("not_receivable", f"{po_id} is {row['status']}. Only a sent order can be received.")
    statements = [("update purchase_orders set status = 'received', received_at = now(), updated_at = now() where po_id = %s",
                   (po_id,))]
    for it in row["items"]:
        statements.append(("update inventory set current_stock = current_stock + %s, updated_at = now() "
                           "where material_id = %s", (it["qty"], it["material_id"])))
    statements.append(log_statement(actor, "receive_purchase_order", "purchase_order", po_id,
                                    before={"status": "sent"}, after={"status": "received", "items": row["items"]},
                                    latency_ms=ms_since(start)))
    db.batch(statements)
    return jsonable({"ok": True, "po_id": po_id, "status": "received", "stock_added": row["items"]})
