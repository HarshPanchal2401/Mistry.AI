"""Database access for Mistry.AI (Supabase Postgres via psycopg).

All business-data reads and writes go through this module, so agents and tools
never build SQL themselves.

Speed: the database is far from the server, so every network round trip is slow (about a second).
The helpers here therefore send several statements in ONE round trip:
    fetch_many(queries)   several reads, one round trip
    batch(statements)     several writes as one transaction, one round trip
`round_trips()` counts them, so tests can check that a tool stays fast.
"""

import os
import time
from contextlib import contextmanager
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

# Load .env from the project root, whatever the current working directory is.
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

_pool: ConnectionPool | None = None
_trips = 0


def round_trips() -> int:
    """Number of database round trips made so far (a pipelined batch counts as one)."""
    return _trips


def get_pool() -> ConnectionPool:
    """Create the connection pool on first use."""
    global _pool
    if _pool is None:
        url = os.getenv("DATABASE_URL")
        if not url:
            raise RuntimeError("DATABASE_URL is not set. Copy .env.example to .env and fill it in.")
        _pool = ConnectionPool(
            conninfo=url,
            min_size=1,
            max_size=5,
            max_idle=60.0,
            max_lifetime=1800.0,
            # prepare_threshold=None keeps this working behind Supabase's
            # transaction pooler (port 6543), which does not support prepared statements.
            kwargs={
                "row_factory": dict_row,
                "prepare_threshold": None,
                "keepalives": 1,
                "keepalives_idle": 30,
                "keepalives_interval": 10,
                "keepalives_count": 3,
            },
            open=True,
        )
    return _pool


def warm_up() -> float:
    """Open the connections before the first user request (the first connection takes seconds)."""
    start = time.perf_counter()
    get_pool().wait(timeout=30)
    fetch_one("select 1")
    return time.perf_counter() - start


def _retry(fn):
    """Run fn(conn) with retry when the pooler drops an idle connection."""
    global _trips
    _trips += 1
    for attempt in range(3):
        try:
            with get_pool().connection() as conn:
                try:
                    return fn(conn)
                except (psycopg.OperationalError, psycopg.InterfaceError):
                    try:
                        conn.close()
                    except Exception:
                        pass
                    raise
        except (psycopg.OperationalError, psycopg.InterfaceError):
            if attempt == 2:
                raise
            try:
                get_pool().check()
            except Exception:
                pass


@contextmanager
def transaction():
    """Run several statements in one transaction. Commits on success, rolls back on error.

    Every statement inside costs its own round trip. Prefer batch() when the statements do not
    depend on each other's results.
    """
    with get_pool().connection() as conn:
        yield conn


def fetch_all(sql: str, params: tuple | dict | None = None) -> list[dict]:
    return _retry(lambda conn: conn.execute(sql, params).fetchall())


def fetch_one(sql: str, params: tuple | dict | None = None) -> dict | None:
    return _retry(lambda conn: conn.execute(sql, params).fetchone())


def execute(sql: str, params: tuple | dict | None = None) -> None:
    _retry(lambda conn: conn.execute(sql, params))


def fetch_many(queries: list[tuple]) -> list[list[dict]]:
    """Several reads in ONE round trip. queries: [(sql, params), ...]. Returns one row list per query."""
    def run(conn):
        with conn.pipeline():
            cursors = [conn.execute(sql, params) for sql, params in queries]
        return [c.fetchall() for c in cursors]
    return _retry(run)


def batch(statements: list[tuple]) -> list[list[dict] | None]:
    """Several statements as ONE transaction in ONE round trip. statements: [(sql, params), ...].

    All succeed or none do. A statement with RETURNING (or a select) gives its rows back, others give
    None. The statements cannot use each other's results, so work out ids and numbers beforehand.
    Raises the database error (for example a duplicate key) after rolling back.
    """
    def run(conn):
        conn.autocommit = True
        try:
            with conn.pipeline():
                conn.execute("begin")
                cursors = [conn.execute(sql, params) for sql, params in statements]
                conn.execute("commit")
            return [c.fetchall() if c.description else None for c in cursors]
        except Exception:
            if not conn.closed:
                try:
                    conn.execute("rollback")
                except Exception:
                    pass
            raise
        finally:
            if not conn.closed:
                try:
                    conn.autocommit = False
                except Exception:
                    pass
    return _retry(run)


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None
