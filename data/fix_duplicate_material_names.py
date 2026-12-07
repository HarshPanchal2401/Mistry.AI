"""Makes every material name unique. Nothing is deleted, so prices, stock and rules keep working.

    .venv\\Scripts\\python.exe data\\fix_duplicate_material_names.py

- Same name with different units (generator filler): every row gets "(unit) [MAT-xxx]".
- Exact copies (same name and unit): the lowest ID keeps its name, later copies get " [MAT-xxx]".
Old names are saved to data/material_name_backup.csv first. Safe to run twice.
"""

import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import db  # noqa: E402

BACKUP = Path(__file__).resolve().parent / "material_name_backup.csv"


def main() -> None:
    rows = db.fetch_all("select material_id, name_en, unit from materials_catalog order by material_id")
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(r["name_en"].lower(), []).append(r)

    renames: list[tuple[str, str, str]] = []  # (material_id, old, new)
    for members in groups.values():
        if len(members) < 2:
            continue
        mixed_units = len({m["unit"] for m in members}) > 1
        for i, m in enumerate(members):
            if mixed_units:
                new = f"{m['name_en']} ({m['unit']}) [{m['material_id']}]"
            elif i > 0:
                new = f"{m['name_en']} [{m['material_id']}]"
            else:
                continue
            renames.append((m["material_id"], m["name_en"], new))

    if not renames:
        print("No duplicate names. Nothing to do.")
        return

    if not BACKUP.exists():
        with BACKUP.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["material_id", "old_name", "new_name"])
            w.writerows(renames)

    with db.transaction() as conn:
        for mid, _old, new in renames:
            conn.execute("update materials_catalog set name_en = %s where material_id = %s", (new, mid))

    print(f"Renamed {len(renames)} materials. Old names saved to {BACKUP.name}.")


if __name__ == "__main__":
    try:
        main()
    finally:
        db.close_pool()
