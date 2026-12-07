r"""Chat with the Mistry.AI multi-agent system in the terminal.

    .venv\Scripts\python.exe chat\run.py                                (owner interactive)
    .venv\Scripts\python.exe chat\run.py "price for wardrobe 8x6x2"      (one message)
    .venv\Scripts\python.exe chat\run.py --customer CUST-001             (customer session)
    .venv\Scripts\python.exe chat\run.py --verified                      (owner verified session)

Needs GOOGLE_API_KEY in .env (AI Studio key). Type 'exit' to quit. Set MISTRY_DEBUG=1 to see tool calls.
"""

import argparse
import asyncio
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from google.adk.runners import InMemoryRunner  # noqa: E402
from google.genai import types  # noqa: E402

from backend.tools import warm_up  # noqa: E402
from chat.agent import customer_agent, root_agent  # noqa: E402

DEBUG = os.getenv("MISTRY_DEBUG") == "1"


async def ask(runner: InMemoryRunner, user_id: str, session_id: str, text: str) -> str:
    start = time.perf_counter()
    reply = []
    async for event in runner.run_async(user_id=user_id, session_id=session_id,
                                        new_message=types.Content(role="user", parts=[types.Part(text=text)])):
        for part in (event.content.parts if event.content and event.content.parts else []):
            if part.function_call and DEBUG:
                print(f"   [tool] {part.function_call.name}({dict(part.function_call.args or {})})")
            elif part.function_response and DEBUG:
                r = part.function_response.response or {}
                if isinstance(r, dict) and "ok" in r:
                    print(f"   [done] {part.function_response.name} ok={r.get('ok')} {r.get('error') or ''}")
                else:
                    print(f"   [done] {part.function_response.name}")
            elif part.text and event.is_final_response():
                reply.append(part.text)
    return "\n".join(reply).strip() + f"\n   ({time.perf_counter() - start:.1f}s)"


async def main() -> None:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--customer", default="")
    parser.add_argument("--verified", action="store_true")
    parser.add_argument("prompt", nargs="*")
    args = parser.parse_args()

    if not os.getenv("GOOGLE_API_KEY") and os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "").upper() != "TRUE":
        sys.exit("GOOGLE_API_KEY is empty in .env. Get a key at https://aistudio.google.com/apikey")
    print("Starting...", warm_up())

    if args.customer:
        agent = customer_agent
        user_id = args.customer
        state = {"customer_id": args.customer}
        banner = f"Mistry.AI customer chat ({args.customer}). Type your request (exit to quit)."
    else:
        agent = root_agent
        user_id = "owner"
        state = {"owner_verified": bool(args.verified)}
        banner = "Mistry.AI owner multi-agent chat. Type your request (exit to quit)."

    runner = InMemoryRunner(agent=agent, app_name="mistry_ai")
    session = await runner.session_service.create_session(app_name="mistry_ai", user_id=user_id, state=state)
    if args.prompt:
        print(await ask(runner, user_id, session.id, " ".join(args.prompt)))
        return
    print(banner)
    while True:
        try:
            text = input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if text.lower() in ("exit", "quit", "q"):
            break
        if text:
            print("\nMistry.AI:", await ask(runner, user_id, session.id, text))


if __name__ == "__main__":
    from backend import db
    try:
        asyncio.run(main())
    finally:
        db.close_pool()
