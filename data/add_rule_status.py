"""Step 4a: approved / draft status for rules.

    .venv\\Scripts\\python.exe data\\add_rule_status.py

LLM-drafted rules are saved as 'draft'. The engine ignores drafts and refuses to quote a furniture type
whose status is 'draft', until the owner approves it. Everything that exists today stays 'approved'.
Additive and safe to run twice. Everything runs in one transaction.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import db  # noqa: E402

TABLES = ("furniture_types", "estimation_rules", "service_rules")


def main() -> None:
    with db.transaction() as conn:
        for table in TABLES:
            conn.execute(f"alter table public.{table} add column if not exists status varchar not null default 'approved'")
            conn.execute(f"alter table public.{table} drop constraint if exists {table}_status_check")
            conn.execute(f"alter table public.{table} add constraint {table}_status_check "
                         "check (status in ('approved','draft'))")
        conn.execute("alter table public.furniture_types add column if not exists archetype varchar")
        conn.execute("alter table public.furniture_types add column if not exists draft_notes text")
    print("Added status to furniture_types, estimation_rules and service_rules (existing rows stay approved).")


if __name__ == "__main__":
    try:
        main()
    finally:
        db.close_pool()
