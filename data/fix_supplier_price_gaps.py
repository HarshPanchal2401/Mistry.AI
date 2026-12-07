"""Brings unrealistic supplier prices in line. The cheapest usable price of every material stays the same.

    .venv\\Scripts\\python.exe data\\fix_supplier_price_gaps.py

For each material, the reference is its cheapest usable price (in_stock or limited, with a rate).
Any price above 1.6x the reference is replaced by reference x a random 1.0-1.3 (seeded, so repeatable).
Old prices are saved to data/price_backup.csv first. Checks that no cheapest price changed before
committing; otherwise it rolls back. Safe to run twice.
"""

import csv
import random
import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import db  # noqa: E402

BACKUP = Path(__file__).resolve().parent / "price_backup.csv"
LIMIT = Decimal("1.6")
USABLE = ("in_stock", "limited")


def cheapest_usable(conn) -> dict:
    rows = conn.execute(
        "select material_id, min(rate_inr) as lo from supplier_prices "
        "where rate_inr is not null and availability in ('in_stock','limited') group by 1").fetchall()
    return {r["material_id"]: r["lo"] for r in rows}


def main() -> None:
    rng = random.Random(2026)
    with db.transaction() as conn:
        before = cheapest_usable(conn)
        rows = conn.execute(
            "select price_id, material_id, supplier_id, rate_inr, availability from supplier_prices "
            "where rate_inr is not null order by price_id").fetchall()

        changes = []  # (price_id, material_id, supplier_id, old, new)
        for r in rows:
            ref = before.get(r["material_id"])
            if ref is None or r["rate_inr"] <= ref * LIMIT:
                continue
            new = Decimal(round(ref * Decimal(str(round(rng.uniform(1.0, 1.3), 4)))))
            changes.append((r["price_id"], r["material_id"], r["supplier_id"], r["rate_inr"], new))

        if not changes:
            print("No unrealistic price gaps. Nothing to do.")
            return

        if not BACKUP.exists():
            with BACKUP.open("w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["price_id", "material_id", "supplier_id", "old_rate_inr", "new_rate_inr"])
                w.writerows(changes)

        with conn.cursor() as cur:
            cur.executemany("update supplier_prices set rate_inr = %s, updated_at = now() where price_id = %s",
                            [(new, pid) for pid, _m, _s, _old, new in changes])

        after = cheapest_usable(conn)
        if after != before:
            raise RuntimeError("A cheapest price changed. Rolled back, nothing saved.")

    print(f"Updated {len(changes)} prices on {len({c[1] for c in changes})} materials. "
          f"Cheapest price unchanged for all {len(before)} materials. Old prices saved to {BACKUP.name}.")


if __name__ == "__main__":
    try:
        main()
    finally:
        db.close_pool()
