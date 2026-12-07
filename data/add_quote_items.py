r"""Adds quotations.items: the furniture items (type, sizes, choices) a quote was priced from.

    .venv\Scripts\python.exe data\add_quote_items.py

The customer message lists these items. Quotes made before this column existed have none
and fall back to the project's saved measurements. Safe to run twice.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import db  # noqa: E402

try:
    db.execute("alter table quotations add column if not exists items jsonb")
    print("quotations.items is ready")
finally:
    db.close_pool()
