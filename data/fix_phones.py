r"""Put every phone number in one format, '+91 98251 10234', and make the database refuse any other.

Tables: customers.phone, workers.phone, suppliers.contact. Safe to run again.

    .venv\Scripts\python.exe data\fix_phones.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from backend import db  # noqa: E402
from backend.tools.common import PHONE_PATTERN, normalize_phone  # noqa: E402

COLUMNS = [("customers", "customer_id", "phone"), ("workers", "worker_id", "phone"), ("suppliers", "supplier_id", "contact")]


def main() -> None:
    statements, bad = [], []
    for table, key, col in COLUMNS:
        for r in db.fetch_all(f"select {key} as id, {col} as v from {table}"):
            if r["v"] is None:
                continue
            clean = normalize_phone(r["v"])
            if clean is None:
                bad.append(f"{table} {r['id']}: {r['v']!r}")
            elif clean != r["v"]:
                print(f"fix {table} {r['id']}: {r['v']!r} -> {clean!r}")
                statements.append((f"update {table} set {col} = %s where {key} = %s", (clean, r["id"])))
    if bad:
        sys.exit("These are not valid mobile numbers, fix them by hand first:\n  " + "\n  ".join(bad))
    for table, _, col in COLUMNS:
        name = f"{table}_{col}_format"
        statements.append((f"alter table {table} drop constraint if exists {name}", None))
        statements.append((f"alter table {table} add constraint {name} check ({col} ~ '{PHONE_PATTERN}')", None))
    db.batch(statements)
    print(f"done: {sum(1 for s in statements if s[0].startswith('update'))} number(s) fixed, format locked on "
          + ", ".join(f"{t}.{c}" for t, _, c in COLUMNS))


if __name__ == "__main__":
    try:
        main()
    finally:
        db.close_pool()
