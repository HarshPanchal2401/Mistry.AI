"""Helpers shared by all tools: readable IDs, action log, JSON-safe results."""

import json
from datetime import date, datetime
from decimal import Decimal

from psycopg.types.json import Jsonb


def jsonable(obj):
    """Make a result safe to return to an agent: Decimal -> float, dates -> text."""
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {k: jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [jsonable(v) for v in obj]
    return obj


PHONE_PATTERN = r"^\+91 [6-9][0-9]{4} [0-9]{5}$"  # the one stored format, also enforced by the database


def normalize_phone(text) -> str | None:
    """Any way an Indian mobile number is written -> '+91 98251 10234'. None if it is not a valid mobile.

    Accepts '9825110234', '+91 98251-10234', '091 9825110234', '919825110234', '098251 10234'.
    """
    digits = "".join(ch for ch in str(text or "") if ch.isdigit())
    if len(digits) == 13 and digits.startswith("091"):
        digits = digits[3:]
    elif len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) != 10 or digits[0] not in "6789":
        return None
    return f"+91 {digits[:5]} {digits[5:]}"


def _dumps(obj) -> str:
    return json.dumps(jsonable(obj))


def next_id(conn, table: str, column: str, prefix: str, width: int = 3) -> str:
    """Next readable ID such as QT-013. Call inside a transaction.

    A transaction-level lock stops two tools picking the same number.
    """
    conn.execute("select pg_advisory_xact_lock(hashtext(%s))", (f"{table}.{column}",))
    row = conn.execute(
        f"select coalesce(max(substring({column} from %s)::int), 0) + 1 as n "
        f"from {table} where {column} ~ %s",
        (len(prefix) + 2, f"^{prefix}-[0-9]+$"),
    ).fetchone()
    return f"{prefix}-{row['n']:0{width}d}"


LOG_SQL = ("insert into action_log (actor, action, entity_type, entity_id, before_data, after_data, status, latency_ms) "
           "values (%s, %s, %s, %s, %s, %s, %s, %s)")


def log_statement(actor: str, action: str, entity_type: str, entity_id: str,
                  before=None, after=None, status: str = "ok", latency_ms: int | None = None) -> tuple:
    """The action_log insert as a (sql, params) pair, to put in a db.batch together with the change."""
    return LOG_SQL, (actor, action, entity_type, entity_id,
                     Jsonb(before, dumps=_dumps) if before is not None else None,
                     Jsonb(after, dumps=_dumps) if after is not None else None,
                     status, latency_ms)


def log_action(conn, actor: str, action: str, entity_type: str, entity_id: str,
               before=None, after=None, status: str = "ok", latency_ms: int | None = None) -> None:
    """Write one row to action_log. Call inside the same transaction as the change."""
    sql, params = log_statement(actor, action, entity_type, entity_id, before, after, status, latency_ms)
    conn.execute(sql, params)


def ms_since(start: float) -> int:
    import time
    return int((time.perf_counter() - start) * 1000)


def error(code: str, message: str, **extra) -> dict:
    """The standard failure result of every tool."""
    return jsonable({"ok": False, "error": code, "message": message, **extra})


# ---------- New readable IDs without extra round trips ----------

def next_number_query(table: str, column: str, prefix: str) -> tuple:
    """A read that returns the next free number as n. Put it in the same db.fetch_many as the other reads."""
    return (f"select coalesce(max(substring({column} from %s)::int), 0) + 1 as n from {table} where {column} ~ %s",
            (len(prefix) + 2, f"^{prefix}-[0-9]+$"))


def make_id(prefix: str, number: int, width: int = 3) -> str:
    return f"{prefix}-{number:0{width}d}"


def create_row(prefix: str, table: str, column: str, number: int, build, width: int = 3):
    """Run build(new_id) -> statements as one batch. If two people took the same number, take the next one.

    Returns (new_id, batch results).
    """
    from backend import db
    import psycopg
    for attempt in (1, 2):
        new_id = make_id(prefix, number, width)
        try:
            return new_id, db.batch(build(new_id))
        except psycopg.errors.UniqueViolation:
            if attempt == 2:
                raise
            number = db.fetch_one(*next_number_query(table, column, prefix))["n"]
