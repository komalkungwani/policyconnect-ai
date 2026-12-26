"""Load cleaned schemes (<slug>.json from scripts/clean.py) into Postgres.

    .venv/bin/python scripts/load_db.py                                  # Documents/SchemesCleanAll
    .venv/bin/python scripts/load_db.py --src Documents/SchemesClean     # the 8 samples

Safe to re-run: creates the tables if missing, and skips schemes whose content_hash is
unchanged, so only new or edited schemes are written. Local only: no network.
Database: DATABASE_URL, default postgresql:///policyconnect.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from schemes import db  # noqa: E402
from schemes.record import load_record  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--src", default=str(ROOT / "Documents/SchemesCleanAll"))
    ap.add_argument("--db", default=None, help="database URL (default: DATABASE_URL or local policyconnect)")
    args = ap.parse_args()

    paths = sorted(p for p in Path(args.src).glob("*.json") if not p.name.startswith("_"))
    start = time.time()
    added = updated = same = failed = 0
    with db.connect(args.db) as conn:
        db.create_schema(conn)
        conn.commit()
        hashes = db.known_hashes(conn)
        for p in paths:
            try:
                rec = load_record(p)
                old = hashes.get(rec.id)
                if old == rec.content_hash:
                    same += 1
                    continue
                db.upsert_scheme(conn, rec)
                conn.commit()
                added, updated = (added + 1, updated) if old is None else (added, updated + 1)
            except Exception as e:  # keep going; report at the end
                conn.rollback()
                failed += 1
                print(f"FAILED {p.name}: {type(e).__name__}: {e}", file=sys.stderr)
        total = conn.execute("SELECT count(*) FROM schemes").fetchone()[0]
    print(f"{len(paths)} files: {added} added, {updated} updated, {same} unchanged, {failed} failed "
          f"in {time.time() - start:.1f}s; {total} schemes in the database")


if __name__ == "__main__":
    main()
