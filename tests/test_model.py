from pathlib import Path

from schemes import Scheme, load_all, load_scheme

FIX = Path(__file__).parent / "fixtures"


def test_parses_sample_from_spec():
    s = load_scheme(FIX / "spec_example_scheme.json")
    assert s.slug == "py-jbocwwb"
    assert s.name == "Pension Yojana (JBOCWWB)"
    assert s.basic.level.value == "state"
    assert s.basic.state.label == "Jharkhand"
    assert s.basic.scheme_close_date == "2025-07-18"
    assert s.content.benefit_type.label == "Cash"
    assert [r.title for r in s.content.references][0] == "Guidelines"
    assert "18-60 years" in s.eligibility_text
    assert s.documents_text.splitlines() == [
        "Proof of Identity (Aadhaar card)",
        "Proof of Address (e.g., utility bill, passport)",
    ]
    assert s.faqs[1].answer_text == "The applicant should be between 18-60 years of age."


def test_missing_fields_become_empty_not_errors():
    s = Scheme.from_dict({"scheme": {"slug": "x", "en": {}}})
    assert s.name is None
    assert s.basic.tags == [] and s.faqs == [] and s.documents_required == []
    assert s.eligibility_text == ""


def test_unknown_fields_are_ignored():
    s = Scheme.from_dict({"scheme": {"slug": "x", "brandNewField": 1, "en": {"basicDetails": {"schemeName": "A", "future": True}}}})
    assert s.name == "A"


def test_eligibility_falls_back_to_rich_text():
    s = Scheme.from_dict({"scheme": {"en": {"schemeContent": {"eligibilityCriteria": {"eligibilityDescription": [
        {"type": "ol_list", "children": [
            {"type": "list_item", "children": [{"text": "Age 18+"}]},
            {"type": "list_item", "children": [{"text": "Resident of "}, {"text": "Kerala", "bold": True}]},
        ]}]}}}}})
    assert s.eligibility_text == "Age 18+\nResident of Kerala"


def test_load_all_reads_every_file():
    assert [s.slug for s in load_all(FIX)] == ["py-jbocwwb"]
