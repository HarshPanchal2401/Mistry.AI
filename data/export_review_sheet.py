"""Step 4c: a review sheet of every drafted furniture type, for the owner to check.

    .venv\\Scripts\\python.exe data\\export_review_sheet.py

Writes data/rules_review.md: for each drafted type a sample size, every material line with quantity and
price, the service lines and the quote total. The owner reads it, corrects what is wrong
(tools/rules.py update_draft_rule) and approves (approve_rules).
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from backend import db  # noqa: E402
from backend.tools import rules as rule_tools  # noqa: E402
import draft_furniture_rules as drafts  # noqa: E402


def inr(x) -> str:
    return f"{x:,.0f}"


def build_sheet() -> tuple[list[dict], str]:
    """Preview every drafted type at its sample size. Returns (results, markdown)."""
    rows = {r["name_en"]: r for r in db.fetch_all(
        "select furniture_id, name_en, aliases, status, draft_notes from furniture_types where status = 'draft'")}
    results, lines = [], ["# Drafted furniture rules - owner review", "",
                          "Every number below is an estimate drafted by the assistant. Check the quantities, "
                          "correct anything wrong, then approve the type. Nothing here is used in a customer "
                          "quote until it is approved.", ""]
    for t in drafts.T:
        row = rows.get(t["name"])
        if row is None:
            continue
        sample = t["sample"]
        preview = rule_tools.preview_draft_rules(row["furniture_id"], sample.get("width_ft"), sample.get("height_ft"),
                                                 sample.get("depth_ft"))
        results.append({"furniture_id": row["furniture_id"], "name": t["name"], "sample": sample, "preview": preview})
        size = " x ".join(f"{sample[k]:g}" for k in ("width_ft", "height_ft", "depth_ft") if k in sample)
        lines += [f"## {row['furniture_id']} {t['name']} (sample {size} ft)", "",
                  f"Also called: {row['aliases']}", ""]
        if row["draft_notes"]:
            lines += [f"Note: {row['draft_notes']}", ""]
        if not preview["ok"]:
            lines += [f"**Could not price: {preview['message']}**", ""]
            continue
        lines += ["| Material | Qty | Unit | Rate | Amount |", "|---|---:|---|---:|---:|"]
        for l in preview["boq_items"]:
            rate = "no price" if l["rate_inr"] is None else inr(l["rate_inr"])
            amount = "-" if l["amount_inr"] is None else inr(l["amount_inr"])
            lines.append(f"| {l['name']} | {l['quantity']:g} | {l['unit']} | {rate} | {amount} |")
        if preview["service_items"]:
            lines += ["", "| Service | Qty | Unit | Amount |", "|---|---:|---|---:|"]
            for s in preview["service_items"]:
                lines.append(f"| {s['name']} | {s['quantity']:g} | {s['unit']} | {inr(s['amount_inr'])} |")
        lines += ["", f"Material {inr(preview['material_cost'])} + labour {inr(preview['labour_cost'])} + services "
                      f"{inr(preview['service_cost'])}. **Quote total {inr(preview['total_inr'])}** "
                      "(with overhead, margin, transport and GST).", ""]
    return results, "\n".join(lines)


if __name__ == "__main__":
    try:
        _, text = build_sheet()
        out = HERE / "rules_review.md"
        out.write_text(text, encoding="utf-8")
        print(f"Wrote {out}")
    finally:
        db.close_pool()
