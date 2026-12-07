"""Customer, project and measurement tools: the owner's words become saved records.

Tools:
    find_furniture(text)                      match what the owner said to a furniture type (no database call)
    find_customer(query)                      by name, phone or area, with their projects
    create_customer(name, phone, area, flat_type)
    create_project(customer_id, site)
    add_measurement(project_id, furniture, width_ft, ...)   / update_measurement / remove_measurement
    get_project(project_id)                   project, customer, measurements and quotes in one call
    list_projects(status)                     projects, newest first
    update_project_status(project_id, status)

Each tool makes at most two database round trips (one read, one write).
"""

import difflib
import re
import time

from psycopg.types.json import Jsonb

from backend import db, estimation as est, refdata
from backend.tools.common import (_dumps, create_row, error, jsonable, log_statement, ms_since, next_number_query,
                                  normalize_phone)

PROJECT_STATUSES = ("enquiry", "measured", "quoted", "approved", "in_progress", "completed", "cancelled")


def _digits(text) -> str:
    return re.sub(r"\D", "", str(text or ""))


# ---------- Furniture ----------

def _furniture_names(f: dict) -> set[str]:
    return {est._norm(f["name_en"]), est._norm(f["furniture_id"]),
            *(est._norm(a) for a in (f["aliases"] or "").split(",") if a.strip())}


def find_furniture(text: str) -> dict:
    """Match what the owner said ('L shape sofa', 'cot', 'wardrobe') to furniture types.

    Returns the best matches with the sizes each needs. A type with status 'draft' cannot be quoted
    until the owner approves its rules.
    """
    want = est._norm(text)
    if not want:
        return error("empty", "Say which furniture.")
    furniture = refdata.get()["furniture"].values()
    exact = [f for f in furniture if want in _furniture_names(f)]
    if exact:
        hits = exact
    else:  # the owner's words contain a known name, or a known name contains the words
        hits = [f for f in furniture
                if any(n and (n in want or want in n) for n in _furniture_names(f) if len(n) >= 3)]
        hits.sort(key=lambda f: -max((len(n) for n in _furniture_names(f) if n in want), default=0))
    if not hits:  # minor typos like 'dinning table' -> 'dining table'
        by_name: dict[str, list[dict]] = {}
        for f in furniture:
            for n in _furniture_names(f):
                if len(n) >= 3:
                    by_name.setdefault(n, []).append(f)
        close = difflib.get_close_matches(want, list(by_name), n=5, cutoff=0.72)
        seen_ids = set()
        for cname in close:
            for f in by_name[cname]:
                if f["furniture_id"] not in seen_ids:
                    seen_ids.add(f["furniture_id"])
                    hits.append(f)
    out = []
    for f in hits[:5]:
        m = {"furniture_id": f["furniture_id"], "name": f["name_en"], "status": f["status"],
             "required_dimensions": est.required_dims(f)}
        if f.get("standard_sizes"):
            m["standard_sizes"] = {k: {d: v[d] for d in ("width_ft", "height_ft", "depth_ft") if v.get(d)}
                                   for k, v in f["standard_sizes"].items()}
            std = est.standard_size(f, text)
            if std:  # the owner already said the size: do not ask for it
                m["size_from_words"] = std
                m["required_dimensions"] = [d for d in m["required_dimensions"] if not std.get(d)]
        out.append(m)
    if not out:
        return error("not_found", f"No furniture type matches '{text}'. It may be a custom item.",
                     known=sorted(f["name_en"] for f in furniture))
    return jsonable({"ok": True, "exact": bool(exact) and len(exact) == 1, "matches": out})


def _resolve_furniture(text) -> tuple[dict | None, str | None]:
    """(furniture row, None) when exactly one type matches, else (None, message)."""
    found = find_furniture(str(text))
    if not found["ok"]:
        return None, found["message"]
    if found["exact"] or len(found["matches"]) == 1:
        return refdata.get()["furniture"][found["matches"][0]["furniture_id"]], None
    names = ", ".join(f"{m['furniture_id']} {m['name']}" for m in found["matches"])
    return None, f"'{text}' could mean more than one furniture: {names}. Ask the owner which."


# ---------- Customers ----------

def find_customer(query: str) -> dict:
    """Customers whose name, phone or area contains the text, each with their projects."""
    q = (query or "").strip()
    if len(q) < 2:
        return error("too_short", "Give at least two letters of the name, or the phone number.")
    digits = _digits(q)
    rows, projects = db.fetch_many([
        ("select * from customers where name ilike %s or area ilike %s or (%s <> '' and regexp_replace(phone, '[^0-9]', '', 'g') like %s) "
         "order by name limit 10", (f"%{q}%", f"%{q}%", digits, f"%{digits}%")),
        ("select p.customer_id, p.project_id, p.title, p.status from projects p join customers c using (customer_id) "
         "where c.name ilike %s or c.area ilike %s or (%s <> '' and regexp_replace(c.phone, '[^0-9]', '', 'g') like %s) "
         "order by p.project_id", (f"%{q}%", f"%{q}%", digits, f"%{digits}%")),
    ])
    by_customer: dict[str, list] = {}
    for p in projects:
        by_customer.setdefault(p["customer_id"], []).append({k: p[k] for k in ("project_id", "title", "status")})
    return jsonable({"ok": True, "count": len(rows),
                     "customers": [{**{k: c[k] for k in ("customer_id", "name", "phone", "area", "flat_type", "address")},
                                    "projects": by_customer.get(c["customer_id"], [])} for c in rows]})


def create_customer(name: str, phone: str, area: str, flat_type: str, address: str | None = None,
                    actor: str = "agent") -> dict:
    """Add a customer. Refuses a phone number that already belongs to a customer."""
    start = time.perf_counter()
    name, phone, area, flat_type = (str(x or "").strip() for x in (name, phone, area, flat_type))
    missing = [k for k, v in (("name", name), ("phone", phone), ("area", area), ("flat_type", flat_type)) if not v]
    if missing:
        return error("missing_details", "Ask the owner for: " + ", ".join(missing), missing=missing)
    clean = normalize_phone(phone)
    if clean is None:
        return error("invalid_phone", f"'{phone}' is not a valid 10-digit Indian mobile number.")
    phone = clean
    dup, num = db.fetch_many([
        ("select customer_id, name from customers where phone = %s limit 1", (phone,)),
        next_number_query("customers", "customer_id", "CUST"),
    ])
    if dup:
        return error("duplicate_customer", f"{dup[0]['name']} ({dup[0]['customer_id']}) already has this phone number.",
                     customer_id=dup[0]["customer_id"])
    customer_id, _ = create_row("CUST", "customers", "customer_id", num[0]["n"], lambda cid: [
        ("insert into customers (customer_id, name, area, flat_type, phone, address) values (%s,%s,%s,%s,%s,%s)",
         (cid, name, area, flat_type, phone, address)),
        log_statement(actor, "create_customer", "customer", cid, after={"name": name, "phone": phone, "area": area},
                      latency_ms=ms_since(start)),
    ])
    return jsonable({"ok": True, "customer_id": customer_id, "name": name})


# ---------- Projects ----------

def create_project(customer_id: str, site: str, title: str | None = None, flat_type: str | None = None,
                   actor: str = "agent") -> dict:
    """Open a project (status 'enquiry') for a customer."""
    start = time.perf_counter()
    site = (site or "").strip()
    if not site:
        return error("missing_details", "Ask the owner for the site address.", missing=["site"])
    cust, num = db.fetch_many([
        ("select customer_id, name, flat_type from customers where customer_id = %s", (customer_id,)),
        next_number_query("projects", "project_id", "PRJ"),
    ])
    if not cust:
        return error("customer_not_found", f"No customer {customer_id}")
    title = title or f"{cust[0]['name']} - {flat_type or cust[0]['flat_type']}"
    flat_type = flat_type or cust[0]["flat_type"]
    project_id, _ = create_row("PRJ", "projects", "project_id", num[0]["n"], lambda pid: [
        ("insert into projects (project_id, customer_id, site, status, title, flat_type) values (%s,%s,%s,'enquiry',%s,%s)",
         (pid, customer_id, site, title, flat_type)),
        log_statement(actor, "create_project", "project", pid, after={"customer_id": customer_id, "site": site, "title": title},
                      latency_ms=ms_since(start)),
    ])
    return jsonable({"ok": True, "project_id": project_id, "title": title, "status": "enquiry"})


def get_project(project_id: str) -> dict:
    """Project, customer, saved measurements and quotes in one call."""
    proj, meas, quotes = db.fetch_many([
        ("select p.*, c.name as customer_name, c.phone, c.area from projects p join customers c using (customer_id) "
         "where p.project_id = %s", (project_id,)),
        ("select m.measurement_id, m.room, m.furniture_id, f.name_en as furniture, m.width_ft, m.height_ft, m.depth_ft, "
         "m.finish, m.options from rooms_measurements m join furniture_types f using (furniture_id) "
         "where m.project_id = %s order by m.measurement_id", (project_id,)),
        ("select quote_id, version, status, total_inr, needs_approval, approved_by from quotations "
         "where project_id = %s order by version", (project_id,)),
    ])
    if not proj:
        return error("not_found", f"No project {project_id}")
    p = proj[0]
    return jsonable({"ok": True, "project_id": project_id, "title": p["title"], "site": p["site"], "status": p["status"],
                     "customer": {"customer_id": p["customer_id"], "name": p["customer_name"], "phone": p["phone"],
                                  "area": p["area"]},
                     "measurements": meas, "quotes": quotes})


def list_projects(status: str | None = None, limit: int = 20) -> dict:
    """Projects, newest first, optionally one status."""
    if status is not None and status not in PROJECT_STATUSES:
        return error("invalid_status", f"Status must be one of: {', '.join(PROJECT_STATUSES)}")
    rows = db.fetch_all(
        "select p.project_id, p.title, p.status, p.site, c.name as customer_name from projects p "
        "join customers c using (customer_id) where (%s::text is null or p.status = %s) "
        "order by p.project_id desc limit %s", (status, status, max(1, min(int(limit), 100))))
    return jsonable({"ok": True, "count": len(rows), "projects": rows})


def update_project_status(project_id: str, status: str, actor: str = "agent") -> dict:
    """Move a project to another status (for example in_progress, completed, cancelled)."""
    start = time.perf_counter()
    if status not in PROJECT_STATUSES:
        return error("invalid_status", f"Status must be one of: {', '.join(PROJECT_STATUSES)}")
    row = db.fetch_one("select status from projects where project_id = %s", (project_id,))
    if row is None:
        return error("not_found", f"No project {project_id}")
    if row["status"] == status:
        return error("no_change", f"{project_id} is already {status}")
    db.batch([
        ("update projects set status = %s, updated_at = now() where project_id = %s", (status, project_id)),
        log_statement(actor, "update_project_status", "project", project_id, before={"status": row["status"]},
                      after={"status": status}, latency_ms=ms_since(start)),
    ])
    return jsonable({"ok": True, "project_id": project_id, "status": status, "was": row["status"]})


# ---------- Measurements ----------

def _check_item(furniture: dict, width, height, depth, choices) -> dict | None:
    """An error result when the sizes or choices cannot be priced, else None. No database call."""
    check = est.check_dimensions(furniture, width, height, depth)
    if not check["ok"]:
        return error("invalid_dimensions", "Sizes are missing or unrealistic. Ask the owner.",
                     missing=check["missing"], unrealistic=check["unrealistic"])
    try:  # a dry run proves the choices are valid, with the valid ones listed if not
        est.generate_boq([{"furniture_id": furniture["furniture_id"], "width_ft": width, "height_ft": height,
                           "depth_ft": depth, **({"choices": choices} if choices else {})}], include_drafts=True)
    except ValueError as e:
        return error("invalid_choice", str(e))
    return None


def add_measurement(project_id: str, furniture: str, width_ft=None, height_ft=None, depth_ft=None, room: str = "Room",
                    finish: str = "Standard", choices: dict | None = None, size: str | None = None,
                    actor: str = "agent") -> dict:
    """Save one item's size for a project. furniture is an ID, a name or what the owner said ('king size bed').

    A standard size ('king', 'queen', or said inside furniture) fills the sizes not given.
    choices: {slot: option}, for example {"finish_sheet": "walnut veneer"}. They are checked now.
    """
    start = time.perf_counter()
    f, problem = _resolve_furniture(furniture)
    if f is None:
        return error("unknown_furniture", problem)
    width_ft, height_ft, depth_ft, choices, std = est.apply_standard_size(
        f, f"{size or ''} {furniture}", width_ft, height_ft, depth_ft, choices)
    bad = _check_item(f, width_ft, height_ft, depth_ft, choices)
    if bad:
        return bad
    got = db.fetch_many([("select project_id from projects where project_id = %s", (project_id,)),
                         next_number_query("rooms_measurements", "measurement_id", "MSR")])
    if not got[0]:
        return error("project_not_found", f"No project {project_id}")
    options = {"choices": choices} if choices else None
    mid, _ = create_row("MSR", "rooms_measurements", "measurement_id", got[1][0]["n"], lambda m: [
        ("insert into rooms_measurements (measurement_id, project_id, room, furniture_id, width_ft, height_ft, depth_ft, "
         "finish, options) values (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
         (m, project_id, room, f["furniture_id"], width_ft, height_ft, depth_ft, finish,
          Jsonb(options, dumps=_dumps) if options else None)),
        ("update projects set status = 'measured', updated_at = now() where project_id = %s and status = 'enquiry'",
         (project_id,)),
        log_statement(actor, "add_room_measurement", "measurement", m,
                      after={"project_id": project_id, "furniture": f["name_en"], "width_ft": width_ft,
                             "height_ft": height_ft, "depth_ft": depth_ft}, latency_ms=ms_since(start)),
    ])
    out = {"ok": True, "measurement_id": mid, "furniture": f["name_en"], "furniture_id": f["furniture_id"],
           "width_ft": width_ft, "height_ft": height_ft, "depth_ft": depth_ft}
    if std:
        out["standard_size"] = std["size"]
    if f["status"] == "draft":
        out["warning"] = f"{f['name_en']} has drafted rules. It cannot be quoted until the owner approves them."
    return jsonable(out)


def update_measurement(measurement_id: str, width_ft=None, height_ft=None, depth_ft=None, finish: str | None = None,
                       choices: dict | None = None, actor: str = "agent") -> dict:
    """Change a saved measurement (for example a corrected height). Anything left out stays as it was."""
    start = time.perf_counter()
    row = db.fetch_one("select * from rooms_measurements where measurement_id = %s", (measurement_id,))
    if row is None:
        return error("not_found", f"No measurement {measurement_id}")
    new = {"width_ft": width_ft if width_ft is not None else row["width_ft"],
           "height_ft": height_ft if height_ft is not None else row["height_ft"],
           "depth_ft": depth_ft if depth_ft is not None else row["depth_ft"],
           "finish": finish if finish is not None else row["finish"]}
    options = row["options"] or {}
    if choices is not None:
        options = {**options, "choices": choices}
    furniture = refdata.get()["furniture"][row["furniture_id"]]
    bad = _check_item(furniture, new["width_ft"], new["height_ft"], new["depth_ft"], options.get("choices"))
    if bad:
        return bad
    before = {k: row[k] for k in ("width_ft", "height_ft", "depth_ft", "finish", "options")}
    db.batch([
        ("update rooms_measurements set width_ft=%s, height_ft=%s, depth_ft=%s, finish=%s, options=%s "
         "where measurement_id=%s",
         (new["width_ft"], new["height_ft"], new["depth_ft"], new["finish"],
          Jsonb(options, dumps=_dumps) if options else None, measurement_id)),
        log_statement(actor, "update_measurement", "measurement", measurement_id, before=before,
                      after={**new, "options": options or None}, latency_ms=ms_since(start)),
    ])
    return jsonable({"ok": True, "measurement_id": measurement_id, **new})


def remove_measurement(measurement_id: str, actor: str = "agent") -> dict:
    """Delete a saved measurement."""
    start = time.perf_counter()
    row = db.fetch_one("select * from rooms_measurements where measurement_id = %s", (measurement_id,))
    if row is None:
        return error("not_found", f"No measurement {measurement_id}")
    db.batch([
        ("delete from rooms_measurements where measurement_id = %s", (measurement_id,)),
        log_statement(actor, "remove_measurement", "measurement", measurement_id, before=dict(row),
                      latency_ms=ms_since(start)),
    ])
    return jsonable({"ok": True, "measurement_id": measurement_id, "removed": True})
