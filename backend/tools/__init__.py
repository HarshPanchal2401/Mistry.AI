"""Every tool the agent may call, in one place.

    from backend.tools import ALL_TOOLS, OWNER_ONLY_TOOLS, warm_up

ALL_TOOLS is a {name: function} map. The agent layer wraps each one for ADK and runs
gate.check_gate before every call. Call warm_up() once when the server starts: it opens the database
connections and loads the reference data, so the first request is as fast as the rest.
"""

import time

from backend import db, refdata
from backend.tools import approvals, procurement, projects, quotation, rules, undo, workers
from backend.tools.gate import OWNER_ONLY as OWNER_ONLY_TOOLS, check_gate  # noqa: F401

_MODULES = {
    quotation: ("create_quotation", "get_quotation", "get_latest_quotation", "apply_discount", "revise_quote",
                "add_service", "send_quotation", "accept_quotation", "reject_quotation", "quotation_message"),
    projects: ("find_furniture", "find_customer", "create_customer", "create_project", "get_project", "list_projects",
               "update_project_status", "add_measurement", "update_measurement", "remove_measurement"),
    approvals: ("list_pending_approvals", "request_approval", "record_owner_decision"),
    rules: ("list_draft_rules", "preview_draft_rules", "update_draft_rule", "create_draft_furniture", "approve_rules"),
    procurement: ("find_material", "check_stock", "compare_suppliers", "get_reorder_list", "create_draft_po",
                  "plan_purchase", "get_purchase_order", "list_purchase_orders", "send_purchase_order",
                  "receive_purchase_order"),
    workers: ("list_workers", "add_worker", "assign_worker", "mark_attendance", "get_attendance", "payroll_summary"),
    undo: ("undo_last_action",),
}

ALL_TOOLS = {name: getattr(module, name) for module, names in _MODULES.items() for name in names}


def warm_up() -> dict:
    """Open the database connections and load the reference data. Returns the seconds each took."""
    t0 = time.perf_counter()
    connect = db.warm_up()
    reference = refdata.warm_up()
    return {"connect_s": round(connect, 2), "reference_data_s": round(reference, 2),
            "total_s": round(time.perf_counter() - t0, 2)}
