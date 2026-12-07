"""Simple Supabase Postgres connection test.

Run from the project root:
    .venv\\Scripts\\python.exe tests\\test_connection.py

It connects using DATABASE_URL from .env, runs a few normal queries and prints
the results. It never prints the connection string or password.
"""

import os
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg.rows import dict_row

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

url = os.getenv("DATABASE_URL")
if not url:
    sys.exit("DATABASE_URL is empty. Copy .env.example to .env and fill it in.")

try:
    with psycopg.connect(url, row_factory=dict_row, prepare_threshold=None, connect_timeout=10) as conn:
        # 1. Basic connectivity
        row = conn.execute("select current_database() as db, current_user as usr, version() as v").fetchone()
        print("Connected OK")
        print(f"  database : {row['db']}")
        print(f"  user     : {row['usr']}")
        print(f"  server   : {row['v'].split(',')[0]}")

        # 2. Normal query on your data
        n = conn.execute("select count(*) as n from public.customers").fetchone()["n"]
        print(f"\ncustomers table has {n} rows. First 5:")
        for c in conn.execute(
            "select customer_id, name, area, flat_type from public.customers order by customer_id limit 5"
        ).fetchall():
            print(f"  {c['customer_id']:8s} {c['name']:25s} {c['area']:15s} {c['flat_type']}")

        # 3. Tables visible in the public schema
        tables = conn.execute(
            "select table_name from information_schema.tables "
            "where table_schema = 'public' order by table_name"
        ).fetchall()
        print(f"\npublic tables ({len(tables)}): " + ", ".join(t["table_name"] for t in tables))

except psycopg.OperationalError as e:
    # Connection errors do not include the password, but show only the first line to be safe.
    sys.exit(f"Connection failed: {str(e).splitlines()[0]}")
except psycopg.errors.UndefinedTable as e:
    sys.exit(f"Connected, but a table is missing: {str(e).splitlines()[0]}")
