"""The quotation agent: Gemini reads the owner's message and calls the quotation tools.

Gemini never does the maths. Every number comes from the rule engine through the tools.
The tools here are thin wrappers with simple types (str, float, bool) so Gemini can call them easily.
"""

import json
import os

from google.adk.agents import Agent

from backend import estimation as est
from backend.tools import approvals, check_gate, projects, quotation, rules

MODEL = os.getenv("MISTRY_MODEL", "gemini-3.5-flash-lite")


def _choices(choices_json: str) -> dict | None:
    if not choices_json or not choices_json.strip():
        return None
    data = json.loads(choices_json)
    return data or None


def _dim(x: float):
    return x if x else None


# ---------- Tools Gemini can call ----------

def find_customer(query: str) -> dict:
    """Find a customer by name, phone or customer ID. Shows their projects."""
    return projects.find_customer(query)


def create_customer(name: str, phone: str, area: str, flat_type: str) -> dict:
    """Add a new customer. flat_type is like '2BHK' or '3BHK'. area is the locality, like 'Bopal'."""
    return projects.create_customer(name, phone, area, flat_type)


def create_project(customer_id: str, site: str, title: str = "") -> dict:
    """Open a new project for a customer. site is the flat/site address."""
    return projects.create_project(customer_id, site, title or None)


def get_project(project_id: str) -> dict:
    """A project with its customer, saved measurements and quotes."""
    return projects.get_project(project_id)


def find_furniture(text: str) -> dict:
    """Match the owner's words ('wardrobe', 'cot', 'L shape sofa') to a furniture type and the sizes it needs."""
    return projects.find_furniture(text)


def list_choices(furniture_id: str) -> dict:
    """Parts of a furniture type the owner can choose (finish, board, mattress...) with options and rates."""
    return {"ok": True, "furniture_id": furniture_id, "slots": est.list_slots(furniture_id)}


def _resolve_estimate_item(furniture: str, width_ft: float = 0, height_ft: float = 0, depth_ft: float = 0,
                           size: str = "", finish: str = "", choices_json: str = "") -> tuple[dict | None, dict | None, dict | None]:
    """Resolve one estimate item (furniture row, engine item dict, error dict)."""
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

    size: a standard size word like 'king', 'queen', 'single' (or put it in furniture: 'king size bed');
    it fills the sizes, so do not ask for them. Use 0 for sizes not given.
    quantity: number of identical items (always pass quantity here instead of multiplying yourself).
    choices_json: optional JSON like '{"finish_sheet": "walnut veneer"}'.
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
    return projects.jsonable({
        "ok": True, "furniture_id": f["furniture_id"], "furniture": f["name_en"], "status": f["status"],
        "is_draft_preview": is_draft, "quantity": int(quantity), "standard_size": item["standard_size"],
        "width_ft": item["width_ft"], "height_ft": item["height_ft"], "depth_ft": item["depth_ft"],
        **{k: q.get(k) for k in keep}, "note": note,
    })


def estimate_quote(items_json: str, discount_pct: float = 0, labour_only: bool = False) -> dict:
    """Quick combined price for MULTIPLE items together without saving anything.

    items_json: JSON array of objects, each with 'furniture' and optional 'quantity' (default 1),
    'width_ft', 'height_ft', 'depth_ft', 'size', 'finish', 'choices_json'.
    Example: '[{"furniture": "king size bed", "quantity": 2}, {"furniture": "dining table", "width_ft": 5, "depth_ft": 3}]'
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
        return projects.jsonable({"ok": False, "error": "item_errors", "problems": problems,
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
    return projects.jsonable({
        "ok": True, "items": resolved_summary, "has_draft_items": bool(draft_names),
        "draft_items": draft_names, **{k: q.get(k) for k in keep}, "note": note,
    })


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
                                    room=room, finish=finish, choices=choices, size=size or None)


def remove_measurement(measurement_id: str) -> dict:
    """Remove a saved measurement."""
    return projects.remove_measurement(measurement_id)


def create_quotation(project_id: str, discount_pct: float = 0, labour_only: bool = False) -> dict:
    """Make and save a quote from the project's saved measurements."""
    return quotation.create_quotation(project_id, discount_pct=discount_pct, labour_only=labour_only)


def apply_discount(quote_id: str, discount_pct: float) -> dict:
    """Change the discount % on a draft quote."""
    return quotation.apply_discount(quote_id, discount_pct)


def revise_quote(quote_id: str, discount_pct: float = -1) -> dict:
    """New version of a quote using the latest measurements. discount_pct -1 keeps the old discount."""
    return quotation.revise_quote(quote_id, discount_pct=None if discount_pct < 0 else discount_pct)


def add_service(quote_id: str, service: str, quantity: float) -> dict:
    """Add an extra service (for example 'glass cutting', 20) as a new quote version."""
    return quotation.add_service(quote_id, service, quantity)


def get_quotation(quote_id: str) -> dict:
    """Full details of a saved quote."""
    return quotation.get_quotation(quote_id)


def quotation_message(quote_id: str, language: str = "en") -> dict:
    """Customer-ready quote text. language: 'en', 'hi' (Hindi) or 'gu' (Gujarati)."""
    return quotation.quotation_message(quote_id, language)


def request_approval(quote_id: str, reason: str) -> dict:
    """Ask the owner to approve a quote (for example a discount above the limit)."""
    return approvals.request_approval("quotation", quote_id, reason)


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
                                     choices=choices, size=size or None)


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
        required_dimensions=required_dimensions or None,
        labour_rate_per_sqft=labour_rate_per_sqft if labour_rate_per_sqft > 0 else None,
        aliases=aliases,
        notes=notes,
    )


def approve_rules(furniture_id: str, approved_by: str) -> dict:
    """Owner-only: approve drafted rules for a furniture type so it can be formally quoted."""
    return rules.approve_rules(furniture_id, approved_by)


TOOLS = [find_customer, create_customer, create_project, get_project, find_furniture, list_choices,
         estimate_price, estimate_quote, add_measurement, remove_measurement, create_quotation, apply_discount,
         revise_quote, add_service, get_quotation, quotation_message, request_approval, send_quotation,
         list_draft_rules, preview_draft_rules, update_draft_rule, create_draft_furniture, approve_rules]


def _gate(tool, args, tool_context):
    """Run the approval gate before every tool. Returning a dict skips the tool."""
    blocked = check_gate(tool.name, args, tool_context.state)
    return blocked or None


INSTRUCTION = """You are Mistry.AI, the assistant of an Indian furniture and interior workshop.
The owner writes to you in English, Hindi or Gujarati (or a mix). Reply in the same language, short and clear.

Your main job: understand the request and produce a quotation using the tools.

Rules:
- NEVER calculate, multiply, or add prices yourself. Every number must come from a tool result.
  - For 2+ of the same item, pass `quantity` to `estimate_price`.
  - For multiple different items together (e.g. 2 beds + 1 dining table), use `estimate_quote`.
- Sizes are in feet: width x height x depth. "8 by 6 by 2" means width 8, height 6, depth 2.
- Standard sizes: if the owner says a size word like "king size bed", "queen bed", "single bed", the size is
  KNOWN. Do NOT ask for width/depth. Pass the word as size (or keep it in furniture) and the tool fills the
  sizes. find_furniture shows standard_sizes and size_from_words. Mention the size used, e.g. "King (6 x 6.25 ft)".
  Ask for sizes only when the tool still returns missing dimensions.
- If the owner only wants a price ("how much for 2 wardrobes 8x6x2?") use estimate_price or estimate_quote. No customer needed.
- To make a real (saved) quotation:
  1. find_customer (by name or phone). If not found, ask for name, phone, area, flat type, then create_customer.
  2. Use the customer's open project, or create_project (ask the site address if unknown).
  3. find_furniture for each item, then add_measurement for each item.
  4. create_quotation, then quotation_message to show the customer-ready text.
- Draft furniture types (status='draft', e.g. Dining Table, Sofa, etc.):
  - They CANNOT be formally quoted via create_quotation until approved via approve_rules.
  - However, `estimate_price`, `estimate_quote`, and `preview_draft_rules` CAN give a **draft preview estimate** once dimensions are known.
  - Always clearly tell the owner when an estimate uses draft rules and needs owner approval before creating a saved quotation.
- Unknown custom furniture (not in the DB at all, `find_furniture` returns `not_found`):
  - Offer to create a new draft furniture template using `create_draft_furniture` (pick archetype: `cabinet`, `table`, `upholstery`, or `panel`), then preview its price and note it stays in `draft` until approved.
- If something is missing (size, customer details), ask ONE short question for exactly what is missing.
- If a tool returns an error, explain it simply and say what is needed.
- If a quote needs approval (discount above limit, margin too low), say so clearly and offer request_approval.
  Never say a quote was sent unless send_quotation returned ok.
- Show money as Indian rupees like Rs 1,02,377.
"""

root_agent = Agent(
    name="mistry_quote_agent",
    model=MODEL,
    instruction=INSTRUCTION,
    tools=TOOLS,
    before_tool_callback=_gate,
)
