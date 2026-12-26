"""The clean, flat form of one scheme: what we save in Documents/SchemesClean and use in the app.

The raw files (Documents/SchemesJson, Documents/SchemasAll) are exactly what myScheme's API
returned: every text section comes twice, as a rich-text tree (`children` lists) and as
markdown (`*_md`). SchemeRecord keeps one copy of each section, as clean markdown, and
replaces {label, value} pairs with their labels.

    raw = json.load(open("Documents/SchemesJson/itg.json"))
    rec = SchemeRecord.from_raw(raw)      # raw API file  -> record
    rec.to_dict() / rec.to_markdown()     # record -> clean JSON / readable .md page
    SchemeRecord.from_dict(d)             # clean JSON  -> record
    rec.chunks()                          # record -> RAG chunks (text + metadata)

`eligibility_questions` are myScheme's "Check Eligibility" questions (from
scripts/myscheme.py fetch-questions), flattened from its JSON Schema tree.

Fixed value sets (level, state, category, ...) are enums from schemes/enums.py; an unknown
value is kept as enums.Other (never dropped) and listed in _new_values.json.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from .enums import (ApplicationMode, BenefitType, Caste, Category, EmploymentStatus, Gender, Level,
                    MaritalStatus, Occupation, Residence, SchemeFor, SchemeType, State, TargetBeneficiary)
from .model import Scheme

SITE = "https://www.myscheme.gov.in/schemes/"
CHECKER = "https://rules.myscheme.gov.in/en/check-eligibility/{slug}?source=myscheme&theme=light"
CHUNK_WORDS = 300  # ~400 tokens: small enough to stay on one topic, big enough to keep a full list


# --- markdown helpers ---------------------------------------------------------------
_LIST_LINE = re.compile(r"^\s*([-*+]|\d+[.)])\s+")


def clean_md(md: str | None) -> str:
    """Tidy myScheme's markdown: decode &quot; etc., drop <br>, one blank line between paragraphs."""
    if not md:
        return ""
    text = html.unescape(md)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    lines = [ln.rstrip() for ln in text.splitlines()]
    # Drop blank lines and empty bullets ("-", "1.") left by empty list items.
    lines = [ln for ln in lines if ln.strip() and not re.fullmatch(r"\s*([-*+]|\d+[.)])\s*", ln)]
    out: list[str] = []
    for ln in lines:
        # Lines in a list stay together; everything else becomes its own paragraph.
        same_list = _LIST_LINE.match(ln) and _LIST_LINE.match(out[-1]) if out else False
        same_table = ln.startswith("|") and out[-1].startswith("|") if out else False
        if out and not (same_list or same_table):
            out.append("")
        out.append(ln)
    return "\n".join(out).strip()


_LISTS = ("ul_list", "ol_list")


def _is_block(n: Any) -> bool:
    return isinstance(n, dict) and n.get("type") not in (None, "link")


def _plain(n: dict) -> str:
    return n.get("text") or "".join(_plain(c) for c in n.get("children") or [] if isinstance(c, dict))


def _inline(n: dict) -> str:
    """One run of text with bold/italic marks and links, as markdown."""
    if "text" in n and not n.get("children"):
        t = n.get("text") or ""
        core = t.strip()
        if not core:
            return t
        if n.get("bold") and n.get("italic"):
            core = f"***{core}***"
        elif n.get("bold"):
            core = f"**{core}**"
        elif n.get("italic"):
            core = f"_{core}_"
        # keep the surrounding spaces outside the marks
        return t[: len(t) - len(t.lstrip())] + core + t[len(t.rstrip()):]
    kids = [c for c in n.get("children") or [] if isinstance(c, dict)]
    if n.get("type") == "link":
        url = n.get("link") or n.get("href") or n.get("url")
        text = "".join(_plain(c) for c in kids).strip()
        if not text:
            return ""
        if url and not re.match(r"^[a-z]+:", url):
            url = "https://" + url
        return f"[{text}]({url})" if url else text
    # a block inside inline content (e.g. paragraphs in a list item): separate with a space
    return " ".join(_inline(c).strip() for c in kids) if any(_is_block(c) for c in kids) \
        else "".join(_inline(c) for c in kids)


def tree_to_md(raw_nodes: list | None) -> str:
    """Markdown from a myScheme rich-text tree (Slate): the original form of every section."""
    out: list[str] = []

    def block(n: dict, depth: int = 0) -> None:
        t = n.get("type")
        kids = [c for c in n.get("children") or [] if isinstance(c, dict)]
        if t in _LISTS:
            num = 0
            for item in kids:
                inner = [c for c in item.get("children") or [] if isinstance(c, dict)]
                text = " ".join(_inline(c).strip() for c in inner if c.get("type") not in _LISTS) \
                    if any(_is_block(c) for c in inner) else "".join(_inline(c) for c in inner)
                text = " ".join(text.split())
                if text:
                    num += 1
                    out.append("  " * depth + (f"{num}. " if t == "ol_list" else "- ") + text)
                for sub in inner:
                    if sub.get("type") in _LISTS:
                        block(sub, depth + 1)
        elif t == "table":
            for r, row in enumerate(kids):
                cells = [" ".join(_inline(c).replace("|", "/").split()) for c in row.get("children") or []]
                out.append("| " + " | ".join(cells) + " |")
                if r == 0:
                    out.append("|" + " --- |" * len(cells))
        elif kids and any(_is_block(c) for c in kids):  # wrappers such as align_justify
            for c in kids:
                block(c, depth) if _is_block(c) else out.append(_inline(c).strip())
        else:
            text = " ".join(_inline(n).split()) if t != "block_quote" else _inline(n).strip()
            if not text:
                return
            if t and t.startswith("heading"):
                level = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}.get(t.split("_")[-1], 4)
                text = "#" * max(level, 3) + " " + " ".join(_plain(n).split())
            elif t == "block_quote":
                text = "> " + " ".join(text.split())
            out.append(text)

    for n in raw_nodes or []:
        if isinstance(n, dict):
            block(n)
    return clean_md("\n".join(out))


def _md(md: str | None, tree: list | None) -> str:
    # The tree is the original; myScheme's `_md` copy is generated from it and sometimes
    # glues list items together after a link (~4% of schemes). Use `_md` only as a fallback.
    return tree_to_md(tree) or clean_md(md)


def _label(lv) -> str | None:
    return lv.label if lv else None


def _labels(items) -> list[str]:
    return [i.label for i in items if i.label]


# --- the record -----------------------------------------------------------------------
@dataclass
class Application:
    mode: ApplicationMode | None
    url: str | None
    steps: str  # markdown


@dataclass
class FaqItem:
    q: str
    a: str  # markdown


@dataclass
class Ref:
    title: str | None
    url: str | None


# myScheme search-filter id -> our Filters field (lists) / (yes-no flags)
_LIST_FILTERS = {"gender": "gender", "caste": "caste", "residence": "residence",
                 "maritalStatus": "marital_status", "employmentStatus": "employment_status",
                 "occupation": "occupation"}
_FLAG_FILTERS = {"minority": "minority", "disability": "disability", "isBpl": "bpl",
                 "isEconomicDistress": "economic_distress", "isGovEmployee": "gov_employee",
                 "isStudent": "student"}
_FILTER_ENUMS = {"gender": Gender, "caste": Caste, "residence": Residence, "marital_status": MaritalStatus,
                 "employment_status": EmploymentStatus, "occupation": Occupation}


@dataclass
class Filters:
    """The scheme's values for myScheme's search filters (from scripts/myscheme.py fetch-filters).

    Lists: "All" means open to everyone on that axis; [] means myScheme gives no value.
    Flags: True = myScheme lists the scheme under "Yes" for that filter (e.g. for BPL families).
    """

    gender: list[Gender] = field(default_factory=list)
    caste: list[Caste] = field(default_factory=list)
    residence: list[Residence] = field(default_factory=list)
    marital_status: list[MaritalStatus] = field(default_factory=list)
    employment_status: list[EmploymentStatus] = field(default_factory=list)
    occupation: list[Occupation] = field(default_factory=list)
    age: dict[str, dict] = field(default_factory=dict)  # per group, e.g. {"female": {"gte": 14, "lte": 40}}
    beneficiary_states: list[str] = field(default_factory=list)  # ["All"] for central schemes
    minority: bool = False
    disability: bool = False
    bpl: bool = False
    economic_distress: bool = False
    gov_employee: bool = False
    student: bool = False

    @classmethod
    def from_myscheme(cls, d: dict) -> Filters:
        """From one scheme's entry in SchemasAll/_filters.json (myScheme's filter ids)."""
        f = cls(age=dict(d.get("age") or {}), beneficiary_states=list(d.get("states") or []))
        for src, name in _LIST_FILTERS.items():
            setattr(f, name, _FILTER_ENUMS[name].parse_list(sorted(d.get(src) or [])))
        for src, name in _FLAG_FILTERS.items():
            setattr(f, name, bool(d.get(src)))
        return f

    @classmethod
    def from_dict(cls, d: dict | None) -> Filters | None:
        if d is None:
            return None
        d = dict(d)
        for name, enum in _FILTER_ENUMS.items():
            d[name] = enum.parse_list(d.get(name))
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in known})

    def summary(self) -> list[tuple[str, str]]:
        """(label, value) pairs for people: states, lists joined, age per group, and the special groups."""
        states = ["All states" if s == "All" else s for s in self.beneficiary_states]
        out = [("States", ", ".join(states) or "Not specified")]
        out += [(label, ", ".join(getattr(self, name)) or "Not specified") for label, name in [
            ("Gender", "gender"), ("Caste", "caste"), ("Residence", "residence"),
            ("Marital status", "marital_status"), ("Employment status", "employment_status"),
            ("Occupation", "occupation")]]
        ages = sorted({(a.get("gte"), a.get("lte")) for a in self.age.values()})
        if len(ages) == 1:
            lo, hi = ages[0]
            out.append(("Age", "Any" if (lo or 0) <= 0 and (hi or 100) >= 100 else f"{lo}–{hi}"))
        elif ages:
            out.append(("Age", "; ".join(f"{g}: {a.get('gte')}–{a.get('lte')}" for g, a in sorted(self.age.items()))))
        else:
            out.append(("Age", "Not specified"))
        flags = [label for label, name in [("Minority", "minority"), ("Person with disability", "disability"),
                                           ("BPL", "bpl"), ("Economic distress", "economic_distress"),
                                           ("Government employee", "gov_employee"), ("Student", "student")]
                 if getattr(self, name)]
        out.append(("Specifically for", ", ".join(flags) if flags else "No special group (not limited to minority, "
                    "disability, BPL, economic distress, government employees or students)"))
        return out


# --- myScheme "Check Eligibility" questions ------------------------------------------
@dataclass
class EligibilityQuestion:
    """One question of the scheme's eligibility checker, in the order the form asks it.

    `shown_if` = {parent question id: the answer that reveals this one}; None for a first question.
    `profile_field` = the user-profile fact that can answer it (see PROFILE_RULES), else None.
    `pass_answer` = the answer that keeps the user eligible. myScheme does not publish it
    (the verdict is computed server-side), so it is None until labelled by hand.
    """

    id: str
    question: str
    type: str = "string"
    options: list[str] = field(default_factory=list)
    required: bool = True
    shown_if: dict[str, str] | None = None
    profile_field: str | None = None
    pass_answer: str | None = None
    notes: list[str] = field(default_factory=list)  # myScheme's `points`: hints shown under the question

    @classmethod
    def from_dict(cls, d: dict) -> EligibilityQuestion:
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in known})


# (profile field, pattern). First match wins, so the more specific rules come first. A question
# is mapped only if it is about the applicant ("you"/"your"): "Was the fisherman a resident of
# Puducherry?" asks about someone else and must not be answered from the user's own state.
PROFILE_RULES: list[tuple[str, re.Pattern]] = [
    ("bpl", re.compile(r"(?i:below\s+poverty\s+line)|\bBPL\b")),
    ("disability", re.compile(r"disab|divyang|handicap", re.I)),
    # abbreviations in capitals only ("st" is also in "1st")
    ("caste", re.compile(r"\b(SC|ST|OBC|SEBC)\b|(?i:\bcaste\b|scheduled\s+tribe|backward\s+class)")),
    ("marital_status", re.compile(r"\bwidow|\bmarital\b|\bmarried\b|\bunmarried\b|\bdivorc|\bseparated\b", re.I)),
    ("gender", re.compile(r"\b(a|an)\s+(woman|girl|female|transgender)\b|\b(woman|girl)\s*/\s*(woman|girl)\b"
                          r"|\bgender\b", re.I)),
    ("age", re.compile(r"\byears?\s+(old|of\s+age)\b|\bage\b|\baged\b", re.I)),
    ("state", re.compile(r"\b(resident|native|domicile|domiciled)\b", re.I)),
    ("student", re.compile(r"\bstudents?\b", re.I)),
    # "Are you a (small) farmer?" -- the applicant's own occupation, not "the heir of a fisherman"
    ("occupation", re.compile(r"\byou\s+(a|an)\s+(\w+\s+)?(farmer|cultivator|fisherm[ae]n|fisherwom[ae]n|weaver"
                              r"|artisan|labou?rer|construction\s+worker|street\s+vendor|craftsm[ae]n)s?\b", re.I)),
]
_ABOUT_YOU = re.compile(r"\byou(r|rs|rself)?\b", re.I)


def profile_field_for(question: str) -> str | None:
    """Which profile fact answers this question, by keyword; None if none clearly does."""
    if not _ABOUT_YOU.search(question):
        return None
    return next((name for name, pat in PROFILE_RULES if pat.search(question)), None)


_GLOSSARY = re.compile(r"\$%(.*?)%\$", re.S)


def _question_text(text) -> str:
    """Tidy a question title: myScheme marks glossary terms as $%term%$ (shown as a popup); keep the term."""
    return " ".join(_GLOSSARY.sub(r"\1", str(text or "")).split())


def _answer(value) -> str:
    """An answer as text; JSON booleans as "true"/"false" (not Python's "True")."""
    return json.dumps(value) if isinstance(value, bool) else _question_text(value)


def questions_from_myscheme(question_data: dict | None) -> list[EligibilityQuestion] | None:
    """Flatten the checker's JSON Schema into a question list, parents before children.

    `question_data` is the saved `questionData` ({"status", "data": {"schema", ...}}). None -> None
    (not fetched). A scheme without a checker (status not "success", e.g. a 404) or with an
    empty schema -> [] (no questions).
    """
    if question_data is None:
        return None
    data = question_data.get("data") if isinstance(question_data, dict) else None
    schema = (data or {}).get("schema") if isinstance(data, dict) else None
    if question_data.get("status") != "success" or not isinstance(schema, dict):
        return []
    deps = schema.get("dependencies") or {}
    out: list[EligibilityQuestion] = []
    seen: set[str] = set()

    def add(qid: str, spec: dict, required: bool, shown_if: dict[str, str] | None) -> None:
        if qid in seen or not isinstance(spec, dict):
            return
        seen.add(qid)
        title = _question_text(spec.get("title"))
        qtype = spec.get("type") or "string"
        options = spec.get("enum") or (spec.get("items") or {}).get("enum") or []
        if not options and qtype == "boolean":
            options = [True, False]
        out.append(EligibilityQuestion(
            id=qid, question=title, type=qtype, options=[_answer(o) for o in options],
            required=required, shown_if=shown_if, profile_field=profile_field_for(title),
            notes=[_question_text(p) for p in spec.get("points") or [] if str(p).strip()]))
        for branch in (deps.get(qid) or {}).get("oneOf") or []:
            props = branch.get("properties") or {}
            cond = props.get(qid) or {}
            answers = cond.get("enum") or ([cond["const"]] if "const" in cond else [])
            answer = ", ".join(_answer(a) for a in answers) if answers else None
            child_required = set(branch.get("required") or [])
            for child, child_spec in props.items():
                if child != qid:
                    add(child, child_spec, child in child_required, {qid: answer} if answer is not None else None)

    top_required = set(schema.get("required") or [])
    for qid, spec in (schema.get("properties") or {}).items():
        add(qid, spec, qid in top_required, None)
    _infer_pass_answers(out)
    return out


def _infer_pass_answers(questions: list[EligibilityQuestion]) -> None:
    """Guess pass_answer from the tree: the one answer that reveals a follow-up question.

    myScheme does not publish which answer passes (the verdict is computed on its server).
    But the checker only asks a follow-up when the previous answer keeps you in the running,
    so the answer that leads onward is almost always the passing one. We fill it only when
    exactly one answer leads to a follow-up; a leaf question (no follow-up) and a question
    that branches to different follow-ups on different answers both stay None. This is a
    heuristic, not official: it can be wrong where a scheme has alternative routes.
    """
    leads: dict[str, set[str]] = {}
    for q in questions:
        for parent_id, answer in (q.shown_if or {}).items():
            leads.setdefault(parent_id, set()).add(answer)
    for q in questions:
        answers = leads.get(q.id)
        if answers and len(answers) == 1:
            q.pass_answer = next(iter(answers))


@dataclass
class SchemeRecord:
    id: str | None
    slug: str | None
    url: str | None
    name: str | None
    short_title: str | None
    level: Level | None
    state: State | None  # None for central schemes
    ministry: str | None
    department: str | None
    implementing_agency: str | None
    scheme_type: SchemeType | None
    scheme_for: SchemeFor | None
    target_beneficiaries: list[TargetBeneficiary]
    categories: list[Category]
    sub_categories: list[str]
    tags: list[str]
    benefit_type: BenefitType | None
    dbt: bool | None
    open_date: str | None
    close_date: str | None
    brief_description: str | None
    # The sections below are markdown text.
    description: str
    benefits: str
    eligibility: str
    exclusions: str
    documents_required: str
    application: list[Application]
    faqs: list[FaqItem]
    references: list[Ref]
    definitions: list[dict] = field(default_factory=list)
    filters: Filters | None = None  # None = filter values not fetched for this scheme
    # None = checker questions not fetched; [] = the scheme has no checker questions
    eligibility_questions: list[EligibilityQuestion] | None = None
    # myScheme's own Check Eligibility form ("Confirm on myScheme"); None if the scheme has no checker
    eligibility_check_url: str | None = None
    fetched_at: str | None = None
    incomplete_sections: list[str] = field(default_factory=list)

    # raw API file -> record
    @classmethod
    def from_raw(cls, raw: dict[str, Any], lang: str = "en", filters: dict | None = None,
                 questions: dict | None = None) -> SchemeRecord:
        """`filters`: this scheme's entry from SchemasAll/_filters.json, if fetched.
        `questions`: its saved checker `questionData` (SchemasAll/_eligibility/<slug>.json), if fetched."""
        s = Scheme.from_dict(raw, lang=lang)
        b, c = s.basic, s.content
        loc = (raw.get("scheme") or {}).get(lang) or {}
        rc = loc.get("schemeContent") or {}
        elig = loc.get("eligibilityCriteria") or rc.get("eligibilityCriteria") or {}
        docs = (raw.get("documents") or {}).get(lang) or {}
        raw_process = loc.get("applicationProcess") or rc.get("applicationProcess") or []
        raw_faqs = ((raw.get("faqs") or {}).get(lang) or {}).get("faqs") or []
        return cls(
            id=s.scheme_id,
            slug=s.slug,
            url=s.source_url or (SITE + s.slug if s.slug else None),
            name=b.scheme_name,
            short_title=b.scheme_short_title,
            level=Level.parse(b.level.value if b.level else None),
            state=State.parse(_label(b.state)),
            ministry=_label(b.nodal_ministry),
            department=_label(b.nodal_department),
            implementing_agency=b.implementing_agency or None,
            scheme_type=SchemeType.parse(_label(b.scheme_type)),
            scheme_for=SchemeFor.parse(b.scheme_for),
            target_beneficiaries=TargetBeneficiary.parse_list(_labels(b.target_beneficiaries)),
            categories=Category.parse_list(_labels(b.scheme_category)),
            sub_categories=_labels(b.scheme_sub_category),
            tags=b.tags,
            benefit_type=BenefitType.parse(_label(c.benefit_type)),
            dbt=b.dbt_scheme,
            open_date=b.scheme_open_date,
            close_date=b.scheme_close_date,
            brief_description=(c.brief_description or "").strip() or None,
            description=_md(rc.get("detailedDescription_md"), rc.get("detailedDescription")),
            benefits=_md(rc.get("benefits_md"), rc.get("benefits")),
            eligibility=_md(elig.get("eligibilityDescription_md"), elig.get("eligibilityDescription")),
            exclusions=_md(rc.get("exclusions_md"), rc.get("exclusions")),
            documents_required=_md(docs.get("documentsRequired_md"), docs.get("documents_required")),
            application=[Application(mode=ApplicationMode.parse(a.get("mode")), url=a.get("url") or None,
                                     steps=_md(a.get("process_md"), a.get("process")))
                         for a in raw_process if isinstance(a, dict)],
            faqs=[FaqItem(q=(f.get("question") or "").strip(), a=_md(f.get("answer_md"), f.get("answer")))
                  for f in raw_faqs if isinstance(f, dict)],
            references=[Ref(r.title, r.url) for r in c.references],
            definitions=s.definitions,
            filters=Filters.from_myscheme(filters) if filters is not None else None,
            eligibility_questions=(qs := questions_from_myscheme(questions)),
            eligibility_check_url=CHECKER.format(slug=s.slug) if qs and s.slug else None,
            fetched_at=s.fetched_at,
            incomplete_sections=s.incomplete_sections,
        )

    # clean JSON <-> record
    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> SchemeRecord:
        known = {f.name for f in fields(cls)}
        d = {k: v for k, v in d.items() if k in known}
        for name, enum in [("level", Level), ("state", State), ("scheme_type", SchemeType),
                           ("scheme_for", SchemeFor), ("benefit_type", BenefitType)]:
            d[name] = enum.parse(d.get(name))
        d["target_beneficiaries"] = TargetBeneficiary.parse_list(d.get("target_beneficiaries"))
        d["categories"] = Category.parse_list(d.get("categories"))
        d["filters"] = Filters.from_dict(d.get("filters"))
        qs = d.get("eligibility_questions")
        d["eligibility_questions"] = None if qs is None else [EligibilityQuestion.from_dict(q) for q in qs]
        d["application"] = [Application(ApplicationMode.parse(a.get("mode")), a.get("url"), a.get("steps") or "")
                            for a in d.get("application") or []]
        d["faqs"] = [FaqItem(**f) for f in d.get("faqs") or []]
        d["references"] = [Ref(**r) for r in d.get("references") or []]
        return cls(**d)

    @property
    def content_hash(self) -> str:
        """Changes only when the scheme's content changes (not on a plain re-fetch)."""
        d = self.to_dict()
        d.pop("fetched_at", None)
        return hashlib.sha256(json.dumps(d, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]

    def metadata(self) -> dict:
        """Filterable facts about the scheme, copied onto every chunk and into the .md front matter."""
        return {
            "scheme_id": self.id, "slug": self.slug, "name": self.name, "short_title": self.short_title,
            "url": self.url, "level": self.level, "state": self.state, "categories": self.categories,
            "target_beneficiaries": self.target_beneficiaries, "scheme_for": self.scheme_for,
            "benefit_type": self.benefit_type, "application_modes": [a.mode for a in self.application if a.mode],
            "dbt": self.dbt, "open_date": self.open_date, "close_date": self.close_date, "tags": self.tags,
            "content_hash": self.content_hash, "fetched_at": self.fetched_at,
            "filters": asdict(self.filters) if self.filters else None,
        }

    def chunks(self, max_words: int = CHUNK_WORDS) -> list[dict]:
        """Split the scheme into retrieval chunks, one topic each.

        One chunk per section (overview, details, benefits, eligibility, exclusions, each
        application mode, documents) and one per FAQ; a long section is split at paragraph
        or list-item boundaries. Each chunk's text starts with a short header naming the
        scheme, its state and the section, so the chunk still makes sense on its own.
        """
        where = self.state or ("Central Government" if self.level == Level.CENTRAL else "")
        head = f"{self.name}" + (f" ({self.short_title})" if self.short_title else "") + (f" | {where}" if where else "")
        overview = "\n".join(x for x in [
            self.brief_description or "",
            f"Categories: {', '.join(self.categories)}" if self.categories else "",
            f"For: {', '.join(self.target_beneficiaries)}" if self.target_beneficiaries else "",
            f"Benefit type: {self.benefit_type}" if self.benefit_type else "",
            f"Apply: {', '.join(a.mode for a in self.application if a.mode)}" if self.application else "",
            f"Tags: {', '.join(self.tags)}" if self.tags else "",
            *[f"{k}: {v}" for k, v in (self.filters.summary() if self.filters else [])],
        ] if x)
        sections: list[tuple[str, str, str]] = [  # (section id, title, markdown)
            ("overview", "Overview", overview), ("details", "Details", self.description),
            ("benefits", "Benefits", self.benefits), ("eligibility", "Eligibility", self.eligibility),
            ("exclusions", "Exclusions", self.exclusions),
        ]
        for a in self.application:
            mode = a.mode or "Process"
            body = (f"Apply at: {a.url}\n\n" if a.url else "") + a.steps
            sections.append((f"application:{_slugify(mode)}", f"How to apply ({mode})", body))
        sections.append(("documents", "Documents Required", self.documents_required))
        sections += [(f"faq:{i}", "FAQ", f"Q: {f.q}\nA: {f.a}") for i, f in enumerate(self.faqs, 1)]

        meta = self.metadata()
        elig_meta = meta
        if self.eligibility_questions is not None:  # the checker questions ride on the eligibility chunks only
            elig_meta = {**meta, "eligibility_questions": [asdict(q) for q in self.eligibility_questions]}
        out = []
        for sec_id, title, body in sections:
            for part, piece in enumerate(_split(body, max_words), 1):
                out.append({
                    "id": f"{self.slug}:{sec_id}:{part}",
                    "section": sec_id.split(":")[0],
                    "text": f"{head} | {title}\n\n{piece}",
                    "metadata": elig_meta if sec_id == "eligibility" else meta,
                })
        return out

    def search_text(self) -> str:
        """The ONE search chunk for this scheme: a header, then description, benefits and eligibility.

        Used for both vector and keyword search. Not split, however long (bge-m3 reads ~6,000 words,
        our longest is ~3,200). FAQs, documents and application steps are left out on purpose:
        they are for answering about a known scheme, not for finding one.
        """
        where = self.state or ("Central Government" if self.level == Level.CENTRAL else "")
        head = " | ".join(x for x in [
            self.name.strip() + (f" ({self.short_title})" if self.short_title else ""), where,
            ", ".join(self.categories)] if x)
        parts = [head]
        for title, body in [("Description", self.description or self.brief_description),
                            ("Benefits", self.benefits), ("Eligibility", self.eligibility)]:
            if body and body.strip():
                parts.append(f"## {title}\n{body.strip()}")
        return "\n\n".join(parts)

    def questions_markdown(self) -> str:
        """The checker questions as a numbered list; follow-ups say which answer reveals them."""
        by_id = {q.id: q for q in self.eligibility_questions or []}
        lines = []
        for n, q in enumerate(self.eligibility_questions or [], 1):
            line = f"{n}. {q.question or q.id}"
            if q.options and q.options != ["Yes", "No"]:
                line += f" _[{' / '.join(q.options)}]_"
            elif not q.options and q.type != "string":
                line += f" _[{q.type}]_"
            if q.shown_if:
                cond = "; ".join(f"{by_id[p].question if p in by_id else p} = {a}" for p, a in q.shown_if.items())
                line += f" (if {cond})"
            lines.append(line)
            lines += [f"   - {note}" for note in q.notes]
        return "\n".join(lines)

    # record -> readable page
    def to_markdown(self) -> str:
        where = self.state if self.level == "state" else "Central"
        facts = [
            ("Level", f"{(self.level or '').title()} ({where})" if self.level else None),
            ("Ministry", self.ministry), ("Department", self.department),
            ("Implementing agency", self.implementing_agency), ("Scheme type", self.scheme_type),
            ("For", self.scheme_for), ("Benefit type", self.benefit_type),
            ("DBT", None if self.dbt is None else ("Yes" if self.dbt else "No")),
            ("Categories", ", ".join(self.categories)), ("Sub-categories", ", ".join(self.sub_categories)),
            ("Open date", self.open_date), ("Close date", self.close_date),
            ("Tags", ", ".join(self.tags)),
        ]
        title = self.name or self.slug or "Scheme"
        if self.short_title:
            title += f" ({self.short_title})"
        front = ["---"] + [f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in self.metadata().items()] + ["---", ""]
        parts = front + [f"# {title}", ""]
        if self.brief_description:
            parts += [f"> {self.brief_description}", ""]
        parts += [f"- **{k}:** {v}" for k, v in facts if v]
        if self.url:
            parts.append(f"- **Source:** {self.url}")
        if self.filters:
            parts += ["", "## Filters", ""] + [f"- **{k}:** {v}" for k, v in self.filters.summary()]
        for heading, body in [("Details", self.description), ("Benefits", self.benefits),
                              ("Eligibility", self.eligibility), ("Exclusions", self.exclusions)]:
            if body:
                parts += ["", f"## {heading}", "", body]
            if heading == "Eligibility" and self.eligibility_questions:
                parts += ["", "## Eligibility check questions", "", self.questions_markdown()]
                if self.eligibility_check_url:
                    parts += ["", f"Confirm on myScheme: {self.eligibility_check_url}"]
        if self.application:
            parts += ["", "## Application Process"]
            for a in self.application:
                parts += ["", f"### {a.mode or 'Process'}"]
                if a.url:
                    parts += ["", f"Apply at: {a.url}"]
                if a.steps:
                    parts += ["", a.steps]
        if self.documents_required:
            parts += ["", "## Documents Required", "", self.documents_required]
        if self.faqs:
            parts += ["", "## Frequently Asked Questions"]
            for f in self.faqs:
                parts += ["", f"### {f.q}", "", f.a]
        if self.references:
            parts += ["", "## Sources and References", ""]
            parts += [f"- [{r.title or r.url}]({r.url})" if r.url else f"- {r.title}" for r in self.references]
        if self.fetched_at:
            parts += ["", "---", "", f"_Fetched from myScheme on {self.fetched_at[:10]}._"]
        return "\n".join(parts).rstrip() + "\n"


def _slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def _split(md: str, max_words: int) -> list[str]:
    """Split markdown into pieces of at most ~max_words, between lines, or between sentences of a long line."""
    md = (md or "").strip()
    if not md:
        return []
    lines = []
    for line in md.split("\n"):  # a single very long line (one huge paragraph) is split at sentences
        if len(line.split()) <= max_words:
            lines.append(line)
            continue
        buf: list[str] = []
        for sent in re.split(r"(?<=[.!?;])\s+", line):
            if buf and len(" ".join(buf + [sent]).split()) > max_words:
                lines.append(" ".join(buf))
                buf = []
            buf.append(sent)
        lines.append(" ".join(buf))
    pieces, cur, n = [], [], 0
    for line in lines:
        w = len(line.split())
        if cur and n + w > max_words:
            pieces.append("\n".join(cur).strip())
            cur, n = [], 0
        cur.append(line)
        n += w
    if cur:
        pieces.append("\n".join(cur).strip())
    return [p for p in pieces if p]


def load_record(path: str | Path) -> SchemeRecord:
    with open(path, encoding="utf-8") as f:
        return SchemeRecord.from_dict(json.load(f))


def load_records(folder: str | Path) -> list[SchemeRecord]:
    return [load_record(p) for p in sorted(Path(folder).glob("*.json")) if not p.name.startswith("_")]
