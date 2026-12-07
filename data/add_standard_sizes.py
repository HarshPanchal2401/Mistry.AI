r"""Standard sizes: when the owner says 'king size bed', the size is known, so nobody asks for it.

Adds furniture_types.standard_sizes (jsonb):
    {"king": {"width_ft": 6, "depth_ft": 6.25, "words": "king size, kingsize", "mattress": "king_foam"}, ...}
'words' are other ways the owner says it. 'mattress' is the matching mattress when the owner just says
"with mattress". Bed sizes match the mattress catalogue (king 6 x 6.25 ft, queen 5 x 6.25, ...).
Add sizes for other types the same way. Safe to run again.

    .venv\Scripts\python.exe data\add_standard_sizes.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from psycopg.types.json import Jsonb  # noqa: E402

from backend import db  # noqa: E402

SIZES = {
    "FRN-004": {  # Hydraulic Bed: width x length (depth_ft)
        "king": {"width_ft": 6, "depth_ft": 6.25, "words": "king size, kingsize, king bed", "mattress": "king_foam"},
        "queen": {"width_ft": 5, "depth_ft": 6.25, "words": "queen size, queensize, queen bed", "mattress": "queen_foam"},
        "double": {"width_ft": 4.5, "depth_ft": 6, "words": "double size, 4.5 ft bed", "mattress": "double_foam"},
        "single": {"width_ft": 3, "depth_ft": 6, "words": "single size, single bed, 3 ft bed", "mattress": "single_foam"},
    },
}


def main() -> None:
    statements = [("alter table furniture_types add column if not exists standard_sizes jsonb", None)]
    statements += [("update furniture_types set standard_sizes = %s where furniture_id = %s", (Jsonb(s), fid))
                   for fid, s in SIZES.items()]
    db.batch(statements)
    for fid, s in SIZES.items():
        print(fid, ", ".join(f"{k} {v['width_ft']} x {v['depth_ft']} ft" for k, v in s.items()))


if __name__ == "__main__":
    try:
        main()
    finally:
        db.close_pool()
