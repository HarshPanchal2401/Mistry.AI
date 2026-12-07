# Mistry.AI

**Mistry.AI** is a multilingual (Gujarati, Hindi, English, and mixed) multi-agent AI assistant for small Indian furniture and interior workshops. It turns natural requests into deterministic carpentry estimates, quotations, stock/purchase checks, worker attendance & payroll, and approval-gated business actions.

Built with **Google ADK**, **Python**, and **Supabase Postgres** (*Hackathon: Build with Google Gemini — Problem 2: Voice-Driven Agentic Workflow Automation · Team: Quantum Crew*).

---

## Key Principles

- **Zero AI Math:** LLMs never calculate quantities, wastage, GST, margins, discounts, or payroll. All calculations come from the deterministic Python rule engine ([`backend/estimation.py`](backend/estimation.py)).
- **Hard Owner Approval Gate:** [`backend/tools/gate.py`](backend/tools/gate.py) blocks `approve_rules` and `record_owner_decision` unless `state["owner_verified"]` is `True`. `send_quotation` and `send_purchase_order` also enforce approval in backend code.
- **Draft vs. Approved Rules:** `furniture_types` with `status='draft'` can be previewed in quick estimates (`estimate_price`, `estimate_quote`, `preview_draft_rules`), while `create_quotation` refuses unapproved draft types until the owner runs `approve_rules`.
- **Audit Log & Undo:** Changes write to `action_log` in the same DB transaction so reversible actions can be rolled back via `undo_last_action`.
- **Customer Data Isolation:** `mistry_customer_agent` runs in a separate session locked to `state["customer_id"]` and never exposes workshop costs or margins.

---

## Multi-Agent Architecture

Defined in [`chat/agent.py`](chat/agent.py) and [`chat/tools.py`](chat/tools.py):

### Owner Multi-Agent (`mistry_main_agent` / `root_agent`)
Orchestrates requests in English, Hindi, or Gujarati, commands 4 specialist sub-agents via ADK `AgentTool`, and holds 4 direct tools (`list_pending_approvals`, `request_approval`, `record_owner_decision`, `undo_last_action`).

| Sub-Agent | Tools | Responsibility |
|---|---|---|
| `project_agent` | 10 (`PROJECT_TOOLS`) | Customer lookup/creation, projects, status updates, furniture matching, room measurements |
| `estimation_agent` | 17 (`ESTIMATION_TOOLS`) | Quick single/multi-item estimates, BOQ quotes, discounts, revisions, services, `en`/`hi`/`gu` quote messages, draft rule preview/custom drafting/approval |
| `procurement_agent` | 10 (`PROCUREMENT_TOOLS`) | Stock checks (by material or quote), supplier comparison, reorder list, draft/send/receive POs |
| `workers_agent` | 6 (`WORKER_TOOLS`) | Worker roster, project assignment, daily attendance, salary advances, payroll summary |

### Customer Agent (`mistry_customer_agent`)
Separate root agent with 6 customer-scoped tools (`my_projects`, `my_project_details`, `my_latest_quotation`, `my_quotation_message`, `accept_my_quotation`, `reject_my_quotation`).

---

## Repository Structure

```text
mistry_ai/
├── backend/
│   ├── db.py                  # Supabase Postgres pool (pipelined reads/batch writes + idle retry)
│   ├── estimation.py          # Deterministic BOQ, slot, service, margin & GST engine
│   ├── refdata.py             # In-memory TTL cache for settings, rules, materials, prices & services
│   └── tools/                 # 46 backend tools + hard approval gate
│       ├── __init__.py
│       ├── approvals.py
│       ├── common.py
│       ├── gate.py
│       ├── procurement.py
│       ├── projects.py
│       ├── quotation.py
│       ├── rules.py
│       ├── undo.py
│       └── workers.py
├── chat/
│   ├── agent.py               # ADK multi-agent definitions (root_agent + customer_agent)
│   ├── tools.py               # ADK tool wrappers + customer-scoped tools
│   └── run.py                 # CLI runner (owner, --verified, --customer)
├── data/                      # DB schema/seed scripts, price backups & rules_review.md
├── tests/                     # Connectivity, speed, estimation, slot, service, draft & tool tests
├── .env.example
├── .gitignore
└── requirements.txt
```

---

## Setup

1. **Create and activate a virtual environment, then install dependencies:**

   ```powershell
   python -m venv .venv
   .venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

2. **Configure environment variables:**

   Copy `.env.example` to `.env` and fill in your credentials:
   - `GOOGLE_API_KEY` (AI Studio) or `GOOGLE_GENAI_USE_VERTEXAI=TRUE` + Vertex AI settings
   - `DATABASE_URL` (Supabase Postgres connection string)
   - Optional: `MISTRY_MODEL` (defaults to `gemini-3.5-flash-lite`), `MISTRY_REF_TTL` (defaults to `300`), `MISTRY_DEBUG=1`

---

## Running the Agents

**Owner multi-agent CLI:**

```powershell
# Interactive chat
.venv\Scripts\python.exe chat\run.py

# Single request with tool debug logs
$env:MISTRY_DEBUG="1"
.venv\Scripts\python.exe chat\run.py "price for 2 king size bed and 1 dining table 5 by 3"

# Owner-verified session (allows approve_rules / record_owner_decision)
.venv\Scripts\python.exe chat\run.py --verified
```

**Customer-scoped CLI:**

```powershell
.venv\Scripts\python.exe chat\run.py --customer CUST-001
```

**ADK Web UI:**

```powershell
.venv\Scripts\adk.exe web
```

---

## Running Tests

Run test files sequentially (do not run DB-mutating tests concurrently):

```powershell
.venv\Scripts\python.exe tests\test_connection.py
.venv\Scripts\python.exe tests\check_db.py
.venv\Scripts\python.exe tests\test_estimation.py
.venv\Scripts\python.exe tests\test_quotation.py
.venv\Scripts\python.exe tests\test_slots.py
.venv\Scripts\python.exe tests\test_services.py
.venv\Scripts\python.exe tests\test_bed.py
.venv\Scripts\python.exe tests\test_drafts.py
.venv\Scripts\python.exe tests\test_tools.py
.venv\Scripts\python.exe tests\test_speed.py
```

---

## Roadmap

- FastAPI + WebSocket + Gemini Live native audio streaming (real-time voice & interruptions)
- Next.js / React Owner Dashboard & Customer App
- In-app / WhatsApp / Email notifications and Redis + Celery scheduled reminders
- Customer repair requests, worker voice progress notes, and PDF quotation exports
