"""Rule review tools: the owner checks LLM-drafted furniture rules and approves them.

Drafted rules never reach a customer quote. A furniture type with status 'draft' is refused by
create_quotation until approve_rules is called for it.

Tools:
    list_draft_rules()                         drafted furniture types waiting for review
    preview_draft_rules(furniture_id, sizes)   what a draft would cost, with every line shown
    update_draft_rule(rule_id, ...)            correct a quantity before approving
    create_draft_furniture(name, ...)          draft a brand-new custom furniture type (needs owner approval)
    approve_rules(furniture_id, approved_by)   make the type quotable (the owner's decision)
"""

import time

from backend import db, estimation as est, refdata
from backend.tools import projects
from backend.tools.common import jsonable, log_statement, make_id, next_number_query


def _ms(start: float) -> int:
    return int((time.perf_counter() - start) * 1000)


def _error(code: str, message: str, **extra) -> dict:
    return jsonable({"ok": False, "error": code, "message": message, **extra})


def list_draft_rules() -> dict:
    """Furniture types whose rules are drafted and not yet approved."""
    rows = db.fetch_all(
        "select f.furniture_id, f.name_en, f.aliases, f.required_dimensions, f.draft_notes, "
        "(select count(*) from estimation_rules r where r.furniture_id = f.furniture_id) as material_rules, "
        "(select count(*) from service_rules s where s.furniture_id = f.furniture_id) as service_rules "
        "from furniture_types f where f.status = 'draft' order by f.furniture_id")
    return jsonable({"ok": True, "count": len(rows), "drafts": rows})


def preview_draft_rules(furniture_id: str, width_ft=None, height_ft=None, depth_ft=None,
                        choices: dict | None = None, size: str | None = None) -> dict:
    """Price one furniture type (by ID or name) from its drafted rules, so the owner can see every line before approving."""
    furniture = est.get_furniture(furniture_id)
    if furniture is None:
        furniture, problem = projects._resolve_furniture(furniture_id)
        if furniture is None:
            return _error("unknown_furniture", problem)
    w, h, d = (x if x else None for x in (width_ft, height_ft, depth_ft))
    w, h, d, choices, std = est.apply_standard_size(furniture, f"{size or ''} {furniture_id}", w, h, d, choices)
    item = {"furniture_id": furniture["furniture_id"], "width_ft": w, "height_ft": h, "depth_ft": d}
    if choices:
        item["choices"] = choices
    check = est.check_dimensions(furniture, w, h, d)
    if not check["ok"]:
        return _error("invalid_dimensions", "Sizes are missing or unrealistic.", missing=check["missing"],
                      unrealistic=check["unrealistic"])
    try:
        q = est.calculate_quote([item], include_drafts=True)
    except ValueError as e:
        return _error("invalid_choice", str(e))
    return jsonable({"ok": True, "furniture_id": furniture["furniture_id"], "furniture": furniture["name_en"],
                     "status": furniture["status"], "standard_size": std and std["size"],
                     "width_ft": w, "height_ft": h, "depth_ft": d,
                     "material_cost": q["material_cost"], "labour_cost": q["labour_cost"],
                     "service_cost": q["service_cost"], "total_inr": q["total_inr"],
                     "boq_items": [{k: l[k] for k in ("material_id", "name", "unit", "quantity", "rate_inr", "amount_inr")}
                                   for l in q["boq_items"]],
                     "service_items": q["service_items"], "warnings": q["warnings"]})


def update_draft_rule(rule_id: str, qty_factor=None, wastage_pct=None, actor: str = "owner") -> dict:
    """Correct the quantity of one DRAFT material rule. Approved rules cannot be changed here."""
    start = time.perf_counter()
    row = db.fetch_one("select * from estimation_rules where rule_id = %s", (rule_id,))
    if row is None:
        return _error("not_found", f"No rule {rule_id}")
    if row["status"] != "draft":
        return _error("not_draft", f"{rule_id} is already approved and live. Only drafts can be edited.")
    if qty_factor is None and wastage_pct is None:
        return _error("nothing_to_change", "Give qty_factor or wastage_pct.")
    new_factor = row["qty_factor"] if qty_factor is None else qty_factor
    new_wastage = row["wastage_pct"] if wastage_pct is None else wastage_pct
    if new_factor <= 0 or not (0 <= new_wastage <= 100):
        return _error("invalid_value", "qty_factor must be above 0 and wastage_pct between 0 and 100.")
    db.batch([
        ("update estimation_rules set qty_factor = %s, wastage_pct = %s where rule_id = %s",
         (new_factor, new_wastage, rule_id)),
        log_statement(actor, "update_draft_rule", "estimation_rule", rule_id,
                      before={"qty_factor": row["qty_factor"], "wastage_pct": row["wastage_pct"]},
                      after={"qty_factor": new_factor, "wastage_pct": new_wastage}, latency_ms=_ms(start)),
    ])
    refdata.invalidate()
    return jsonable({"ok": True, "rule_id": rule_id, "qty_factor": new_factor, "wastage_pct": new_wastage})


ARCHETYPES = {
    "cabinet": {
        "dims": "width_ft,height_ft",
        "labour": 400,
        "rules": [
            ("MAT-001", "FRONT_AREA", 0.085, 10, "body_board"),
            ("MAT-003", "FRONT_AREA", 0.032, 8, "back_board"),
            ("MAT-006", "FRONT_AREA", 0.048, 10, "finish_sheet"),
            ("MAT-008", "FRONT_AREA", 0.055, 8, None),
            ("MAT-010", "FRONT_AREA", 0.04, 5, None),
            ("MAT-015", "FRONT_AREA", 0.12, 5, None),
            ("MAT-141", "FRONT_AREA", 0.05, 5, None),
            ("MAT-011", "WIDTH", 2.0, 0, None),
            ("MAT-017", "WIDTH", 0.5, 0, "handle"),
            ("MAT-569", "FIXED", 1, 0, None),
            ("MAT-568", "FIXED", 1, 0, None),
            ("MAT-562", "FIXED", 1, 0, None),
        ],
        "services": [("On-site Fixing and Hanging (wardrobe / units)", "FIXED", 1)],
    },
    "table": {
        "dims": "width_ft,depth_ft",
        "labour": 350,
        "rules": [
            ("MAT-001", "TOP_AREA", 0.045, 10, "body_board"),
            ("MAT-006", "TOP_AREA", 0.04, 10, "finish_sheet"),
            ("MAT-010", "TOP_AREA", 0.05, 5, None),
            ("MAT-015", "TOP_AREA", 0.06, 5, None),
            ("MAT-141", "TOP_AREA", 0.02, 5, None),
            ("MAT-587", "WIDTH", 3.0, 8, None),
            ("MAT-018", "FIXED", 0.5, 5, None),
            ("MAT-549", "FIXED", 1, 0, None),
            ("MAT-569", "FIXED", 1, 0, None),
            ("MAT-568", "FIXED", 1, 0, None),
            ("MAT-562", "FIXED", 1, 0, None),
        ],
        "services": [],
    },
    "upholstery": {
        "dims": "width_ft,depth_ft",
        "labour": 450,
        "rules": [
            ("MAT-136", "TOP_AREA", 1.2, 8, None),
            ("MAT-002", "TOP_AREA", 0.04, 8, None),
            ("MAT-503", "TOP_AREA", 0.06, 5, None),
            ("MAT-502", "TOP_AREA", 0.05, 5, None),
            ("MAT-506", "TOP_AREA", 0.45, 10, "upholstery_fabric"),
            ("MAT-505", "TOP_AREA", 0.03, 5, None),
            ("MAT-513", "TOP_AREA", 0.4, 5, None),
            ("MAT-518", "FIXED", 1, 0, None),
            ("MAT-516", "FIXED", 1, 0, None),
            ("MAT-517", "FIXED", 1, 0, None),
            ("MAT-523", "FIXED", 1, 0, None),
            ("MAT-547", "FIXED", 1, 0, None),
        ],
        "services": [],
    },
    "panel": {
        "dims": "width_ft,height_ft",
        "labour": 300,
        "rules": [
            ("MAT-002", "FRONT_AREA", 0.032, 8, "secondary_board"),
            ("MAT-006", "FRONT_AREA", 0.032, 10, "finish_sheet"),
            ("MAT-015", "FRONT_AREA", 0.08, 5, None),
            ("MAT-144", "FIXED", 1, 0, None),
            ("MAT-141", "FRONT_AREA", 0.02, 5, None),
        ],
        "services": [("On-site Fixing and Hanging (wardrobe / units)", "FIXED", 1)],
    },
}


def create_draft_furniture(name: str, archetype: str = "cabinet", required_dimensions: str | None = None,
                           labour_rate_per_sqft: float | None = None, aliases: str = "", notes: str = "",
                           actor: str = "agent") -> dict:
    """Draft a new custom furniture type from a carpentry template (cabinet, table, upholstery, panel).

    Saved as 'draft' so it can be previewed immediately, adjusted with update_draft_rule, and approved
    by the owner with approve_rules before appearing on a real customer quotation.
    """
    start = time.perf_counter()
    clean_name = " ".join((name or "").split())
    if not clean_name:
        return _error("missing_details", "Give a name for the custom furniture type.")
    arch_key = est._norm(archetype)
    spec = ARCHETYPES.get(arch_key)
    if spec is None:
        return _error("invalid_archetype", f"archetype must be one of: {', '.join(ARCHETYPES)}")

    ref = refdata.get()
    want = est._norm(clean_name)
    for f in ref["furniture"].values():
        if want in projects._furniture_names(f):
            return _error("already_exists", f"'{f['name_en']}' ({f['furniture_id']}, status={f['status']}) already exists.",
                          furniture_id=f["furniture_id"], status=f["status"])

    dims = required_dimensions or spec["dims"]
    valid_dims = {"width_ft", "height_ft", "depth_ft"}
    dim_list = [d.strip() for d in dims.split(",") if d.strip()]
    if not dim_list or any(d not in valid_dims for d in dim_list):
        return _error("invalid_dimensions", "required_dimensions must be a comma-separated subset of width_ft,height_ft,depth_ft")
    labour = spec["labour"] if labour_rate_per_sqft is None else float(labour_rate_per_sqft)
    if labour <= 0:
        return _error("invalid_value", "labour_rate_per_sqft must be more than zero.")

    svc_by_name = {s["name_en"]: s["service_id"] for s in ref["services"]}
    got = db.fetch_many([
        next_number_query("furniture_types", "furniture_id", "FRN"),
        next_number_query("estimation_rules", "rule_id", "RUL"),
        next_number_query("service_rules", "rule_id", "SVR"),
    ])
    frn_n, rul_n, svr_n = got[0][0]["n"], got[1][0]["n"], got[2][0]["n"]
    fid = make_id("FRN", frn_n)
    alias_text = ", ".join(dict.fromkeys([clean_name.lower(), *(a.strip().lower() for a in (aliases or "").split(",") if a.strip())]))
    statements = [(
        "insert into furniture_types (furniture_id, name_en, aliases, required_dimensions, default_options, "
        "labour_rate_per_sqft, status, draft_notes) values (%s,%s,%s,%s,'{}',%s,'draft',%s)",
        (fid, clean_name, alias_text, ",".join(dim_list), labour, notes or f"Custom {arch_key} draft"),
    )]
    for i, (mat_id, basis, factor, wastage, slot) in enumerate(spec["rules"]):
        statements.append((
            "insert into estimation_rules (rule_id, furniture_id, material_id, calc_basis, qty_factor, wastage_pct, "
            "slot, only_if_slot, status) values (%s,%s,%s,%s,%s,%s,%s,null,'draft')",
            (make_id("RUL", rul_n + i), fid, mat_id, basis, factor, wastage, slot),
        ))
    for i, (svc_name, basis, factor) in enumerate(spec["services"]):
        sid = svc_by_name.get(svc_name)
        if sid:
            statements.append((
                "insert into service_rules (rule_id, furniture_id, service_id, calc_basis, qty_factor, when_slot, "
                "when_option, status) values (%s,%s,%s,%s,%s,null,null,'draft')",
                (make_id("SVR", svr_n + i), fid, sid, basis, factor),
            ))
    statements.append(log_statement(
        actor, "create_draft_furniture", "furniture_type", fid,
        after={"name": clean_name, "archetype": arch_key, "required_dimensions": ",".join(dim_list),
               "labour_rate_per_sqft": labour, "status": "draft"},
        status="needs_approval", latency_ms=_ms(start),
    ))
    db.batch(statements)
    refdata.invalidate()
    return jsonable({"ok": True, "furniture_id": fid, "name": clean_name, "status": "draft",
                     "archetype": arch_key, "required_dimensions": dim_list,
                     "material_rules": len(spec["rules"]),
                     "note": "Drafted. You can preview its price now; owner approval (approve_rules) is needed before real quotes."})


def approve_rules(furniture_id: str, approved_by: str) -> dict:
    """The owner approves a drafted furniture type: its rules go live and it can be quoted.

    approved_by is required. The decision is written to action_log with who made it.
    """
    start = time.perf_counter()
    if not approved_by or not approved_by.strip():
        return _error("approver_required", "Say who approved these rules.")
    furniture = est.get_furniture(furniture_id)
    if furniture is None:
        return _error("unknown_furniture", f"Unknown furniture {furniture_id}")
    if furniture["status"] != "draft":
        return _error("not_draft", f"{furniture['name_en']} is already approved.")
    # action_log only allows owner / agent / customer / system as actor; the name goes in the details
    done = db.batch([
        ("update estimation_rules set status = 'approved' where furniture_id = %s and status = 'draft' returning rule_id",
         (furniture_id,)),
        ("update service_rules set status = 'approved' where furniture_id = %s and status = 'draft' returning rule_id",
         (furniture_id,)),
        ("update furniture_types set status = 'approved' where furniture_id = %s", (furniture_id,)),
        log_statement("owner", "approve_rules", "furniture_type", furniture_id, before={"status": "draft"},
                      after={"status": "approved", "approved_by": approved_by.strip(), "rules_approved": True},
                      status="approved", latency_ms=_ms(start)),
    ])
    refdata.invalidate()
    counts = {"estimation_rules": len(done[0]), "service_rules": len(done[1])}
    return jsonable({"ok": True, "furniture_id": furniture_id, "furniture": furniture["name_en"],
                     "approved_material_rules": counts["estimation_rules"],
                     "approved_service_rules": counts["service_rules"], "approved_by": approved_by.strip()})
