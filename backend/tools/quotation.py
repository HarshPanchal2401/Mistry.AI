"""Quotation tools: create, discount, revise, send, customer answer, customer message.

Plain Python. Prices come from backend.estimation, never from an agent. Every tool returns a
JSON-safe dict with "ok", and writes an action_log row in the same transaction as the change.

Speed: the database is far away, so each tool makes at most two round trips: one read (everything it
needs, pipelined) and one write (the change and its log row, in one transaction).

Lifecycle (DB statuses): draft -> pending_approval (if a rule is broken) -> sent -> accepted / rejected.
A negotiation after sending is a new version via revise_quote; the old one becomes "revised".
"""

import time
from decimal import Decimal

import psycopg
from psycopg.types.json import Jsonb

from backend import db, estimation as est
from backend.tools.common import _dumps, error as _error, jsonable, log_statement, ms_since as _ms

EDITABLE = ("draft", "pending_approval")  # a discount can change these in place
LIVE = ("draft", "pending_approval", "sent")  # a new version replaces these
BOQ_KEYS = ("material_id", "supplier_id", "unit", "quantity", "rate_inr", "amount_inr")  # same shape as seeded quotes

_MEASURED = ("select furniture_id, width_ft, height_ft, depth_ft, finish, options, room from rooms_measurements "
             "where project_id = %s order by measurement_id")


def _items_from_measurements(rows: list[dict]) -> list[dict]:
    """Items from the saved measurements. The owner's choices come from options.choices, and the
    saved finish text (for example 'High-Gloss Acrylic') picks the finish_sheet when it is a known finish."""
    items = []
    for r in rows:
        item = {k: r[k] for k in ("furniture_id", "width_ft", "height_ft", "depth_ft")}
        choices = est.choices_from_finish(r["furniture_id"], r["finish"])
        choices.update((r["options"] or {}).get("choices") or {})
        if choices:
            item["choices"] = choices
        items.append(item)
    return items


def _summary(row: dict) -> dict:
    keys = ("quote_id", "project_id", "version", "status", "material_cost", "labour_cost", "service_cost",
            "transport", "overhead", "margin_pct", "margin_amount", "discount_pct", "discount_amount",
            "effective_margin_pct", "gst", "total_inr", "needs_approval", "approval_reasons",
            "approved_by", "approved_at", "sent_at")
    return jsonable({k: row[k] for k in keys})


# ---------- Read ----------

def get_quotation(quote_id: str) -> dict:
    """One quotation with its BOQ and service lines."""
    row = db.fetch_one("select * from quotations where quote_id = %s", (quote_id,))
    if row is None:
        return _error("not_found", f"No quotation {quote_id}")
    return {"ok": True, **_summary(row), "items": jsonable(row.get("items")), "boq_items": jsonable(row["boq_items"]),
            "service_items": jsonable(row["service_items"] or [])}


def get_latest_quotation(project_id: str) -> dict:
    """Highest version for a project."""
    row = db.fetch_one("select * from quotations where project_id = %s order by version desc limit 1", (project_id,))
    if row is None:
        return _error("not_found", f"No quotation for {project_id}")
    return {"ok": True, **_summary(row), "items": jsonable(row.get("items")), "boq_items": jsonable(row["boq_items"]),
            "service_items": jsonable(row["service_items"] or [])}


# ---------- Write ----------

def create_quotation(project_id: str, items: list[dict] | None = None, discount_pct=0,
                     labour_only: bool = False, services: list[dict] | None = None, actor: str = "agent") -> dict:
    """Price a project and save it as the next quote version.

    items: [{furniture_id, width_ft, height_ft, depth_ft, choices?}]. Left out, the project's saved
    measurements are used. services: extra services the owner asked for,
    [{"service": "glass cutting", "quantity": 20}]; the services a furniture type or a chosen finish needs
    are added automatically. Refuses a quote with unpriced materials, so a wrong total is never saved.
    """
    start = time.perf_counter()
    est.get_settings()  # loads the reference data now if it is not loaded or has expired (one round trip, rarely)
    reads = [
        ("select project_id, status from projects where project_id = %s", (project_id,)),
        ("select (select coalesce(max(substring(quote_id from 4)::int), 0) + 1 from quotations "
         "         where quote_id ~ '^QT-[0-9]+$') as n, "
         "       (select coalesce(max(version), 0) + 1 from quotations where project_id = %s) as v", (project_id,)),
        ("select quote_id, status from quotations where project_id = %s and status in ('draft','pending_approval','sent')",
         (project_id,)),
    ]
    if items is None:
        reads.append((_MEASURED, (project_id,)))
    got = db.fetch_many(reads)
    project = got[0][0] if got[0] else None
    if project is None:
        return _error("project_not_found", f"No project {project_id}")
    number, version = got[1][0]["n"], got[1][0]["v"]
    live_quotes = {r["quote_id"]: r["status"] for r in got[2]}

    if items is None:
        items = _items_from_measurements(got[3])
    if not items:
        return _error("no_measurements", f"{project_id} has no saved measurements. Ask for the sizes first.")

    problems, names = [], []
    for it in items:
        furniture = est.get_furniture(it["furniture_id"])
        if furniture is None:
            return _error("unknown_furniture", f"Unknown furniture {it['furniture_id']}")
        names.append(furniture["name_en"])
        check = est.check_dimensions(furniture, it.get("width_ft"), it.get("height_ft"), it.get("depth_ft"))
        if not check["ok"]:
            problems.append({"furniture": furniture["name_en"], "missing": check["missing"],
                             "unrealistic": check["unrealistic"]})
    if problems:
        return _error("invalid_dimensions", "Some sizes are missing or unrealistic. Ask the owner.", problems=problems)

    try:
        q = est.calculate_quote(items, discount_pct=discount_pct, labour_only=labour_only, services=services)
    except est.RulesNotApproved as e:
        return _error("rules_not_approved", f"{e}. Ask the owner to approve them first.")
    except ValueError as e:  # an unknown option, part or service: the message lists the valid ones
        return _error("invalid_choice", str(e))
    if not q["complete"]:
        unpriced = [{"material_id": l["material_id"], "name": l["name"]}
                    for l in q["boq_items"] if l["supplier_id"] is None]
        return _error("missing_supplier_price",
                      "No supplier price for some materials, so the total would be wrong. Nothing saved.",
                      materials=unpriced)

    boq = [{k: l[k] for k in BOQ_KEYS} for l in q["boq_items"]]
    status = "pending_approval" if q["needs_approval"] else "draft"
    saved_items = [{"furniture_id": it["furniture_id"], "furniture": name, "width_ft": it.get("width_ft"),
                    "height_ft": it.get("height_ft"), "depth_ft": it.get("depth_ft"), "choices": it.get("choices") or {}}
                   for it, name in zip(items, names)]

    for attempt in (1, 2):
        quote_id = f"QT-{number:03d}"
        statements = [
            ("insert into quotations (quote_id, project_id, version, total_inr, status, material_cost, labour_cost, "
             "transport, overhead, margin_pct, margin_amount, discount_pct, discount_amount, effective_margin_pct, "
             "gst, boq_items, needs_approval, approval_reasons, service_cost, service_items, items, updated_at) "
             "values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now())",
             (quote_id, project_id, version, q["total_inr"], status, q["material_cost"], q["labour_cost"],
              q["transport"], q["overhead"], q["margin_pct"], q["margin_amount"], q["discount_pct"],
              q["discount_amount"], q["effective_margin_pct"], q["gst"], Jsonb(boq, dumps=_dumps),
              q["needs_approval"], q["approval_reasons"], q["service_cost"],
              Jsonb(q["service_items"], dumps=_dumps), Jsonb(saved_items, dumps=_dumps))),
            ("update quotations set status = 'revised', updated_at = now() "
             "where project_id = %s and quote_id <> %s and status in ('draft','pending_approval','sent')",
             (project_id, quote_id)),
            ("update projects set status = 'quoted', updated_at = now() "
             "where project_id = %s and status in ('enquiry','measured')", (project_id,)),
            log_statement(actor, "create_quotation", "quotation", quote_id,
                          before={"project_status": project["status"], "superseded": live_quotes},
                          after={"version": version, "total_inr": q["total_inr"], "status": status,
                                 "discount_pct": q["discount_pct"], "labour_only": labour_only,
                                 "choices": [it.get("choices") for it in items]},
                          status="needs_approval" if q["needs_approval"] else "ok", latency_ms=_ms(start)),
        ]
        try:
            db.batch(statements)
            break
        except psycopg.errors.UniqueViolation:  # someone else took that number a moment ago
            if attempt == 2:
                raise
            row = db.fetch_one("select coalesce(max(substring(quote_id from 4)::int), 0) + 1 as n from quotations "
                               "where quote_id ~ '^QT-[0-9]+$'")
            number = row["n"]

    return jsonable({"ok": True, "quote_id": quote_id, "project_id": project_id, "version": version,
                     "status": status, "labour_only": labour_only, "material_cost": q["material_cost"],
                     "labour_cost": q["labour_cost"], "service_cost": q["service_cost"],
                     "services": q["service_items"], "transport": q["transport"], "gst": q["gst"],
                     "discount_pct": q["discount_pct"], "total_inr": q["total_inr"],
                     "needs_approval": q["needs_approval"], "approval_reasons": q["approval_reasons"],
                     "materials_used": q["slot_materials"],
                     "warnings": q["warnings"], "superseded": list(live_quotes)})


def apply_discount(quote_id: str, discount_pct, actor: str = "agent") -> dict:
    """Change the discount on a draft or pending quote. Re-checks the approval rules.

    A changed discount cancels any earlier approval. A sent quote must go through revise_quote.
    """
    start = time.perf_counter()
    try:
        pct = Decimal(str(discount_pct))
    except Exception:
        return _error("invalid_discount", f"{discount_pct!r} is not a number")
    if not (0 <= pct <= 100):
        return _error("invalid_discount", "Discount must be between 0 and 100 percent")

    row = db.fetch_one("select * from quotations where quote_id = %s", (quote_id,))
    if row is None:
        return _error("not_found", f"No quotation {quote_id}")
    if row["status"] not in EDITABLE:
        return _error("not_editable", f"{quote_id} is {row['status']}. Use revise_quote for a new version.")

    labour_only = Decimal(row["transport"] or 0) == 0
    t = est.calculate_totals(row["material_cost"], row["labour_cost"], est.get_settings(),
                             margin_pct=row["margin_pct"], discount_pct=pct, labour_only=labour_only,
                             service=row["service_cost"] or 0)
    status = "pending_approval" if t["needs_approval"] else "draft"
    snapshot = {k: row[k] for k in ("discount_pct", "discount_amount", "effective_margin_pct", "gst", "total_inr",
                                    "needs_approval", "approval_reasons", "status", "approved_by", "approved_at")}

    db.batch([
        ("update quotations set discount_pct=%s, discount_amount=%s, effective_margin_pct=%s, gst=%s, "
         "total_inr=%s, needs_approval=%s, approval_reasons=%s, status=%s, approved_by=null, approved_at=null, "
         "updated_at=now() where quote_id=%s",
         (t["discount_pct"], t["discount_amount"], t["effective_margin_pct"], t["gst"], t["total_inr"],
          t["needs_approval"], t["approval_reasons"], status, quote_id)),
        log_statement(actor, "apply_quotation_discount", "quotation", quote_id,
                      before=snapshot, after={"discount_pct": t["discount_pct"], "total_inr": t["total_inr"], "status": status},
                      status="needs_approval" if t["needs_approval"] else "ok", latency_ms=_ms(start)),
    ])

    return jsonable({"ok": True, "quote_id": quote_id, "status": status, "discount_pct": t["discount_pct"],
                     "discount_amount": t["discount_amount"], "effective_margin_pct": t["effective_margin_pct"],
                     "total_inr": t["total_inr"], "needs_approval": t["needs_approval"],
                     "approval_reasons": t["approval_reasons"]})


def _extra_services(service_items) -> list[dict]:
    """The services the owner asked for (not the ones added by rules), from a saved quote."""
    return [{"service": l["service_id"], "quantity": l["extra_quantity"]}
            for l in (service_items or []) if l.get("extra_quantity")]


def revise_quote(quote_id: str, discount_pct=None, items: list[dict] | None = None,
                 labour_only: bool | None = None, services: list[dict] | None = None,
                 actor: str = "agent") -> dict:
    """New version of an existing quote (negotiation, changed sizes). The old one becomes 'revised'.

    Anything left out is kept from the old quote, including the extra services. Items left out are
    re-read from the saved measurements. services=[] removes the extra services.
    """
    old = db.fetch_one("select project_id, discount_pct, transport, service_items from quotations "
                       "where quote_id = %s", (quote_id,))
    if old is None:
        return _error("not_found", f"No quotation {quote_id}")
    return create_quotation(
        old["project_id"], items=items,
        discount_pct=old["discount_pct"] if discount_pct is None else discount_pct,
        labour_only=(Decimal(old["transport"] or 0) == 0) if labour_only is None else labour_only,
        services=_extra_services(old["service_items"]) if services is None else services,
        actor=actor)


def add_service(quote_id: str, service: str, quantity, actor: str = "agent") -> dict:
    """Add a service the owner asked for (for example 'glass cutting', 20) as a new quote version."""
    old = db.fetch_one("select service_items from quotations where quote_id = %s", (quote_id,))
    if old is None:
        return _error("not_found", f"No quotation {quote_id}")
    extras = _extra_services(old["service_items"]) + [{"service": service, "quantity": quantity}]
    return revise_quote(quote_id, services=extras, actor=actor)


def send_quotation(quote_id: str, actor: str = "agent") -> dict:
    """Mark a quote as sent. Hard gate: a quote that needs approval cannot go out until the owner approved it."""
    start = time.perf_counter()
    row = db.fetch_one("select * from quotations where quote_id = %s", (quote_id,))
    if row is None:
        return _error("not_found", f"No quotation {quote_id}")
    if row["status"] not in EDITABLE:
        return _error("not_sendable", f"{quote_id} is already {row['status']}")

    if row["needs_approval"] and row["approved_at"] is None:
        db.batch([log_statement(actor, "send_quotation_blocked", "quotation", quote_id,
                                after={"reason": row["approval_reasons"]}, status="needs_approval",
                                latency_ms=_ms(start))])
        return _error("approval_required", "Owner approval is needed before this quote can be sent.",
                      approval_reasons=row["approval_reasons"])

    db.batch([
        ("update quotations set status='sent', sent_at=now(), updated_at=now() where quote_id=%s", (quote_id,)),
        log_statement(actor, "send_quotation", "quotation", quote_id,
                      before={"status": row["status"], "sent_at": row["sent_at"]},
                      after={"status": "sent", "total_inr": row["total_inr"]}, latency_ms=_ms(start)),
    ])
    return jsonable({"ok": True, "quote_id": quote_id, "status": "sent", "total_inr": row["total_inr"]})


def _customer_answer(quote_id: str, accepted: bool, actor: str) -> dict:
    start = time.perf_counter()
    row = db.fetch_one("select * from quotations where quote_id = %s", (quote_id,))
    if row is None:
        return _error("not_found", f"No quotation {quote_id}")
    if row["status"] != "sent":
        return _error("not_sent", f"{quote_id} is {row['status']}. Only a sent quote can be accepted or rejected.")
    new_status = "accepted" if accepted else "rejected"
    statements = [("update quotations set status=%s, updated_at=now() where quote_id=%s", (new_status, quote_id))]
    if accepted:
        statements.append(("update projects set status='approved', updated_at=now() "
                           "where project_id=%s and status in ('enquiry','measured','quoted')", (row["project_id"],)))
    statements.append(log_statement(actor, "accept_quotation" if accepted else "reject_quotation", "quotation", quote_id,
                                    before={"status": "sent"}, after={"status": new_status, "total_inr": row["total_inr"]},
                                    status="approved" if accepted else "rejected", latency_ms=_ms(start)))
    db.batch(statements)
    return jsonable({"ok": True, "quote_id": quote_id, "status": new_status, "project_id": row["project_id"],
                     "total_inr": row["total_inr"]})


def accept_quotation(quote_id: str, actor: str = "customer") -> dict:
    """The customer accepted a sent quote. The project moves to 'approved'."""
    return _customer_answer(quote_id, True, actor)


def reject_quotation(quote_id: str, actor: str = "customer") -> dict:
    """The customer turned a sent quote down. Negotiate with revise_quote to make a new version."""
    return _customer_answer(quote_id, False, actor)


# ---------- Customer-readable message ----------

LANGUAGES = {"en": "en", "english": "en", "hi": "hi", "hindi": "hi", "gu": "gu", "gujarati": "gu"}
WORDS = {
    "en": {"title": "Quotation", "no": "Quote no.", "customer": "Customer", "site": "Site", "items": "Items",
           "work": "Work included", "amount": "Amount", "discount": "Discount", "gst": "GST", "total": "Total",
           "finish": "finish", "thanks": "Thank you. Please reply to confirm.", "hello": "Hello"},
    "hi": {"title": "कोटेशन", "no": "कोटेशन नंबर", "customer": "ग्राहक", "site": "साइट", "items": "आइटम",
           "work": "शामिल काम", "amount": "राशि", "discount": "छूट", "gst": "जीएसटी", "total": "कुल",
           "finish": "फिनिश", "thanks": "धन्यवाद। कृपया पुष्टि के लिए जवाब दें।", "hello": "नमस्ते"},
    "gu": {"title": "ક્વોટેશન", "no": "ક્વોટેશન નંબર", "customer": "ગ્રાહક", "site": "સાઇટ", "items": "આઇટમ",
           "work": "સામેલ કામ", "amount": "રકમ", "discount": "ડિસ્કાઉન્ટ", "gst": "જીએસટી", "total": "કુલ",
           "finish": "ફિનિશ", "thanks": "આભાર. કૃપા કરીને પુષ્ટિ માટે જવાબ આપો.", "hello": "નમસ્તે"},
}


def inr(x) -> str:
    """Rupees with Indian digit grouping: 102377.43 -> ₹1,02,377.43"""
    value = Decimal(str(x)).quantize(Decimal("0.01"))
    whole, paise = f"{abs(value):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    text = ",".join(groups + [tail]) if groups else tail
    text += "" if paise == "00" else f".{paise}"
    return ("-" if value < 0 else "") + "₹" + text


def _size(it: dict) -> str:
    parts = [f"{float(it[k]):g}" for k in ("width_ft", "height_ft", "depth_ft") if it.get(k)]
    return " x ".join(parts) + " ft" if parts else ""


def quotation_message(quote_id: str, language: str = "en") -> dict:
    """The quote as a message a customer can read (WhatsApp style), in English, Hindi or Gujarati.

    It shows what the customer needs: items, work included, amount, discount, GST and total. It never
    shows cost, overhead or margin.
    """
    lang = LANGUAGES.get(str(language).strip().lower())
    if lang is None:
        return _error("unknown_language", f"Language '{language}' is not supported. Use english, hindi or gujarati.")
    got = db.fetch_many([
        ("select q.*, p.site, c.name as customer_name from quotations q join projects p using (project_id) "
         "join customers c on c.customer_id = p.customer_id where q.quote_id = %s", (quote_id,)),
        ("select m.furniture_id, m.width_ft, m.height_ft, m.depth_ft, m.finish, f.name_en from rooms_measurements m "
         "join furniture_types f using (furniture_id) where m.project_id = (select project_id from quotations "
         "where quote_id = %s) order by m.measurement_id", (quote_id,)),
    ])
    if not got[0]:
        return _error("not_found", f"No quotation {quote_id}")
    q = got[0][0]
    w = WORDS[lang]
    items = q.get("items")
    if items:
        lines = []
        for it in items:
            extra = ", ".join(str(v).replace("_", " ") for v in (it.get("choices") or {}).values())
            lines.append(f"- {it['furniture']} {_size(it)}".rstrip() + (f" ({extra})" if extra else ""))
    else:  # a quote made before items were stored: use what was measured
        lines = [f"- {m['name_en']} {_size(m)}".rstrip() + (f" ({w['finish']}: {m['finish']})" if m["finish"] else "")
                 for m in got[1]]

    taxable = Decimal(q["total_inr"]) - Decimal(q["gst"] or 0)
    discount = Decimal(q["discount_amount"] or 0)
    out = [f"{w['hello']} {q['customer_name']},", "", f"*{w['title']}* - {w['no']} {q['quote_id']}",
           f"{w['site']}: {q['site']}", "", f"{w['items']}:", *lines]
    services = [s["name"] for s in (q["service_items"] or [])]
    if services:
        out += ["", f"{w['work']}:", *[f"- {name}" for name in services]]
    out += ["", f"{w['amount']}: {inr(taxable + discount)}"]
    if discount > 0:
        out.append(f"{w['discount']} ({Decimal(q['discount_pct']):g}%): -{inr(discount)}")
    out += [f"{w['gst']}: {inr(q['gst'] or 0)}", f"*{w['total']}: {inr(q['total_inr'])}*", "", w["thanks"]]
    ready = q["status"] == "sent" or (q["status"] == "draft" and not q["needs_approval"])
    return jsonable({"ok": True, "quote_id": quote_id, "language": lang, "message": "\n".join(out),
                     "status": q["status"], "ready_to_send": ready,
                     "note": None if ready else f"Quote is {q['status']}; it needs the owner's approval before it can be sent."})
