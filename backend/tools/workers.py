"""Worker tools: who is on which site, attendance, advances and pay.

Tools:
    list_workers(project_id)
    add_worker(name, phone, salary_per_day)
    assign_worker(worker_id, project_id)
    mark_attendance(worker_id, status, work_date, advance_inr)   one record per worker per day
    get_attendance(worker_id, project_id, from_date, to_date)
    payroll_summary(from_date, to_date, worker_id)               days worked, gross, advances, net

Pay: present = 1 day, half = 0.5 day, absent = 0. gross = days x salary_per_day. net = gross - advances.
"""

import time
from datetime import date, datetime
from decimal import Decimal

from backend import db, estimation as est
from backend.tools.common import (create_row, error, jsonable, log_statement, ms_since, next_number_query,
                                  normalize_phone)

DAY_VALUE = {"present": Decimal(1), "half": Decimal("0.5"), "absent": Decimal(0)}
STATUS_WORDS = {"present": "present", "p": "present", "half": "half", "half day": "half", "halfday": "half",
                "absent": "absent", "a": "absent", "leave": "absent"}


def _date(value, default=None) -> date | None:
    if value is None:
        return default
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def list_workers(project_id: str | None = None) -> dict:
    """Workers, optionally only those on one project."""
    rows = db.fetch_all("select worker_id, name, role, phone, salary_per_day, skills, project_id from workers "
                        "where (%s::text is null or project_id = %s) order by worker_id", (project_id, project_id))
    return jsonable({"ok": True, "count": len(rows), "workers": rows})


def _find_worker(text: str, rows: list[dict]) -> tuple[dict | None, str | None]:
    """A worker by ID or by the name the owner said ('Vinubhai')."""
    want = est._norm(text)
    hits = [w for w in rows if want in (est._norm(w["worker_id"]), est._norm(w["name"]))] or \
           [w for w in rows if want and want in est._norm(w["name"])]
    if len(hits) == 1:
        return hits[0], None
    if not hits:
        return None, f"No worker matches '{text}'."
    return None, f"'{text}' matches more than one worker: " + ", ".join(f"{w['worker_id']} {w['name']}" for w in hits)


def add_worker(name: str, phone: str, salary_per_day, role: str = "worker", skills: str | None = None,
               project_id: str | None = None, actor: str = "agent") -> dict:
    """Add a worker or helper."""
    start = time.perf_counter()
    name = (name or "").strip()
    if not name or not (phone or "").strip():
        return error("missing_details", "A worker needs a name and a phone number.")
    clean = normalize_phone(phone)
    if clean is None:
        return error("invalid_phone", f"'{phone}' is not a valid 10-digit Indian mobile number.")
    phone = clean
    if role not in ("worker", "helper"):
        return error("invalid_role", "role must be 'worker' or 'helper'")
    try:
        pay = Decimal(str(salary_per_day))
    except Exception:
        return error("invalid_salary", f"{salary_per_day!r} is not a number")
    if pay <= 0:
        return error("invalid_salary", "Salary per day must be more than zero")
    got = db.fetch_many([next_number_query("workers", "worker_id", "WRK"),
                         ("select project_id from projects where project_id = %s", (project_id,))])
    if project_id and not got[1]:
        return error("project_not_found", f"No project {project_id}")
    worker_id, _ = create_row("WRK", "workers", "worker_id", got[0][0]["n"], lambda w: [
        ("insert into workers (worker_id, name, role, phone, salary_per_day, skills, project_id) "
         "values (%s,%s,%s,%s,%s,%s,%s)", (w, name, role, phone, pay, skills, project_id)),
        log_statement(actor, "add_worker", "worker", w, after={"name": name, "salary_per_day": pay},
                      latency_ms=ms_since(start)),
    ])
    return jsonable({"ok": True, "worker_id": worker_id, "name": name})


def assign_worker(worker: str, project_id: str, actor: str = "agent") -> dict:
    """Put a worker on a project. worker is an ID or the name the owner said."""
    start = time.perf_counter()
    workers, project = db.fetch_many([("select worker_id, name, project_id from workers", None),
                                      ("select project_id from projects where project_id = %s", (project_id,))])
    w, problem = _find_worker(worker, workers)
    if w is None:
        return error("unknown_worker", problem)
    if not project:
        return error("project_not_found", f"No project {project_id}")
    db.batch([
        ("update workers set project_id = %s where worker_id = %s", (project_id, w["worker_id"])),
        log_statement(actor, "assign_worker", "worker", w["worker_id"], before={"project_id": w["project_id"]},
                      after={"project_id": project_id}, latency_ms=ms_since(start)),
    ])
    return jsonable({"ok": True, "worker_id": w["worker_id"], "name": w["name"], "project_id": project_id,
                     "was": w["project_id"]})


def mark_attendance(worker: str, status: str, work_date=None, advance_inr=0, project_id: str | None = None,
                    actor: str = "agent") -> dict:
    """Record a day: present, half or absent, and any advance paid. Marking the same day again corrects it.

    worker is an ID or the name the owner said. work_date defaults to today. project_id defaults to the
    worker's current project.
    """
    start = time.perf_counter()
    state = STATUS_WORDS.get(est._norm(status))
    if state is None:
        return error("invalid_status", "Status must be present, half or absent.")
    try:
        day = _date(work_date, date.today())
        advance = Decimal(str(advance_inr or 0))
    except Exception:
        return error("invalid_value", "work_date must be like 2026-12-03 and advance_inr a number.")
    if advance < 0:
        return error("invalid_value", "An advance cannot be negative.")
    if day > date.today():
        return error("future_date", "Attendance cannot be marked for a future day.")
    workers, existing, num = db.fetch_many([
        ("select worker_id, name, project_id from workers", None),
        ("select * from attendance where work_date = %s", (day,)),
        next_number_query("attendance", "attendance_id", "ATT"),
    ])
    w, problem = _find_worker(worker, workers)
    if w is None:
        return error("unknown_worker", problem)
    project = project_id or w["project_id"]
    prev = next((a for a in existing if a["worker_id"] == w["worker_id"]), None)
    if prev:
        db.batch([
            ("update attendance set status = %s, advance_inr = %s, project_id = %s where attendance_id = %s",
             (state, advance, project, prev["attendance_id"])),
            log_statement(actor, "mark_attendance", "attendance", prev["attendance_id"],
                          before={"status": prev["status"], "advance_inr": prev["advance_inr"],
                                  "project_id": prev["project_id"]},
                          after={"status": state, "advance_inr": advance, "project_id": project, "worker_id": w["worker_id"]},
                          latency_ms=ms_since(start)),
        ])
        attendance_id = prev["attendance_id"]
    else:
        attendance_id, _ = create_row("ATT", "attendance", "attendance_id", num[0]["n"], lambda a: [
            ("insert into attendance (attendance_id, worker_id, project_id, work_date, status, advance_inr) "
             "values (%s,%s,%s,%s,%s,%s)", (a, w["worker_id"], project, day, state, advance)),
            log_statement(actor, "mark_attendance", "attendance", a,
                          after={"status": state, "advance_inr": advance, "project_id": project,
                                 "worker_id": w["worker_id"], "created": True}, latency_ms=ms_since(start)),
        ])
    return jsonable({"ok": True, "attendance_id": attendance_id, "worker_id": w["worker_id"], "name": w["name"],
                     "work_date": day, "status": state, "advance_inr": advance, "corrected": prev is not None})


def get_attendance(worker: str | None = None, project_id: str | None = None, from_date=None, to_date=None) -> dict:
    """Attendance records, newest first. Filter by worker, project and dates (inclusive)."""
    try:
        start, end = _date(from_date), _date(to_date)
    except ValueError:
        return error("invalid_value", "Dates must be like 2026-12-03.")
    workers = db.fetch_all("select worker_id, name from workers")
    worker_id = None
    if worker:
        w, problem = _find_worker(worker, workers)
        if w is None:
            return error("unknown_worker", problem)
        worker_id = w["worker_id"]
    rows = db.fetch_all(
        "select a.attendance_id, a.worker_id, w.name, a.project_id, a.work_date, a.status, a.advance_inr "
        "from attendance a join workers w using (worker_id) "
        "where (%s::text is null or a.worker_id = %s) and (%s::text is null or a.project_id = %s) "
        "and (%s::date is null or a.work_date >= %s) and (%s::date is null or a.work_date <= %s) "
        "order by a.work_date desc, a.worker_id limit 200",
        (worker_id, worker_id, project_id, project_id, start, start, end, end))
    return jsonable({"ok": True, "count": len(rows), "records": rows})


def payroll_summary(from_date=None, to_date=None, worker: str | None = None, project_id: str | None = None) -> dict:
    """Days worked, gross pay, advances taken and net pay per worker for a period (default: this month)."""
    try:
        today = date.today()
        start, end = _date(from_date, today.replace(day=1)), _date(to_date, today)
    except ValueError:
        return error("invalid_value", "Dates must be like 2026-12-03.")
    workers, records = db.fetch_many([
        ("select worker_id, name, salary_per_day, project_id from workers order by worker_id", None),
        ("select worker_id, status, advance_inr from attendance where work_date >= %s and work_date <= %s",
         (start, end)),
    ])
    if worker:
        w, problem = _find_worker(worker, workers)
        if w is None:
            return error("unknown_worker", problem)
        workers = [w]
    if project_id:
        workers = [w for w in workers if w["project_id"] == project_id]
    out, total_net = [], Decimal(0)
    for w in workers:
        mine = [r for r in records if r["worker_id"] == w["worker_id"]]
        days = sum((DAY_VALUE[r["status"]] for r in mine), Decimal(0))
        advances = sum((Decimal(r["advance_inr"]) for r in mine), Decimal(0))
        gross = est.money(days * Decimal(w["salary_per_day"]))
        out.append({"worker_id": w["worker_id"], "name": w["name"], "days_worked": days,
                    "salary_per_day": w["salary_per_day"], "gross_inr": gross, "advances_inr": advances,
                    "net_inr": gross - advances})
        total_net += gross - advances
    return jsonable({"ok": True, "from": start, "to": end, "workers": [o for o in out if o["days_worked"] or o["advances_inr"]],
                     "total_net_inr": total_net})
