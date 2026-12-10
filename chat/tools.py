"""ADK-friendly tool wrappers for all Mistry.AI agents.

Gemini never calculates numbers or writes SQL directly. Every wrapper uses simple types
(str, int, float, bool) and delegates to the deterministic backend modules.
"""

import json

from google.adk.tools import ToolContext

from backend import db, estimation as est
from backend.tools import approvals, procurement, projects, quotation, rules, undo, workers
from backend.tools.common import error, jsonable


def _choices(choices_json: str) -> dict | None:
    if not choices_json or not choices_json.strip():
        return None
    data = json.loads(choices_json)
    return data or None


def _dim(x: float):
    return x if x else None


def _opt(s: str) -> str | None:
    return s.strip() if s and s.strip() else None


# ---------- Project & Measurement Tools ----------

def find_customer(query: str) -> dict:
    """Find a customer by name, phone or area. Shows their projects."""
    return projects.find_customer(query)


def create_customer(name: str, phone: str, area: str, flat_type: str, address: str = "") -> dict:
    """Add a new customer. flat_type is like '2BHK' or '3BHK'. area is the locality, like 'Bopal'."""
    return projects.create_customer(name, phone, area, flat_type, address=_opt(address))


def create_project(customer_id: str, site: str, title: str = "", flat_type: str = "") -> dict:
    """Open a new project for a customer. site is the flat/site address."""
    return projects.create_project(customer_id, site, title=_opt(title), flat_type=_opt(flat_type))


def get_project(project_id: str) -> dict:
    """Get a project with its customer, saved measurements and quotes."""
    return projects.get_project(project_id)


def list_projects(status: str = "", limit: int = 20) -> dict:
    """List projects newest first, optionally filtered by status (enquiry, measured, quoted, approved, in_progress, completed, cancelled)."""
    return projects.list_projects(status=_opt(status), limit=limit)


def update_project_status(project_id: str, status: str) -> dict:
    """Move a project to another status (enquiry, measured, quoted, approved, in_progress, completed, cancelled)."""
    return projects.update_project_status(project_id, status)


def find_furniture(text: str) -> dict:
    """Match the owner's words ('wardrobe', 'cot', 'L shape sofa', 'dining table') to a furniture type and the sizes it needs."""
    return projects.find_furniture(text)


def add_measurement(project_id: str, furniture: str, width_ft: float = 0, height_ft: float = 0, depth_ft: float = 0,
                    size: str = "", room: str = "Room", finish: str = "Standard", choices_json: str = "") -> dict:
    """Save one item's size (feet) on a project. Use 0 for sizes not given.

    size: a standard size word like 'king', 'queen', 'single' (or put it in furniture: 'king size bed');
    it fills the sizes, so do not ask for them.
    choices_json: optional JSON like '{"finish_sheet": "walnut veneer", "mattress": "none"}'.
    """
    try:
        choices = _choices(choices_json)
    except ValueError:
        return {"ok": False, "error": "bad_choices", "message": "choices_json must be JSON like {\"slot\": \"option\"}"}
    return projects.add_measurement(project_id, furniture, _dim(width_ft), _dim(height_ft), _dim(depth_ft),
                                    room=room, finish=finish, choices=choices, size=_opt(size))


def update_measurement(measurement_id: str, width_ft: float = 0, height_ft: float = 0, depth_ft: float = 0,
                       finish: str = "", choices_json: str = "") -> dict:
    """Correct a saved measurement (e.g. a revised height). Pass 0 or empty string to keep existing values."""
    try:
        choices = _choices(choices_json)
    except ValueError:
        return {"ok": False, "error": "bad_choices", "message": "choices_json must be valid JSON"}
    return projects.update_measurement(
        measurement_id,
        width_ft=_dim(width_ft),
        height_ft=_dim(height_ft),
        depth_ft=_dim(depth_ft),
        finish=_opt(finish),
        choices=choices,
    )


def remove_measurement(measurement_id: str) -> dict:
    """Remove a saved measurement."""
    return projects.remove_measurement(measurement_id)


# ---------- Estimation, Quotation & Rule-Review Tools ----------

def list_choices(furniture_id: str) -> dict:
    """Parts of a furniture type the owner can choose (finish, board, mattress...) with options and rates."""
    return jsonable({"ok": True, "furniture_id": furniture_id, "slots": est.list_slots(furniture_id)})


def _resolve_estimate_item(furniture: str, width_ft: float = 0, height_ft: float = 0, depth_ft: float = 0,
                           size: str = "", finish: str = "", choices_json: str = "") -> tuple[dict | None, dict | None, dict | None]:
    f, problem = projects._resolve_furniture(furniture)
    if f is None:
        return None, None, {"ok": False, "error": "unknown_furniture", "message": problem}
    choices = _choices(choices_json) or est.choices_from_finish(f["furniture_id"], finish) or None
    w, h, d, choices, std = est.apply_standard_size(
        f, f"{size} {furniture}", _dim(width_ft), _dim(height_ft), _dim(depth_ft), choices
    )
    check = est.check_dimensions(f, w, h, d)
    if not check["ok"]:
        return f, None, {
            "ok": False, "error": "invalid_dimensions", "furniture": f["name_en"],
            "status": f["status"], "missing": check["missing"], "unrealistic": check["unrealistic"],
            "message": f"{f['name_en']} needs {', '.join(check['missing'])}" if check["missing"]
            else "; ".join(check["unrealistic"]),
        }
    item = {"furniture_id": f["furniture_id"], "width_ft": w, "height_ft": h, "depth_ft": d,
            "choices": choices, "standard_size": std and std["size"]}
    return f, item, None


def estimate_price(furniture: str, width_ft: float = 0, height_ft: float = 0, depth_ft: float = 0,
                   size: str = "", finish: str = "", choices_json: str = "", discount_pct: float = 0,
                   quantity: int = 1) -> dict:
    """Quick price for one furniture type (quantity 1 or more) without saving anything (no customer needed).

    If the furniture type is in 'draft', returns a clearly marked draft preview estimate.
    """
    if quantity < 1:
        return {"ok": False, "error": "invalid_quantity", "message": "quantity must be at least 1"}
    try:
        f, item, err = _resolve_estimate_item(furniture, width_ft, height_ft, depth_ft, size, finish, choices_json)
    except ValueError:
        return {"ok": False, "error": "bad_choices", "message": "choices_json must be valid JSON"}
    if err:
        return err
    is_draft = f["status"] == "draft"
    try:
        engine_item = {k: item[k] for k in ("furniture_id", "width_ft", "height_ft", "depth_ft", "choices") if item[k] is not None}
        q = est.calculate_quote([engine_item] * int(quantity), discount_pct=discount_pct, include_drafts=is_draft)
    except Exception as e:
        return {"ok": False, "error": type(e).__name__, "message": str(e)}
    keep = ("material_cost", "labour_cost", "service_cost", "transport", "discount_pct", "discount_amount",
            "gst", "total_inr", "needs_approval", "approval_reasons", "complete", "warnings")
    note = ("DRAFT PREVIEW ONLY: these rules are still 'draft' and need owner approval (approve_rules) before saving a real quotation."
            if is_draft else "Estimate only, not saved. Use add_measurement + create_quotation to save.")
    return jsonable({
        "ok": True, "furniture_id": f["furniture_id"], "furniture": f["name_en"], "status": f["status"],
        "is_draft_preview": is_draft, "quantity": int(quantity), "standard_size": item["standard_size"],
        "width_ft": item["width_ft"], "height_ft": item["height_ft"], "depth_ft": item["depth_ft"],
        **{k: q.get(k) for k in keep}, "note": note,
    })


def estimate_quote(items_json: str, discount_pct: float = 0, labour_only: bool = False) -> dict:
    """Quick combined price for MULTIPLE items together without saving anything.

    items_json: JSON array of objects with 'furniture' and optional 'quantity', 'width_ft', 'height_ft',
    'depth_ft', 'size', 'finish', 'choices_json'.
    """
    try:
        raw_items = json.loads(items_json)
    except ValueError:
        return {"ok": False, "error": "bad_items_json", "message": "items_json must be a JSON array of items"}
    if not isinstance(raw_items, list) or not raw_items:
        return {"ok": False, "error": "bad_items_json", "message": "items_json must be a non-empty JSON array"}

    engine_items, resolved_summary, draft_names, problems = [], [], [], []
    for raw in raw_items:
        qty = int(raw.get("quantity") or 1)
        if qty < 1:
            return {"ok": False, "error": "invalid_quantity", "message": "Each item quantity must be at least 1"}
        choices_raw = raw.get("choices_json") or ""
        if not choices_raw and isinstance(raw.get("choices"), dict):
            choices_raw = json.dumps(raw["choices"])
        f, item, err = _resolve_estimate_item(
            str(raw.get("furniture", "")),
            float(raw.get("width_ft") or 0), float(raw.get("height_ft") or 0), float(raw.get("depth_ft") or 0),
            str(raw.get("size") or ""), str(raw.get("finish") or ""), choices_raw,
        )
        if err:
            problems.append(err)
            continue
        if f["status"] == "draft" and f["name_en"] not in draft_names:
            draft_names.append(f["name_en"])
        engine_item = {k: item[k] for k in ("furniture_id", "width_ft", "height_ft", "depth_ft", "choices") if item[k] is not None}
        engine_items.extend([engine_item] * qty)
        resolved_summary.append({
            "furniture_id": f["furniture_id"], "furniture": f["name_en"], "status": f["status"],
            "quantity": qty, "width_ft": item["width_ft"], "height_ft": item["height_ft"], "depth_ft": item["depth_ft"],
        })
    if problems:
        return jsonable({"ok": False, "error": "item_errors", "problems": problems,
                         "message": "; ".join(p["message"] for p in problems)})
    try:
        q = est.calculate_quote(engine_items, discount_pct=discount_pct, labour_only=labour_only,
                                include_drafts=bool(draft_names))
    except Exception as e:
        return {"ok": False, "error": type(e).__name__, "message": str(e)}
    keep = ("material_cost", "labour_cost", "service_cost", "transport", "discount_pct", "discount_amount",
            "gst", "total_inr", "needs_approval", "approval_reasons", "complete", "warnings")
    note = (f"DRAFT PREVIEW ONLY for {', '.join(draft_names)}: owner must approve their rules (approve_rules) before saving a real quotation."
            if draft_names else "Combined estimate only, not saved.")
    return jsonable({
        "ok": True, "items": resolved_summary, "has_draft_items": bool(draft_names),
        "draft_items": draft_names, **{k: q.get(k) for k in keep}, "note": note,
    })


def create_quotation(project_id: str, discount_pct: float = 0, labour_only: bool = False) -> dict:
    """Make and save a quote from the project's saved measurements."""
    return quotation.create_quotation(project_id, discount_pct=discount_pct, labour_only=labour_only)


def get_quotation(quote_id: str) -> dict:
    """Full details of a saved quote."""
    return quotation.get_quotation(quote_id)


def get_latest_quotation(project_id: str) -> dict:
    """Highest version quote for a project."""
    return quotation.get_latest_quotation(project_id)


def apply_discount(quote_id: str, discount_pct: float) -> dict:
    """Change the discount % on a draft or pending quote."""
    return quotation.apply_discount(quote_id, discount_pct)


def revise_quote(quote_id: str, discount_pct: float = -1) -> dict:
    """New version of a quote using the latest measurements. discount_pct -1 keeps the old discount."""
    return quotation.revise_quote(quote_id, discount_pct=None if discount_pct < 0 else discount_pct)


def add_service(quote_id: str, service: str, quantity: float) -> dict:
    """Add an extra service (for example 'glass cutting', 20) as a new quote version."""
    return quotation.add_service(quote_id, service, quantity)


def quotation_message(quote_id: str, language: str = "en") -> dict:
    """Customer-ready quote text. language: 'en', 'hi' (Hindi) or 'gu' (Gujarati)."""
    return quotation.quotation_message(quote_id, language)


def send_quotation(quote_id: str) -> dict:
    """Mark a quote as sent to the customer. Blocked until the owner approves when approval is needed."""
    return quotation.send_quotation(quote_id)


def list_draft_rules() -> dict:
    """List furniture types whose rules are in 'draft' and waiting for owner approval."""
    return rules.list_draft_rules()


def preview_draft_rules(furniture: str, width_ft: float = 0, height_ft: float = 0, depth_ft: float = 0,
                        size: str = "", choices_json: str = "") -> dict:
    """Preview BOQ and cost for a drafted furniture type (by ID or name) before the owner approves it."""
    try:
        choices = _choices(choices_json)
    except ValueError:
        return {"ok": False, "error": "bad_choices", "message": "choices_json must be valid JSON"}
    return rules.preview_draft_rules(furniture, _dim(width_ft), _dim(height_ft), _dim(depth_ft),
                                     choices=choices, size=_opt(size))


def update_draft_rule(rule_id: str, qty_factor: float = 0, wastage_pct: float = -1) -> dict:
    """Adjust one draft material rule's qty_factor or wastage_pct before approval. Use 0 / -1 to keep unchanged."""
    return rules.update_draft_rule(
        rule_id,
        qty_factor=qty_factor if qty_factor > 0 else None,
        wastage_pct=wastage_pct if wastage_pct >= 0 else None,
    )


def create_draft_furniture(name: str, archetype: str = "cabinet", required_dimensions: str = "",
                           labour_rate_per_sqft: float = 0, aliases: str = "", notes: str = "") -> dict:
    """Draft a brand-new custom furniture type not in the database yet (archetype: cabinet, table, upholstery, panel)."""
    return rules.create_draft_furniture(
        name=name,
        archetype=archetype,
        required_dimensions=_opt(required_dimensions),
        labour_rate_per_sqft=labour_rate_per_sqft if labour_rate_per_sqft > 0 else None,
        aliases=aliases,
        notes=notes,
    )


def approve_rules(furniture_id: str, approved_by: str) -> dict:
    """Owner-only: approve drafted rules for a furniture type so it can be formally quoted."""
    return rules.approve_rules(furniture_id, approved_by)


# ---------- Procurement & Inventory Tools ----------

def find_material(text: str, limit: int = 8) -> dict:
    """Match material ID or words ('18mm marine ply', 'fevicol') to materials."""
    return procurement.find_material(text, limit=limit)


def check_stock(material: str = "", quote_id: str = "") -> dict:
    """Check stock of one material OR whether workshop stock covers a whole quote_id. Pass exactly one."""
    return procurement.check_stock(material=_opt(material), quote_id=_opt(quote_id))


def compare_suppliers(material: str, quantity: float = 1) -> dict:
    """Compare every supplier's price, delivery days, rating and total for a material and quantity."""
    return procurement.compare_suppliers(material, quantity)


def get_reorder_list(limit: int = 50) -> dict:
    """Materials at or below reorder level with suggested quantity and cheapest supplier."""
    return procurement.get_reorder_list(limit=limit)


def create_draft_po(supplier_id: str, items_json: str, project_id: str = "") -> dict:
    """Draft a purchase order. items_json: JSON array like '[{"material": "MAT-001", "qty": 12}]'."""
    try:
        items = json.loads(items_json)
    except ValueError:
        return {"ok": False, "error": "bad_items_json", "message": "items_json must be a JSON array"}
    return procurement.create_draft_po(supplier_id, items, project_id=_opt(project_id))


def plan_purchase(quote_id: str) -> dict:
    """Draft purchase orders (cheapest supplier per material) for everything a quote is short of. Nothing is sent."""
    return procurement.plan_purchase(quote_id)


def get_purchase_order(po_id: str) -> dict:
    """Get details of one purchase order."""
    return procurement.get_purchase_order(po_id)


def list_purchase_orders(status: str = "") -> dict:
    """List purchase orders, optionally filtered by status (draft, pending_approval, approved, sent, received, cancelled)."""
    return procurement.list_purchase_orders(status=_opt(status))


def send_purchase_order(po_id: str) -> dict:
    """Send an approved purchase order to the supplier. Blocked until owner approves it."""
    return procurement.send_purchase_order(po_id)


def receive_purchase_order(po_id: str) -> dict:
    """Mark a sent purchase order as received and add its items to stock."""
    return procurement.receive_purchase_order(po_id)


# ---------- Worker & Attendance Tools ----------

def list_workers(project_id: str = "") -> dict:
    """List workers, optionally filtered to one project_id."""
    return workers.list_workers(project_id=_opt(project_id))


def add_worker(name: str, phone: str, salary_per_day: float, role: str = "worker",
               skills: str = "", project_id: str = "") -> dict:
    """Add a new worker or helper (role: 'worker' or 'helper')."""
    return workers.add_worker(name, phone, salary_per_day, role=role, skills=_opt(skills), project_id=_opt(project_id))


def assign_worker(worker: str, project_id: str) -> dict:
    """Assign a worker (by ID or name) to a project."""
    return workers.assign_worker(worker, project_id)


def mark_attendance(worker: str, status: str, work_date: str = "", advance_inr: float = 0,
                    project_id: str = "") -> dict:
    """Mark attendance for a worker ('present', 'half', 'absent') and any advance paid. work_date: YYYY-MM-DD (default today)."""
    return workers.mark_attendance(worker, status, work_date=_opt(work_date), advance_inr=advance_inr,
                                   project_id=_opt(project_id))


def get_attendance(worker: str = "", project_id: str = "", from_date: str = "", to_date: str = "") -> dict:
    """Get attendance records filtered by worker, project_id, and YYYY-MM-DD dates."""
    return workers.get_attendance(worker=_opt(worker), project_id=_opt(project_id),
                                  from_date=_opt(from_date), to_date=_opt(to_date))


def payroll_summary(from_date: str = "", to_date: str = "", worker: str = "", project_id: str = "") -> dict:
    """Calculate days worked, gross pay, advances and net pay for a period (defaults to this month)."""
    return workers.payroll_summary(from_date=_opt(from_date), to_date=_opt(to_date),
                                   worker=_opt(worker), project_id=_opt(project_id))


# ---------- Main Agent Approval & Undo Tools ----------

def list_pending_approvals() -> dict:
    """List quotes, purchase orders, and drafted furniture types waiting for owner approval."""
    return approvals.list_pending_approvals()


def request_approval(entity_type: str, entity_id: str, reason: str = "") -> dict:
    """Ask the owner to approve a quotation or purchase order. entity_type: 'quotation' or 'purchase_order'."""
    return approvals.request_approval(entity_type, entity_id, reason=_opt(reason))


def record_owner_decision(entity_type: str, entity_id: str, decision: str, approved_by: str, note: str = "") -> dict:
    """Owner-only: record owner's 'approved' or 'rejected' decision on a quotation or purchase_order."""
    return approvals.record_owner_decision(entity_type, entity_id, decision, approved_by, note=_opt(note))


def undo_last_action(entity_id: str = "") -> dict:
    """Undo the most recent reversible action (optionally filtered to one entity_id)."""
    return undo.undo_last_action(entity_id=_opt(entity_id))


# ---------- Customer-Scoped Tools (Strictly isolated to state['customer_id']) ----------

def _session_customer_id(tool_context: ToolContext) -> tuple[str | None, dict | None]:
    cid = (tool_context.state or {}).get("customer_id")
    if not cid:
        return None, error("not_authenticated", "Customer session is not linked to a customer_id.")
    return str(cid), None


def _owns_project(project_id: str, customer_id: str) -> dict | None:
    row = db.fetch_one("select project_id, customer_id from projects where project_id = %s", (project_id,))
    if row is None or row["customer_id"] != customer_id:
        return error("access_denied", f"Project {project_id} is not in your account.")
    return None


def _owns_quote(quote_id: str, customer_id: str) -> dict | None:
    row = db.fetch_one(
        "select q.quote_id, p.customer_id from quotations q join projects p using (project_id) where q.quote_id = %s",
        (quote_id,),
    )
    if row is None or row["customer_id"] != customer_id:
        return error("access_denied", f"Quotation {quote_id} is not in your account.")
    return None


def my_projects(tool_context: ToolContext) -> dict:
    """List only the logged-in customer's projects."""
    cid, err = _session_customer_id(tool_context)
    if err:
        return err
    rows = db.fetch_all(
        "select project_id, title, site, status, updated_at from projects where customer_id = %s order by project_id desc",
        (cid,),
    )
    return jsonable({"ok": True, "customer_id": cid, "count": len(rows), "projects": rows})


def my_project_details(project_id: str, tool_context: ToolContext) -> dict:
    """Get details, measurements, and quote summaries for one of the customer's own projects."""
    cid, err = _session_customer_id(tool_context)
    if err:
        return err
    denied = _owns_project(project_id, cid)
    if denied:
        return denied
    return projects.get_project(project_id)


def my_quotation_message(quote_id: str, tool_context: ToolContext, language: str = "en") -> dict:
    """Read a customer-friendly quote message (items, work, GST, total — never internal cost/margin) for own quote."""
    cid, err = _session_customer_id(tool_context)
    if err:
        return err
    denied = _owns_quote(quote_id, cid)
    if denied:
        return denied
    return quotation.quotation_message(quote_id, language)


def my_latest_quotation(project_id: str, tool_context: ToolContext, language: str = "en") -> dict:
    """Get the latest sent/answered quote for one of the customer's projects, formatted safely for the customer."""
    cid, err = _session_customer_id(tool_context)
    if err:
        return err
    denied = _owns_project(project_id, cid)
    if denied:
        return denied
    row = db.fetch_one(
        "select quote_id, status from quotations where project_id = %s and status in ('sent','accepted','rejected') "
        "order by version desc limit 1",
        (project_id,),
    )
    if row is None:
        return error("not_found", f"No sent quotation found yet for {project_id}.")
    return quotation.quotation_message(row["quote_id"], language)


def accept_my_quotation(quote_id: str, tool_context: ToolContext) -> dict:
    """Accept a sent quotation belonging to this customer."""
    cid, err = _session_customer_id(tool_context)
    if err:
        return err
    denied = _owns_quote(quote_id, cid)
    if denied:
        return denied
    return quotation.accept_quotation(quote_id, actor="customer")


def reject_my_quotation(quote_id: str, tool_context: ToolContext) -> dict:
    """Reject a sent quotation belonging to this customer."""
    cid, err = _session_customer_id(tool_context)
    if err:
        return err
    denied = _owns_quote(quote_id, cid)
    if denied:
        return denied
    return quotation.reject_quotation(quote_id, actor="customer")


# ---------- Tool Groups ----------

PROJECT_TOOLS = [
    find_customer, create_customer, create_project, get_project, list_projects, update_project_status,
    find_furniture, add_measurement, update_measurement, remove_measurement,
]

ESTIMATION_TOOLS = [
    find_furniture, list_choices, estimate_price, estimate_quote,
    create_quotation, get_quotation, get_latest_quotation, apply_discount, revise_quote, add_service,
    quotation_message, send_quotation,
    list_draft_rules, preview_draft_rules, update_draft_rule, create_draft_furniture, approve_rules,
]

PROCUREMENT_TOOLS = [
    find_material, check_stock, compare_suppliers, get_reorder_list,
    create_draft_po, plan_purchase, get_purchase_order, list_purchase_orders,
    send_purchase_order, receive_purchase_order,
]

WORKER_TOOLS = [
    list_workers, add_worker, assign_worker, mark_attendance, get_attendance, payroll_summary,
]

MAIN_DIRECT_TOOLS = [
    list_pending_approvals, request_approval, record_owner_decision, undo_last_action,
]

CUSTOMER_TOOLS = [
    my_projects, my_project_details, my_latest_quotation, my_quotation_message,
    accept_my_quotation, reject_my_quotation,
]
