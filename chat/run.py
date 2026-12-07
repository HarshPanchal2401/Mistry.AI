r"""Chat with the quotation agent in the terminal.

    .venv\Scripts\python.exe chat\run.py                      (interactive)
    .venv\Scripts\python.exe chat\run.py "price for wardrobe 8x6x2"   (one message)

Needs GOOGLE_API_KEY in .env (AI Studio key). Type 'exit' to quit. Set MISTRY_DEBUG=1 to see tool calls.
"""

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
from chat.agent import root_agent  # noqa: E402

DEBUG = os.getenv("MISTRY_DEBUG") == "1"
USER = "owner"


async def ask(runner: InMemoryRunner, session_id: str, text: str) -> str:
    start = time.perf_counter()
    reply = []
    async for event in runner.run_async(user_id=USER, session_id=session_id,
                                        new_message=types.Content(role="user", parts=[types.Part(text=text)])):
        for part in (event.content.parts if event.content and event.content.parts else []):
            if part.function_call and DEBUG:
                print(f"   [tool] {part.function_call.name}({dict(part.function_call.args or {})})")
            elif part.function_response and DEBUG:
                r = part.function_response.response or {}
                print(f"   [done] {part.function_response.name} ok={r.get('ok')} {r.get('error') or ''}")
            elif part.text and event.is_final_response():
                reply.append(part.text)
    return "\n".join(reply).strip() + f"\n   ({time.perf_counter() - start:.1f}s)"


async def main() -> None:
    if not os.getenv("GOOGLE_API_KEY") and os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "").upper() != "TRUE":
        sys.exit("GOOGLE_API_KEY is empty in .env. Get a key at https://aistudio.google.com/apikey")
    print("Starting...", warm_up())
    runner = InMemoryRunner(agent=root_agent, app_name="mistry_ai")
    session = await runner.session_service.create_session(app_name="mistry_ai", user_id=USER,
                                                          state={"owner_verified": False})
    if len(sys.argv) > 1:
        print(await ask(runner, session.id, " ".join(sys.argv[1:])))
        return
    print("Mistry.AI quotation chat. Type your request (exit to quit).")
    while True:
        try:
            text = input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if text.lower() in ("exit", "quit", "q"):
            break
        if text:
            print("\nMistry.AI:", await ask(runner, session.id, text))


if __name__ == "__main__":
    from backend import db
    try:
        asyncio.run(main())
    finally:
        db.close_pool()
