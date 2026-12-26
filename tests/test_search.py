"""Search chunk, model registry and filter rules (no model download or database needed)."""

from pathlib import Path

import pytest

from schemes import db
from schemes.models import embedding_names, get_embedder, load_config
from schemes.record import load_record
from schemes.search import OPEN_SQL, _filter_sql, _why

CLEAN = Path(__file__).resolve().parent.parent / "Documents" / "SchemesClean"


def test_search_text_is_one_chunk_with_header_and_three_sections():
    rec = load_record(CLEAN / "itg.json")
    text = rec.search_text()
    head = text.splitlines()[0]
    assert head.startswith("Incentive To Girls") and "Rajasthan" in head
    assert "## Description" in text and "## Benefits" in text and "## Eligibility" in text
    assert "## FAQ" not in text and "Documents" not in text.split("## Eligibility")[0].split("\n", 1)[0]
    assert "15,000" in text  # a benefit amount is in the chunk


def test_search_row_hash_follows_text():
    rec = load_record(CLEAN / "itg.json")
    row = db.search_row(rec)
    assert row["text"] == rec.search_text() and len(row["text_hash"]) == 16
    assert db.search_row(rec)["text_hash"] == row["text_hash"]


def test_model_registry_default_and_override(monkeypatch):
    assert load_config()["embedding"]["default"] in embedding_names()
    emb = get_embedder("bge-m3")
    assert (emb.dims, emb.table, emb.max_tokens) == (1024, "scheme_vectors_bge_m3", 8192)
    monkeypatch.setenv("EMBEDDING_MODEL", "bge-m3")
    assert get_embedder() is emb  # loaded once, reused
    with pytest.raises(KeyError):
        get_embedder("no-such-model")


def test_filter_rules():
    where, params = _filter_sql("Karnataka", "Male", "Scheduled Caste (SC)")
    assert params == {"states": ["Karnataka", "All"], "castes": ["Scheduled Caste (SC)", "All"],
                      "genders": ["Male", "All", "Male"]}
    assert "f.states = '{}'" in where and "f.gender && %(genders)s" in where
    assert "f.student" not in where  # student not asked yet = no student filter
    assert _filter_sql(None, None, None) == (OPEN_SQL, {})  # nothing asked = only "not closed"
    where_s, _ = _filter_sql(None, None, None, student=False)
    assert where_s == f"{OPEN_SQL} AND NOT f.student"
    assert _filter_sql(None, None, None, student=True)[0] == OPEN_SQL  # students also see general schemes


def test_why_names_own_state_and_persona_matches():
    row = {"state": "Rajasthan", "gender": ["Female"], "caste": ["Scheduled Caste (SC)"],
           "occupation": ["Farmer"], "student": True}
    person = dict(state="Rajasthan", gender="Female", caste="Scheduled Caste (SC)",
                  occupation="Farmer", student=True)
    assert _why(row, **person) == ["own state", "for Farmer", "for students", "for Female",
                                   "for Scheduled Caste (SC)"]
    general = {"state": None, "gender": ["All"], "caste": ["All"], "occupation": [], "student": False}
    assert _why(general, **person) == []
    open_caste = dict(row, caste=["All", "Scheduled Caste (SC)"])  # "All" means not caste-specific
    assert "for Scheduled Caste (SC)" not in _why(open_caste, **person)


def test_gender_filter_in_database():
    """Female-only and Transgender-only schemes are hidden from men; Male-only hides no one."""
    psycopg = pytest.importorskip("psycopg")
    try:
        conn = db.connect()
    except psycopg.OperationalError:
        pytest.skip("no database")
    with conn:
        def visible(gender):
            where, params = _filter_sql(None, gender, None)
            return {r[0] for r in conn.execute(
                f"SELECT DISTINCT f.gender::text FROM scheme_filters f WHERE {where}", params)}
        men, women, trans = visible("Male"), visible("Female"), visible("Transgender")
        assert "{Female}" not in men and "{Transgender}" not in men and "{Male}" in men
        assert "{Transgender}" not in women and "{Male}" in women and "{Female}" in women
        assert "{Female}" not in trans and "{Transgender}" in trans


def test_llm_registry_and_env(tmp_path, monkeypatch):
    from schemes.models import LLMError, get_llm, load_env
    env = tmp_path / ".env"
    env.write_text("# comment\nTEST_ONLY_KEY = 'abc'\n")
    monkeypatch.delenv("TEST_ONLY_KEY", raising=False)
    load_env(env)
    import os
    assert os.environ["TEST_ONLY_KEY"] == "abc"
    llm = get_llm("groq-qwen38-27b")
    assert llm.provider == "openai" and llm.api_key_env == "GROQ_API_KEY" and "groq.com" in llm.base_url
    monkeypatch.setattr(llm, "api_key_env", "NO_SUCH_KEY_FOR_TEST")
    with pytest.raises(LLMError, match="set NO_SUCH_KEY_FOR_TEST"):
        llm.chat("x", "y")


def test_keyword_query_drops_generic_words():
    psycopg = pytest.importorskip("psycopg")
    try:
        conn = db.connect()
    except psycopg.OperationalError:
        pytest.skip("no database")
    from schemes.search import common_words, keyword_query
    with conn:
        assert {"scheme", "benefit", "elig"} <= common_words(conn)  # in almost every scheme
        q = keyword_query(conn, "I am a farmer, I need a scheme for crop damage")
        assert set(q.replace("'", "").split(" | ")) == {"farmer", "crop", "damag"}
        assert keyword_query(conn, "benefits of the scheme") == ""  # nothing left: meaning-search only


def test_topic_words_are_kept():
    psycopg = pytest.importorskip("psycopg")
    try:
        conn = db.connect()
    except psycopg.OperationalError:
        pytest.skip("no database")
    from schemes.search import keyword_query
    with conn:
        assert "educ" in keyword_query(conn, "I need an education loan")  # 32% of schemes: still a topic


def test_closed_schemes_never_show():
    psycopg = pytest.importorskip("psycopg")
    try:
        conn = db.connect()
    except psycopg.OperationalError:
        pytest.skip("no database")
    with conn:
        where, params = _filter_sql("Karnataka", "Female", "Scheduled Caste (SC)", student=False)
        slugs = {r[0] for r in conn.execute(
            f"SELECT s.slug FROM schemes s JOIN scheme_filters f ON f.scheme_id = s.id WHERE {where}", params)}
        assert "sui" not in slugs          # Stand-Up India closed 2025-03-31
        assert "issscste" in slugs         # open schemes still there
