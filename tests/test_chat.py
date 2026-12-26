"""Chat: rule intent (no model), tools and the flow on the real database (skipped without it).
The LLM is replaced by the rules here, so tests are fast, free and the same every run."""

import pytest

from schemes.chat import engine, tools
from schemes.chat.intent import parse


def test_rules_intent_types():
    it = parse("I am a farmer, what schemes are there for me?")
    assert (it.type, it.occupation, it.need, it.for_whom) == ("persona", "Farmer", None, "self")
    it = parse("Main kisan hoon aur mujhe solar pump chahiye")
    assert it.type == "persona_need" and it.occupation == "Farmer" and "solar pump" in it.need
    it = parse("Which schemes give a loan without collateral?")
    assert it.type == "open" and it.occupation is None and "collateral" in it.search_query
    assert parse("mere bete ki padhai ke liye madad").for_whom == "son"
    assert parse("which one gives the most money?", has_results=True).followup == "money"
    assert parse("which one gives the most money?", has_results=False).type != "followup"


@pytest.fixture(scope="module")
def conn():
    psycopg = pytest.importorskip("psycopg")
    from schemes import db
    try:
        c = db.connect()
    except psycopg.OperationalError:
        pytest.skip("no database")
    yield c
    c.close()


def test_eligibility_follows_branching(conn):
    # KSSK: question 6 "Select your area" leads to different questions for Urban and Rural
    a = {"doYou": "Yes", "isThere": "Yes", "doYouBelong": "Yes", "haveYou": "Yes", "areYou": "Yes"}
    q = tools.eligibility_next(conn, "kssk", a)
    assert q["id"] == "selectYour" and q["number"] == 6
    assert tools.eligibility_next(conn, "kssk", a | {"selectYour": "Rural Area"})["id"] == "doesYourFamilys"
    assert tools.eligibility_next(conn, "kssk", a | {"selectYour": "Urban Area"})["id"] == "doesYour"
    assert tools.eligibility_next(conn, "kssk", {"doYou": "No"})["done"]  # branch ends


def test_find_scheme_by_name(conn):
    assert tools.find_scheme_by_name(conn, "pm kisan")[0]["slug"] == "pm-kisan"
    assert tools.find_scheme_by_name(conn, "KSSK")[0]["slug"] == "kssk"
    assert tools.find_scheme_by_name(conn, "fasal bima yojana")[0]["slug"] == "pmfby"


def test_ask_basics_order():
    assert tools.ask_basics({}) == "state"
    assert tools.ask_basics({"state": "Bihar", "gender": "Male"}) == "caste"
    assert tools.ask_basics({"state": "Bihar", "gender": "Male", "caste": "General", "student": False}) is None


def test_flow_farmer(conn, monkeypatch):
    monkeypatch.setattr(engine, "parse_llm", lambda t, has_results=False, previous=None, history=None, asking_about=None: parse(t, has_results=has_results))
    st = engine.new_state()
    types = lambda r: [b["type"] for b in r["blocks"]]
    r = engine.handle(conn, st, {"text": "I am a farmer, what schemes are there for me?"})
    assert st["awaiting"] == "who"  # always asked: "I am…" users still ask for relatives
    r = engine.handle(conn, st, {"action": "who", "value": "self"})
    assert "select" in types(r) and st["awaiting"] == "basic:state"
    for v in ["Rajasthan", "Male", "General", False]:
        r = engine.handle(conn, st, {"action": "basic", "value": v})
    assert "needs" in types(r) and len(st["pool"]) > 12
    labels = [n["label"] for n in st["needs"]]
    r = engine.handle(conn, st, {"action": "need", "value": labels.index("Land & water") if "Land & water" in labels else 0})
    cards = next(b for b in r["blocks"] if b["type"] == "cards")["items"]
    assert cards and all(c["state"] in ("Rajasthan", "Central") for c in cards)


def test_relative_resets_person(conn, monkeypatch):
    monkeypatch.setattr(engine, "parse_llm", lambda t, has_results=False, previous=None, history=None, asking_about=None: parse(t, has_results=has_results))
    st = engine.new_state()
    st.update(for_whom="self", person={"state": "Bihar", "gender": "Male", "caste": "General", "student": False})
    r = engine.handle(conn, st, {"text": "mere bete ki coaching fees ke liye madad"})
    assert st["for_whom"] == "son" and st["person"] == {}  # asked again, about the son
    assert "bete ke liye" in r["blocks"][0]["text"]  # Hinglish message → Hinglish reply


def test_speaker_job_not_used_for_relative(conn, monkeypatch):
    monkeypatch.setattr(engine, "parse_llm", lambda t, has_results=False, previous=None, history=None, asking_about=None: parse(t, has_results=has_results))
    st = engine.new_state()
    engine.handle(conn, st, {"text": "mere bete ki coaching fees ke liye madad chahiye, main machhuara hoon"})
    assert st["for_whom"] == "son" and st["intent"]["occupation"] is None
    assert "fisher" not in st["intent"]["search_query"].lower() and "coaching" in st["intent"]["search_query"]


def test_named_scheme_is_answered_alone(conn, monkeypatch):
    """'PMFBY benefits kya hai' with a list on screen → about PMFBY only, never a comparison."""
    calls = []
    monkeypatch.setattr(engine, "parse_llm", lambda t, has_results=False, previous=None, history=None, asking_about=None: parse(t, has_results=has_results))
    monkeypatch.setattr(engine, "answer_about", lambda conn, slug, q, lang="English": calls.append((slug, lang)) or [])
    monkeypatch.setattr(engine, "compare_money", lambda *a: calls.append("compare") or [])
    st = engine.new_state()
    st.update(for_whom="self", list=["pmfby", "kcc", "smam"], shown=3)
    engine.handle(conn, st, {"text": "Pradhan Mantri Fasal Bima Yojna (PMFBY). benefits kya hai bhai eske"})
    assert calls == [("pmfby", "Hinglish (Hindi written in Roman letters)")]


def test_language_detection():
    assert engine.language("What documents are needed?") == "English"
    assert engine.language("benefits kya hai bhai eske").startswith("Hinglish")
    assert engine.language("इसके फायदे क्या हैं").startswith("Hindi")


def test_pool_keeps_only_relevant(conn):
    """A need question gets a small relevant pool, not a fixed 50 (the Punjab crop-damage case)."""
    p = {"state": "Punjab", "gender": "Male", "caste": "Other Backward Class (OBC)", "student": False}
    pool, _ = tools.find_schemes(conn, "I am a farmer, I need a scheme for crop damage", p, "Farmer")
    assert 5 <= len(pool) <= 20
    assert "pmfby" in pool[:3]
    names = {c["name"] for c in tools.cards(conn, pool)}
    assert not any("PhD" in n or "Telecom" in n for n in names)
    broad, _ = tools.find_schemes(conn, "I am a farmer", p, "Farmer", broad=True)
    assert len(broad) > len(pool)  # broad questions also add every farmer-tagged scheme


class _FakeLLM:
    """Stands in for the model: returns a fixed JSON, so the checks on its output are tested offline."""
    name = used = "fake"

    def __init__(self, out):
        self.out = out

    def chat_json(self, *a, **k):
        return self.out


def test_llm_need_named_badly_keeps_type_and_details():
    from schemes.chat.intent import parse_llm
    out = {"type": "persona_need", "occupation": "Farmer", "need": "scheme", "for_whom": "self", "followup": None,
           "scheme_name": None, "search_query": "I am a farmer whose crops are damaged by rain, I need compensation"}
    it = parse_llm("mere crops barish se kharab", llm=_FakeLLM(out))
    assert it.type == "persona_need"  # not downgraded to a broad persona because need said "scheme"
    assert it.need is None and "damaged by rain" in it.search_query  # the detail lives in the query
    broad = dict(out, type="persona", need=None, search_query="I am a farmer")
    assert parse_llm("I am a farmer", llm=_FakeLLM(broad)).type == "persona"


class _FakeReranker:
    """Scores by a fixed table, so the keep/order rules are tested without the 2 GB model."""
    def __init__(self, table):
        self.table = table

    def score(self, query, texts):
        return [self.table.get(i, 0.0) for i in range(len(texts))]


def test_rerank_orders_and_cuts(conn, monkeypatch):
    slugs = [r[0] for r in conn.execute("SELECT slug FROM schemes ORDER BY slug LIMIT 8")]
    fake = _FakeReranker({0: 0.05, 1: 0.9, 2: 0.4, 3: 0.02, 4: 0.6, 5: 0.01, 6: 0.3, 7: 0.15})
    monkeypatch.setattr(tools, "get_reranker", lambda: fake)
    info = {}
    keep = tools.rerank(conn, "q", slugs, {"keep_above": 0.10, "min_keep": 3}, info)
    assert keep == [slugs[1], slugs[4], slugs[2], slugs[6], slugs[7]]  # by score, ≥ 0.10 only
    assert info["scored"] == 8 and info["kept"] == 5
    assert info["rest"] == [slugs[0], slugs[3], slugs[5]]  # not dropped: the "Also worth a look" tier
    few = tools.rerank(conn, "q", slugs, {"keep_above": 0.95, "min_keep": 3}, {})
    assert few == [slugs[1], slugs[4], slugs[2]]  # nothing passes: still show the best min_keep


def test_rerank_switch(monkeypatch):
    monkeypatch.setenv("RERANK", "0")
    assert tools.rerank_settings() is None
    monkeypatch.setenv("RERANK", "1")
    assert tools.rerank_settings()["candidates"] > 0


def test_eligibility_goes_to_myscheme(conn):
    """No in-chat check: each scheme links to myScheme's official checker, or its page if it has none."""
    with_check = engine.check_link(tools.get_scheme(conn, "pmfby"))
    assert with_check["action"] == "link" and "check-eligibility/pmfby" in with_check["value"]
    without = engine.check_link(tools.get_scheme(conn, "rflvy"))  # no official checker
    assert without["value"].endswith("/schemes/rflvy") and "rules" in without["label"]
    state = engine.new_state()
    state.update(list=["pmfby", "rflvy"], shown=2)
    out = engine.where_to_check(conn, state)
    links = [b for blk in out if blk["type"] == "buttons" for b in blk["items"]]
    assert [b["action"] for b in links] == ["link", "link"]
    assert "check" not in state and "checked" not in state


def test_refine_keeps_context(conn, monkeypatch):
    """'inme se Haryana wali' filters the shown list by place; other refines re-search with the person kept."""
    state = engine.new_state()
    state.update(person={"state": "Haryana", "gender": "Male", "caste": "General", "student": False},
                 for_whom="self", list=["bvby", "pmfby", "pm-kisan"], shown=3,
                 intent={"type": "persona_need", "occupation": "Farmer", "need": "schemes for small farmers",
                         "search_query": "I am a small farmer from Haryana, I need schemes for small farmers"})
    it = engine.parse_llm.__globals__["Intent"](type="followup", text="esmai se haryana wali", followup="refine", only="own_state")
    out = engine.refine(conn, state, it)
    assert state["list"] == ["bvby"]  # Haryana's own, nothing new, farmer list kept
    assert any(b["type"] == "cards" for b in out)
    seen = {}
    monkeypatch.setattr(engine, "run_search", lambda conn, st: seen.update(st["intent"]) or [])
    it2 = engine.parse_llm.__globals__["Intent"](type="followup", text="sirf loan wale", followup="refine",
                                                 search_query="I am a small farmer from Haryana, I need a loan")
    engine.refine(conn, state, it2)
    assert seen["occupation"] == "Farmer" and seen["search_query"].endswith("I need a loan")


def test_followup_without_kind_is_a_refine():
    from schemes.chat.intent import parse_llm
    out = {"type": "followup", "occupation": None, "need": None, "for_whom": None, "followup": None, "only": "own_state",
           "scheme_name": None, "search_query": "I am a small farmer from Haryana, I need schemes specific to Haryana"}
    it = parse_llm("esmai se haryana wali", has_results=True, previous="x", llm=_FakeLLM(out))
    assert (it.type, it.followup, it.only) == ("followup", "refine", "own_state")


def test_refines_chain(conn, monkeypatch):
    """Follow-up 2 sets 'Haryana only'; follow-up 3 ('inme se loan wale') re-searches but keeps it, and stays inside the list."""
    Intent = engine.parse_llm.__globals__["Intent"]
    state = engine.new_state()
    state.update(person={"state": "Haryana", "gender": "Male", "caste": "General", "student": False},
                 for_whom="self", list=["bvby", "pmfby", "kcc", "sebpu"], shown=4,
                 intent={"type": "persona_need", "occupation": "Farmer", "need": "schemes for small farmers",
                         "search_query": "I am a small farmer from Haryana, I need schemes for small farmers"})
    engine.refine(conn, state, Intent(type="followup", text="haryana wali", followup="refine", only="own_state"))
    assert state["list"] == ["bvby", "sebpu"] and state["only"] == "own_state"
    monkeypatch.setattr(tools, "find_schemes", lambda *a, **k: (["kcc", "sebpu", "bvby", "x-haryana"], {}))
    engine.refine(conn, state, Intent(type="followup", text="inme se loan wale", followup="refine", from_shown=True,
                                      need="loan", search_query="I am a small farmer from Haryana, I need a loan"))
    assert state["list"] == ["sebpu", "bvby"]  # kcc (central) dropped by the lasting filter; only shown ones
    assert state["refines"] == ["haryana wali", "inme se loan wale"]


def test_dates_cover_every_shown_scheme(conn):
    """'enmai se koi 2026 mein valid?' answers for ALL shown schemes, from data, not a search."""
    state = engine.new_state()
    state.update(list=["pm-gkay", "day-nrlm", "sby", "onorc", "sjy"], shown=5)
    out = engine.dates_answer(conn, state)
    body = out[0]["text"]
    assert body.startswith("All 5 are valid now.")  # no end date = still valid
    assert body.count("\n- ✅") == 5
    assert "open until 01 Sep 2027" in body  # PMGKAY's end date
    assert body.count(", no end date") == 4
    assert [c["open"] for c in tools.cards(conn, ["pm-gkay", "sby"])] == ["Open until 01 Sep 2027", "Open"]


def test_ask_mode_lets_list_questions_through(conn, monkeypatch):
    """After 'Ask about this' on one scheme, a question about the list must not be answered about that scheme."""
    from schemes.chat.intent import Intent
    state = engine.new_state()
    state.update(list=["pm-gkay", "day-nrlm", "sby", "onorc", "sjy"], shown=5, awaiting="ask:pm-gkay", lang="Hinglish",
                 person={"state": "Bihar"}, intent={"search_query": "I am a poor beggar, I need money for food"})
    monkeypatch.setattr(engine, "parse_llm", lambda *a, **k: Intent(type="followup", text="x", followup="dates"))
    monkeypatch.setattr(engine, "answer_about", lambda *a, **k: (_ for _ in ()).throw(AssertionError("answered one scheme")))
    out = engine.handle(conn, state, {"text": "enmai se koi aise scheme hai jo abhi 2026 mai bh valid ho ??"})
    assert "abhi valid hain" in out["blocks"][0]["text"] and state["awaiting"] is None  # Hinglish in, Hinglish out
    monkeypatch.setattr(engine, "parse_llm", lambda *a, **k: Intent(type="scheme_name", text="x", scheme_query="PMGKAY"))
    seen = []
    monkeypatch.setattr(engine, "answer_about", lambda conn, slug, *a, **k: seen.append(slug) or [])
    state["awaiting"] = "ask:pm-gkay"
    engine.handle(conn, state, {"text": "isme kitna anaaj milta hai"})
    assert seen == ["pm-gkay"]  # a question about the same scheme stays with it


def test_chosen_state_wins_in_query():
    states = ["Haryana", "Punjab", "Jammu and Kashmir", "Delhi"]
    assert tools.with_state("I am a farmer in Punjab, I need support for crops", "Haryana", states) == \
        "I am a farmer in Haryana, I need support for crops"
    assert tools.with_state("I am a small farmer from haryana", "Haryana", states) == "I am a small farmer from haryana"
    assert tools.with_state("I need a loan", "Delhi", states) == "I need a loan. I live in Delhi."
    assert tools.with_state("I need a loan", None, states) == "I need a loan"


def test_low_scores_become_also_worth_a_look(conn, monkeypatch):
    """Reranker's lower scores aren't dropped: after the best matches, a button shows them."""
    slugs = [r[0] for r in conn.execute("SELECT slug FROM schemes ORDER BY slug LIMIT 12")]
    def fake_find(conn, q, person, occ, broad=False, info=None, keywords=None, ideal_scheme=None):
        info.update(rest=slugs[3:12], scores={}, ms=1, scored=12, kept=3)
        return slugs[:3], {s: [] for s in slugs}
    monkeypatch.setattr(tools, "find_schemes", fake_find)
    state = engine.new_state()
    state.update(person={"state": "Haryana"}, intent={"type": "open", "search_query": "crops", "need": "crops"})
    cards = [b for b in engine.run_search(conn, state) if b["type"] == "cards"][0]
    assert len(cards["items"]) == 3 and cards["more"] == 0 and cards["extra"] == 9
    extra = engine._handle(conn, state, {"action": "extra"}, {})[0]
    assert extra["title"] == "Also worth a look · 9" and len(extra["items"]) == engine.PAGE and extra["more"] == 9 - engine.PAGE
    assert state["list"] == slugs and state["extra"] == []  # follow-ups (dates) now cover them too


def test_no_clear_match_says_so(conn, monkeypatch):
    """Nothing passes keep_above ("subsidy for a smartphone"): the closest few, labelled honestly."""
    slugs = [r[0] for r in conn.execute("SELECT slug FROM schemes ORDER BY slug LIMIT 6")]
    def fake_find(conn, q, person, occ, broad=False, info=None, keywords=None, ideal_scheme=None):
        info.update(rest=slugs[2:], clear=False, scores={}, ms=1, scored=6, kept=2)
        return slugs[:2], {s: [] for s in slugs}
    monkeypatch.setattr(tools, "find_schemes", fake_find)
    state = engine.new_state()
    state.update(person={"state": "Delhi"}, intent={"type": "open", "search_query": "smartphone", "need": "smartphone"})
    out = engine.run_search(conn, state)
    assert any("couldn't find a scheme that clearly matches" in b.get("text", "") for b in out)
    cards = [b for b in out if b["type"] == "cards"][0]
    assert cards["title"] == "Closest I found · 2" and cards["extra"] == 4


def test_which_of_these_helps_with_a_need_is_a_refine():
    """'esmai se kaunsi coaching fees mai help kr skti hai': the LLM may call it "chances", but a
    question with a need is narrowing the list, not asking about eligibility."""
    from schemes.chat.intent import parse_llm
    reply = ({"type": "followup", "followup": "chances", "need": "coaching fees for class 11",
                        "search_query": "student finishing class 10, needs help with IIT JEE coaching fees in class 11"})
    it = parse_llm("esmai se kaunsi 11th class ki studies mai help kr skti hai coaching fees mai",
                   has_results=True, previous=None, history=[], asking_about=None, llm=_FakeLLM(reply))
    assert it.type == "followup" and it.followup == "refine" and it.from_shown


def test_fixed_sentences_follow_the_language(conn):
    """Bot's own sentences: English for English, Hinglish for Hinglish (hand-written, not LLM)."""
    en, hg = engine.new_state(), engine.new_state()
    hg["lang"] = engine.language("mai ek student hu mjhe help chye padne mai")
    assert engine.hi(hg) and not engine.hi(en)
    assert engine.ask_who(en)[0]["text"] == "Who are these schemes for?"
    assert engine.ask_who(hg)[0]["text"] == "Ye schemes kiske liye dhoondhun?"
    assert engine.where_to_check(conn, hg)[0]["text"].startswith("Pehle kuch schemes")
    assert engine.language("I am a farmer and need a loan") == "English"


def test_scheme_name_left_empty_comes_from_the_words():
    """Intent eval miss i11: the LLM typed scheme_name but left the name out ("PM Kisan kya hai")."""
    from schemes.chat.intent import parse_llm
    it = parse_llm("PM Kisan kya hai", has_results=False, previous=None, history=[], asking_about=None,
                   llm=_FakeLLM({"type": "scheme_name", "scheme_name": None, "search_query": "PM Kisan scheme"}))
    assert it.type == "scheme_name" and it.scheme_query == "pm kisan"


def test_from_shown_makes_a_new_search_a_refine():
    """Intent eval miss i17: "inme se sirf loan wale" came back as a new search with from_shown true."""
    from schemes.chat.intent import parse_llm
    reply = {"type": "persona_need", "from_shown": True, "need": "loan", "occupation": "Farmer",
             "search_query": "I am a small farmer from Haryana, I need a loan"}
    it = parse_llm("inme se sirf loan wale", has_results=True, previous="I am a small farmer from Haryana",
                   history=[], asking_about=None, llm=_FakeLLM(reply))
    assert it.type == "followup" and it.followup == "refine" and it.from_shown
    fresh = parse_llm("inme se sirf loan wale", has_results=False, previous=None, history=[], asking_about=None,
                      llm=_FakeLLM(reply))
    assert fresh.type != "followup"  # nothing shown yet: it stays a search


def test_hyde_text_is_used_for_meaning_search(monkeypatch):
    """The intent's imagined ideal scheme feeds meaning search only when HyDE is switched on."""
    from schemes.chat.intent import parse_llm
    reply = {"type": "open", "need": "money for food", "search_query": "I need money for food",
             "ideal_scheme": "A scheme that gives poor families free food grain every month."}
    it = parse_llm("khane ke liye paise chahiye", has_results=False, previous=None, history=[], asking_about=None,
                   llm=_FakeLLM(reply))
    assert it.ideal_scheme.startswith("A scheme that gives poor families")
    monkeypatch.setenv("HYDE", "1")
    assert tools.hyde_query(it.search_query, it.ideal_scheme) == \
        "I need money for food. A scheme that gives poor families free food grain every month."
    monkeypatch.setenv("HYDE", "0")
    assert tools.hyde_query(it.search_query, it.ideal_scheme) is None
