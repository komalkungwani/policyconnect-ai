"""Postgres storage for SchemeRecords: connection, row builders and an upsert.

The database is the source of truth for the app; the .json/.md files are the cleaning output
we load from. Connection string comes from DATABASE_URL (default: the local `policyconnect`
database over the Unix socket, which needs no password).
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from schemes.record import SchemeRecord

SCHEMA = Path(__file__).resolve().parent.parent / "db" / "schema.sql"
DEFAULT_URL = "postgresql:///policyconnect"

# Columns of `schemes` that come straight from SchemeRecord.to_dict(), same name.
SCHEME_COLUMNS = [
    "id", "slug", "url", "name", "short_title", "level", "state", "ministry", "department",
    "implementing_agency", "scheme_type", "scheme_for", "target_beneficiaries", "categories",
    "sub_categories", "tags", "benefit_type", "dbt", "open_date", "close_date", "brief_description",
    "description", "benefits", "eligibility", "exclusions", "documents_required", "application",
    "faqs", "references", "definitions", "eligibility_check_url", "incomplete_sections", "fetched_at",
]
JSON_COLUMNS = {"application", "faqs", "references", "definitions"}
FILTER_LISTS = ["states", "gender", "caste", "residence", "marital_status", "employment_status", "occupation"]
FILTER_FLAGS = ["minority", "disability", "bpl", "economic_distress", "gov_employee", "student"]


def connect(url: str | None = None):
    import psycopg  # imported here so the rest of the package works without the driver

    return psycopg.connect(url or os.environ.get("DATABASE_URL", DEFAULT_URL))


def create_schema(conn) -> None:
    conn.execute(SCHEMA.read_text())


def scheme_row(rec: SchemeRecord) -> dict:
    """The `schemes` row: plain values, JSON parts as Python lists (wrapped for JSONB on insert)."""
    d = rec.to_dict()
    row = {c: d.get(c) for c in SCHEME_COLUMNS}
    for c in ("target_beneficiaries", "categories", "sub_categories", "tags", "incomplete_sections"):
        row[c] = row[c] or []
    for c in ("brief_description", "description", "benefits", "eligibility", "exclusions", "documents_required"):
        row[c] = row[c] or ""
    for c in JSON_COLUMNS:
        row[c] = row[c] or []
    row["dbt"] = bool(row["dbt"])
    row["content_hash"] = rec.content_hash
    return row


def filters_row(rec: SchemeRecord) -> dict | None:
    """The `scheme_filters` row, or None when the scheme has no filter data."""
    if rec.filters is None:
        return None
    f = rec.to_dict()["filters"]
    ranges = [r for r in (f.get("age") or {}).values() if isinstance(r, dict)]
    row = {"scheme_id": rec.id, "states": list(f.get("beneficiary_states") or [])}
    for name in FILTER_LISTS[1:]:
        row[name] = list(f.get(name) or [])
    row["age_min"] = min((r["gte"] for r in ranges if r.get("gte") is not None), default=None)
    row["age_max"] = max((r["lte"] for r in ranges if r.get("lte") is not None), default=None)
    row["age_by_group"] = dict(f.get("age") or {})
    for name in FILTER_FLAGS:
        row[name] = bool(f.get(name))
    return row


def question_rows(rec: SchemeRecord) -> list[dict]:
    """One `eligibility_questions` row per question, numbered in asking order."""
    rows = []
    for i, q in enumerate(rec.to_dict().get("eligibility_questions") or [], start=1):
        rows.append({
            "scheme_id": rec.id, "position": i, "question_id": q.get("id") or "",
            "question": q["question"], "type": q.get("type") or "string",
            "options": list(q.get("options") or []), "required": bool(q.get("required", True)),
            "shown_if": q.get("shown_if"), "profile_field": q.get("profile_field"),
            "pass_answer": q.get("pass_answer"), "notes": list(q.get("notes") or []),
        })
    return rows


def _insert(table: str, row: dict, conflict: str | None = None) -> tuple[str, dict]:
    from psycopg.types.json import Jsonb

    cols = list(row)
    vals = {c: Jsonb(v) if isinstance(v, (dict, list)) and (c in JSON_COLUMNS or c in ("age_by_group", "shown_if")) else v
            for c, v in row.items()}
    quoted = ", ".join(f'"{c}"' for c in cols)
    sql = f"INSERT INTO {table} ({quoted}) VALUES ({', '.join(f'%({c})s' for c in cols)})"
    if conflict:
        updates = ", ".join(f'"{c}" = EXCLUDED."{c}"' for c in cols if c != conflict)
        sql += f' ON CONFLICT ("{conflict}") DO UPDATE SET {updates}' + (', updated_at = now()' if table == 'schemes' else '')
    return sql, vals


def known_hashes(conn) -> dict[str, str]:
    """content_hash of every fully loaded scheme (one without a search chunk counts as not loaded)."""
    return dict(conn.execute("SELECT s.id, s.content_hash FROM schemes s "
                             "JOIN search_chunks c ON c.scheme_id = s.id").fetchall())


def search_row(rec: SchemeRecord) -> dict:
    """The `search_chunks` row: the scheme's one search text and its hash."""
    text = rec.search_text()
    return {"scheme_id": rec.id, "text": text, "text_hash": hashlib.sha256(text.encode()).hexdigest()[:16]}


def upsert_scheme(conn, rec: SchemeRecord) -> None:
    """Insert or replace one scheme with its filters and questions, in one transaction."""
    with conn.transaction():
        conn.execute(*_insert("schemes", scheme_row(rec), conflict="id"))
        conn.execute("DELETE FROM scheme_filters WHERE scheme_id = %s", (rec.id,))
        conn.execute("DELETE FROM eligibility_questions WHERE scheme_id = %s", (rec.id,))
        if (f := filters_row(rec)) is not None:
            conn.execute(*_insert("scheme_filters", f))
        for q in question_rows(rec):
            conn.execute(*_insert("eligibility_questions", q))
        conn.execute(*_insert("search_chunks", search_row(rec), conflict="scheme_id"))
