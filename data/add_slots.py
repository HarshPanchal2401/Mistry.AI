"""Step 1 of the real-world estimation design: choosable slots.

    .venv\\Scripts\\python.exe data\\add_slots.py

A rule can name a "slot" (for example body_board or finish_sheet). The rule keeps its default
material, and slot_options lists the materials the owner can pick instead. Quantities for the
default are unchanged. Additive and safe to run twice. Everything runs in one transaction.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import db  # noqa: E402

# (option_key, label, material_id, aliases). Aliases must be unique inside a slot.
BOARDS = [
    ("marine_18", "Marine plywood 18mm", "MAT-001", "marine 18, 18mm marine ply"),
    ("marine_12", "Marine plywood 12mm", "MAT-019", "marine 12, 12mm marine ply"),
    ("commercial_18", "Commercial plywood 18mm", "MAT-022", "commercial 18, 18mm commercial ply"),
    ("commercial_12", "Commercial plywood 12mm", "MAT-002", "commercial 12, 12mm commercial ply"),
    ("hdhmr_18", "HDHMR board 18mm", "MAT-005", "hdhmr 18, 18mm hdhmr"),
    ("hdhmr_12", "HDHMR board 12mm", "MAT-031", "hdhmr 12, 12mm hdhmr"),
    ("mdf_18", "MDF board 18mm", "MAT-033", "mdf 18, 18mm mdf"),
    ("mdf_12", "MDF board 12mm", "MAT-034", "mdf 12, 12mm mdf"),
    ("blockboard_19", "BWP blockboard 19mm", "MAT-165", "blockboard, block board"),
]
BACK_BOARDS = [
    ("backing_6", "Backing plywood 6mm", "MAT-003", "backing ply, back ply"),
    ("marine_6", "Marine plywood 6mm", "MAT-020", "marine 6, 6mm marine ply"),
    ("commercial_9", "Commercial plywood 9mm", "MAT-023", "commercial 9, 9mm commercial ply"),
    ("commercial_4", "Commercial plywood 4mm", "MAT-024", "commercial 4, 4mm commercial ply"),
    ("mdf_6", "MDF board 6mm", "MAT-035", "mdf 6, 6mm mdf"),
    ("hdhmr_8", "HDHMR board 8mm", "MAT-032", "hdhmr 8, 8mm hdhmr"),
]
VENEERS = [
    ("veneer_teak", "Natural Teak Veneer", "MAT-009", "teak veneer, teak"),
    ("veneer_white_oak", "Natural White Oak Veneer", "MAT-057", "white oak veneer, white oak"),
    ("veneer_walnut", "Natural Walnut Veneer", "MAT-056", "walnut veneer, walnut"),
    ("veneer_eucalyptus", "Smoked Eucalyptus Veneer", "MAT-058", "eucalyptus veneer, smoked eucalyptus"),
    ("veneer_recon", "Recon Engineered Veneer", "MAT-059", "recon veneer, engineered veneer"),
    ("fluted_veneer", "Fluted Veneer Sheet", "MAT-156", "fluted veneer, fluted panel"),
]
FINISHES = [
    ("matte_laminate", "Matte Laminate", "MAT-006", "matte, matte finish"),
    ("high_gloss_acrylic", "High-Gloss Acrylic", "MAT-186", "gloss acrylic, glossy acrylic, high gloss"),  # priced acrylic
    ("suede_laminate", "Suede Finish Laminate", "MAT-046", "suede, suede finish"),
    ("woodgrain_laminate", "Textured Woodgrain Laminate", "MAT-047", "woodgrain, wood grain laminate"),
    ("textured_oak", "Textured Oak Laminate", "MAT-171", "oak laminate"),
    ("matte_acrylic", "Anti-Scratch Matte Acrylic", "MAT-049", "matte acrylic"),
    ("hpl_matte", "Matte HPL Sunmica", "MAT-176", "sunmica, matte sunmica, hpl matte"),
    ("hpl_gloss", "High-Gloss HPL", "MAT-048", "gloss hpl, high gloss sunmica"),
    ("metallic_laminate", "Metallic Brushed Laminate", "MAT-050", "metallic, brushed metallic"),
    ("anti_fingerprint", "Anti-Fingerprint Matte", "MAT-166", "anti fingerprint, afp"),
] + VENEERS
HANDLES = [
    ("profile_handle", "SS-304 Profile Handle", "MAT-017", "profile handle, steel handle, ss handle"),
    ("d_pull_12", "Wardrobe D-Pull Handle 12 inch", "MAT-103", "d pull, d handle"),
    ("architectural_24", "Wardrobe Architectural Handle 24 inch", "MAT-104", "long handle, architectural handle"),
    ("round_knob", "Cabinet Knob Round", "MAT-105", "knob, round knob"),
]

SLOT_OPTIONS = {
    "body_board": BOARDS,
    "secondary_board": BOARDS,
    "back_board": BACK_BOARDS,
    "finish_sheet": FINISHES,
    "accent_sheet": VENEERS,
    "handle": HANDLES,
}

# rule_id -> slot (the rule's own material stays the default)
SLOT_OF_RULE = {
    **{r: "body_board" for r in ("RUL-001", "RUL-008", "RUL-015", "RUL-021", "RUL-026", "RUL-031")},
    **{r: "secondary_board" for r in ("RUL-009", "RUL-022")},
    **{r: "back_board" for r in ("RUL-002", "RUL-056")},
    **{r: "finish_sheet" for r in ("RUL-003", "RUL-010", "RUL-016", "RUL-023", "RUL-027", "RUL-032")},
    "RUL-017": "accent_sheet",
    **{r: "handle" for r in ("RUL-014", "RUL-030", "RUL-036")},
}


def main() -> None:
    with db.transaction() as conn:
        conn.execute("alter table estimation_rules add column if not exists slot varchar")
        conn.execute("""
            create table if not exists public.slot_options (
                slot        varchar not null,
                option_key  varchar not null,
                label       varchar not null,
                material_id varchar not null references materials_catalog(material_id),
                aliases     varchar,
                created_at  timestamptz not null default now(),
                primary key (slot, option_key)
            )""")
        conn.execute("alter table public.slot_options enable row level security")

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

        for rule_id, slot in SLOT_OF_RULE.items():
            conn.execute("update estimation_rules set slot = %s where rule_id = %s", (slot, rule_id))

        # Every option must have the same unit as the default material of each rule using the slot
        bad = conn.execute("""
            select r.rule_id, r.slot, o.option_key, dm.unit as rule_unit, om.unit as option_unit
            from estimation_rules r
            join materials_catalog dm on dm.material_id = r.material_id
            join slot_options o on o.slot = r.slot
            join materials_catalog om on om.material_id = o.material_id
            where r.slot is not null and dm.unit <> om.unit""").fetchall()
        if bad:
            raise RuntimeError(f"Unit mismatch, nothing saved: {bad[:5]}")

        counts = conn.execute("select slot, count(*) n from slot_options group by 1 order by 1").fetchall()
        tagged = conn.execute("select count(*) n from estimation_rules where slot is not null").fetchone()["n"]

    print(f"Tagged {tagged} rules with slots. Options per slot: " + ", ".join(f"{c['slot']}={c['n']}" for c in counts))


if __name__ == "__main__":
    try:
        main()
    finally:
        db.close_pool()
