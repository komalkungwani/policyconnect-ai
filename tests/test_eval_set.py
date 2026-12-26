"""The core eval set must stay usable: right fields, valid grades, and every slug a real scheme."""
import json
from pathlib import Path

import pytest

SET = Path(__file__).resolve().parent.parent / "eval" / "golden_core5.jsonl"
FIELDS = {"id", "type", "query", "search_query", "person", "tests", "label_terms", "grades", "must_not",
          "hidden_not", "expect_no_clear_match", "notes", "labeled_by", "why"}


def rows():
    return [json.loads(line) for line in SET.read_text().splitlines() if line.strip()]


def test_fields_and_grades():
    rs = rows()
    assert len(rs) >= 5 and len({r["id"] for r in rs}) == len(rs)
    for r in rs:
        assert FIELDS <= set(r), r["id"]
        assert all(g in (1, 2, 3) for g in r["grades"].values()), r["id"]
        graded, bad = set(r["grades"]), set(r["must_not"]) | set(r["hidden_not"])
        assert not graded & bad, f"{r['id']}: a slug is both graded and must-not"
        assert r["expect_no_clear_match"] == (not r["grades"]), r["id"]
        assert graded | bad == set(r["why"]), f"{r['id']}: every graded or wrong scheme needs a reason in why"


def test_every_slug_is_a_scheme():
    psycopg = pytest.importorskip("psycopg")
    from schemes import db
    try:
        conn = db.connect()
    except psycopg.OperationalError:
        pytest.skip("no database")
    known = {s for (s,) in conn.execute("SELECT slug FROM schemes")}
    for r in rows():
        missing = (set(r["grades"]) | set(r["must_not"]) | set(r["hidden_not"])) - known
        assert not missing, f"{r['id']}: {missing}"


def test_intent_cases_and_checks():
    """Intent cases parse, and the checker passes a right intent and catches a wrong one (no LLM)."""
    import sys
    sys.path.insert(0, str(SET.parent.parent / "scripts"))
    from run_intent_eval import CASES, check
    from schemes.chat.intent import Intent
    cases = [json.loads(line) for line in CASES.read_text().splitlines() if line.strip()]
    assert len({c["id"] for c in cases}) == len(cases) >= 20
    c = next(c for c in cases if c["id"] == "i14")
    good = Intent(type="followup", text=c["msg"], followup="refine", from_shown=True, need="coaching fees")
    assert check(c, good) == []
    wrong = Intent(type="followup", text=c["msg"], followup="chances", need="coaching fees")
    assert any(b.startswith("followup") for b in check(c, wrong))


def test_save_labels_from_the_page(tmp_path):
    """The eval page's Save: labels move between grades / must_not / hidden_not, reasons are required,
    and a bad request writes nothing."""
    from schemes import evalset
    f = tmp_path / "set.jsonl"
    f.write_text(SET.read_text())
    known = {"us", "dlbe", "sui", "kcc"}
    row = evalset.save_labels("c01", {
        "us": {"label": "2", "reason": "owner: central-like", "priority": 1},
        "dlbe": {"label": "hidden", "reason": "minority only"},
        "sui": {"label": "none", "reason": ""},
        "kcc": {"label": "1", "reason": "loans", "priority": None},
    }, known, path=f)
    assert row["grades"]["us"] == 2 and row["priority"]["us"] == 1
    assert "dlbe" in row["hidden_not"] and "dlbe" not in row["grades"]
    assert "sui" not in row["must_not"] and "sui" not in row["why"]
    assert row["why"]["kcc"] == "loans"
    before = f.read_text()
    with pytest.raises(ValueError, match="add a reason"):
        evalset.save_labels("c01", {"us": {"label": "3", "reason": ""}}, known, path=f)
    with pytest.raises(ValueError, match="not a scheme"):
        evalset.save_labels("c01", {"nope": {"label": "3", "reason": "x"}}, known, path=f)
    assert f.read_text() == before  # nothing written on a bad request


def test_run_all_gives_shown_and_expected():
    """The eval page's run: every question gets scores, the bot's top 10 (labelled) and the expected list."""
    psycopg = pytest.importorskip("psycopg")
    from schemes import db, evalset
    try:
        conn = db.connect()
    except psycopg.OperationalError:
        pytest.skip("no database")
    res = evalset.run_all(conn)
    assert res["summary"]["n"] == len(evalset.load())
    for q in res["questions"]:
        assert all(x["label"] in evalset.LABELS for x in q["shown"]) and [x["pos"] for x in q["shown"]] == list(range(1, len(q["shown"]) + 1))
        assert {x["slug"] for x in q["expected"]} == set(next(r for r in evalset.load() if r["id"] == q["id"])["grades"])
        assert all(x["slug"] in res["schemes"] for x in q["shown"])
