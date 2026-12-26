"""Tests on the official data saved by scripts/myscheme.py (no network)."""

import json
from pathlib import Path

from schemes import SearchFilter, SearchPage, load_all, load_scheme

ROOT = Path(__file__).resolve().parent.parent
OFFICIAL = ROOT / "Documents" / "SchemesJson"
FROM_HTML = ROOT / "Documents" / "SchemesFromHtml"
FIX = Path(__file__).parent / "fixtures"


def test_all_eight_schemes_have_core_fields():
    schemes = load_all(OFFICIAL)
    assert [s.slug for s in schemes] == ["imspeksyrc", "imspesy", "itg", "nstdtd", "rcmrf-mh", "rpkpcy", "sfsa", "wise-pdf"]
    for s in schemes:
        assert s.scheme_id and s.name and s.basic.level and s.basic.scheme_category, s.slug
        assert s.content.detailed_description and s.content.benefits and s.eligibility, s.slug
        assert s.application_process and all(a.mode for a in s.application_process), s.slug
        assert s.documents_required and s.faqs and all(f.answer for f in s.faqs), s.slug


def test_fields_the_html_page_did_not_show():
    s = load_scheme(OFFICIAL / "rcmrf-mh.json")
    assert s.scheme_id == "641d9453ed6317c1931b1134"
    assert s.basic.scheme_short_title == "RCMRF-MH"
    assert s.basic.nodal_department.label == "Medical, Health and Family Welfare Department"
    assert [c.label for c in s.basic.scheme_category] == ["Health & Wellness"]
    assert s.content.benefit_type.label == "Cash"
    assert s.basic.scheme_for == "Individual"
    offline = [a for a in s.application_process if a.mode == "Offline"][0]
    assert "apply offline by downloading the application form" in "\n".join(n.to_text() for n in offline.process)


def test_official_text_matches_what_we_extracted_from_html():
    for p in sorted(OFFICIAL.glob("*.json")):
        a, h = load_scheme(p), load_scheme(FROM_HTML / p.name)
        assert a.name.strip() == h.name.strip(), p.stem
        assert [f.question.strip() for f in a.faqs] == [f.question for f in h.faqs], p.stem
        assert a.documents_text == h.documents_text, p.stem
        assert a.eligibility_text == h.eligibility_text, p.stem


def test_search_page_parses():
    page = SearchPage.from_response(json.load(open(FIX / "search" / "search_page.json")))
    assert page.total > 0 and page.size == 3 and len(page.items) == 3
    itg = next(s for s in page.items if s.slug == "itg")
    assert itg.scheme_name == "Incentive To Girls" and itg.level == "State"
    assert itg.beneficiary_states == ["Rajasthan"]
    assert itg.age["female"].gte == 14 and itg.age["female"].lte == 40
    assert [(f.identifier, f.value) for f in page.applied_filters] == [("beneficiaryState", "Rajasthan")]
    assert {"beneficiaryState", "schemeCategory", "gender", "caste", "occupation"} <= {f.identifier for f in page.facets}
    assert page.facet("level").entries and page.facet("level").type == "RefinementSelectFacet"
    assert "schemename-asc" in [o.value for o in page.sort_options]


def test_search_filter_serialises_for_q_param():
    assert json.dumps([SearchFilter("gender", "Female").to_dict()]) == '[{"identifier": "gender", "value": "Female"}]'
