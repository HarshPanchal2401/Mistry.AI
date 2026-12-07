"""The hard approval gate, for the agent's before_tool_callback.

Prompts can be ignored by a model; this cannot. Call check_gate(tool_name, args, state) before every
tool call. When it returns a dict, do not run the tool and give that dict to the agent as the result.

    state["owner_verified"]  is set to True ONLY by the app when the owner personally confirmed
                             (a tap on the dashboard, or a voice confirmation the app has verified).
                             The agent can never set it.

Two layers, so no single mistake sends something unapproved:
    1. This gate: approve_rules and record_owner_decision are the owner's own acts, so they are refused
       unless the owner confirmed in this session. No database call, so it adds no delay.
    2. The tools themselves: send_quotation refuses a quote that needs approval until the owner's decision
       is recorded, and send_purchase_order refuses any order that is not approved. These checks are in
       the tool code, not in a prompt.
"""

from backend.tools.common import error

OWNER_ONLY = {"approve_rules", "record_owner_decision"}


def check_gate(tool_name: str, args: dict, state: dict | None = None) -> dict | None:
    """None when the call may go ahead, else the error result to give back instead."""
    state = state or {}
    if tool_name in OWNER_ONLY and not state.get("owner_verified"):
        return error("owner_only", f"{tool_name} is the owner's decision. Ask the owner to confirm it; "
                                   "do not do it for them.")
    return None
