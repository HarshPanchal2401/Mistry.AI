"""Step 2: service lines in quotes.

    .venv\\Scripts\\python.exe data\\add_service_rules.py

- New table service_rules: which services a furniture type needs, or which a chosen option needs
  (for example a veneer finish needs veneer pressing and PU polish).
- quotations gets service_cost and service_items (the priced service lines).
Additive and safe to run twice. Everything runs in one transaction.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import db  # noqa: E402

FIXING = "On-site Fixing and Hanging (wardrobe / units)"
VENEER_OPTIONS = ["veneer_teak", "veneer_white_oak", "veneer_walnut", "veneer_eucalyptus", "veneer_recon", "fluted_veneer"]

# (furniture_id or None, service name, calc_basis, qty_factor, when_slot, when_option)
RULES = [
    ("FRN-001", FIXING, "FIXED", 1, None, None),
    ("FRN-002", "Modular Kitchen Installation", "FIXED", 1, None, None),
    ("FRN-003", FIXING, "FIXED", 1, None, None),
    ("FRN-003", "LED Profile Wiring and Fitting", "PERIMETER", 0.1, None, None),
] + [
    (None, name, "AREA", 1, "finish_sheet", option)
    for option in VENEER_OPTIONS
    for name in ("Veneer Pressing", "PU Polish")
]


def main() -> None:
    with db.transaction() as conn:
        conn.execute("""
            create table if not exists public.service_rules (
                rule_id      varchar primary key,
                furniture_id varchar references furniture_types(furniture_id),
                service_id   varchar not null references services_catalog(service_id),
                calc_basis   varchar not null check (calc_basis in
                             ('FRONT_AREA','TOP_AREA','PERIMETER','WIDTH','FIXED','AREA')),
                qty_factor   numeric not null check (qty_factor > 0),
                when_slot    varchar,
                when_option  varchar,
                created_at   timestamptz not null default now(),
                check ((when_slot is null) = (when_option is null)),
                check (furniture_id is not null or when_slot is not null)
            )""")
        conn.execute("alter table public.service_rules enable row level security")
        conn.execute("alter table quotations add column if not exists service_cost numeric not null default 0")
        conn.execute("alter table quotations add column if not exists service_items jsonb")

        ids = {r["name_en"]: r["service_id"] for r in conn.execute("select service_id, name_en from services_catalog").fetchall()}
        have = {(r["furniture_id"], r["service_id"], r["calc_basis"], r["when_slot"], r["when_option"])
                for r in conn.execute("select furniture_id, service_id, calc_basis, when_slot, when_option from service_rules").fetchall()}
        n = conn.execute("select count(*) as n from service_rules").fetchone()["n"]
        added = 0
        for furniture_id, name, basis, factor, slot, option in RULES:
            if name not in ids:
                raise RuntimeError(f"No service named {name!r}")
            if (furniture_id, ids[name], basis, slot, option) in have:
                continue
            n += 1
            conn.execute(
                "insert into service_rules (rule_id, furniture_id, service_id, calc_basis, qty_factor, when_slot, when_option) "
                "values (%s,%s,%s,%s,%s,%s,%s)",
                (f"SVR-{n:03d}", furniture_id, ids[name], basis, factor, slot, option))
            added += 1
    print(f"Added {added} service rules.")


if __name__ == "__main__":
    try:
        main()
    finally:
        db.close_pool()
