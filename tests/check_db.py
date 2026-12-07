"""Connectivity and data check. Run from the project root:

    .venv\\Scripts\\python.exe tests\\check_db.py

Prints row counts per table and the distinct status values in use. Prints no secrets.
"""

import sys
from pathlib import Path

# Lets this file run directly (run button or `python backend\check_db.py`) as well as
# with `python -m backend.check_db`: put the project root on the import path.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import db  # noqa: E402

TABLES = [
    "business_settings", "customers", "projects", "materials_catalog",
    "furniture_types", "estimation_rules", "suppliers", "supplier_prices",
    "inventory", "rooms_measurements", "quotations", "purchase_orders",
    "workers", "attendance", "action_log",
]

STATUS_COLUMNS = [
    ("projects", "status"),
    ("quotations", "status"),
    ("purchase_orders", "status"),
    ("supplier_prices", "availability"),
]


def main() -> None:
    print("Row counts")
    for table in TABLES:
        row = db.fetch_one(f"select count(*) as n from public.{table}")
        print(f"  {table:20s} {row['n']}")

    print("\nStatus values in use")
    for table, col in STATUS_COLUMNS:
        rows = db.fetch_all(f"select {col} as v, count(*) as n from public.{table} group by 1 order by 2 desc")
        values = ", ".join(f"{r['v']} ({r['n']})" for r in rows) or "(no rows)"
        print(f"  {table}.{col}: {values}")

    db.close_pool()


if __name__ == "__main__":
    main()
