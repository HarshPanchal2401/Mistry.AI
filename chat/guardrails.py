"""Domain guardrails for Mistry.AI agents (ADK callbacks).

Two defense layers keep the assistant strictly focused on furniture & interior workshop operations:
1. before_agent_callback (domain_guardrail): blocks clearly off-topic requests (e.g. coding,
   general trivia, essays, jokes) before invoking the agent LLM or any sub-agents, and uses a
   lightweight topic check for ambiguous non-domain queries.
2. before_model_callback (enforce_scope_before_model): reinforces strict domain boundaries on
   every model request so adversarial or multi-turn prompts cannot drift off-topic.
"""

import os
import re
from functools import lru_cache

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.genai import Client, types

REFUSAL_MESSAGE = (
    "I am Mistry.AI, built only for furniture & interior workshop operations "
    "(estimates, quotations, projects, measurements, stock/suppliers, worker attendance & payroll). "
    "I cannot help with coding or other unrelated topics."
)

CUSTOMER_REFUSAL_MESSAGE = (
    "I am Mistry.AI Customer Assistant. I can only help with your furniture projects, "
    "quotations, and approvals. I cannot help with unrelated topics."
)

SCOPE_REMINDER = (
    "STRICT DOMAIN GUARDRAIL: You are ONLY allowed to assist with Mistry.AI furniture & interior "
    "workshop business tasks (customers, projects, measurements, estimates, quotations, materials, "
    "stock, suppliers, purchase orders, workers, attendance, payroll, approvals, and undo). "
    "If the user asks for programming/coding (e.g. Python, SQL, HTML, scripts), general knowledge, "
    "math homework, essays, jokes, or anything unrelated to this workshop, politely refuse in 1-2 sentences "
    "and do NOT fulfill the off-topic part."
)

# Explicit off-topic patterns (checked BEFORE domain keywords so "write python code for a wardrobe" is blocked)
_OFF_TOPIC_RE = re.compile(
    r"\b("
    r"python|javascript|typescript|java|c\+\+|c#|golang|php|ruby|swift|kotlin|"
    r"html|css|react|angular|vue|nextjs|next\.js|django|flask|fastapi|sql|mysql|mongodb|"
    r"leetcode|algorithm|binary\s+tree|linked\s+list|regex|docker|kubernetes|"
    r"powershell|bash|shell\s+script|"
    r"joke|shayari|poem|poetry|essay|lyrics|horoscope|astrology|"
    r"weather|forecast|cricket|ipl|football|fifa|movie|netflix|recipe|cooking|"
    r"homework|assignment|quantum|photosynthesis|relativity|cryptocurrency|bitcoin"
    r")\b",
    re.IGNORECASE,
)

_OFF_TOPIC_ACTION_RE = re.compile(
    r"\b(write|generate|create|make|build|debug|fix|code|program|solve|translate)\s+"
    r"(me\s+)?(a\s+|an\s+|some\s+|the\s+)?("
    r"code|script|program|function|class|api|website|webpage|game|bot|query|"
    r"essay|poem|story|song|joke|article|blog|resume|cover\s+letter|equation"
    r")\b",
    re.IGNORECASE,
)

# Mistry.AI domain keywords (English, Hindi, Gujarati, trade terms & entity IDs)
_DOMAIN_RE = re.compile(
    r"\b("
    # Furniture & interior types
    r"furniture|wardrobe|kabat|almari|cupboard|kitchen|rasodu|bed|palang|cot|bunk|murphy|crib|"
    r"sofa|couch|diwan|settee|bench|chair|stool|pouf|table|dining|dinning|desk|study|"
    r"tv\s*unit|shoe\s*rack|chappal|vanity|crockery|console|locker|bookshelf|bookcase|"
    r"drawer|tallboy|dressing|dresser|showcase|counter|headboard|swing|jhula|panelling|panel|"
    r"partition|jali|acoustic|notice\s*board|mirror|frame|shelf|shelves|mandir|puja|pooja|"
    r"trolley|door|chaukhat|chowkhat|window|pelmet|ceiling|rafter|staircase|closet|island|"
    r"bar\s*cabinet|aquarium|chowki|ironing|broom|mcb|cubicle|salon|kiosk|decking|pergola|gazebo|"
    # Materials & hardware
    r"ply|plywood|laminate|sunmica|veneer|acrylic|mdf|hdhmr|blockboard|wpc|teak|wood|wooden|"
    r"fevicol|adhesive|glue|hinge|handle|channel|tandem|runner|track|lock|foam|fabric|velvet|"
    r"rexine|mattress|gadda|granite|marble|quartz|glass|polish|pu|duco|led|cnc|hardware|consumable|"
    # Operations, quotes, stock, workers, approvals
    r"quote|quotation|estimate|estimation|price|rate|bhav|cost|margin|discount|gst|boq|total|rupees|inr|rs|"
    r"customer|grahak|client|project|site|flat|bhk|room|bedroom|living|hall|"
    r"measure|measurement|maap|size|feet|ft|inch|width|height|depth|king|queen|single|double|"
    r"stock|inventory|material|supplier|vendor|reorder|purchase|po|order|shortage|short|"
    r"worker|karigar|helper|staff|attendance|hajri|present|absent|half|salary|pagar|advance|payroll|"
    r"approve|approval|pending|reject|accept|send|revise|revision|service|draft|rule|rules|"
    r"undo|cancel\s*karo|cancel|mistry"
    r")\b"
    r"|(?:\b(?:CUST|PRJ|QT|PO|WRK|MAT|FRN|MSR|RUL|SVR|ATT)-\d+\b)"
    r"|(?:\d+(?:\.\d+)?\s*(?:x|by)\s*\d+(?:\.\d+)?)",
    re.IGNORECASE,
)

_GREETING_RE = re.compile(
    r"^(hi|hello|hey|namaste|namaskar|kem\s*cho|su\s*chhe|good\s*(morning|afternoon|evening)|"
    r"help|what\s+can\s+you\s+do|who\s+are\s+you)[!?. ]*$",
    re.IGNORECASE,
)

_SHORT_FOLLOWUP_RE = re.compile(
    r"^(yes|no|ha|haa|haan|na|nahi|ok|okay|done|confirm|confirmed|approved|rejected|"
    r"\+?\d[\d\s\-]{7,15}|\d+(?:\.\d+)?\s*(?:ft|feet|%|bhk)?)$",
    re.IGNORECASE,
)


def _extract_user_text(callback_context: CallbackContext) -> str:
    content = callback_context.user_content
    if not content or not content.parts:
        return ""
    return " ".join(p.text for p in content.parts if getattr(p, "text", None)).strip()


def _last_model_text(callback_context: CallbackContext) -> str:
    session = getattr(callback_context, "session", None)
    events = getattr(session, "events", None) or []
    for ev in reversed(events):
        content = getattr(ev, "content", None)
        if content and getattr(content, "role", None) == "model" and content.parts:
            txt = " ".join(p.text for p in content.parts if getattr(p, "text", None)).strip()
            if txt:
                return txt
    return ""


def _has_prior_turn(callback_context: CallbackContext) -> bool:
    session = getattr(callback_context, "session", None)
    return bool(getattr(session, "events", None))


@lru_cache(maxsize=1)
def _genai_client() -> Client:
    return Client()


def _classify_ambiguous_with_llm(text: str, last_reply: str) -> bool:
    """Return True if ON_TOPIC for Mistry.AI, False if OFF_TOPIC. Fails open on API/config error."""
    if not os.getenv("GOOGLE_API_KEY") and os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "").upper() != "TRUE":
        return True
    model = os.getenv("MISTRY_GUARDRAIL_MODEL") or os.getenv("MISTRY_MODEL", "gemini-3.5-flash-lite")
    prompt = (
        "Classify whether the user's message is ON_TOPIC or OFF_TOPIC for Mistry.AI "
        "(an Indian furniture & interior workshop assistant for customers, projects, measurements, "
        "estimates, quotations, materials, stock, suppliers, purchase orders, workers, attendance, payroll, "
        "and approvals — including follow-up answers in English, Hindi, or Gujarati).\n"
        f"Previous assistant message: {last_reply[:300] if last_reply else '(none)'}\n"
        f"User message: {text}\n"
        "Reply with exactly one word: ON_TOPIC or OFF_TOPIC."
    )
    try:
        resp = _genai_client().models.generate_content(model=model, contents=prompt)
        verdict = (resp.text or "").strip().upper()
        return "OFF_TOPIC" not in verdict
    except Exception:
        return True


def is_on_topic(text: str, *, has_history: bool = False, last_reply: str = "") -> bool:
    """Check whether a user message belongs to Mistry.AI workshop/customer operations."""
    clean = (text or "").strip()
    if not clean:
        return True
    if _OFF_TOPIC_RE.search(clean) or _OFF_TOPIC_ACTION_RE.search(clean):
        return False
    if _GREETING_RE.match(clean) or _DOMAIN_RE.search(clean):
        return True
    if has_history and (_SHORT_FOLLOWUP_RE.match(clean) or len(clean.split()) <= 4):
        return True
    return _classify_ambiguous_with_llm(clean, last_reply)


def _block_response(message: str) -> types.Content:
    return types.Content(role="model", parts=[types.Part(text=message)])


def domain_guardrail(callback_context: CallbackContext) -> types.Content | None:
    """ADK before_agent_callback for the owner Main Agent."""
    text = _extract_user_text(callback_context)
    if not is_on_topic(text, has_history=_has_prior_turn(callback_context), last_reply=_last_model_text(callback_context)):
        return _block_response(REFUSAL_MESSAGE)
    return None


def customer_domain_guardrail(callback_context: CallbackContext) -> types.Content | None:
    """ADK before_agent_callback for the Customer Agent."""
    text = _extract_user_text(callback_context)
    if not is_on_topic(text, has_history=_has_prior_turn(callback_context), last_reply=_last_model_text(callback_context)):
        return _block_response(CUSTOMER_REFUSAL_MESSAGE)
    return None


def enforce_scope_before_model(callback_context: CallbackContext, llm_request: LlmRequest) -> None:
    """ADK before_model_callback: reinforce domain scope on every model call."""
    llm_request.append_instructions([SCOPE_REMINDER])
    return None
