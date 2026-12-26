"""Row builders (no database needed) + one round trip against a real Postgres when available."""

import json
import uuid
from pathlib import Path

import pytest

from schemes import db
from schemes.record import load_record

CLEAN = Path(__file__).resolve().parent.parent / "Documents" / "SchemesClean"


def _itg():
    return load_record(CLEAN / "itg.json")


def test_scheme_row_has_every_column_and_hash():
    rec = _itg()
    row = db.scheme_row(rec)
    assert set(db.SCHEME_COLUMNS) <= set(row) and row["content_hash"] == rec.content_hash
    assert row["slug"] == "itg" and row["state"] == "Rajasthan" and isinstance(row["faqs"], list)
    json.dumps({c: row[c] for c in db.JSON_COLUMNS})  # JSON parts are plain JSON


def test_filters_row_uses_arrays_and_widest_age():
    row = db.filters_row(_itg())
    assert row["states"] == ["Rajasthan"] and row["gender"] == ["Female"] and row["caste"] == ["All"]
    assert row["occupation"] == [] and (row["age_min"], row["age_max"]) == (14, 40)
    assert row["age_by_group"] == {"female": {"gte": 14, "lte": 40}} and row["student"] is False


def test_question_rows_keep_order_and_branching():
    rows = db.question_rows(_itg())
    assert [r["position"] for r in rows] == list(range(1, len(rows) + 1))
    assert rows[0]["shown_if"] is None and rows[1]["shown_if"] is not None
    assert rows[0]["options"] == ["Yes", "No"]


def _conn_or_skip():
    try:
        return db.connect()
    except Exception as e:  # no local Postgres: the unit tests above still run
        pytest.skip(f"no database: {e}")


def test_upsert_round_trip_and_array_filter():
    """Writes into a throwaway schema, so the real tables are never touched."""
    conn = _conn_or_skip()
    schema = f"test_{uuid.uuid4().hex[:8]}"
    try:
        conn.execute(f"CREATE SCHEMA {schema}")
        conn.execute(f"SET search_path TO {schema}")
        db.create_schema(conn)
        rec = _itg()
        db.upsert_scheme(conn, rec)
        db.upsert_scheme(conn, rec)  # second write replaces, never duplicates
        assert db.known_hashes(conn) == {rec.id: rec.content_hash}
        n_q = conn.execute("SELECT count(*) FROM eligibility_questions").fetchone()[0]
        assert n_q == len(rec.eligibility_questions)
        # values with commas are passed as parameters, so they are never split
        hit = conn.execute(
            "SELECT s.slug FROM scheme_filters f JOIN schemes s ON s.id = f.scheme_id "
            "WHERE f.states && %s AND f.gender && %s AND %s BETWEEN f.age_min AND f.age_max",
            (["Rajasthan", "All"], ["Female", "All"], 20)).fetchall()
        miss = conn.execute("SELECT count(*) FROM scheme_filters WHERE gender && %s",
                            (["Male"],)).fetchone()[0]
        assert hit == [("itg",)] and miss == 0
    finally:
        conn.rollback()
        conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        conn.commit()
        conn.close()
