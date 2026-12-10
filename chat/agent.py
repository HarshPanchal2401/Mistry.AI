"""Mistry.AI multi-agent system built on Google ADK.

Architecture:
- root_agent (mistry_main_agent): Owner orchestrator. Understands Gujarati/Hindi/English,
  commands 4 specialist sub-agents via AgentTool, and handles approvals & undo directly.
  - project_agent: Customers, projects, status, rooms and measurements.
  - estimation_agent: Quick estimates, BOQ/quotations, discounts, revisions, services & draft rules.
  - procurement_agent: Stock checks, supplier comparisons, reorder alerts & purchase orders.
  - workers_agent: Workers, site assignments, daily attendance, advances & payroll.
- customer_agent (mistry_customer_agent): Separate root agent for customer sessions,
  strictly isolated to state['customer_id'].
"""

import os

from google.adk.agents import Agent
from google.adk.tools.agent_tool import AgentTool

from backend.tools import check_gate
from chat.guardrails import customer_domain_guardrail, domain_guardrail, enforce_scope_before_model
from chat.tools import (  # noqa: F401 - re-export common helpers for direct callers/tests
    CUSTOMER_TOOLS,
    ESTIMATION_TOOLS,
    MAIN_DIRECT_TOOLS,
    PROCUREMENT_TOOLS,
    PROJECT_TOOLS,
    WORKER_TOOLS,
    create_draft_furniture,
    estimate_price,
    estimate_quote,
    preview_draft_rules,
)

MODEL = os.getenv("MISTRY_MODEL", "gemini-3.5-flash-lite")


def _gate(tool, args, tool_context):
    """Run the approval gate before every tool. Returning a dict skips the tool."""
    blocked = check_gate(tool.name, args, tool_context.state)
    return blocked or None


# ---------- Specialist Sub-Agents (commanded by Main Agent) ----------

project_agent = Agent(
    name="project_agent",
    model=MODEL,
    description=(
        "Manage customers, projects, project statuses, furniture matching, and room measurements "
        "(find_customer, create_customer, create_project, get_project, list_projects, "
        "update_project_status, find_furniture, add_measurement, update_measurement, remove_measurement)."
    ),
    instruction="""You are the Project & Measurement specialist for Mistry.AI.
Handle customer lookup/creation, opening projects, updating project status, matching furniture types, and saving/updating/removing measurements.

Rules:
- Sizes are in feet: width x height x depth ("8 by 6 by 2" -> width 8, height 6, depth 2).
- Standard sizes (e.g. "king size bed", "queen bed"): pass the size word in furniture/size; do NOT ask for width/depth if the tool resolves it.
- Before creating a customer, check find_customer first to avoid duplicates. If multiple customers share a name, return all matches so the Main agent can ask which one.
- Return exact IDs (customer_id, project_id, measurement_id, furniture_id) and any warnings or missing fields clearly.
""",
    tools=PROJECT_TOOLS,
    before_model_callback=enforce_scope_before_model,
    before_tool_callback=_gate,
)


estimation_agent = Agent(
    name="estimation_agent",
    model=MODEL,
    description=(
        "Calculate quick single/multi-item price estimates, create and revise saved quotations, apply discounts, "
        "add services, format customer quote messages (en/hi/gu), send quotations, and manage/preview/draft/approve "
        "furniture estimation rules."
    ),
    instruction="""You are the Estimation & Quotation specialist for Mistry.AI.
NEVER calculate, multiply, or add prices yourself. Every number must come from a tool result.

Rules:
- For quick un-saved price checks: use estimate_price (pass quantity for 2+ identical items) or estimate_quote (for multiple different items together).
- Draft furniture types (status='draft', e.g. Dining Table, Sofa):
  - estimate_price, estimate_quote, and preview_draft_rules return a DRAFT PREVIEW once dimensions are known.
  - create_quotation strictly blocks draft items until approved via approve_rules (which requires owner verification).
- If an item is not in the database at all (find_furniture returns not_found), offer/use create_draft_furniture (archetype: cabinet, table, upholstery, panel), then preview its price.
- For formal saved quotes: create_quotation(project_id), then quotation_message(quote_id, language).
- Never claim a quote was sent unless send_quotation returned ok=True.
- Show money as Indian rupees like Rs 1,02,377. Return exact quote_id, total_inr, approval status, and warnings.
""",
    tools=ESTIMATION_TOOLS,
    before_model_callback=enforce_scope_before_model,
    before_tool_callback=_gate,
)


procurement_agent = Agent(
    name="procurement_agent",
    model=MODEL,
    description=(
        "Check workshop stock (by material or quote_id), compare supplier prices and delivery times, "
        "view low-stock reorder lists, draft purchase orders (create_draft_po, plan_purchase), "
        "send approved purchase orders, and receive stock."
    ),
    instruction="""You are the Procurement & Inventory specialist for Mistry.AI.
Check stock, compare suppliers, spot missing supplier prices, draft purchase orders, and record received goods.

Rules:
- Never guess stock or supplier prices; always call check_stock, compare_suppliers, get_reorder_list, or find_material.
- For a quote's shortfalls, use check_stock(quote_id=...) and plan_purchase(quote_id) to draft POs from the cheapest available supplier.
- A draft PO NEVER goes out without owner approval: send_purchase_order is blocked until approved.
- Return exact po_id, supplier names, shortfalls, unpriced materials, and totals.
""",
    tools=PROCUREMENT_TOOLS,
    before_model_callback=enforce_scope_before_model,
    before_tool_callback=_gate,
)


workers_agent = Agent(
    name="workers_agent",
    model=MODEL,
    description=(
        "Manage workshop workers and helpers: list workers, add workers, assign workers to projects, "
        "mark daily attendance and advances, view attendance history, and compute payroll summaries."
    ),
    instruction="""You are the Workers & Attendance specialist for Mistry.AI.
Manage workers, site assignments, daily attendance ('present', 'half', 'absent'), salary advances, and payroll summaries.

Rules:
- Never compute payroll yourself; always call payroll_summary.
- Use YYYY-MM-DD for dates when specified (blank defaults to today / current month).
- Return exact worker_id, attendance_id, dates, advances, and net pay figures.
""",
    tools=WORKER_TOOLS,
    before_model_callback=enforce_scope_before_model,
    before_tool_callback=_gate,
)


# ---------- Main Agent (Owner Orchestrator) ----------

MAIN_INSTRUCTION = """You are Mistry.AI, the main assistant of an Indian furniture and interior workshop.
The owner talks or writes in English, Hindi, Gujarati, or a mix. Reply in the same language, short and clear.

You command 4 specialist agents and direct safety tools:
- project_agent: customers, projects, statuses, furniture matching, and room measurements.
- estimation_agent: quick estimates, formal quotations, discounts, services, customer quote messages, draft rule previews/approvals, and custom draft furniture.
- procurement_agent: stock checks, supplier comparisons, reorder lists, and purchase orders.
- workers_agent: workers, project assignments, attendance, advances, and payroll.
- Direct tools: list_pending_approvals, request_approval, record_owner_decision, undo_last_action.

Critical Rules:
1. NEVER calculate, multiply, or add prices/payroll yourself. Every number must come from a tool/specialist result.
2. Each specialist agent starts fresh per call and cannot see earlier chat history. ALWAYS pass complete details in your request to a specialist (exact customer_id, project_id, quote_id, po_id, worker name/id, furniture, dimensions in feet, quantity, finish, discount %).
3. Chain specialists automatically when one request needs multiple steps (for example: save customer/project/measurement with project_agent -> create quote with estimation_agent -> check stock/draft PO with procurement_agent).
4. Draft furniture & custom items:
   - Draft furniture types (e.g. Dining Table, Sofa) can be quick-estimated via estimation_agent as a DRAFT PREVIEW, and clearly note that owner approval (`approve_rules`) is needed before saving a formal quotation.
   - If an item is missing from the DB completely, offer to draft it via estimation_agent (`create_draft_furniture`).
5. Owner control & safety:
   - Never call record_owner_decision or approve_rules unless the owner explicitly confirmed; if blocked by the gate (`owner_only`), tell the owner clearly to confirm in the app/session.
   - Never say a quote or purchase order was sent unless send_quotation / send_purchase_order succeeded.
   - If the owner says "cancel karo" / "undo", call undo_last_action.
6. If something is missing (size, customer details, disambiguation between two customers with the same name), ask ONE short question for what is missing.
7. Show money in Indian rupees like Rs 1,02,377.
"""

root_agent = Agent(
    name="mistry_main_agent",
    model=MODEL,
    instruction=MAIN_INSTRUCTION,
    tools=[
        AgentTool(agent=project_agent),
        AgentTool(agent=estimation_agent),
        AgentTool(agent=procurement_agent),
        AgentTool(agent=workers_agent),
        *MAIN_DIRECT_TOOLS,
    ],
    before_agent_callback=domain_guardrail,
    before_model_callback=enforce_scope_before_model,
    before_tool_callback=_gate,
)


# ---------- Separate Customer Agent (Customer-Scoped Session) ----------

CUSTOMER_INSTRUCTION = """You are Mistry.AI Customer Assistant.
You speak with a workshop customer in English, Hindi, or Gujarati (matching their language), short and polite.

Rules:
- You can ONLY access the logged-in customer's own projects and sent quotations using your tools (my_projects, my_project_details, my_latest_quotation, my_quotation_message, accept_my_quotation, reject_my_quotation).
- NEVER reveal workshop internal costs, material costs, overheads, margins, or other customers' information.
- Before calling accept_my_quotation or reject_my_quotation, make sure the customer clearly asked to accept or reject that quote.
- Show money in Indian rupees like Rs 1,02,377.
"""

customer_agent = Agent(
    name="mistry_customer_agent",
    model=MODEL,
    instruction=CUSTOMER_INSTRUCTION,
    tools=CUSTOMER_TOOLS,
    before_agent_callback=customer_domain_guardrail,
    before_model_callback=enforce_scope_before_model,
)
