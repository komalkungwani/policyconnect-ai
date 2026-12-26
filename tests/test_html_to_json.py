import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from html_to_json import convert  # noqa: E402
from schemes import Scheme, load_all  # noqa: E402
from schemes.model import rich_to_text  # noqa: E402

HTML = ROOT / "Documents" / "Schemes"
JSON = ROOT / "Documents" / "SchemesFromHtml"


def parse(name: str) -> tuple[dict, Scheme]:
    path = HTML / name
    raw = convert(path.read_text(encoding="utf-8"), path)
    return raw, Scheme.from_dict(raw)


def links(nodes):
    for n in nodes:
        if n.type == "link":
            yield n.link
        yield from links(n.children)


def test_state_scheme_header_and_sections():
    _, s = parse("Indira Mahila Shakti Udyam Protsahan Yojana.html")
    assert s.slug == "imspesy"
    assert s.name == "Indira Mahila Shakti Udyam Protsahan Yojana"
    assert s.basic.level.value == "state" and s.basic.state.label == "Rajasthan"
    assert s.basic.tags == ["Development", "Empowerment", "Motivaction", "Women"]
    assert s.eligibility_text.splitlines()[0] == "The applicant's age should be 18 years or more."
    assert rich_to_text(s.content.exclusions).startswith("Such applicants whose family members have benefited")
    assert s.documents_text.splitlines()[0] == "Aadhar card."
    assert s.source_url == "https://www.myscheme.gov.in/schemes/imspesy"


def test_brief_description_comes_from_meta_tag():
    _, s = parse("Incentive To Girls.html")
    assert s.content.brief_description == 'Rajasthan State started a scheme "Incentive for Girls" for state students.'


def test_central_scheme_uses_ministry_not_state():
    _, s = parse("WISE Post-Doctoral Fellowship.html")
    assert s.basic.level.value == "central"
    assert s.basic.nodal_ministry.label == "Ministry Of Science And Technology"
    assert s.basic.state is None
    assert rich_to_text(s.content.detailed_description).startswith("The Department of Science and Technology (DST)")


def test_references_and_inline_links_keep_their_urls():
    _, s = parse("WISE Post-Doctoral Fellowship.html")
    assert s.content.references[0].title == "Guidelines"
    assert s.content.references[0].url.endswith("WISE-PDF-Guidelines.pdf")
    assert "https://online-wosa.gov.in/" in links(s.application_process[0].process)


def test_bold_text_is_marked():
    raw, _ = parse("WISE Post-Doctoral Fellowship.html")
    process = raw["scheme"]["en"]["applicationProcess"][0]["process"]

    def leaves(nodes):
        for n in nodes:
            yield n
            yield from leaves(n.get("children", []))

    assert {"text": "Step 01:", "bold": True} in list(leaves(process))


def test_tables_become_rows():
    _, s = parse("Rajya Pratibha Khoj Pariksha Chhatravriti Yojana.html")
    assert "table" in [n.type for n in s.content.benefits]
    assert "Class 10th | 50 students (≥80% marks) |" in rich_to_text(s.content.benefits)


def test_tab_not_saved_is_flagged_not_guessed():
    _, s = parse("Rajasthan Chief Minister's Relief Fund - Medical Help.html")
    assert [(a.mode, bool(a.process)) for a in s.application_process] == [("Online", True), ("Offline", False)]
    assert s.incomplete_sections == ["applicationProcess.Offline"]


def test_faqs_pair_questions_with_answers():
    _, s = parse("National Savings Time Deposit (TD).html")
    assert len(s.faqs) == 9
    assert s.faqs[-1].question == "Does TD qualify for tax benefits?"
    assert s.faqs[-1].answer_text == "Only the 5-year TD account qualifies for Section 80C tax benefits."


def test_every_saved_json_parses_and_has_core_fields():
    schemes = load_all(JSON)
    assert len(schemes) == len(list(HTML.glob("*.html"))) == 8
    for s in schemes:
        assert s.slug and s.name and s.basic.level, s.slug
        assert s.content.detailed_description and s.content.benefits and s.eligibility_text, s.slug
        assert s.documents_required and s.faqs and s.content.references, s.slug
        assert all(r.url for r in s.content.references), s.slug
