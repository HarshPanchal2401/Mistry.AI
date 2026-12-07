"""Approval tools: the owner decides what the agent may not decide alone.

The agent asks (request_approval), the owner answers (record_owner_decision). The answer is written
with approved_by and approved_at, and send_quotation / send_purchase_order refuse to go ahead without it.

Tools:
    list_pending_approvals()
    request_approval(entity_type, entity_id, reason)    entity_type: 'quotation' or 'purchase_order'
    record_owner_decision(entity_type, entity_id, decision, approved_by, note)

record_owner_decision is the owner's own act. The agent must never call it on its own; backend/tools/gate.py
refuses the call unless the session says the owner personally confirmed.
"""

import time

from backend import db
from backend.tools.common import error, jsonable, log_statement, ms_since

ENTITIES = ("quotation", "purchase_order")


def list_pending_approvals() -> dict:
    """Everything waiting for the owner: quotes, purchase orders and drafted furniture rules."""
    quotes, pos, drafts = db.fetch_many([
        ("select quote_id, project_id, total_inr, discount_pct, effective_margin_pct, approval_reasons from quotations "
         "where status = 'pending_approval' and approved_at is null order by quote_id", None),
        ("select po_id, project_id, supplier_id, total_inr from purchase_orders "
         "where status = 'pending_approval' order by po_id", None),
        ("select count(*) as n from furniture_types where status = 'draft'", None),
    ])
    return jsonable({"ok": True, "quotations": quotes, "purchase_orders": pos, "draft_furniture_types": drafts[0]["n"],
                     "count": len(quotes) + len(pos)})


def _load(entity_type: str, entity_id: str) -> dict | None:
    if entity_type == "quotation":
        return db.fetch_one("select * from quotations where quote_id = %s", (entity_id,))
    return db.fetch_one("select * from purchase_orders where po_id = %s", (entity_id,))


def request_approval(entity_type: str, entity_id: str, reason: str | None = None, actor: str = "agent") -> dict:
    """Ask the owner to approve a quote or purchase order. Returns what to tell the owner.

    A quote that breaks no rule needs no approval. A purchase order always does.
    """
    start = time.perf_counter()
    if entity_type not in ENTITIES:
        return error("invalid_entity", f"entity_type must be one of: {', '.join(ENTITIES)}")
    row = _load(entity_type, entity_id)
    if row is None:
        return error("not_found", f"No {entity_type} {entity_id}")

    if entity_type == "quotation":
        if row["status"] not in ("draft", "pending_approval"):
            return error("not_editable", f"{entity_id} is {row['status']}.")
        if not row["needs_approval"]:
            return error("no_approval_needed", f"{entity_id} is within the discount and margin limits.")
        if row["approved_at"] is not None:
            return error("already_approved", f"{entity_id} was approved by {row['approved_by']}.")
        text = (f"Quote {entity_id} for {float(row['total_inr']):,.2f} rupees needs your approval: "
                f"{row['approval_reasons']}.")
        statements = [("update quotations set status = 'pending_approval', updated_at = now() where quote_id = %s",
                       (entity_id,))]
    else:
        if row["status"] not in ("draft", "pending_approval"):
            return error("not_editable", f"{entity_id} is {row['status']}.")
        if row["approved_at"] is not None:
            return error("already_approved", f"{entity_id} was approved by {row['approved_by']}.")
        text = f"Purchase order {entity_id} for {float(row['total_inr']):,.2f} rupees needs your approval."
        statements = [("update purchase_orders set status = 'pending_approval', updated_at = now() where po_id = %s",
                       (entity_id,))]
    statements.append(log_statement(actor, "request_approval", entity_type, entity_id,
                                    before={"status": row["status"]},
                                    after={"status": "pending_approval", "reason": reason or text},
                                    status="needs_approval", latency_ms=ms_since(start)))
    db.batch(statements)
    return jsonable({"ok": True, "entity_type": entity_type, "entity_id": entity_id, "status": "pending_approval",
                     "ask_owner": text})


def record_owner_decision(entity_type: str, entity_id: str, decision: str, approved_by: str,
                          note: str | None = None) -> dict:
    """Write down the owner's answer. decision is 'approved' or 'rejected'; approved_by is the owner's name.

    Approving a quote lets send_quotation go ahead. Approving a purchase order lets send_purchase_order
    go ahead. Rejecting a quote leaves it blocked: lower the discount with apply_discount instead.
    Rejecting a purchase order cancels it.
    """
    start = time.perf_counter()
    if entity_type not in ENTITIES:
        return error("invalid_entity", f"entity_type must be one of: {', '.join(ENTITIES)}")
    if decision not in ("approved", "rejected"):
        return error("invalid_decision", "decision must be 'approved' or 'rejected'")
    if not approved_by or not approved_by.strip():
        return error("approver_required", "Say who made this decision.")
    who = approved_by.strip()
    row = _load(entity_type, entity_id)
    if row is None:
        return error("not_found", f"No {entity_type} {entity_id}")
    if row["status"] not in ("draft", "pending_approval"):
        return error("not_pending", f"{entity_id} is {row['status']}, so there is nothing to decide.")
    if row["approved_at"] is not None:
        return error("already_approved", f"{entity_id} was already approved by {row['approved_by']}.")

    after = {"decision": decision, "approved_by": who, "note": note}
    if entity_type == "quotation":
        if decision == "approved":
            statements = [("update quotations set approved_by = %s, approved_at = now(), updated_at = now() "
                           "where quote_id = %s", (who, entity_id))]
        else:
            statements = []
    else:
        if decision == "approved":
            statements = [("update purchase_orders set status = 'approved', approved_by = %s, approved_at = now(), "
                           "updated_at = now() where po_id = %s", (who, entity_id))]
            after["status"] = "approved"
        else:
            statements = [("update purchase_orders set status = 'cancelled', updated_at = now() where po_id = %s",
                           (entity_id,))]
            after["status"] = "cancelled"
    # action_log allows only owner / agent / customer / system as actor, so the name is kept in the details
    statements.append(log_statement("owner", "record_owner_decision", entity_type, entity_id,
                                    before={"status": row["status"], "approved_by": row["approved_by"]},
                                    after=after, status=decision if decision == "approved" else "rejected",
                                    latency_ms=ms_since(start)))
    db.batch(statements)
    out = {"ok": True, "entity_type": entity_type, "entity_id": entity_id, "decision": decision, "approved_by": who}
    if entity_type == "quotation" and decision == "rejected":
        out["next"] = "The quote stays blocked. Lower the discount with apply_discount and ask again."
    return jsonable(out)
