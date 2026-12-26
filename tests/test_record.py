"""Tests for the clean format (schemes/record.py, scripts/clean.py). No network."""

import json
from pathlib import Path

from schemes import SchemeRecord, load_scheme
from schemes.record import clean_md, tree_to_md

ROOT = Path(__file__).resolve().parent.parent
OFFICIAL = ROOT / "Documents" / "SchemesJson"


def rec(slug):
    return SchemeRecord.from_raw(json.loads((OFFICIAL / f"{slug}.json").read_text()))


def test_labels_replace_label_value_pairs():
    r = rec("rcmrf-mh")
    assert (r.id, r.slug, r.short_title) == ("641d9453ed6317c1931b1134", "rcmrf-mh", "RCMRF-MH")
    assert (r.level, r.state, r.benefit_type) == ("state", "Rajasthan", "Cash")
    assert r.department == "Medical, Health and Family Welfare Department"
    assert r.categories == ["Health & Wellness"]
    assert r.url == "https://www.myscheme.gov.in/schemes/rcmrf-mh"


def test_every_section_is_markdown_without_tree_or_html_leftovers():
    for p in sorted(OFFICIAL.glob("*.json")):
        r = SchemeRecord.from_raw(json.loads(p.read_text()))
        d = r.to_dict()
        text = json.dumps(d, ensure_ascii=False)
        assert '"children"' not in text and "&quot;" not in text and "&#39;" not in text and "<br>" not in text
        assert r.description and r.benefits and r.eligibility and r.documents_required, p.stem
        assert r.application and r.faqs and all(f.q and f.a for f in r.faqs), p.stem


def test_no_text_lost_against_the_raw_model():
    for p in sorted(OFFICIAL.glob("*.json")):
        s, r = load_scheme(p), SchemeRecord.from_raw(json.loads(p.read_text()))
        for line in s.eligibility_text.splitlines():
            assert " ".join(line.split())[:30] in r.eligibility, (p.stem, line)
        assert [f.question.strip() for f in s.faqs] == [f.q for f in r.faqs]


def test_list_after_link_is_not_glued():
    # myScheme's own process_md loses the line break after a link: "...portal.](url)1. Click on login."
    steps = rec("itg").application[0].steps
    assert "](https://rajkisan.rajasthan.gov.in/)\n2. Click on login." in steps


def test_round_trip_and_markdown_page():
    r = rec("rcmrf-mh")
    again = SchemeRecord.from_dict(json.loads(json.dumps(r.to_dict())))
    assert again == r
    page = r.to_markdown()
    assert page.startswith("---\n") and "\n# Rajasthan Chief Minister's Relief Fund - Medical Help (RCMRF-MH)\n" in page
    for heading in ("## Benefits", "## Eligibility", "## Application Process", "### Offline",
                    "## Documents Required", "## Frequently Asked Questions"):
        assert heading in page


def test_tree_to_md_handles_marks_links_tables_and_wrappers():
    tree = [
        {"type": "align_justify", "children": [{"type": "paragraph", "children": [
            {"text": "Step 1:", "bold": True}, {"text": " visit "},
            {"type": "link", "href": "example.gov.in", "children": [{"text": "portal"}]}]}]},
        {"type": "ol_list", "children": [
            {"type": "list_item", "children": [{"text": "one"}]},
            {"type": "list_item", "children": [{"text": ""}]},
            {"type": "list_item", "children": [{"text": "two", "italic": True}]}]},
        {"type": "table", "children": [
            {"type": "table_row", "children": [{"type": "table_cell", "children": [{"text": "A"}]},
                                               {"type": "table_cell", "children": [{"text": "B"}]}]},
            {"type": "table_row", "children": [{"type": "table_cell", "children": [{"text": "1"}]},
                                               {"type": "table_cell", "children": [{"text": "2"}]}]}]},
    ]
    assert tree_to_md(tree) == (
        "**Step 1:** visit [portal](https://example.gov.in)\n\n"
        "1. one\n2. _two_\n\n"
        "| A | B |\n| --- | --- |\n| 1 | 2 |"
    )


def test_clean_md_decodes_entities_and_drops_br():
    assert clean_md("Say &quot;hi&quot; &amp; it&#39;s\n<br>\n\n- a\n- \n- b\n") == "Say \"hi\" & it's\n\n- a\n- b"


# --- enums -------------------------------------------------------------------------
from schemes.enums import NEW_VALUES, ApplicationMode, Category, Level, Other, SchemeFor, State  # noqa: E402


def test_fixed_fields_are_enums_and_survive_a_json_round_trip():
    r = rec("rcmrf-mh")
    assert r.level is Level.STATE and r.state is State.RAJASTHAN
    assert r.categories == [Category.HEALTH]
    assert [a.mode for a in r.application] == [ApplicationMode.ONLINE, ApplicationMode.OFFLINE]
    d = json.loads(json.dumps(r.to_dict()))
    assert d["state"] == "Rajasthan" and d["level"] == "state"  # saved as plain labels
    assert SchemeRecord.from_dict(d).state is State.RAJASTHAN


def test_unknown_enum_value_is_kept_as_other_and_recorded():
    assert Level.parse("state") is Level.STATE and Level.parse("Central") is Level.CENTRAL
    assert SchemeFor.parse("#N/A") is None and State.parse(None) is None and State.parse("") is None
    assert Category.parse("health & wellness") is Category.HEALTH  # case-insensitive
    v = State.parse("Atlantis")
    assert isinstance(v, Other) and v == "Atlantis" and v.enum == "State" and not v.is_known
    assert State.RAJASTHAN.is_known
    assert NEW_VALUES["State"]["Atlantis"] >= 1
    assert json.dumps({"state": v}) == '{"state": "Atlantis"}'  # stored as the plain label


def test_record_with_new_values_round_trips():
    raw = json.loads((OFFICIAL / "itg.json").read_text())
    raw["scheme"]["en"]["schemeContent"]["benefitTypes"] = {"label": "Voucher", "value": "voucher"}
    r = SchemeRecord.from_raw(raw)
    assert isinstance(r.benefit_type, Other) and r.benefit_type == "Voucher"
    again = SchemeRecord.from_dict(json.loads(json.dumps(r.to_dict())))
    assert again.benefit_type == "Voucher" and isinstance(again.benefit_type, Other)


# --- RAG chunks and front matter -----------------------------------------------------
def test_chunks_carry_context_header_and_filterable_metadata():
    r = rec("itg")
    chunks = r.chunks()
    ids = [c["id"] for c in chunks]
    assert len(ids) == len(set(ids))
    assert {"itg:overview:1", "itg:eligibility:1", "itg:application:online:1", "itg:documents:1", "itg:faq:1:1"} <= set(ids)
    elig = next(c for c in chunks if c["id"] == "itg:eligibility:1")
    assert elig["text"].startswith("Incentive To Girls (ITG) | Rajasthan | Eligibility\n\n1. The student should be a native")
    m = elig["metadata"]
    assert m["state"] == "Rajasthan" and m["slug"] == "itg" and m["content_hash"] == r.content_hash
    assert m["url"] == "https://www.myscheme.gov.in/schemes/itg"


def test_long_sections_split_without_breaking_lines():
    from schemes.record import _split
    md = "\n".join(f"- item {i}" + " word" * 20 for i in range(40))
    parts = _split(md, 100)
    assert len(parts) > 1 and all(len(p.split()) <= 100 for p in parts)
    assert "\n".join(parts) == md
    long_line = " ".join(f"Sentence {i} has several words in it." for i in range(100))
    assert all(len(p.split()) <= 100 for p in _split(long_line, 100))


def test_content_hash_ignores_fetch_time_only():
    r = rec("itg")
    h = r.content_hash
    r.fetched_at = "2030-01-01T00:00:00+00:00"
    assert r.content_hash == h
    r.eligibility += "\n5. New rule."
    assert r.content_hash != h


def test_markdown_page_starts_with_front_matter():
    page = rec("itg").to_markdown()
    head = page.split("---\n")[1]
    assert 'slug: "itg"' in head and 'state: "Rajasthan"' in head and "content_hash:" in head


# --- filters (from myscheme.py fetch-filters) ------------------------------------------
from schemes.enums import Caste, Gender  # noqa: E402

SAMPLE_FILTERS = {"states": ["Rajasthan"], "age": {"female": {"gte": 14, "lte": 40}},
                  "gender": ["Female"], "caste": ["All"], "residence": ["Both"], "isStudent": True,
                  "isBpl": False, "occupation": ["Student"]}


def test_filters_parsed_into_enums_and_shown_everywhere():
    raw = json.loads((OFFICIAL / "itg.json").read_text())
    r = SchemeRecord.from_raw(raw, filters=SAMPLE_FILTERS)
    f = r.filters
    assert f.gender == [Gender.FEMALE] and f.caste == [Caste.ALL] and f.student and not f.bpl
    assert f.beneficiary_states == ["Rajasthan"] and f.age == {"female": {"gte": 14, "lte": 40}}
    page = r.to_markdown()
    assert "## Filters" in page and "- **Gender:** Female" in page and "- **Age:** 14–40" in page
    assert "- **Specifically for:** Student" in page and "- **States:** Rajasthan" in page
    overview = next(c for c in r.chunks() if c["section"] == "overview")
    assert "Gender: Female" in overview["text"]
    assert overview["metadata"]["filters"]["gender"] == ["Female"]
    again = SchemeRecord.from_dict(json.loads(json.dumps(r.to_dict())))
    assert again.filters == f


def test_no_filters_means_null_not_empty():
    r = rec("itg")
    assert r.filters is None and r.to_dict()["filters"] is None
    assert "## Filters" not in r.to_markdown()


# --- Check Eligibility questions (myScheme checker, saved by `myscheme.py fetch-questions`) ---
from schemes.record import EligibilityQuestion, profile_field_for, questions_from_myscheme  # noqa: E402

QFIX = Path(__file__).parent / "fixtures" / "eligibility"


def qdata(slug):
    return json.loads((QFIX / f"{slug}.json").read_text())


def test_question_tree_is_flattened_parents_first():
    qs = questions_from_myscheme(qdata("imspesy"))
    assert [q.id for q in qs] == ["areYou", "areYou18", "areYouA", "areYouAMember", "isThe"]
    assert qs[0].question == "Are you a woman/girl?" and qs[0].shown_if is None
    assert qs[1].shown_if == {"areYou": "Yes"} and qs[4].shown_if == {"areYouAMember": "Yes"}
    assert all(q.options == ["Yes", "No"] and q.type == "string" and q.required for q in qs)
    # pass_answer inferred from the tree: "Yes" leads to the next question; the leaf stays None
    assert [q.pass_answer for q in qs] == ["Yes", "Yes", "Yes", "Yes", None]
    # every follow-up comes after the question that reveals it
    pos = {q.id: i for i, q in enumerate(qs)}
    assert all(pos[p] < pos[q.id] for q in qs for p in (q.shown_if or {}))


def test_profile_mapping_on_real_questions():
    assert [q.profile_field for q in questions_from_myscheme(qdata("imspesy"))] == \
        ["gender", "age", "state", None, None]  # "member of a women's SHG" is not gender


def test_profile_mapping_rules():
    cases = {
        "Are you a woman scientist?": "gender",
        "Is your age between 27 years to 60 years?": "age",
        "Are you a native of Rajasthan State?": "state",
        'Are you from "Below Poverty Line"?': "bpl",
        "Are you a student?": "student",
        "Do you have a disability of 40% or more?": "disability",
        "Do you belong to SC/ST category?": "caste",
        "Are you a widow?": "marital_status",
        "Are you a small farmer?": "occupation",
        # not about the applicant, or no clear profile fact
        "Was the fisherman a resident of Puducherry?": None,
        "Are you the legal heir of the missing fisherman?": None,
        "Did you pass the 1st year exam?": None,
        "Is the annual income of your family less than ₹2,00,000?": None,
    }
    assert {q: profile_field_for(q) for q in cases} == cases


def test_generic_schema_other_types_and_nesting():
    qd = {"status": "success", "data": {"schema": {
        "required": ["cat"],
        "properties": {"cat": {"type": "string", "title": " Your  category? ", "enum": ["General", "SC", "ST"]}},
        "dependencies": {
            "cat": {"oneOf": [{"properties": {"cat": {"enum": ["SC"]}, "inc": {"type": "number", "title": "Income?"}},
                               "required": []},
                              {"properties": {"cat": {"enum": ["ST"]}, "tribe": {"type": "string", "title": "Tribe?"}},
                               "required": ["tribe"]}]},
            "inc": {"oneOf": []}}}}}
    qs = questions_from_myscheme(qd)
    assert [(q.id, q.question, q.type, q.options, q.required, q.shown_if) for q in qs] == [
        ("cat", "Your category?", "string", ["General", "SC", "ST"], True, None),
        ("inc", "Income?", "number", [], False, {"cat": "SC"}),
        ("tribe", "Tribe?", "string", [], True, {"cat": "ST"}),
    ]


def test_questions_none_vs_empty():
    assert questions_from_myscheme(None) is None                  # not fetched
    assert questions_from_myscheme(qdata("nstdtd")) == []         # checker page is a 404: no questions
    assert rec("nstdtd").eligibility_questions is None
    r = SchemeRecord.from_raw(json.loads((OFFICIAL / "nstdtd.json").read_text()), questions=qdata("nstdtd"))
    assert r.eligibility_questions == []
    assert "## Eligibility check questions" not in r.to_markdown()
    for value in (None, []):
        r.eligibility_questions = value
        assert SchemeRecord.from_dict(json.loads(json.dumps(r.to_dict()))).eligibility_questions == value


def test_questions_round_trip_markdown_and_chunks():
    r = SchemeRecord.from_raw(json.loads((OFFICIAL / "imspesy.json").read_text()), questions=qdata("imspesy"))
    again = SchemeRecord.from_dict(json.loads(json.dumps(r.to_dict())))
    assert again == r and isinstance(again.eligibility_questions[0], EligibilityQuestion)
    page = r.to_markdown()
    assert page.index("## Eligibility\n") < page.index("## Eligibility check questions") < page.index("## Exclusions")
    assert "\n1. Are you a woman/girl?\n" in page
    assert "\n2. Are you 18 years old or above? (if Are you a woman/girl? = Yes)\n" in page
    chunks = r.chunks()
    elig = [c for c in chunks if c["section"] == "eligibility"]
    assert elig and all(len(c["metadata"]["eligibility_questions"]) == 5 for c in elig)
    assert all("eligibility_questions" not in c["metadata"] for c in chunks if c["section"] != "eligibility")
    assert [c["text"] for c in chunks] == [c["text"] for c in rec("imspesy").chunks()]  # no new chunk text


def test_boolean_questions_and_glossary_markers():
    qd = {"status": "success", "data": {"schema": {
        "required": ["isEx"],
        "properties": {"isEx": {"type": "boolean", "title": "Are you an ex-serviceman?"}},
        "dependencies": {"isEx": {"oneOf": [{"properties": {
            "isEx": {"enum": [False]},
            "ssc": {"type": "boolean", "title": "Are you in any $%statutory social security scheme%$?",
                    "points": ["See $%SSS%$ list"]}}, "required": ["ssc"]}]}}}}}
    qs = questions_from_myscheme(qd)
    assert [(q.id, q.options, q.shown_if) for q in qs] == [
        ("isEx", ["true", "false"], None), ("ssc", ["true", "false"], {"isEx": "false"})]
    assert qs[1].question == "Are you in any statutory social security scheme?"
    assert qs[1].notes == ["See SSS list"]


def test_pass_answer_inference():
    # one answer leads on -> that answer; branch on two answers -> None; leaf -> None
    qd = {"status": "success", "data": {"schema": {
        "required": ["q1"],
        "properties": {"q1": {"type": "string", "title": "Resident?", "enum": ["Yes", "No"]}},
        "dependencies": {
            "q1": {"oneOf": [{"properties": {"q1": {"enum": ["Yes"]},
                "q2": {"type": "string", "title": "Category?", "enum": ["SC", "ST", "Gen"]}},
                "required": ["q2"]}]},
            "q2": {"oneOf": [
                {"properties": {"q2": {"enum": ["SC"]}, "q3": {"type": "string", "title": "A?", "enum": ["Yes", "No"]}},
                 "required": ["q3"]},
                {"properties": {"q2": {"enum": ["ST"]}, "q4": {"type": "string", "title": "B?", "enum": ["Yes", "No"]}},
                 "required": ["q4"]}]},
            "q3": {"oneOf": []}, "q4": {"oneOf": []}}}}}
    qs = {q.id: q.pass_answer for q in questions_from_myscheme(qd)}
    assert qs == {"q1": "Yes", "q2": None, "q3": None, "q4": None}  # q2 branches, q3/q4 are leaves


def test_eligibility_check_url():
    raw = lambda slug: json.loads((OFFICIAL / f"{slug}.json").read_text())
    r = SchemeRecord.from_raw(raw("imspesy"), questions=qdata("imspesy"))
    assert r.eligibility_check_url == \
        "https://rules.myscheme.gov.in/en/check-eligibility/imspesy?source=myscheme&theme=light"
    assert f"Confirm on myScheme: {r.eligibility_check_url}" in r.to_markdown()
    assert SchemeRecord.from_dict(json.loads(json.dumps(r.to_dict()))) == r
    # no checker (404) or not fetched -> no link
    assert SchemeRecord.from_raw(raw("nstdtd"), questions=qdata("nstdtd")).eligibility_check_url is None
    assert SchemeRecord.from_raw(raw("imspesy")).eligibility_check_url is None


from schemes.record import Filters  # noqa: E402


def test_filters_summary_says_when_no_special_group():
    f = Filters.from_dict({"beneficiary_states": ["All"], "gender": ["All"]})
    rows = dict(f.summary())
    assert rows["States"] == "All states"
    assert rows["Specifically for"].startswith("No special group")
    assert rows["Occupation"] == "Not specified" and rows["Age"] == "Not specified"
