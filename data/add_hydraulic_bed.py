"""Step 3: the hydraulic double bed as a full worked example.

    .venv\\Scripts\\python.exe data\\add_hydraulic_bed.py

Before: a bed was boards + laminate + edge band + glue + lifter + screws.
Now it also has:
- consumables every bed needs (tapes, sandpaper, dowels, confirmat screws)
- an optional mattress (slot "mattress": the owner names a size and the mattress becomes a line)
- an optional cushioned headboard (slot "headboard_fabric": the owner names a fabric and the
  foam, cushion panel, staples, thread, needle, spray glue and the stitching service all come with it)

New column estimation_rules.only_if_slot: the rule counts only when the owner chose that slot.
service_rules.when_option may now be empty, meaning "any option of that slot".
Additive and safe to run twice. Everything runs in one transaction.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import db  # noqa: E402

BED = "FRN-004"

# (material_id, calc_basis, qty_factor, wastage_pct, slot, only_if_slot)
RULES = [
    # consumables, always
    ("MAT-569", "FIXED", 2, 0, None, None),  # cello tape
    ("MAT-568", "FIXED", 2, 0, None, None),  # masking tape
    ("MAT-561", "FIXED", 1, 0, None, None),  # sandpaper 120
    ("MAT-562", "FIXED", 1, 0, None, None),  # sandpaper 220
    ("MAT-541", "FIXED", 1, 0, None, None),  # dowel pins
    ("MAT-535", "FIXED", 1, 0, None, None),  # confirmat screws
    # mattress, only when the owner picks one
    ("MAT-528", "FIXED", 1, 0, "mattress", "mattress"),
    # cushioned headboard, only when the owner picks a fabric (about 3.5 ft tall, whole bed width)
    ("MAT-506", "WIDTH", 0.40, 10, "headboard_fabric", "headboard_fabric"),  # metres of fabric
    ("MAT-502", "WIDTH", 0.18, 5, None, "headboard_fabric"),  # 2 in foam sheets
    ("MAT-002", "WIDTH", 0.11, 8, None, "headboard_fabric"),  # cushion panel board
    ("MAT-518", "FIXED", 1, 0, None, "headboard_fabric"),  # staple pins
    ("MAT-516", "FIXED", 1, 0, None, "headboard_fabric"),  # thread
    ("MAT-517", "FIXED", 1, 0, None, "headboard_fabric"),  # needles
    ("MAT-523", "FIXED", 1, 0, None, "headboard_fabric"),  # spray adhesive
]

# (option_key, label, material_id, aliases)
SLOT_OPTIONS = {
    "mattress": [
        ("single_foam", "Foam mattress single", "MAT-525", "single mattress, single bed mattress"),
        ("double_foam", "Foam mattress double", "MAT-526", "double mattress, 4.5 ft mattress"),
        ("queen_foam", "Foam mattress queen", "MAT-527", "queen mattress, queen size mattress, 5 ft mattress"),
        ("king_foam", "Foam mattress king", "MAT-528", "king mattress, king size mattress, foam mattress, mattress, 6 ft mattress"),
        ("spring_queen", "Spring mattress queen", "MAT-529", "spring mattress, queen spring mattress"),
        ("orthopaedic_king", "Orthopaedic mattress king", "MAT-530", "orthopedic mattress, ortho mattress, orthopaedic mattress"),
    ],
    "headboard_fabric": [
        ("velvet", "Velvet", "MAT-506", "velvet fabric, makhmal"),
        ("chenille", "Chenille", "MAT-507", "chenille fabric"),
        ("cotton_blend", "Cotton blend", "MAT-508", "cotton fabric, cotton"),
        ("jacquard", "Jacquard", "MAT-509", "jacquard fabric"),
        ("leatherette", "Leatherette", "MAT-510", "rexine, leather, leatherette fabric"),
        ("pu_leatherette", "Premium PU leatherette", "MAT-511", "pu leather, premium leatherette, premium pu"),
    ],
}

HEADBOARD_HEIGHT_FT = 3.5  # stitching is charged on width x this height


def main() -> None:
    with db.transaction() as conn:
        conn.execute("alter table estimation_rules add column if not exists only_if_slot varchar")

        # a service rule may say "any option of this slot" (when_option empty)
        for c in conn.execute("""
                select conname from pg_constraint
                where conrelid = 'public.service_rules'::regclass and contype = 'c'
                  and pg_get_constraintdef(oid) ilike '%when_slot%' and pg_get_constraintdef(oid) ilike '%when_option%'
                """).fetchall():
            conn.execute(f'alter table public.service_rules drop constraint "{c["conname"]}"')
        conn.execute("alter table public.service_rules drop constraint if exists service_rules_option_needs_slot")
        conn.execute("alter table public.service_rules add constraint service_rules_option_needs_slot "
                     "check (when_option is null or when_slot is not null)")

        for slot, options in SLOT_OPTIONS.items():
            seen: dict[str, str] = {}
            for key, label, material_id, aliases in options:
                for name in {key.replace("_", " "), label.lower(), *(a.strip().lower() for a in aliases.split(","))}:
                    if seen.get(name, key) != key:
                        raise RuntimeError(f"{slot}: '{name}' belongs to both {seen[name]} and {key}")
                    seen[name] = key
                conn.execute(
                    "insert into slot_options (slot, option_key, label, material_id, aliases) values (%s,%s,%s,%s,%s) "
                    "on conflict (slot, option_key) do update set label = excluded.label, "
                    "material_id = excluded.material_id, aliases = excluded.aliases",
                    (slot, key, label, material_id, aliases))

        have = {(r["material_id"], r["calc_basis"], r["slot"], r["only_if_slot"]) for r in conn.execute(
            "select material_id, calc_basis, slot, only_if_slot from estimation_rules where furniture_id = %s",
            (BED,)).fetchall()}
        n = conn.execute("select max(substring(rule_id from 5)::int) as n from estimation_rules").fetchone()["n"]
        added = 0
        for material_id, basis, factor, wastage, slot, only_if in RULES:
            if (material_id, basis, slot, only_if) in have:
                continue
            n += 1
            conn.execute(
                "insert into estimation_rules (rule_id, furniture_id, material_id, calc_basis, qty_factor, wastage_pct, "
                "slot, only_if_slot) values (%s,%s,%s,%s,%s,%s,%s,%s)",
                (f"RUL-{n:03d}", BED, material_id, basis, factor, wastage, slot, only_if))
            added += 1

        stitching = conn.execute("select service_id from services_catalog where name_en = 'Headboard Padding and Stitching'"
                                 ).fetchone()["service_id"]
        exists = conn.execute(
            "select 1 as x from service_rules where furniture_id = %s and service_id = %s and when_slot = 'headboard_fabric'",
            (BED, stitching)).fetchone()
        if not exists:
            m = conn.execute("select max(substring(rule_id from 5)::int) as n from service_rules").fetchone()["n"]
            conn.execute(
                "insert into service_rules (rule_id, furniture_id, service_id, calc_basis, qty_factor, when_slot, when_option) "
                "values (%s,%s,%s,'WIDTH',%s,'headboard_fabric',null)",
                (f"SVR-{m + 1:03d}", BED, stitching, HEADBOARD_HEIGHT_FT))

        # every option must be sold in the same unit as the rule's default material
        bad = conn.execute("""
            select r.rule_id, o.option_key from estimation_rules r
            join materials_catalog dm on dm.material_id = r.material_id
            join slot_options o on o.slot = r.slot
            join materials_catalog om on om.material_id = o.material_id
            where r.slot is not null and dm.unit <> om.unit""").fetchall()
        if bad:
            raise RuntimeError(f"Unit mismatch, nothing saved: {bad[:5]}")
    print(f"Added {added} bed rules. Slots now: mattress, headboard_fabric.")


if __name__ == "__main__":
    try:
        main()
    finally:
        db.close_pool()
