"""Step 4b: drafted rules for the rest of the furniture list (saved as DRAFT, owner approves later).

    .venv\\Scripts\\python.exe data\\draft_furniture_rules.py

Each furniture type is built from an archetype (a template of materials per sq ft / per ft of width / fixed
count, copied from the real wardrobe, TV unit, study table and bed rules) plus a few type-specific parts and
services. Variants from the owner's list (L-shape sofa, 6-seater table ...) are aliases of the base type.

Everything saved here is status 'draft': the engine ignores drafted rules and refuses to quote a drafted type
until the owner approves it (tools/rules.py). The numbers are estimates for the owner to correct.
Safe to run twice: drafts are rebuilt, approved types are never touched. One transaction.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import db  # noqa: E402

FIX = "On-site Fixing and Hanging (wardrobe / units)"


def R(material, basis, factor, wastage=0, slot=None, only_if=None):
    return (material, basis, factor, wastage, slot, only_if)


# ---------- shared pieces ----------
def consumables():
    return [R("MAT-569", "FIXED", 1), R("MAT-568", "FIXED", 1), R("MAT-562", "FIXED", 1)]  # tapes, sandpaper


def carcass(body=0.085, back=0.032, lam=0.048, liner=0.055, edge=0.04, glue=0.12, screw=0.05):
    rules = [R("MAT-001", "FRONT_AREA", body, 10, "body_board"),
             R("MAT-003", "FRONT_AREA", back, 8, "back_board"),
             R("MAT-006", "FRONT_AREA", lam, 10, "finish_sheet")]
    if liner:
        rules.append(R("MAT-008", "FRONT_AREA", liner, 8))
    return rules + [R("MAT-010", "FRONT_AREA", edge, 5), R("MAT-015", "FRONT_AREA", glue, 5),
                    R("MAT-141", "FRONT_AREA", screw, 5)]


def doors(hinges_per_ft=2.0, handles_per_ft=0.5):
    rules = [R("MAT-011", "WIDTH", hinges_per_ft)]
    if handles_per_ft:
        rules.append(R("MAT-017", "WIDTH", handles_per_ft, 0, "handle"))
    return rules


def drawers(n):
    return [R("MAT-002", "FRONT_AREA", 0.045, 8, "secondary_board"), R("MAT-012", "FIXED", n),
            R("MAT-017", "FIXED", n, 0, "handle")]


def table(legs_rft=10, rails_per_ft=3, top=0.045):
    return [R("MAT-001", "TOP_AREA", top, 10, "body_board"), R("MAT-006", "TOP_AREA", 0.04, 10, "finish_sheet"),
            R("MAT-010", "TOP_AREA", 0.05, 5), R("MAT-015", "TOP_AREA", 0.06, 5), R("MAT-141", "TOP_AREA", 0.02, 5),
            R("MAT-587", "FIXED", legs_rft, 8), R("MAT-587", "WIDTH", rails_per_ft, 8),
            R("MAT-018", "FIXED", 0.5, 5), R("MAT-549", "FIXED", 1)]


def upholstery(foam_seat="MAT-503", foam_seat_f=0.06, foam_back_f=0.05, fabric_f=0.45, springs=0.0, legs="MAT-547"):
    rules = [R("MAT-136", "TOP_AREA", 1.2, 8), R("MAT-002", "TOP_AREA", 0.04, 8),
             R(foam_seat, "TOP_AREA", foam_seat_f, 5)] + ([R("MAT-502", "TOP_AREA", foam_back_f, 5)] if foam_back_f else []) + [
             R("MAT-506", "TOP_AREA", fabric_f, 10, "upholstery_fabric"), R("MAT-505", "TOP_AREA", 0.03, 5),
             R("MAT-513", "TOP_AREA", 0.4, 5), R("MAT-518", "FIXED", 1), R("MAT-516", "FIXED", 1),
             R("MAT-517", "FIXED", 1), R("MAT-523", "FIXED", 1), R(legs, "FIXED", 1)]
    if springs:
        rules.append(R("MAT-515", "TOP_AREA", springs, 5))
    return rules


def small_seat(fabric_f=0.5):  # chair, pouf, stool
    return [R("MAT-136", "TOP_AREA", 1.5, 8), R("MAT-002", "TOP_AREA", 0.06, 8), R("MAT-501", "TOP_AREA", 0.13, 5),
            R("MAT-506", "TOP_AREA", fabric_f, 10, "upholstery_fabric"), R("MAT-518", "FIXED", 1),
            R("MAT-523", "FIXED", 1), R("MAT-547", "FIXED", 1), R("MAT-015", "FIXED", 0.2)]


def panel(face=0.032, base=0.032, glue=0.08):
    return [R("MAT-002", "FRONT_AREA", base, 8, "secondary_board"), R("MAT-006", "FRONT_AREA", face, 10, "finish_sheet"),
            R("MAT-015", "FRONT_AREA", glue, 5), R("MAT-144", "FIXED", 1), R("MAT-141", "FRONT_AREA", 0.02, 5)]


def counter():
    return [R("MAT-001", "FRONT_AREA", 0.09, 10, "body_board"), R("MAT-003", "FRONT_AREA", 0.03, 8, "back_board"),
            R("MAT-006", "FRONT_AREA", 0.05, 10, "finish_sheet"), R("MAT-008", "FRONT_AREA", 0.05, 8),
            R("MAT-010", "FRONT_AREA", 0.045, 5), R("MAT-015", "FRONT_AREA", 0.12, 5), R("MAT-141", "FRONT_AREA", 0.05, 5),
            R("MAT-001", "TOP_AREA", 0.034, 10), R("MAT-006", "TOP_AREA", 0.034, 10),  # laminated counter top
            R("MAT-011", "WIDTH", 1.5), R("MAT-017", "WIDTH", 0.5, 0, "handle"), R("MAT-012", "FIXED", 2),
            R("MAT-580", "TOP_AREA", 1.0, 5, "stone_top", "stone_top")]  # optional stone top


# ---------- the furniture types ----------
# name, aliases, required dims, labour Rs/sqft, sample size, rules, services, note
# services: (service name, calc_basis, qty_factor, when_slot, when_option); AREA = labour area of the item
T = []


def add(name, aliases, dims, labour, sample, rules, services=(), note=""):
    T.append(dict(name=name, aliases=aliases, dims=dims, labour=labour, sample=sample, rules=rules,
                  services=list(services), note=note))


FIXING = [(FIX, "FIXED", 1, None, None)]

add("Kitchen Base Cabinets", "base cabinet, base cabinets, kitchen base unit, drawer unit base, corner unit, sink unit, hob unit",
    "width_ft,height_ft", 450, dict(width_ft=6, height_ft=3),
    carcass(0.09) + doors(1.0) + [R("MAT-013", "WIDTH", 0.5), R("MAT-128", "WIDTH", 1.0, 5)] + consumables(),
    note="One run of base units. For a whole kitchen use Modular Kitchen (includes installation).")
add("Kitchen Wall Cabinets", "wall cabinet, wall cabinets, overhead cabinet, shutter cabinet, lift-up cabinet, glass wall cabinet, open wall cabinet",
    "width_ft,height_ft", 420, dict(width_ft=6, height_ft=2.5), carcass() + doors(2.0) + consumables(),
    note="One run of wall units.")
add("Kitchen Tall Unit", "tall unit, tall kitchen unit, appliance tower, fridge unit, pantry tower",
    "width_ft,height_ft", 450, dict(width_ft=2, height_ft=7),
    carcass(0.09) + doors(3.0) + [R("MAT-123", "FIXED", 1)] + consumables(), note="Includes one 6-tier pantry pull-out.")
add("Crockery Unit", "crockery cabinet, crockery unit, dining cabinet",
    "width_ft,height_ft", 420, dict(width_ft=4, height_ft=6),
    carcass() + doors(2.0) + [R("MAT-576", "FRONT_AREA", 0.35, 10), R("MAT-080", "WIDTH", 1.0)] + consumables(),
    [(FIX, "FIXED", 1, None, None), ("Glass Cutting to Size", "AREA", 0.35, None, None)],
    note="Lower half solid shutters, upper half glass.")
add("Utility Cabinet", "laundry cabinet, utility storage, utility cabinet, under-stair storage, under stair storage, storage cabinet, storage cabinets, staff room storage, file storage, filing cabinet, medicine cabinet, pharmacy cabinet, pantry unit, office pantry, kids toy storage, toy storage",
    "width_ft,height_ft", 400, dict(width_ft=4, height_ft=6), carcass() + doors(2.0) + consumables(), FIXING)
add("Loft Storage", "loft, loft cabinet, loft storage, overhead loft",
    "width_ft,height_ft", 380, dict(width_ft=8, height_ft=2),
    carcass(0.08, liner=0) + doors(2.0) + consumables(), FIXING)
add("Bathroom Vanity", "vanity, bathroom vanity, basin cabinet, wash basin cabinet",
    "width_ft,height_ft", 480, dict(width_ft=3, height_ft=2.5),
    [R("MAT-038", "FRONT_AREA", 0.09, 10), R("MAT-006", "FRONT_AREA", 0.05, 10, "finish_sheet"),
     R("MAT-010", "FRONT_AREA", 0.045, 5), R("MAT-130", "FRONT_AREA", 0.1, 5), R("MAT-141", "FRONT_AREA", 0.05, 5),
     R("MAT-133", "FIXED", 1), R("MAT-011", "WIDTH", 1.5), R("MAT-017", "WIDTH", 0.5, 0, "handle")] + consumables(),
    FIXING, note="Water-resistant WPC foam board body. Basin, tap and plumbing not included.")
add("Entrance Console", "foyer unit, entrance console, console unit, foyer console, shoe console",
    "width_ft,height_ft,depth_ft", 420, dict(width_ft=4, height_ft=3, depth_ft=1.25),
    carcass(0.08) + drawers(2) + doors(1.0, 0) + consumables(), FIXING)
add("Locker Unit", "lockers, locker unit, wooden locker, staff locker, school locker",
    "width_ft,height_ft", 400, dict(width_ft=4, height_ft=6),
    carcass(0.095, liner=0) + doors(3.0, 0) + [R("MAT-597", "WIDTH", 1.0)] + consumables(), FIXING,
    note="About one locker per foot of width, each with a cam lock. Steel lockers are not covered.")
add("Bookshelf", "bookcase, book shelf, library rack, library racks, wall display rack, wall display racks, storage rack, storage racks, gondola shelving, back bar shelving, pharmacy rack, pharmacy racks, medicine rack, magazine rack, display rack",
    "width_ft,height_ft", 300, dict(width_ft=4, height_ft=6),
    carcass(0.075, liner=0, glue=0.1, screw=0.04) + consumables(), FIXING)
add("Kitchen Pull-out Rack", "spice rack, plate rack, bottle pull-out, bottle pullout, kitchen rack, pull out rack, kitchen pull-out",
    "width_ft,height_ft", 380, dict(width_ft=1, height_ft=2.5),
    [R("MAT-001", "FRONT_AREA", 0.07, 10, "body_board"), R("MAT-006", "FRONT_AREA", 0.04, 10, "finish_sheet"),
     R("MAT-010", "FRONT_AREA", 0.04, 5), R("MAT-015", "FRONT_AREA", 0.1, 5), R("MAT-141", "FRONT_AREA", 0.04, 5),
     R("MAT-120", "FIXED", 1, 0, "pullout")] + consumables(),
    note="Default fitting is the bottle pull-out. Say another pull-out to change it.")
add("Chest of Drawers", "drawer chest, chest drawers, chest of drawers, tallboy",
    "width_ft,height_ft,depth_ft", 420, dict(width_ft=3, height_ft=4, depth_ft=1.5),
    carcass(0.075, liner=0.04) + drawers(4) + consumables())
add("Bedside Table", "side table, bedside table, night stand, nightstand, patient bed side cabinet, bedside cabinet",
    "width_ft,height_ft,depth_ft", 420, dict(width_ft=1.5, height_ft=2, depth_ft=1.25),
    carcass(0.08, liner=0.04) + drawers(1) + consumables())
add("Pedestal Drawer Unit", "pedestal, pedestal drawer unit, drawer pedestal, mobile pedestal",
    "width_ft,height_ft,depth_ft", 420, dict(width_ft=1.5, height_ft=2, depth_ft=1.75),
    carcass(0.08, liner=0.04) + drawers(3) + [R("MAT-108", "FIXED", 1), R("MAT-546", "FIXED", 1)] + consumables(),
    note="Three drawers, central lock and castors.")
add("Dressing Table", "dresser, dressing table, vanity table, dressing unit, makeup table",
    "width_ft,height_ft,depth_ft", 430, dict(width_ft=3.5, height_ft=5, depth_ft=1.5),
    carcass(0.08, liner=0.04) + drawers(2) + [R("MAT-574", "WIDTH", 3.0, 5), R("MAT-595", "FIXED", 1)] + consumables(),
    [("Mirror Fitting", "WIDTH", 3.0, None, None)], note="Mirror about 3 ft tall across the full width.")
add("Showcase Cabinet", "display cabinet, showcase, glass showcase, jewellery showcase, crockery showcase, mobile shop display",
    "width_ft,height_ft", 450, dict(width_ft=4, height_ft=6),
    carcass(0.07, liner=0.04) + doors(2.0) + [R("MAT-576", "FRONT_AREA", 0.7, 10), R("MAT-080", "WIDTH", 1.0),
                                              R("MAT-145", "WIDTH", 1.0, 5), R("MAT-146", "FIXED", 1), R("MAT-148", "FIXED", 1)]
    + consumables(),
    [FIXING[0], ("Glass Cutting to Size", "AREA", 0.7, None, None), ("Glass Edge Polishing", "PERIMETER", 1.0, None, None)],
    note="Glass shutters over the full front with LED lighting.")
add("Dining Table", "dining table, 4 seater table, 6 seater table, 8 seater table, extendable dining table, foldable dining table, dining set table",
    "width_ft,depth_ft", 350, dict(width_ft=5, depth_ft=3), table(10, 3),
    note="Extendable or foldable: add the slide / bracket as an extra part.")
add("Centre Table", "coffee table, centre table, center table, tea table",
    "width_ft,depth_ft", 350, dict(width_ft=3.5, depth_ft=2), table(6, 2))
add("Conference Table", "office conference table, workstation, manager table, manager cabin table, doctor table, consultation table, teacher table, teachers table, lab table, lab workstation, classroom desk, office desk, writing table",
    "width_ft,depth_ft", 350, dict(width_ft=5, depth_ft=2.5),
    table(10, 3) + [R("MAT-002", "WIDTH", 0.05, 8), R("MAT-012", "FIXED", 1), R("MAT-017", "FIXED", 1, 0, "handle")],
    note="Includes a modesty panel and one drawer.")
add("Counter", "reception counter, cash counter, service counter, bar counter, bar unit, buffet counter, cafe counter, café counter, display counter, nurse station, nurse station counter, breakfast counter, mobile display counter",
    "width_ft,height_ft,depth_ft", 450, dict(width_ft=6, height_ft=3.5, depth_ft=2),
    counter() + consumables(), FIXING,
    note="Laminated top. Say 'stone top' choices (granite, quartz, marble) to add a stone top.")
add("Sofa", "sofa, 3 seater sofa, 2 seater sofa, l shape sofa, u shape sofa, recliner, chesterfield sofa, modular sofa, sofa cum bed, couch",
    "width_ft,depth_ft", 150, dict(width_ft=7, depth_ft=3), upholstery(springs=0.12),
    [("Sofa Upholstery Labour (per seat)", "WIDTH", 0.4, None, None)],
    note="Seats counted at one per 2.5 ft of width. L / U shapes: quote each arm as its own sofa.")
add("Diwan", "diwan, settee, diwan settee, divan seating",
    "width_ft,depth_ft", 150, dict(width_ft=6, depth_ft=3), upholstery(foam_seat_f=0.05),
    [("Sofa Upholstery Labour (per seat)", "WIDTH", 0.3, None, None)])
add("Bench Seating", "bench, bed end bench, bench at bed end, window seat, storage bench, waiting sofa, waiting area seating, lounge seating, restaurant booth, booth seating, prayer hall seating, hall bench, balcony seating",
    "width_ft,depth_ft", 150, dict(width_ft=5, depth_ft=1.75),
    upholstery(foam_seat="MAT-502", foam_seat_f=0.08, foam_back_f=0.0, fabric_f=0.4),
    [("Sofa Upholstery Labour (per seat)", "WIDTH", 0.3, None, None)],
    note="Padded bench or booth, one seat per 3 ft.")
add("Chair", "dining chair, dining chairs, chair, chairs, wooden chair, upholstered chair, office chair, chair re-upholstery, chair repair",
    "width_ft,depth_ft", 200, dict(width_ft=1.5, depth_ft=1.5), small_seat(),
    [("Chair Re-upholstery", "FIXED", 1, None, None)], note="Price is for one chair.")
add("Pouf and Stool", "pouf, ottoman, stool, stools, shoe stool, bar stool",
    "width_ft,depth_ft", 200, dict(width_ft=1.5, depth_ft=1.5), small_seat(0.45),
    [("Cushion / Pillow Stitching", "FIXED", 1, None, None)], note="Price is for one piece.")
add("Examination Couch", "examination couch, exam couch, patient couch, treatment couch",
    "width_ft,depth_ft", 250, dict(width_ft=6, depth_ft=2),
    [R("MAT-001", "TOP_AREA", 0.05, 10, "body_board"), R("MAT-136", "TOP_AREA", 1.0, 8), R("MAT-502", "TOP_AREA", 0.07, 5),
     R("MAT-510", "TOP_AREA", 0.45, 10, "upholstery_fabric"), R("MAT-518", "FIXED", 1), R("MAT-523", "FIXED", 1),
     R("MAT-548", "FIXED", 1), R("MAT-015", "FIXED", 0.3)] + consumables(),
    [("Sofa Upholstery Labour (per seat)", "FIXED", 1, None, None)], note="Leatherette top by default.")
add("Headboard Panel", "headboard, padded headboard, wooden headboard, wall panel headboard, mattress and headboard",
    "width_ft,height_ft", 300, dict(width_ft=6, height_ft=3.5),
    [R("MAT-001", "FRONT_AREA", 0.04, 10, "body_board"), R("MAT-006", "FRONT_AREA", 0.035, 10, "finish_sheet"),
     R("MAT-010", "FRONT_AREA", 0.03, 5), R("MAT-015", "FRONT_AREA", 0.08, 5), R("MAT-141", "FRONT_AREA", 0.03, 5),
     R("MAT-506", "WIDTH", 0.40, 10, "headboard_fabric", "headboard_fabric"),
     R("MAT-502", "WIDTH", 0.18, 5, None, "headboard_fabric"), R("MAT-518", "FIXED", 1, 0, None, "headboard_fabric"),
     R("MAT-516", "FIXED", 1, 0, None, "headboard_fabric"), R("MAT-517", "FIXED", 1, 0, None, "headboard_fabric"),
     R("MAT-523", "FIXED", 1, 0, None, "headboard_fabric"),
     R("MAT-528", "FIXED", 1, 0, "mattress", "mattress")] + consumables(),
    [("Headboard Padding and Stitching", "AREA", 1, "headboard_fabric", None)],
    note="Wooden panel by default. Name a headboard fabric to pad it; name a mattress to add one.")
add("Swing", "jhula, swing, balcony swing, indoor swing",
    "width_ft,depth_ft", 300, dict(width_ft=4, depth_ft=2),
    [R("MAT-588", "WIDTH", 6, 8), R("MAT-134", "FIXED", 8, 8), R("MAT-593", "FIXED", 1), R("MAT-502", "TOP_AREA", 0.1, 5),
     R("MAT-506", "TOP_AREA", 0.5, 10, "upholstery_fabric"), R("MAT-018", "FIXED", 0.5, 5), R("MAT-518", "FIXED", 1)] + consumables(),
    [("Wood Turning (Legs / Pillars)", "FIXED", 2, None, None)], note="Sheesham seat frame with chain set. Ceiling hook fixing not included.")
add("Wall Panelling", "wall panel, wall panelling, wooden panelling, fluted panelling, pu panelling, laminate panelling, panelling",
    "width_ft,height_ft", 150, dict(width_ft=10, height_ft=8), panel() + consumables(),
    [("Wall Panelling Installation", "AREA", 1, None, None)], note="Choose the finish (laminate, veneer, fluted) to change the face.")
add("Partition", "partition, jali partition, fluted partition, glass frame partition, cabin partition, opd partition, trial room, glass partition, wooden partition, screen",
    "width_ft,height_ft", 200, dict(width_ft=6, height_ft=7),
    [R("MAT-136", "FRONT_AREA", 0.8, 8), R("MAT-002", "FRONT_AREA", 0.032, 8, "secondary_board"),
     R("MAT-006", "FRONT_AREA", 0.064, 10, "finish_sheet"), R("MAT-015", "FRONT_AREA", 0.08, 5), R("MAT-141", "FRONT_AREA", 0.03, 5),
     R("MAT-010", "FRONT_AREA", 0.03, 5)] + consumables(),
    FIXING,
    note="Plain two-face panel on a timber frame. Jali, glass or fluted: add the service or part.")
add("Acoustic Panel", "acoustic panel, acoustic panels, sound panel, wall acoustic panel",
    "width_ft,height_ft", 150, dict(width_ft=8, height_ft=4),
    [R("MAT-034", "FRONT_AREA", 0.032, 8), R("MAT-599", "FRONT_AREA", 0.032, 10, "acoustic_face"),
     R("MAT-015", "FRONT_AREA", 0.06, 5), R("MAT-144", "FIXED", 1)] + consumables(),
    [("Wall Panelling Installation", "AREA", 1, None, None)])
add("Notice Board", "notice board, pin board, cork board, menu board frame, menu board",
    "width_ft,height_ft", 250, dict(width_ft=4, height_ft=3),
    [R("MAT-002", "FRONT_AREA", 0.032, 8), R("MAT-598", "FRONT_AREA", 0.1667, 5), R("MAT-134", "PERIMETER", 1.0, 8),
     R("MAT-015", "FRONT_AREA", 0.06, 5), R("MAT-018", "FIXED", 0.2, 5), R("MAT-537", "FIXED", 1)] + consumables())
add("Mirror Frame", "mirror frame, mirror, wall mirror, mirror with frame",
    "width_ft,height_ft", 250, dict(width_ft=2, height_ft=3),
    [R("MAT-574", "FRONT_AREA", 1.0, 5), R("MAT-134", "PERIMETER", 1.0, 8), R("MAT-003", "FRONT_AREA", 0.032, 8),
     R("MAT-595", "FIXED", 1), R("MAT-018", "FIXED", 0.2, 5), R("MAT-015", "FIXED", 0.1)] + consumables(),
    [("Mirror Fitting", "AREA", 1, None, None)])
add("Photo and Name Frame", "photo frame, frame, name plate, nameplate, name board, picture frame",
    "width_ft,height_ft", 300, dict(width_ft=1.5, height_ft=1),
    [R("MAT-134", "PERIMETER", 1.0, 8), R("MAT-575", "FRONT_AREA", 1.0, 5), R("MAT-003", "FRONT_AREA", 0.032, 8),
     R("MAT-018", "FIXED", 0.1, 5), R("MAT-015", "FIXED", 0.1)] + consumables(),
    note="Glass-front frame. For an engraved name plate add CNC Engraving - Nameplate.")
add("Wall Shelf", "wall shelf, floating shelf, wall shelves, key holder, key holder shelf, hooks and key holders",
    "width_ft,depth_ft", 300, dict(width_ft=3, depth_ft=0.8),
    [R("MAT-001", "TOP_AREA", 0.034, 10, "body_board"), R("MAT-006", "TOP_AREA", 0.034, 10, "finish_sheet"),
     R("MAT-010", "TOP_AREA", 0.05, 5), R("MAT-543", "FIXED", 2), R("MAT-537", "FIXED", 1),
     R("MAT-141", "FIXED", 0.1)] + consumables(), note="One shelf board with brackets.")
add("Small Wooden Box and Tray", "wooden tray, tray, donation box, planter box, plant stand, small box",
    "width_ft,height_ft", 300, dict(width_ft=1.5, height_ft=1),
    [R("MAT-002", "FRONT_AREA", 0.25, 10, "secondary_board"), R("MAT-006", "FRONT_AREA", 0.2, 10, "finish_sheet"),
     R("MAT-010", "FRONT_AREA", 0.2, 5), R("MAT-015", "FIXED", 0.2), R("MAT-018", "FIXED", 0.1, 5)] + consumables(),
    note="Small plywood box. For a donation box add the lock as an extra part.")
add("Mandir / Puja Unit", "mandir, puja unit, puja mandir, temple, temple woodwork, wall mandir, floor mandir, pooja unit",
    "width_ft,height_ft", 600, dict(width_ft=3, height_ft=5),
    carcass(0.09, liner=0.04) + doors(2.0, 0) + [R("MAT-009", "FRONT_AREA", 0.035, 10), R("MAT-016", "FRONT_AREA", 1.5, 8),
                                                 R("MAT-018", "FRONT_AREA", 0.05, 5), R("MAT-145", "WIDTH", 1.0, 5),
                                                 R("MAT-146", "FIXED", 1), R("MAT-148", "FIXED", 1)] + consumables(),
    FIXING + [("PU Polish", "AREA", 1, None, None)],
    note="Teak veneer front with beading and LED. Carving or CNC jali: add the service.")
add("Serving Trolley", "kitchen trolley, instrument trolley, serving trolley, utility trolley",
    "width_ft,depth_ft", 350, dict(width_ft=2.5, depth_ft=1.5),
    table(8, 2, 0.08) + [R("MAT-546", "FIXED", 1), R("MAT-002", "TOP_AREA", 0.035, 8)],
    note="Two-tier trolley on castors.")

# ---------- doors, ceilings, bed variants, kitchen/utility & outdoor additions ----------
add("Main Entrance Door", "main door, entrance door, wooden main door, veneer main door, teak door",
    "width_ft,height_ft", 450, dict(width_ft=3.5, height_ft=7),
    [R("MAT-030", "FRONT_AREA", 0.035, 5), R("MAT-009", "FRONT_AREA", 0.065, 10, "finish_sheet"),
     R("MAT-135", "PERIMETER", 1.0, 5), R("MAT-015", "FRONT_AREA", 0.1, 5), R("MAT-018", "FRONT_AREA", 0.05, 5),
     R("MAT-110", "FIXED", 2), R("MAT-111", "FIXED", 1), R("MAT-112", "FIXED", 2), R("MAT-113", "FIXED", 1),
     R("MAT-596", "FIXED", 1)] + consumables(),
    FIXING + [("PU Polish", "AREA", 1, None, None)],
    note="30mm flush door core with both-side veneer, mortise lock, heavy hinges and closer.")
add("Flush Door", "flush door, bedroom door, bathroom door, laminated door, internal door, wpc door",
    "width_ft,height_ft", 350, dict(width_ft=3, height_ft=7),
    [R("MAT-030", "FRONT_AREA", 0.035, 5), R("MAT-006", "FRONT_AREA", 0.065, 10, "finish_sheet"),
     R("MAT-135", "PERIMETER", 1.0, 5), R("MAT-015", "FRONT_AREA", 0.1, 5),
     R("MAT-110", "FIXED", 2), R("MAT-111", "FIXED", 1), R("MAT-112", "FIXED", 1), R("MAT-113", "FIXED", 1)] + consumables(),
    FIXING)
add("Door Frame (Chaukhat)", "door frame, chaukhat, wooden chaukhat, teak frame, door chowkhat",
    "width_ft,height_ft", 280, dict(width_ft=3.5, height_ft=7),
    [R("MAT-134", "PERIMETER", 1.0, 8), R("MAT-538", "FIXED", 8), R("MAT-559", "FIXED", 0.5),
     R("MAT-560", "FIXED", 0.5), R("MAT-018", "FIXED", 0.5), R("MAT-140", "FIXED", 0.5)] + consumables(),
    FIXING)
add("Sliding Door", "sliding door, pocket door, room sliding door, wooden sliding door, glass sliding door",
    "width_ft,height_ft", 420, dict(width_ft=4, height_ft=7),
    [R("MAT-030", "FRONT_AREA", 0.035, 5), R("MAT-006", "FRONT_AREA", 0.065, 10, "finish_sheet"),
     R("MAT-093", "FIXED", 1), R("MAT-106", "FIXED", 1), R("MAT-017", "FIXED", 2, 0, "handle"),
     R("MAT-015", "FRONT_AREA", 0.1, 5)] + consumables(),
    FIXING)
add("Safety Jali Door", "safety door, jali door, mesh door, main safety door, mosquito door",
    "width_ft,height_ft", 380, dict(width_ft=3.5, height_ft=7),
    [R("MAT-134", "PERIMETER", 1.0, 8), R("MAT-552", "PERIMETER", 1.2, 8), R("MAT-555", "FRONT_AREA", 1.0, 8),
     R("MAT-110", "FIXED", 2), R("MAT-111", "FIXED", 1), R("MAT-112", "FIXED", 1),
     R("MAT-534", "FIXED", 0.5), R("MAT-564", "FIXED", 1.0)] + consumables(),
    FIXING + [("MS Frame Fabrication and Welding", "AREA", 0.5, None, None)])
add("Window Frame and Louvers", "window frame, wooden window, louver shutter, wooden louvers, window shutter",
    "width_ft,height_ft", 400, dict(width_ft=4, height_ft=4),
    [R("MAT-134", "PERIMETER", 1.2, 8), R("MAT-587", "WIDTH", 3.0, 8), R("MAT-575", "FRONT_AREA", 0.6, 10),
     R("MAT-110", "FIXED", 2), R("MAT-112", "FIXED", 2), R("MAT-018", "FIXED", 0.5)] + consumables(),
    FIXING + [("Glass Cutting to Size", "AREA", 0.6, None, None)])
add("Curtain Pelmet / Box", "pelmet, curtain pelmet, curtain box, cove pelmet, window pelmet",
    "width_ft,height_ft", 280, dict(width_ft=8, height_ft=1),
    [R("MAT-001", "FRONT_AREA", 0.08, 10, "body_board"), R("MAT-006", "FRONT_AREA", 0.05, 10, "finish_sheet"),
     R("MAT-010", "FRONT_AREA", 0.05, 5), R("MAT-015", "FRONT_AREA", 0.1, 5), R("MAT-141", "FRONT_AREA", 0.05, 5),
     R("MAT-145", "WIDTH", 1.0, 5), R("MAT-146", "FIXED", 1)] + consumables(),
    FIXING + [("LED Profile Wiring and Fitting", "WIDTH", 1.0, None, None)])
add("False Ceiling", "false ceiling, pop ceiling, gypsum ceiling, wooden ceiling, pvc ceiling, ceiling work",
    "width_ft,depth_ft", 180, dict(width_ft=12, depth_ft=10),
    [R("MAT-136", "TOP_AREA", 1.1, 8), R("MAT-003", "TOP_AREA", 0.035, 8, "back_board"),
     R("MAT-006", "TOP_AREA", 0.035, 10, "finish_sheet"), R("MAT-142", "TOP_AREA", 0.02, 5),
     R("MAT-145", "WIDTH", 2.0, 5), R("MAT-146", "FIXED", 2), R("MAT-148", "FIXED", 1),
     R("MAT-560", "TOP_AREA", 0.05, 5)] + consumables(),
    [("POP False Ceiling with Cove Light", "AREA", 1.0, None, None),
     ("LED Profile Wiring and Fitting", "WIDTH", 2.0, None, None)])
add("Ceiling Rafters and Beams", "ceiling rafters, wooden rafters, ceiling beams, pergola ceiling, decorative beams",
    "width_ft,depth_ft", 250, dict(width_ft=10, depth_ft=8),
    [R("MAT-587", "TOP_AREA", 0.8, 8), R("MAT-001", "TOP_AREA", 0.035, 10, "body_board"),
     R("MAT-006", "TOP_AREA", 0.04, 10, "finish_sheet"), R("MAT-015", "TOP_AREA", 0.06, 5),
     R("MAT-141", "TOP_AREA", 0.03, 5), R("MAT-018", "TOP_AREA", 0.04, 5)] + consumables(),
    FIXING)
add("Wooden Staircase Cladding", "wooden staircase, stair cladding, staircase handrail, wooden railing, stair steps",
    "width_ft,depth_ft", 480, dict(width_ft=10, depth_ft=3.5),
    [R("MAT-588", "TOP_AREA", 1.2, 8), R("MAT-004", "TOP_AREA", 0.04, 8), R("MAT-587", "WIDTH", 2.0, 8),
     R("MAT-015", "TOP_AREA", 0.08, 5), R("MAT-141", "TOP_AREA", 0.03, 5),
     R("MAT-018", "TOP_AREA", 0.06, 5)] + consumables(),
    FIXING + [("PU Polish", "AREA", 1.0, None, None)])
add("Bunk Bed", "bunk bed, double decker bed, kids bunk bed, 2 tier bed",
    "width_ft,depth_ft", 450, dict(width_ft=3.5, depth_ft=6.25),
    [R("MAT-001", "TOP_AREA", 0.16, 10, "body_board"), R("MAT-002", "TOP_AREA", 0.08, 8, "secondary_board"),
     R("MAT-006", "TOP_AREA", 0.12, 10, "finish_sheet"), R("MAT-010", "TOP_AREA", 0.06, 5),
     R("MAT-015", "TOP_AREA", 0.15, 5), R("MAT-535", "FIXED", 2), R("MAT-541", "FIXED", 2),
     R("MAT-554", "FIXED", 14, 5), R("MAT-531", "FIXED", 2, 0, "mattress", "mattress")] + consumables(),
    FIXING)
add("Murphy Wall Bed", "murphy bed, wall bed, folding wall bed, fold down bed, hidden bed",
    "width_ft,depth_ft", 520, dict(width_ft=5.5, depth_ft=6.5),
    [R("MAT-001", "TOP_AREA", 0.12, 10, "body_board"), R("MAT-003", "TOP_AREA", 0.04, 8, "back_board"),
     R("MAT-006", "TOP_AREA", 0.08, 10, "finish_sheet"), R("MAT-590", "FIXED", 1),
     R("MAT-535", "FIXED", 2), R("MAT-538", "FIXED", 8), R("MAT-015", "TOP_AREA", 0.1, 5),
     R("MAT-527", "FIXED", 1, 0, "mattress", "mattress")] + consumables(),
    FIXING)
add("Kids Bed", "kids bed, baby crib, baby cot, toddler bed, child bed",
    "width_ft,depth_ft", 380, dict(width_ft=3, depth_ft=5),
    [R("MAT-002", "TOP_AREA", 0.09, 10, "body_board"), R("MAT-006", "TOP_AREA", 0.07, 10, "finish_sheet"),
     R("MAT-010", "TOP_AREA", 0.05, 5), R("MAT-015", "TOP_AREA", 0.1, 5), R("MAT-535", "FIXED", 1),
     R("MAT-541", "FIXED", 1), R("MAT-531", "FIXED", 1, 0, "mattress", "mattress")] + consumables())
add("Walk-in Closet", "walk in closet, walk-in wardrobe, open wardrobe, dressing closet, open closet",
    "width_ft,height_ft,depth_ft", 450, dict(width_ft=10, height_ft=8, depth_ft=2),
    carcass(0.09, liner=0.05) + drawers(4) + [R("MAT-114", "WIDTH", 1.0, 5), R("MAT-545", "FIXED", 2),
                                             R("MAT-145", "WIDTH", 1.0, 5), R("MAT-146", "FIXED", 1)] + consumables(),
    FIXING + [("LED Profile Wiring and Fitting", "WIDTH", 1.0, None, None)])
add("Kitchen Island", "kitchen island, island counter, breakfast island, center kitchen counter",
    "width_ft,height_ft,depth_ft", 520, dict(width_ft=6, height_ft=3, depth_ft=3),
    counter() + [R("MAT-013", "FIXED", 3)] + consumables(),
    [("Modular Kitchen Installation", "FIXED", 1, None, None)])
add("Bar Cabinet and Wine Rack", "bar cabinet, wine rack, home bar, liquor cabinet, wine unit",
    "width_ft,height_ft", 480, dict(width_ft=4, height_ft=6.5),
    carcass() + doors(2.0) + [R("MAT-576", "FRONT_AREA", 0.25, 10), R("MAT-145", "WIDTH", 1.0, 5),
                              R("MAT-146", "FIXED", 1)] + consumables(),
    FIXING + [("Glass Cutting to Size", "AREA", 0.25, None, None)])
add("Dining Set", "dining set, dining table with chairs, 4 seater dining set, 6 seater dining set",
    "width_ft,depth_ft", 450, dict(width_ft=5.5, depth_ft=3),
    table(14, 4, 0.06) + [R("MAT-586", "WIDTH", 4.0, 8), R("MAT-502", "TOP_AREA", 0.08, 5),
                          R("MAT-506", "TOP_AREA", 0.35, 10, "upholstery_fabric"), R("MAT-518", "FIXED", 1)],
    [("Wood Turning (Legs / Pillars)", "FIXED", 4, None, None)],
    note="Dining table plus matching upholstered chairs.")
add("Aquarium Stand", "aquarium stand, fish tank stand, aquarium cabinet",
    "width_ft,height_ft,depth_ft", 400, dict(width_ft=4, height_ft=3, depth_ft=1.5),
    [R("MAT-001", "FRONT_AREA", 0.08, 10, "body_board"), R("MAT-006", "FRONT_AREA", 0.06, 10, "finish_sheet"),
     R("MAT-552", "WIDTH", 6.0, 8), R("MAT-011", "FIXED", 4), R("MAT-015", "FRONT_AREA", 0.1, 5),
     R("MAT-141", "FIXED", 0.5)] + consumables(),
    [("MS Frame Fabrication and Welding", "WIDTH", 2.0, None, None)])
add("Pooja Chowki", "pooja chowki, puja chowki, wooden chowki, aasan, bajot",
    "width_ft,depth_ft", 400, dict(width_ft=2, depth_ft=1.5),
    [R("MAT-588", "TOP_AREA", 1.0, 8), R("MAT-001", "TOP_AREA", 0.05, 10, "body_board"),
     R("MAT-009", "TOP_AREA", 0.05, 10), R("MAT-015", "FIXED", 0.3), R("MAT-018", "FIXED", 0.2)] + consumables(),
    [("Wood Turning (Legs / Pillars)", "FIXED", 4, None, None)])
add("Magazine Stand", "magazine stand, newspaper stand, literature stand, brochure stand",
    "width_ft,height_ft", 320, dict(width_ft=2, height_ft=3.5),
    [R("MAT-002", "FRONT_AREA", 0.08, 10, "secondary_board"), R("MAT-006", "FRONT_AREA", 0.07, 10, "finish_sheet"),
     R("MAT-010", "FRONT_AREA", 0.06, 5), R("MAT-015", "FIXED", 0.3), R("MAT-534", "FIXED", 0.5)] + consumables())
add("Corner Stand", "corner stand, plant pedestal, flower stand, corner shelf stand",
    "width_ft,height_ft", 340, dict(width_ft=1.5, height_ft=4),
    [R("MAT-001", "FRONT_AREA", 0.08, 10, "body_board"), R("MAT-006", "FRONT_AREA", 0.07, 10, "finish_sheet"),
     R("MAT-010", "FRONT_AREA", 0.05, 5), R("MAT-015", "FIXED", 0.3), R("MAT-141", "FIXED", 0.5)] + consumables())
add("Ironing Board Cabinet", "ironing cabinet, wall ironing board, foldable ironing cabinet",
    "width_ft,height_ft", 420, dict(width_ft=1.5, height_ft=4.5),
    carcass(0.08, liner=0) + doors(2.0, 0) + [R("MAT-591", "FIXED", 1), R("MAT-508", "FIXED", 1.5)] + consumables(),
    FIXING)
add("Broom and Mop Tall Cabinet", "broom cabinet, mop cabinet, tall utility closet, cleaning cabinet",
    "width_ft,height_ft", 400, dict(width_ft=2, height_ft=7),
    carcass(0.09) + doors(2.5) + [R("MAT-601", "FIXED", 1)] + consumables(),
    FIXING)
add("Electrical MCB Cover Cabinet", "mcb box cover, meter box cabinet, db box cover, electrical panel cover",
    "width_ft,height_ft", 360, dict(width_ft=2, height_ft=2.5),
    [R("MAT-002", "FRONT_AREA", 0.09, 10, "secondary_board"), R("MAT-006", "FRONT_AREA", 0.08, 10, "finish_sheet"),
     R("MAT-011", "FIXED", 2), R("MAT-109", "FIXED", 1), R("MAT-015", "FIXED", 0.25),
     R("MAT-141", "FIXED", 0.25)] + consumables(),
    FIXING)
add("Office Cubicle Pod", "cubicle, office cubicle, workstation pod, office pod, modular workstation",
    "width_ft,height_ft,depth_ft", 420, dict(width_ft=5, height_ft=4, depth_ft=2.5),
    carcass(0.06, liner=0) + [R("MAT-042", "FRONT_AREA", 0.035, 8), R("MAT-012", "FIXED", 2),
                              R("MAT-597", "FIXED", 1), R("MAT-145", "WIDTH", 1.0, 5)] + consumables(),
    FIXING)
add("Salon Mirror Station", "salon station, parlour station, salon mirror unit, beauty parlour unit, barber station",
    "width_ft,height_ft", 460, dict(width_ft=3.5, height_ft=6.5),
    carcass(0.07) + drawers(2) + [R("MAT-574", "FRONT_AREA", 0.45, 10), R("MAT-145", "WIDTH", 1.5, 5),
                                  R("MAT-146", "FIXED", 1)] + consumables(),
    FIXING + [("Mirror Fitting", "AREA", 0.45, None, None)])
add("Retail Billing Kiosk", "billing kiosk, kiosk, mall kiosk, pos kiosk, retail kiosk",
    "width_ft,height_ft,depth_ft", 480, dict(width_ft=6, height_ft=3.5, depth_ft=2.5),
    counter() + [R("MAT-597", "FIXED", 2), R("MAT-145", "WIDTH", 1.5, 5), R("MAT-146", "FIXED", 1)] + consumables(),
    FIXING)
add("Balcony Wooden Decking", "wooden decking, balcony decking, terrace decking, wpc decking, outdoor flooring",
    "width_ft,depth_ft", 260, dict(width_ft=10, depth_ft=5),
    [R("MAT-038", "TOP_AREA", 0.04, 10), R("MAT-552", "TOP_AREA", 0.6, 8), R("MAT-538", "TOP_AREA", 0.3, 5),
     R("MAT-534", "TOP_AREA", 0.03, 5), R("MAT-566", "TOP_AREA", 0.04, 5)] + consumables(),
    FIXING)
add("Outdoor Pergola and Gazebo", "pergola, gazebo, wooden pergola, terrace pergola, garden gazebo",
    "width_ft,depth_ft", 380, dict(width_ft=10, depth_ft=8),
    [R("MAT-553", "TOP_AREA", 0.8, 8), R("MAT-038", "TOP_AREA", 0.035, 10), R("MAT-587", "TOP_AREA", 0.6, 8),
     R("MAT-538", "FIXED", 8), R("MAT-539", "FIXED", 2), R("MAT-566", "TOP_AREA", 0.04, 5)] + consumables(),
    FIXING + [("MS Frame Fabrication and Welding", "AREA", 0.5, None, None)])


# ---------- extra slot options ----------
FABRICS = [
    ("velvet", "Velvet", "MAT-506", "velvet fabric, makhmal"),
    ("chenille", "Chenille", "MAT-507", "chenille fabric"),
    ("cotton_blend", "Cotton blend", "MAT-508", "cotton fabric, cotton"),
    ("jacquard", "Jacquard", "MAT-509", "jacquard fabric"),
    ("leatherette", "Leatherette", "MAT-510", "rexine, leather, leatherette fabric"),
    ("pu_leatherette", "Premium PU leatherette", "MAT-511", "pu leather, premium leatherette, premium pu"),
]
SLOT_OPTIONS = {
    "upholstery_fabric": FABRICS,
    "acoustic_face": [
        ("felt", "Acoustic felt", "MAT-599", "felt, acoustic felt, felt panel"),
        ("slotted_mdf", "Slotted acoustic MDF", "MAT-042", "slotted mdf, slotted panel, acoustic mdf"),
    ],
    "stone_top": [
        ("black_granite", "Black granite", "MAT-580", "granite, black granite top"),
        ("quartz", "Quartz", "MAT-581", "quartz top, quartz slab"),
        ("makrana_marble", "Makrana marble", "MAT-582", "marble, marble top"),
        ("kadappa", "Kadappa stone", "MAT-583", "kadappa stone, kadappa top"),
    ],
    "pullout": [
        ("bottle_pullout", "Bottle pull-out 2-tier", "MAT-120", "bottle pull-out, bottle pullout, spice rack, spice pull-out"),
        ("magic_corner", "Magic corner organizer", "MAT-121", "magic corner, corner organizer"),
        ("carousel_corner", "Corner carousel tray", "MAT-122", "carousel, corner carousel, s carousel"),
        ("pantry_pullout", "Tall pantry pull-out", "MAT-123", "pantry pull-out, tall pantry"),
        ("under_sink", "Under-sink dustbin holder", "MAT-126", "dustbin holder, under sink pull-out, dustbin pull-out"),
    ],
}


def main() -> None:
    mats = {m["material_id"]: m for m in db.fetch_all("select material_id, name_en, unit from materials_catalog")}
    priced = {p["material_id"] for p in db.fetch_all(
        "select distinct material_id from supplier_prices where rate_inr is not null "
        "and availability in ('in_stock','limited')")}
    services = {s["name_en"]: s["service_id"] for s in db.fetch_all("select service_id, name_en from services_catalog")}

    # ---- checks before saving anything ----
    problems = []
    for t in T:
        for material, basis, factor, wastage, slot, only_if in t["rules"]:
            if material not in mats:
                problems.append(f"{t['name']}: unknown material {material}")
            elif material not in priced:
                problems.append(f"{t['name']}: no usable supplier price for {material} {mats[material]['name_en']}")
        for service, *_ in t["services"]:
            if service not in services:
                problems.append(f"{t['name']}: unknown service {service!r}")
        if len({r[0:2] + (r[4], r[5]) for r in t["rules"]}) != len(t["rules"]):
            problems.append(f"{t['name']}: the same part is listed twice with the same basis")
    for slot, options in SLOT_OPTIONS.items():
        seen = {}
        for key, label, material, aliases in options:
            for name in {key.replace("_", " "), label.lower(), *(a.strip().lower() for a in aliases.split(","))}:
                if seen.get(name, key) != key:
                    problems.append(f"slot {slot}: '{name}' belongs to both {seen[name]} and {key}")
                seen[name] = key
            if material not in priced:
                problems.append(f"slot {slot}: {material} has no usable price")
    existing = db.fetch_all("select furniture_id, name_en, aliases, status from furniture_types")
    keep = {e["name_en"] for e in existing if e["status"] == "approved"}
    taken = {}
    for e in existing:
        for a in [e["name_en"], *(e["aliases"] or "").split(",")]:
            if a.strip():
                taken.setdefault(a.strip().lower(), e["name_en"])
    mine = {}
    for t in T:
        if t["name"] in keep:
            continue
        for a in [t["name"], *t["aliases"].split(",")]:
            a = a.strip().lower()
            if a in mine and mine[a] != t["name"]:
                problems.append(f"alias '{a}' is used by both {mine[a]} and {t['name']}")
            owner = taken.get(a)
            if owner and owner != t["name"]:
                problems.append(f"alias '{a}' of {t['name']} already belongs to {owner}")
            mine[a] = t["name"]
    if problems:
        raise RuntimeError("Nothing saved. Fix these first:\n  " + "\n  ".join(problems))

    existing_by_name = {e["name_en"]: e for e in existing}
    saved = skipped = 0
    with db.transaction() as conn:
        conn.execute("alter table estimation_rules add column if not exists only_if_slot varchar")
        with conn.pipeline():
            for slot, options in SLOT_OPTIONS.items():
                for key, label, material, aliases in options:
                    conn.execute(
                        "insert into slot_options (slot, option_key, label, material_id, aliases) values (%s,%s,%s,%s,%s) "
                        "on conflict (slot, option_key) do update set label = excluded.label, "
                        "material_id = excluded.material_id, aliases = excluded.aliases",
                        (slot, key, label, material, aliases))

        next_frn = conn.execute("select max(substring(furniture_id from 5)::int) as n from furniture_types").fetchone()["n"]
        next_rul = conn.execute("select max(substring(rule_id from 5)::int) as n from estimation_rules").fetchone()["n"]
        next_svr = conn.execute("select max(substring(rule_id from 5)::int) as n from service_rules").fetchone()["n"]

        with conn.pipeline():
            for t in T:
                row = existing_by_name.get(t["name"])
                if row and row["status"] == "approved":
                    skipped += 1
                    continue
                if row:
                    fid = row["furniture_id"]
                    conn.execute("delete from estimation_rules where furniture_id = %s", (fid,))
                    conn.execute("delete from service_rules where furniture_id = %s", (fid,))
                    conn.execute("update furniture_types set aliases=%s, required_dimensions=%s, labour_rate_per_sqft=%s, "
                                 "draft_notes=%s where furniture_id=%s",
                                 (t["aliases"], t["dims"], t["labour"], t["note"], fid))
                else:
                    next_frn += 1
                    fid = f"FRN-{next_frn:03d}"
                    conn.execute(
                        "insert into furniture_types (furniture_id, name_en, aliases, required_dimensions, default_options, "
                        "labour_rate_per_sqft, status, draft_notes) values (%s,%s,%s,%s,'{}',%s,'draft',%s)",
                        (fid, t["name"], t["aliases"], t["dims"], t["labour"], t["note"]))
                for material, basis, factor, wastage, slot, only_if in t["rules"]:
                    next_rul += 1
                    conn.execute(
                        "insert into estimation_rules (rule_id, furniture_id, material_id, calc_basis, qty_factor, wastage_pct, "
                        "slot, only_if_slot, status) values (%s,%s,%s,%s,%s,%s,%s,%s,'draft')",
                        (f"RUL-{next_rul:03d}", fid, material, basis, factor, wastage, slot, only_if))
                for service, basis, factor, when_slot, when_option in t["services"]:
                    if not factor:
                        continue
                    next_svr += 1
                    conn.execute(
                        "insert into service_rules (rule_id, furniture_id, service_id, calc_basis, qty_factor, when_slot, "
                        "when_option, status) values (%s,%s,%s,%s,%s,%s,%s,'draft')",
                        (f"SVR-{next_svr:03d}", fid, services[service], basis, factor, when_slot, when_option))
                saved += 1

        # every option of a slot must be sold in the same unit as the default material of each rule using it
        bad = conn.execute("""
            select r.furniture_id, r.slot, o.option_key from estimation_rules r
            join materials_catalog dm on dm.material_id = r.material_id
            join slot_options o on o.slot = r.slot
            join materials_catalog om on om.material_id = o.material_id
            where r.slot is not null and dm.unit <> om.unit""").fetchall()
        if bad:
            raise RuntimeError(f"Unit mismatch, nothing saved: {bad[:6]}")
    print(f"Saved {saved} drafted furniture types ({skipped} already approved, left alone).")


if __name__ == "__main__":
    try:
        main()
    finally:
        db.close_pool()
