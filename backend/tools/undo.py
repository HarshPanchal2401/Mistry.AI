"""undo_last_action: take back the most recent change, using what action_log recorded.

The latest change that has not been undone is the one undone. If it is something that cannot be taken
back (a quote already sent to the customer, an approval, goods received) the tool says so and changes
nothing; it never skips ahead to an older action, which would surprise the owner.

Each undo is itself logged (action 'undo_last_action', status 'undone', with the log id it reversed), so
the same action is never undone twice and the history stays complete.
"""

import time

from psycopg.types.json import Jsonb

from backend import db
from backend.tools import quotation as qt
from backend.tools.common import _dumps, error, jsonable, log_statement, ms_since

IGNORED = ("undo_last_action", "send_quotation_blocked", "send_po_blocked")  # these changed nothing
NOT_UNDOABLE = {
    "send_quotation": "the quote was already sent to the customer. Make a new version with revise_quote instead.",
    "accept_quotation": "the customer has accepted it.",
    "reject_quotation": "the customer has answered it.",
    "record_owner_decision": "an owner decision is final. Ask the owner to decide again if needed.",
    "approve_rules": "the owner approved those rules.",
    "request_approval": "the owner may already have seen the request.",
    "send_purchase_order": "the order was already sent to the supplier.",
    "receive_purchase_order": "the goods were already added to stock.",
}


class Cannot(Exception):
    """This action cannot be undone right now."""


def _quote(quote_id: str) -> dict:
    row = db.fetch_one("select * from quotations where quote_id = %s", (quote_id,))
    if row is None:
        raise Cannot(f"{quote_id} no longer exists.")
    return row


# Each handler: (log row) -> (statements, what was undone). It raises Cannot when it is not safe.

def _undo_discount(log):
    q = _quote(log["entity_id"])
    if q["status"] not in qt.EDITABLE:
        raise Cannot(f"{q['quote_id']} is {q['status']} now.")
    if log["after_data"] and float(q["discount_pct"]) != float(log["after_data"]["discount_pct"]):
        raise Cannot("the discount was changed again after that.")
    b = log["before_data"]
    return ([("update quotations set discount_pct=%s, discount_amount=%s, effective_margin_pct=%s, gst=%s, total_inr=%s, "
              "needs_approval=%s, approval_reasons=%s, status=%s, approved_by=%s, approved_at=%s, updated_at=now() "
              "where quote_id=%s",
              (b["discount_pct"], b["discount_amount"], b["effective_margin_pct"], b["gst"], b["total_inr"],
               b["needs_approval"], b["approval_reasons"], b["status"], b["approved_by"], b["approved_at"],
               q["quote_id"]))],
            f"discount on {q['quote_id']} back to {b['discount_pct']}%")


def _undo_create_quotation(log):
    q = _quote(log["entity_id"])
    if q["status"] not in qt.EDITABLE:
        raise Cannot(f"{q['quote_id']} is {q['status']} now.")
    b = log["before_data"] or {}
    statements = [("delete from quotations where quote_id = %s", (q["quote_id"],))]
    for old_id, old_status in (b.get("superseded") or {}).items():
        statements.append(("update quotations set status = %s, updated_at = now() where quote_id = %s and status = 'revised'",
                           (old_status, old_id)))
    if b.get("project_status") in ("enquiry", "measured"):
        statements.append(("update projects set status = %s, updated_at = now() where project_id = %s and status = 'quoted' "
                           "and not exists (select 1 from quotations where project_id = %s)",
                           (b["project_status"], q["project_id"], q["project_id"])))
    restored = ", ".join((b.get("superseded") or {})) or "none"
    return statements, f"quote {q['quote_id']} removed (earlier versions restored: {restored})"


def _undo_add_measurement(log):
    mid = log["entity_id"]
    row = db.fetch_one("select project_id from rooms_measurements where measurement_id = %s", (mid,))
    if row is None:
        raise Cannot(f"{mid} no longer exists.")
    return ([("delete from rooms_measurements where measurement_id = %s", (mid,)),
             ("update projects set status = 'enquiry', updated_at = now() where project_id = %s and status = 'measured' "
              "and not exists (select 1 from rooms_measurements where project_id = %s)",
              (row["project_id"], row["project_id"]))], f"measurement {mid} removed")


def _undo_update_measurement(log):
    mid, b = log["entity_id"], log["before_data"]
    if db.fetch_one("select 1 as x from rooms_measurements where measurement_id = %s", (mid,)) is None:
        raise Cannot(f"{mid} no longer exists.")
    return ([("update rooms_measurements set width_ft=%s, height_ft=%s, depth_ft=%s, finish=%s, options=%s "
              "where measurement_id=%s",
              (b["width_ft"], b["height_ft"], b["depth_ft"], b["finish"],
               Jsonb(b["options"], dumps=_dumps) if b["options"] else None, mid))], f"measurement {mid} back as it was")


def _undo_remove_measurement(log):
    b = log["before_data"]
    if db.fetch_one("select 1 as x from projects where project_id = %s", (b["project_id"],)) is None:
        raise Cannot(f"project {b['project_id']} no longer exists.")
    return ([("insert into rooms_measurements (measurement_id, project_id, room, furniture_id, width_ft, height_ft, "
              "depth_ft, finish, options) values (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
              (b["measurement_id"], b["project_id"], b["room"], b["furniture_id"], b["width_ft"], b["height_ft"],
               b["depth_ft"], b["finish"], Jsonb(b["options"], dumps=_dumps) if b["options"] else None))],
            f"measurement {b['measurement_id']} put back")


def _undo_attendance(log):
    aid, a, b = log["entity_id"], log["after_data"], log["before_data"]
    if db.fetch_one("select 1 as x from attendance where attendance_id = %s", (aid,)) is None:
        raise Cannot(f"{aid} no longer exists.")
    if a.get("created"):
        return [("delete from attendance where attendance_id = %s", (aid,))], f"attendance {aid} removed"
    return ([("update attendance set status=%s, advance_inr=%s, project_id=%s where attendance_id=%s",
              (b["status"], b["advance_inr"], b["project_id"], aid))], f"attendance {aid} back to {b['status']}")


def _undo_draft_po(log):
    po = db.fetch_one("select status from purchase_orders where po_id = %s", (log["entity_id"],))
    if po is None:
        raise Cannot(f"{log['entity_id']} no longer exists.")
    if po["status"] not in ("draft", "pending_approval"):
        raise Cannot(f"{log['entity_id']} is {po['status']} now.")
    return ([("update purchase_orders set status = 'cancelled', updated_at = now() where po_id = %s", (log["entity_id"],))],
            f"purchase order {log['entity_id']} cancelled")


def _undo_create_customer(log):
    cid = log["entity_id"]
    if db.fetch_one("select 1 as x from projects where customer_id = %s limit 1", (cid,)):
        raise Cannot(f"{cid} already has projects.")
    return [("delete from customers where customer_id = %s", (cid,))], f"customer {cid} removed"


def _undo_create_project(log):
    pid = log["entity_id"]
    used = db.fetch_many([("select 1 as x from quotations where project_id = %s limit 1", (pid,)),
                          ("select 1 as x from rooms_measurements where project_id = %s limit 1", (pid,)),
                          ("select 1 as x from purchase_orders where project_id = %s limit 1", (pid,))])
    if any(used):
        raise Cannot(f"{pid} already has quotes, measurements or orders.")
    return ([("update workers set project_id = null where project_id = %s", (pid,)),
             ("delete from projects where project_id = %s", (pid,))], f"project {pid} removed")


def _undo_project_status(log):
    pid = log["entity_id"]
    row = db.fetch_one("select status from projects where project_id = %s", (pid,))
    if row is None or row["status"] != log["after_data"]["status"]:
        raise Cannot(f"{pid} was changed again after that.")
    return ([("update projects set status = %s, updated_at = now() where project_id = %s", (log["before_data"]["status"], pid))],
            f"project {pid} back to {log['before_data']['status']}")


def _undo_assign_worker(log):
    b = log["before_data"]
    return ([("update workers set project_id = %s where worker_id = %s", (b["project_id"], log["entity_id"]))],
            f"worker {log['entity_id']} back on {b['project_id'] or 'no project'}")


def _undo_add_worker(log):
    wid = log["entity_id"]
    if db.fetch_one("select 1 as x from attendance where worker_id = %s limit 1", (wid,)):
        raise Cannot(f"{wid} already has attendance records.")
    return [("delete from workers where worker_id = %s", (wid,))], f"worker {wid} removed"


HANDLERS = {
    "apply_quotation_discount": _undo_discount,
    "create_quotation": _undo_create_quotation,
    "add_room_measurement": _undo_add_measurement,
    "update_measurement": _undo_update_measurement,
    "remove_measurement": _undo_remove_measurement,
    "mark_attendance": _undo_attendance,
    "create_draft_po": _undo_draft_po,
    "create_customer": _undo_create_customer,
    "create_project": _undo_create_project,
    "update_project_status": _undo_project_status,
    "assign_worker": _undo_assign_worker,
    "add_worker": _undo_add_worker,
}


def undo_last_action(entity_id: str | None = None, actor: str = "agent") -> dict:
    """Undo the most recent change (or the most recent change to entity_id, for example a quote number).

    Returns what was undone, or why it cannot be. Nothing else is touched.
    """
    start = time.perf_counter()
    last = db.fetch_one(
        "select * from action_log a where a.action <> all(%s) and a.status <> 'undone' "
        "and (%s::text is null or a.entity_id = %s) "
        "and not exists (select 1 from action_log u where u.action = 'undo_last_action' "
        "                and u.after_data->>'undone_log_id' = a.log_id::text) "
        "order by a.created_at desc limit 1", (list(IGNORED), entity_id, entity_id))
    if last is None:
        return error("nothing_to_undo", "There is nothing to undo.")
    action = last["action"]
    if action in NOT_UNDOABLE:
        return error("not_undoable", f"The last action ({action} on {last['entity_id']}) cannot be undone: "
                                     f"{NOT_UNDOABLE[action]}", action=action, entity_id=last["entity_id"])
    handler = HANDLERS.get(action)
    if handler is None:
        return error("not_undoable", f"The last action ({action} on {last['entity_id']}) is not one I can undo.",
                     action=action, entity_id=last["entity_id"])
    try:
        statements, summary = handler(last)
    except Cannot as e:
        return error("cannot_undo_now", f"Cannot undo {action} on {last['entity_id']}: {e}", action=action,
                     entity_id=last["entity_id"])
    statements.append(log_statement(
        actor, "undo_last_action", last["entity_type"], last["entity_id"],
        before=last["after_data"], after={"undone_log_id": str(last["log_id"]), "undone_action": action,
                                           "entity_id": last["entity_id"], "summary": summary},
        status="undone", latency_ms=ms_since(start)))
    db.batch(statements)
    return jsonable({"ok": True, "undone_action": action, "entity_id": last["entity_id"], "summary": summary})
