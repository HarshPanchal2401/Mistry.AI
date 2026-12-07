"""Adds missing materials (with supplier prices and stock) and a new services table.

    .venv\\Scripts\\python.exe data\\add_materials_services.py

Additive and safe to run twice: existing rows are never changed, except that Fevicol-style
search words are appended to a few adhesive aliases. Everything runs in one transaction.
Prices and stock are synthetic (seeded random, so the same every run).
"""

import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import db  # noqa: E402

# (name, unit, size, grade, category, aliases, coverage_sqft, base_rate_inr)
MATERIALS = [
    # --- upholstery ---
    ("HD Foam 32D (1in)", "sheet", "6ft x 3ft x 1in", "Density 32", "upholstery", "foam, gadda, hd foam, 1 inch foam", 18, 450),
    ("HD Foam 32D (2in)", "sheet", "6ft x 3ft x 2in", "Density 32", "upholstery", "foam, gadda, hd foam, 2 inch foam", 18, 900),
    ("HD Foam 40D (4in)", "sheet", "6ft x 3ft x 4in", "Density 40", "upholstery", "foam, gadda, sofa foam, 4 inch foam", 18, 2300),
    ("Rebonded Foam (3in)", "sheet", "6ft x 3ft x 3in", "Rebonded", "upholstery", "rebonded foam, chip foam, cheap foam", 18, 620),
    ("Polyester Wadding Fibre", "kg", "loose", "Standard", "upholstery", "wadding, fibre, rui, cushion filling", 1, 140),
    ("Velvet Upholstery Fabric (per metre)", "metre", "54in width", "Premium", "upholstery", "velvet, kapda, fabric, sofa fabric", 1, 320),
    ("Chenille Upholstery Fabric (per metre)", "metre", "54in width", "Standard", "upholstery", "chenille, kapda, fabric, sofa fabric", 1, 260),
    ("Cotton Blend Fabric (per metre)", "metre", "54in width", "Economy", "upholstery", "cotton, kapda, fabric", 1, 180),
    ("Jacquard Upholstery Fabric (per metre)", "metre", "54in width", "Premium", "upholstery", "jacquard, kapda, fabric, designer fabric", 1, 380),
    ("Leatherette / Rexine (per metre)", "metre", "54in width", "Standard", "upholstery", "rexine, leatherite, leatherette, artificial leather", 1, 290),
    ("Premium PU Leatherette (per metre)", "metre", "54in width", "Premium", "upholstery", "pu leather, leatherette, rexine premium", 1, 450),
    ("Genuine Leather (per sq ft)", "sqft", "hide", "Full grain", "upholstery", "leather, chamda, real leather", 1, 110),
    ("Jute Webbing (per metre)", "metre", "2in width", "Standard", "upholstery", "jute, webbing, patta, belt", 1, 18),
    ("Elastic Webbing (per metre)", "metre", "2in width", "Standard", "upholstery", "elastic, webbing, rubber belt", 1, 25),
    ("Zig-Zag Sofa Spring", "kg", "8 gauge wire", "Spring steel", "upholstery", "spring, s spring, sofa spring, zigzag", 1, 120),
    ("Upholstery Thread (cone)", "piece", "500g cone", "Nylon bonded", "upholstery", "thread, dhaga, nylon thread, stitching thread", 1, 180),
    ("Upholstery Needle Pack", "box", "assorted, pack of 12", "Steel", "upholstery", "needle, sui, curved needle, stitching needle", 1, 120),
    ("Staple Pins 13mm", "box", "13mm, 5000 pcs", "Galvanised", "upholstery", "staple, pin, stapler pin, tacker pin", 1, 220),
    ("Tufting Cover Buttons", "box", "pack of 100", "Standard", "upholstery", "button, tufting, diamond button, headboard button", 1, 250),
    ("Piping Cord (per metre)", "metre", "6mm", "Cotton", "upholstery", "piping, cord, rassi, border cord", 1, 8),
    ("Zipper (cushion, 36in)", "piece", "36in", "Nylon", "upholstery", "zip, zipper, chain", 1, 40),
    ("Velcro Tape (per metre)", "metre", "2in", "Standard", "upholstery", "velcro, hook loop", 1, 35),
    ("Fabric Spray Adhesive", "piece", "500ml can", "Standard", "upholstery", "spray glue, fabric glue, foam glue", 1, 380),
    ("Black Dust Cover Cloth (per metre)", "metre", "44in", "Standard", "upholstery", "dust cover, black cloth, bottom cloth", 1, 30),
    # --- mattress (bought-in) ---
    ("Foam Mattress Single (6ft x 3ft, 4in)", "piece", "6ft x 3ft x 4in", "HR foam", "mattress", "mattress, gadda, single mattress", 18, 3500),
    ("Foam Mattress Double (6ft x 4.5ft, 6in)", "piece", "6ft x 4.5ft x 6in", "HR foam", "mattress", "mattress, gadda, double mattress", 27, 6800),
    ("Foam Mattress Queen (6.25ft x 5ft, 6in)", "piece", "6.25ft x 5ft x 6in", "HR foam", "mattress", "mattress, gadda, queen mattress", 31.25, 8500),
    ("Foam Mattress King (6.25ft x 6ft, 6in)", "piece", "6.25ft x 6ft x 6in", "HR foam", "mattress", "mattress, gadda, king mattress", 37.5, 10500),
    ("Spring Mattress Queen (6.25ft x 5ft, 8in)", "piece", "6.25ft x 5ft x 8in", "Bonnell spring", "mattress", "spring mattress, queen mattress", 31.25, 12500),
    ("Orthopaedic Mattress King (6.25ft x 6ft, 8in)", "piece", "6.25ft x 6ft x 8in", "Orthopaedic", "mattress", "orthopedic mattress, king mattress", 37.5, 16500),
    ("Kids / Cradle Mattress (4ft x 2ft, 2in)", "piece", "4ft x 2ft x 2in", "Soft foam", "mattress", "kids mattress, cradle mattress, baby gadda", 8, 1800),
    # --- fasteners and brackets ---
    ("MS Wood Screw 1in", "box", "1in, 200 pcs", "Zinc plated", "fasteners", "screw, pench, wood screw", 1, 80),
    ("MS Wood Screw 1.5in", "box", "1.5in, 200 pcs", "Zinc plated", "fasteners", "screw, pench, wood screw", 1, 110),
    ("MS Wood Screw 2in", "box", "2in, 100 pcs", "Zinc plated", "fasteners", "screw, pench, wood screw", 1, 150),
    ("Confirmat Screw 7x50mm", "box", "7x50mm, 100 pcs", "Zinc plated", "fasteners", "confirmat, euro screw, cabinet screw", 1, 220),
    ("MS Wire Nails 1.5in", "kg", "1.5in", "Bright", "fasteners", "nail, keel, wire nail", 1, 85),
    ("Plastic Wall Plug 8mm", "box", "8mm, 100 pcs", "Nylon", "fasteners", "wall plug, rawl plug, gitti", 1, 90),
    ("Anchor Expansion Bolt 10mm", "piece", "10mm x 75mm", "Zinc plated", "fasteners", "anchor bolt, expansion bolt, fastener", 1, 18),
    ("Nut Bolt M6 Set", "box", "M6 x 40mm, 50 sets", "Zinc plated", "fasteners", "nut bolt, bolt, nut", 1, 350),
    ("Washer M6", "box", "M6, 200 pcs", "Zinc plated", "fasteners", "washer, flat washer", 1, 120),
    ("Wooden Dowel Pins 8mm", "box", "8x35mm, 100 pcs", "Hardwood", "fasteners", "dowel, wooden pin, joint pin", 1, 130),
    ("Corner Bracket MS 3in", "pair", "3in", "Powder coated", "fasteners", "corner bracket, angle, kona", 1, 28),
    ("L-Angle Bracket 4in", "pair", "4in", "Zinc plated", "fasteners", "l angle, angle bracket, l bracket", 1, 35),
    ("Flat Mending Plate 4in", "piece", "4in", "Zinc plated", "fasteners", "flat plate, mending plate, patti", 1, 9),
    ("Wardrobe Rod Flange", "pair", "19mm", "Chrome", "fasteners", "rod flange, rod holder, hanger socket", 1, 45),
    # --- feet and wheels ---
    ("Furniture Castor Wheel 2in with Lock", "set", "set of 4", "Nylon", "feet_wheels", "wheel, castor, pahiya, trolley wheel", 1, 220),
    ("Tapered Wooden Sofa Leg 6in", "set", "set of 4, 6in", "Rubber wood", "feet_wheels", "sofa leg, wooden leg, pagaa", 1, 650),
    ("SS Furniture Leg 8in", "set", "set of 4, 8in", "SS 304", "feet_wheels", "steel leg, ss leg, table leg", 1, 780),
    ("Adjustable Levelling Foot", "set", "set of 4", "Zinc and rubber", "feet_wheels", "leveller, foot, adjustable leg", 1, 90),
    ("Felt Furniture Pads", "box", "pack of 100", "Felt", "feet_wheels", "felt pad, glide, floor protector", 1, 60),
    ("Rubber Stopper Pads", "box", "pack of 50", "Rubber", "feet_wheels", "rubber pad, stopper, anti skid", 1, 80),
    # --- metal frames ---
    ("MS Square Pipe 25x25mm", "rft", "25x25x1.2mm", "MS", "metal", "square pipe, ms pipe, frame pipe", 1, 22),
    ("MS Square Pipe 40x40mm", "rft", "40x40x1.5mm", "MS", "metal", "square pipe, ms pipe, frame pipe", 1, 38),
    ("SS 304 Round Pipe 1in", "rft", "25mm", "SS 304", "metal", "steel pipe, ss pipe, round pipe", 1, 95),
    ("MS Flat 25x3mm", "rft", "25x3mm", "MS", "metal", "flat, patti, ms flat", 1, 14),
    ("MS Angle 25x25mm", "rft", "25x25x3mm", "MS", "metal", "angle, ms angle, l angle", 1, 18),
    ("GI Sheet 20G", "sheet", "8ft x 4ft", "GI", "metal", "gi sheet, tin sheet, pattra", 32, 4300),
    ("Welding Rod 3.15mm", "box", "3.15mm, 5kg", "Mild steel", "metal", "welding rod, electrode", 1, 520),
    # --- finishing ---
    ("Wood Putty", "kg", "paste", "Standard", "finishing", "putty, wood filler, lakdi putty", 1, 140),
    ("Wood Primer", "litre", "1 litre", "PU base", "finishing", "primer, wood primer, undercoat", 1, 260),
    ("Sandpaper 120 Grit (pack of 10)", "box", "9in x 11in", "Aluminium oxide", "finishing", "sandpaper, regmal, 120 grit", 1, 150),
    ("Sandpaper 220 Grit (pack of 10)", "box", "9in x 11in", "Aluminium oxide", "finishing", "sandpaper, regmal, 220 grit", 1, 170),
    ("PU Clear Gloss Lacquer", "litre", "1 litre", "Premium", "finishing", "pu, lacquer, pu polish, clear coat", 1, 750),
    ("Duco Paint", "litre", "1 litre", "Standard", "finishing", "duco, nc paint, colour paint, rang", 1, 520),
    ("Lacquer Thinner", "litre", "1 litre", "Standard", "finishing", "thinner, solvent", 1, 120),
    ("Wood Varnish", "litre", "1 litre", "Standard", "finishing", "varnish, polish, vanish", 1, 380),
    ("Paint Brush 2in", "piece", "2in", "Bristle", "finishing", "brush, paint brush, brush 2 inch", 1, 60),
    # --- tapes and packing ---
    ("Masking Tape 1in", "piece", "1in x 20m", "Paper", "tapes_packing", "masking tape, paper tape, tape", 1, 35),
    ("Cello Tape 2in (BOPP)", "piece", "2in x 65m", "BOPP", "tapes_packing", "cello tape, tape, packing tape", 1, 40),
    ("Double-Sided Foam Tape", "piece", "1in x 5m", "Foam", "tapes_packing", "double tape, foam tape, chipku tape", 1, 55),
    ("Bubble Wrap Roll", "piece", "50m roll", "Standard", "tapes_packing", "bubble wrap, packing roll", 1, 950),
    ("Stretch Film Roll", "piece", "500mm roll", "Standard", "tapes_packing", "stretch film, wrapping film, plastic wrap", 1, 380),
    ("Corner Guards (pack of 100)", "box", "pack of 100", "Cardboard", "tapes_packing", "corner guard, edge guard, packing corner", 1, 420),
    # --- glass and mirror ---
    ("Plain Mirror 5mm (per sq ft)", "sqft", "5mm", "Silver", "glass_mirror", "mirror, aaina, kaanch, aina", 1, 90),
    ("Clear Glass 5mm (per sq ft)", "sqft", "5mm", "Float", "glass_mirror", "glass, kaanch, clear glass", 1, 65),
    ("Clear Glass 8mm (per sq ft)", "sqft", "8mm", "Float", "glass_mirror", "glass, kaanch, clear glass 8mm", 1, 95),
    ("Toughened Glass 10mm (per sq ft)", "sqft", "10mm", "Toughened", "glass_mirror", "toughened glass, tempered glass, kaanch", 1, 160),
    ("Frosted Glass 5mm (per sq ft)", "sqft", "5mm", "Frosted", "glass_mirror", "frosted glass, matte glass, kaanch", 1, 90),
    ("Acrylic Sheet 3mm Clear", "sheet", "8ft x 4ft x 3mm", "Cast acrylic", "glass_mirror", "acrylic, perspex, plastic glass", 32, 4500),
    # --- stone and sanitary ---
    ("Black Granite Slab (per sq ft)", "sqft", "20mm", "Polished", "stone", "granite, kitchen platform, black granite", 1, 160),
    ("Quartz Slab (per sq ft)", "sqft", "20mm", "Engineered", "stone", "quartz, counter top, kitchen top", 1, 420),
    ("Makrana Marble (per sq ft)", "sqft", "18mm", "Polished", "stone", "marble, makrana, white marble", 1, 280),
    ("Kadappa Stone (per sq ft)", "sqft", "18mm", "Polished", "stone", "kadappa, kadapa, black stone", 1, 85),
    ("SS Kitchen Sink 24x18 (single bowl)", "piece", "24in x 18in", "SS 304", "stone", "sink, kitchen sink, steel sink", 1, 4200),
    ("Kitchen Sink Mixer Tap", "piece", "single lever", "Chrome", "stone", "tap, mixer tap, nal, sink tap", 1, 1800),
    # --- solid wood ---
    ("Rubber Wood Plank 1in x 6in", "rft", "1in x 6in", "Seasoned", "solid_wood", "rubber wood, lakdi, plank", 1, 85),
    ("Sal Wood 3in x 2in", "rft", "3in x 2in", "Seasoned", "solid_wood", "sal, sal wood, frame wood, lakdi", 1, 240),
    ("Sheesham Plank 1in x 6in", "rft", "1in x 6in", "Seasoned", "solid_wood", "sheesham, shisham, rosewood", 1, 190),
    ("Mango Wood Plank 1in x 6in", "rft", "1in x 6in", "Seasoned", "solid_wood", "mango wood, aam ki lakdi, plank", 1, 120),
    # --- special mechanisms ---
    ("Wall Bed Mechanism (Queen)", "set", "queen size", "Heavy duty", "mechanism", "wall bed, murphy bed, foldable bed", 1, 18500),
    ("Folding Table Bracket", "pair", "12in", "MS powder coated", "mechanism", "folding bracket, fold table, wall table", 1, 450),
    ("Extendable Table Slide", "set", "set of 2, 48in", "Aluminium", "mechanism", "extendable table, table slide, dining slide", 1, 2800),
    ("Swing Hook and Chain Set", "set", "2 hooks, 5ft chain", "Heavy duty", "mechanism", "swing chain, jhula chain, swing hook", 1, 1800),
    ("TV Wall Bracket Swivel (32-55in)", "piece", "32-55in", "MS", "mechanism", "tv bracket, tv stand, wall mount", 1, 1100),
    ("Mirror Clips", "set", "set of 4", "Chrome", "mechanism", "mirror clip, mirror holder", 1, 90),
    ("Hydraulic Door Closer", "piece", "standard", "Aluminium", "mechanism", "door closer, auto closer", 1, 380),
    ("Locker Cam Lock", "piece", "standard", "Zinc", "mechanism", "locker lock, cam lock, almirah lock", 1, 160),
    # --- boards and small accessories ---
    ("Cork Board Sheet (3ft x 2ft, 12mm)", "piece", "3ft x 2ft x 12mm", "Natural cork", "misc", "cork, pin board, notice board", 6, 480),
    ("Acoustic Felt Panel (8ft x 4ft)", "sheet", "8ft x 4ft x 12mm", "Polyester felt", "misc", "acoustic panel, felt panel, sound panel", 32, 2200),
    ("Whiteboard (4ft x 3ft)", "piece", "4ft x 3ft", "Magnetic", "misc", "whiteboard, marker board", 12, 1400),
    ("Wall Hooks (pack of 6)", "box", "pack of 6", "SS", "misc", "hook, wall hook, kila", 1, 120),
    ("Wooden Key Holder", "piece", "8 hooks", "Rubber wood", "misc", "key holder, chaabi stand, key hook", 1, 250),
    ("SS Towel Rail 24in", "piece", "24in", "SS 304", "misc", "towel rod, towel rail, towel holder", 1, 450),
]

# Which suppliers stock which category (first supplier is always in stock, so a quote can always be priced).
SUPPLIERS_FOR = {
    "upholstery": ["SUP-002", "SUP-003", "SUP-006"],
    "mattress": ["SUP-003", "SUP-002", "SUP-006"],
    "fasteners": ["SUP-002", "SUP-003", "SUP-005"],
    "feet_wheels": ["SUP-003", "SUP-002", "SUP-005"],
    "metal": ["SUP-005", "SUP-003"],
    "finishing": ["SUP-001", "SUP-002", "SUP-006"],
    "tapes_packing": ["SUP-002", "SUP-003", "SUP-005"],
    "glass_mirror": ["SUP-006", "SUP-005"],
    "stone": ["SUP-004", "SUP-001"],
    "solid_wood": ["SUP-004", "SUP-001", "SUP-003"],
    "mechanism": ["SUP-005", "SUP-002"],
    "misc": ["SUP-002", "SUP-006", "SUP-003"],
}
LOCATION = {
    "upholstery": "Upholstery Store", "mattress": "Upholstery Store", "fasteners": "Hardware Bins",
    "feet_wheels": "Hardware Bins", "metal": "Metal Yard", "finishing": "Paint Room",
    "tapes_packing": "Packing Shelf", "glass_mirror": "Glass Rack", "stone": "Stone Yard",
    "solid_wood": "Timber Yard", "mechanism": "Hardware Bins", "misc": "Main Workshop Rack C",
}
STOCK_RANGE = {"sheet": (6, 30), "piece": (8, 60), "pair": (5, 30), "set": (3, 20), "box": (5, 40),
               "kg": (10, 80), "rft": (40, 300), "metre": (30, 200), "sqft": (40, 300), "litre": (6, 40)}

# (name, category, unit, rate_inr, min_charge_inr, vendor, lead_days, aliases)
SERVICES = [
    ("POP False Ceiling (plain)", "pop", "sqft", 95, 3000, "POP contractor", 3, "pop ceiling, false ceiling, pop"),
    ("POP False Ceiling with Cove Light", "pop", "sqft", 140, 4000, "POP contractor", 4, "cove ceiling, pop cove, false ceiling design"),
    ("POP Cornice / Moulding", "pop", "rft", 70, 1500, "POP contractor", 2, "cornice, moulding, pop border"),
    ("POP Wall Design / Texture", "pop", "sqft", 120, 3000, "POP contractor", 3, "pop wall, wall design, texture"),
    ("PVC Ceiling Installation", "pvc", "sqft", 75, 2500, "PVC contractor", 2, "pvc ceiling, pvc false ceiling"),
    ("PVC Wall Panel Installation", "pvc", "sqft", 60, 2000, "PVC contractor", 2, "pvc panel, pvc wall panel"),
    ("PVC Louver / Fluted Panel Fitting", "pvc", "sqft", 80, 2500, "PVC contractor", 2, "pvc louver, fluted panel, louvers"),
    ("PVC Door and Frame Work", "pvc", "piece", 6500, 6500, "PVC contractor", 3, "pvc door, bathroom door, pvc frame"),
    ("Glass Cutting to Size", "glass", "sqft", 12, 150, "Glass shop", 1, "glass cutting, kaanch katai"),
    ("Glass Edge Polishing", "glass", "rft", 25, 150, "Glass shop", 1, "glass polish, edge polish"),
    ("Glass Drilling / Cutout", "glass", "piece", 120, 120, "Glass shop", 1, "glass hole, glass drilling, cutout"),
    ("Glass Toughening (outsourced)", "glass", "sqft", 55, 500, "Glass processing unit", 4, "toughening, tempering, tempered glass"),
    ("Mirror Fitting", "glass", "sqft", 40, 300, "Glass shop", 1, "mirror fitting, aaina fitting"),
    ("Sandblasting / Frosting", "glass", "sqft", 70, 400, "Glass shop", 2, "sandblast, frosting, glass design"),
    ("Back-Painted Glass Fitting", "glass", "sqft", 90, 800, "Glass shop", 2, "back painted glass, lacquered glass fitting"),
    ("CNC Cutting - Jali / Pattern", "cnc", "sqft", 85, 1000, "CNC workshop", 2, "cnc, jali cutting, pattern cutting"),
    ("CNC Carving - 3D Relief", "cnc", "sqft", 160, 2000, "CNC workshop", 3, "cnc carving, 3d carving, relief"),
    ("CNC Engraving - Nameplate", "cnc", "piece", 450, 450, "CNC workshop", 2, "nameplate, engraving, name plate"),
    ("Hand Carving (Mandir / Panel)", "carving", "sqft", 450, 3000, "Carving artisan", 7, "hand carving, mandir carving, nakkashi"),
    ("Wood Turning (Legs / Pillars)", "carving", "piece", 350, 350, "Turning workshop", 3, "wood turning, pillar, leg turning"),
    ("PU Polish", "finish", "sqft", 55, 1000, "Polish contractor", 3, "pu polish, polish, pu finish"),
    ("Duco Paint", "finish", "sqft", 48, 1000, "Polish contractor", 3, "duco, duco paint, colour paint"),
    ("Melamine Polish", "finish", "sqft", 38, 800, "Polish contractor", 2, "melamine, melamine polish"),
    ("Veneer Pressing", "finish", "sqft", 30, 600, "Press workshop", 2, "veneer pressing, veneer lagana"),
    ("Powder Coating", "metal", "sqft", 45, 500, "Powder coating unit", 3, "powder coating, powder coat, metal coating"),
    ("MS Frame Fabrication and Welding", "metal", "kg", 95, 1500, "Fabricator", 3, "welding, fabrication, ms frame, welder"),
    ("Sofa Upholstery Labour (per seat)", "upholstery", "piece", 2200, 2200, "Upholstery karigar", 4, "sofa labour, sofa work, upholstery"),
    ("Chair Re-upholstery", "upholstery", "piece", 650, 650, "Upholstery karigar", 2, "chair repair, chair reupholstery, chair cover"),
    ("Cushion / Pillow Stitching", "upholstery", "piece", 180, 180, "Upholstery karigar", 1, "cushion, pillow, takiya"),
    ("Headboard Padding and Stitching", "upholstery", "sqft", 140, 1500, "Upholstery karigar", 3, "headboard padding, headboard stitching, cushion panel"),
    ("Cane Weaving", "upholstery", "sqft", 220, 1000, "Cane artisan", 4, "cane weaving, cane work, bet"),
    ("Modular Kitchen Installation", "installation", "job", 15000, 15000, "Installation team", 2, "kitchen installation, kitchen fitting"),
    ("Wall Panelling Installation", "installation", "sqft", 45, 1500, "Installation team", 2, "panel fitting, wall panel installation"),
    ("On-site Fixing and Hanging (wardrobe / units)", "installation", "job", 3500, 3500, "Installation team", 1, "fixing, hanging, site fitting, installation"),
    ("Old Furniture Dismantling and Disposal", "installation", "job", 2500, 2500, "Labour team", 1, "dismantle, old furniture removal, tod fod"),
    ("LED Profile Wiring and Fitting", "installation", "rft", 60, 600, "Electrician", 1, "led wiring, profile light fitting, electrician"),
    ("Transport - Tempo (within city)", "transport", "job", 1800, 1800, "Tempo owner", 1, "tempo, transport, delivery"),
    ("Transport - Loading and Unloading", "transport", "job", 800, 800, "Labour team", 1, "loading, unloading, hamali"),
]

FEVICOL_UPDATES = ["Synthetic Wood Adhesive", "Fast-Setting Wood Adhesive", "Heatproof Contact Adhesive"]


def next_number(conn, table, column, prefix):
    row = conn.execute(
        f"select coalesce(max(substring({column} from %s)::int), 0) as n from {table} where {column} ~ %s",
        (len(prefix) + 2, f"^{prefix}-[0-9]+$")).fetchone()
    return row["n"]


def main() -> None:
    rng = random.Random(2026)
    with db.transaction() as conn:
        # 1. Allow the new units
        conn.execute("alter table materials_catalog drop constraint if exists materials_catalog_unit_check")
        conn.execute("alter table materials_catalog add constraint materials_catalog_unit_check check "
                     "(unit in ('sheet','rft','piece','pair','set','kg','box','metre','sqft','litre'))")

        # 2. New materials (skip any whose name already exists)
        existing = {r["name_en"].lower() for r in conn.execute("select name_en from materials_catalog").fetchall()}
        mat_n = next_number(conn, "materials_catalog", "material_id", "MAT")
        new_rows = []
        for name, unit, size, grade, cat, aliases, cov, rate in MATERIALS:
            if name.lower() in existing:
                continue
            mat_n += 1
            mid = f"MAT-{mat_n:03d}"
            conn.execute(
                "insert into materials_catalog (material_id, name_en, unit, size, grade, category, aliases, coverage_sqft) "
                "values (%s,%s,%s,%s,%s,%s,%s,%s)", (mid, name, unit, size, grade, cat, aliases, cov))
            new_rows.append((mid, unit, cat, rate))

        # 3. Supplier prices and stock for the new materials
        prc_n = next_number(conn, "supplier_prices", "price_id", "PRC")
        inv_n = next_number(conn, "inventory", "inventory_id", "INV")
        for mid, unit, cat, rate in new_rows:
            for i, sup in enumerate(SUPPLIERS_FOR[cat]):
                roll = rng.random()
                avail = "in_stock" if (i == 0 or roll < 0.78) else "limited" if roll < 0.90 else \
                        "not_available" if roll < 0.95 else "price_not_received"
                price = None if avail == "price_not_received" else round(rate * rng.uniform(0.92, 1.10))
                prc_n += 1
                conn.execute(
                    "insert into supplier_prices (price_id, supplier_id, material_id, rate_inr, availability, last_updated) "
                    "values (%s,%s,%s,%s,%s, now())", (f"PRC-{prc_n:03d}", sup, mid, price, avail))
            lo, hi = STOCK_RANGE[unit]
            reorder = max(1, round(hi * 0.2))
            stock = rng.randint(lo, hi)
            if rng.random() < 0.12:  # a few low-stock items for the procurement demo
                stock = rng.randint(0, reorder)
            inv_n += 1
            conn.execute(
                "insert into inventory (inventory_id, material_id, current_stock, reorder_level, unit, location) "
                "values (%s,%s,%s,%s,%s,%s)", (f"INV-{inv_n:03d}", mid, stock, reorder, unit, LOCATION[cat]))

        # 4. Brand search words on existing adhesives, so "Fevicol" is understood
        for name in FEVICOL_UPDATES:
            conn.execute(
                "update materials_catalog set aliases = coalesce(aliases || ', ', '') || 'fevicol, gum' "
                "where name_en = %s and coalesce(aliases, '') not ilike '%%fevicol%%'", (name,))

        # 5. Services table
        conn.execute("""
            create table if not exists public.services_catalog (
                service_id      varchar primary key,
                name_en         varchar not null unique,
                category        varchar not null,
                unit            varchar not null check (unit in ('sqft','rft','piece','job','kg')),
                rate_inr        numeric(10,2) not null check (rate_inr >= 0),
                min_charge_inr  numeric(10,2) not null default 0 check (min_charge_inr >= 0),
                vendor          varchar,
                lead_days       integer not null default 1,
                aliases         varchar,
                created_at      timestamptz not null default now(),
                updated_at      timestamptz
            )""")
        conn.execute("create index if not exists idx_services_category on public.services_catalog(category)")
        conn.execute("alter table public.services_catalog enable row level security")  # same as every other table
        srv_n = next_number(conn, "services_catalog", "service_id", "SRV")
        known = {r["name_en"].lower() for r in conn.execute("select name_en from services_catalog").fetchall()}
        added_services = 0
        for name, cat, unit, rate, min_charge, vendor, lead, aliases in SERVICES:
            if name.lower() in known:
                continue
            srv_n += 1
            conn.execute(
                "insert into services_catalog (service_id, name_en, category, unit, rate_inr, min_charge_inr, vendor, "
                "lead_days, aliases) values (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (f"SRV-{srv_n:03d}", name, cat, unit, rate, min_charge, vendor, lead, aliases))
            added_services += 1

    print(f"Added {len(new_rows)} materials, {added_services} services.")


if __name__ == "__main__":
    try:
        main()
    finally:
        db.close_pool()
