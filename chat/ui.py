"""Streamlit UI for Mistry.AI showing live agent handoffs and tool calls while chatting.

Run from the project root:
    .venv\\Scripts\\streamlit.exe run chat\\ui.py
"""

import asyncio
import json
import os
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

import streamlit as st  # noqa: E402
from google.adk.plugins import BasePlugin  # noqa: E402
from google.adk.runners import InMemoryRunner  # noqa: E402
from google.genai import types  # noqa: E402

from backend.tools import warm_up  # noqa: E402
from chat.agent import customer_agent, root_agent  # noqa: E402


@st.cache_resource(show_spinner="Connecting to Supabase & loading reference data...")
def init_backend() -> dict:
    return warm_up()


class LiveTracePlugin(BasePlugin):
    """Pushes live agent & tool execution events into a thread-safe queue for Streamlit."""

    def __init__(self, event_queue: queue.Queue):
        super().__init__(name="mistry_live_trace")
        self.q = event_queue
        self._agent_t0: dict[str, float] = {}
        self._tool_t0: dict[str, float] = {}

    def _agent_label(self, ctx: Any) -> str:
        name = getattr(ctx, "agent_name", None)
        if name:
            return name
        inv = getattr(ctx, "_invocation_context", None)
        ag = getattr(inv, "agent", None)
        return getattr(ag, "name", "agent")

    async def before_agent_callback(self, *, agent, callback_context):
        self._agent_t0[agent.name] = time.perf_counter()
        self.q.put({"type": "agent_start", "agent": agent.name, "ts": time.perf_counter()})
        return None

    async def after_agent_callback(self, *, agent, callback_context):
        t0 = self._agent_t0.pop(agent.name, time.perf_counter())
        self.q.put({
            "type": "agent_done",
            "agent": agent.name,
            "ms": int((time.perf_counter() - t0) * 1000),
        })
        return None

    async def before_tool_callback(self, *, tool, tool_args, tool_context):
        agent_name = self._agent_label(tool_context)
        key = f"{agent_name}:{tool.name}"
        self._tool_t0[key] = time.perf_counter()
        self.q.put({
            "type": "tool_start",
            "agent": agent_name,
            "tool": tool.name,
            "args": tool_args or {},
        })
        return None

    async def after_tool_callback(self, *, tool, tool_args, tool_context, result):
        agent_name = self._agent_label(tool_context)
        key = f"{agent_name}:{tool.name}"
        t0 = self._tool_t0.pop(key, time.perf_counter())
        ok = result.get("ok") if isinstance(result, dict) else True
        err = result.get("error") if isinstance(result, dict) else None
        self.q.put({
            "type": "tool_done",
            "agent": agent_name,
            "tool": tool.name,
            "ok": ok,
            "error": err,
            "ms": int((time.perf_counter() - t0) * 1000),
        })
        return None

    async def on_tool_error_callback(self, *, tool, tool_args, tool_context, error):
        agent_name = self._agent_label(tool_context)
        self.q.put({
            "type": "tool_error",
            "agent": agent_name,
            "tool": tool.name,
            "error": str(error),
        })
        return None


def _short_args(args: dict) -> str:
    if not args:
        return ""
    if "request" in args and len(args) == 1:
        text = str(args["request"])
        return text[:110] + ("..." if len(text) > 110 else "")
    raw = json.dumps(args, ensure_ascii=False)
    return raw[:110] + ("..." if len(raw) > 110 else "")


def _format_step(ev: dict) -> str:
    kind = ev["type"]
    if kind == "agent_start":
        badge = "🧠 Main Agent" if ev["agent"] == "mistry_main_agent" else f"🤖 Sub-Agent `{ev['agent']}`"
        return f"**Started** {badge}"
    if kind == "agent_done":
        return f"✅ Finished `{ev['agent']}` ({ev['ms']} ms)"
    if kind == "tool_start":
        arg_txt = _short_args(ev["args"])
        if ev["tool"].endswith("_agent"):
            return f"🔀 `{ev['agent']}` handing off → **`{ev['tool']}`** — _{arg_txt}_"
        return f"🛠️ `{ev['agent']}` calling **`{ev['tool']}`**({arg_txt})"
    if kind == "tool_done":
        if ev.get("error"):
            return f"⛔ `{ev['tool']}` blocked/failed (`{ev['error']}`) · {ev['ms']} ms"
        status = "ok" if ev.get("ok") is not False else "failed"
        return f"✔️ `{ev['tool']}` {status} · {ev['ms']} ms"
    if kind == "tool_error":
        return f"❌ `{ev['tool']}` error: {ev['error']}"
    return str(ev)


def _get_runner_bundle(mode: str, customer_id: str, owner_verified: bool) -> dict:
    """Keep a persistent InMemoryRunner & session per mode/customer in session_state."""
    key = f"{mode}:{customer_id}" if mode == "Customer" else "Owner"
    bundles = st.session_state.setdefault("runners", {})
    if key not in bundles:
        q: queue.Queue = queue.Queue()
        plugin = LiveTracePlugin(q)
        agent = customer_agent if mode == "Customer" else root_agent
        runner = InMemoryRunner(agent=agent, app_name="mistry_ai", plugins=[plugin])
        user_id = customer_id if mode == "Customer" else "owner"
        state = {"customer_id": customer_id} if mode == "Customer" else {"owner_verified": owner_verified}
        session = asyncio.run(
            runner.session_service.create_session(app_name="mistry_ai", user_id=user_id, state=state)
        )
        bundles[key] = {"runner": runner, "user_id": user_id, "session_id": session.id, "queue": q}
    elif mode == "Owner":
        # Keep owner_verified synced with the sidebar toggle
        b = bundles[key]
        sess = asyncio.run(
            b["runner"].session_service.get_session(
                app_name="mistry_ai", user_id=b["user_id"], session_id=b["session_id"]
            )
        )
        if sess is not None:
            sess.state["owner_verified"] = owner_verified
    return bundles[key]


def run_prompt_live(bundle: dict, prompt: str, status_box, steps_placeholder) -> tuple[str, list[str], float]:
    q: queue.Queue = bundle["queue"]
    while not q.empty():
        q.get_nowait()

    result_box: dict[str, Any] = {"reply": "", "error": None}
    t0 = time.perf_counter()

    def worker():
        async def _go():
            parts_out = []
            async for ev in bundle["runner"].run_async(
                user_id=bundle["user_id"],
                session_id=bundle["session_id"],
                new_message=types.Content(role="user", parts=[types.Part(text=prompt)]),
            ):
                if ev.content and ev.content.parts:
                    for p in ev.content.parts:
                        if getattr(p, "text", None) and ev.is_final_response():
                            parts_out.append(p.text.strip())
            return "\n".join(parts_out).strip()

        try:
            result_box["reply"] = asyncio.run(_go())
        except Exception as exc:
            result_box["error"] = str(exc)
        finally:
            q.put({"type": "_eof"})

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()

    trace_lines: list[str] = []
    done = False
    while not done:
        updated = False
        while True:
            try:
                ev = q.get_nowait()
            except queue.Empty:
                break
            if ev["type"] == "_eof":
                done = True
                break
            line = _format_step(ev)
            trace_lines.append(line)
            updated = True
            if ev["type"] == "agent_start":
                status_box.update(label=f"Running agent: {ev['agent']}...", state="running")
            elif ev["type"] == "tool_start":
                status_box.update(label=f"{ev['agent']} → {ev['tool']}...", state="running")
        if updated:
            steps_placeholder.markdown("\n\n".join(trace_lines))
        if not done:
            time.sleep(0.08)

    thread.join(timeout=2)
    elapsed = time.perf_counter() - t0
    if result_box["error"]:
        raise RuntimeError(result_box["error"])
    if not trace_lines:
        trace_lines.append("🛡️ Guardrail / direct response (no tools invoked)")
        steps_placeholder.markdown(trace_lines[0])
    status_box.update(label=f"Completed ({len(trace_lines)} steps · {elapsed:.1f}s)", state="complete", expanded=False)
    return result_box["reply"], trace_lines, elapsed


def main() -> None:
    st.set_page_config(page_title="Mistry.AI — Live Agent Trace", page_icon="🪚", layout="wide")

    if not os.getenv("GOOGLE_API_KEY") and os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "").upper() != "TRUE":
        st.error("GOOGLE_API_KEY is empty in .env. Fill it in to chat with Mistry.AI.")
        st.stop()

    warm_stats = init_backend()

    with st.sidebar:
        st.title("🪚 Mistry.AI")
        st.caption(f"DB warm-up: {warm_stats.get('total_s', '?')}s · Multi-Agent Live Trace")

        mode = st.radio("Session Mode", ["Owner", "Customer"], horizontal=True)
        owner_verified = False
        customer_id = "CUST-001"
        if mode == "Owner":
            owner_verified = st.toggle(
                "Owner Verified (Approvals Unlocked)",
                value=False,
                help="Allows approve_rules and record_owner_decision through gate.py",
            )
            st.caption("Gate status: " + ("🔓 Verified" if owner_verified else "🔒 Locked (owner_only tools blocked)"))
        else:
            customer_id = st.text_input("Customer ID", value="CUST-001").strip() or "CUST-001"
            st.caption(f"Isolated to `{customer_id}`")

        st.divider()
        st.subheader("Quick Test Prompts")
        demos = (
            [
                "price for 2 king size bed and 1 dining table 5 by 3",
                "Rahul Patel na projects batavo ane pending approvals check karo",
                "check stock for MAT-001 and how many workers do we have",
                "approve furniture FRN-023 Dining Table by Harsh",
                "generate python code for binary search",
            ]
            if mode == "Owner"
            else ["show my projects", "show my latest quote in Gujarati", "write python code"]
        )
        picked_demo = None
        for d in demos:
            if st.button(d, use_container_width=True):
                picked_demo = d

        st.divider()
        if st.button("Reset Chat Session", use_container_width=True):
            st.session_state.pop("messages", None)
            st.session_state.pop("runners", None)
            st.rerun()

    st.subheader(
        f"Mistry.AI — {'Owner Orchestrator (`mistry_main_agent`)' if mode == 'Owner' else f'Customer Assistant (`{customer_id}`)'}"
    )

    messages = st.session_state.setdefault("messages", [])
    for msg in messages:
        with st.chat_message(msg["role"]):
            if msg.get("trace"):
                with st.expander(f"Agent & Tool Process ({len(msg['trace'])} steps · {msg.get('secs', 0):.1f}s)", expanded=False):
                    st.markdown("\n\n".join(msg["trace"]))
            st.markdown(msg["content"])

    user_prompt = st.chat_input("Speak/type in Gujarati, Hindi, or English...") or picked_demo
    if not user_prompt:
        return

    messages.append({"role": "user", "content": user_prompt})
    with st.chat_message("user"):
        st.markdown(user_prompt)

    bundle = _get_runner_bundle(mode, customer_id, owner_verified)
    with st.chat_message("assistant"):
        status_box = st.status("Starting agent...", expanded=True)
        with status_box:
            steps_placeholder = st.empty()
        try:
            reply, trace_lines, elapsed = run_prompt_live(bundle, user_prompt, status_box, steps_placeholder)
        except Exception as exc:
            status_box.update(label=f"Error: {exc}", state="error")
            reply = f"Error: {exc}"
            trace_lines = []
            elapsed = 0.0
        st.markdown(reply)

    messages.append({"role": "assistant", "content": reply, "trace": trace_lines, "secs": elapsed})


if __name__ == "__main__":
    main()
