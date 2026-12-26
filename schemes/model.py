"""Python model for myScheme data: one full scheme, and the search/filter listing.

Shapes follow what myScheme actually returns (checked against live responses,
Dec 2026), which differs a little from the published v6 OpenAPI spec
(https://cdn.myscheme.in/documents/schemes/schemes-6.0.0.yaml):
`applicationProcess` and `eligibilityCriteria` sit next to `schemeContent`, not
inside it; the id is `_id`; and most rich-text fields also come as markdown (`*_md`).

One scheme is stored as one JSON file:

    {
      "scheme":    {"_id", "slug", "en": {"basicDetails", "schemeContent",
                                          "eligibilityCriteria", "applicationProcess",
                                          "schemeDefinitions"}},
      "documents": {"_id", "schemeId", "en": {"documents_required", "documentsRequired_md"}},
      "faqs":      {"_id", "schemeId", "en": {"faqs": [{"question", "answer", "answer_md"}]}},
      "_source":   {"url", "fetched_at", "incomplete_sections"}      # added by us
    }

A search page (GET /api/apisetu/search/schemes) is parsed by SearchPage.

Parsing is lenient: any field may be missing (it becomes None or an empty
list), and fields we don't model are ignored.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


# --- small shared types ----------------------------------------------------------
@dataclass
class LabelValue:
    """myScheme's dropdown values, e.g. {"value": "state", "label": "State"}."""

    value: str | int | None
    label: str | None

    @classmethod
    def from_dict(cls, d: dict | None) -> LabelValue | None:
        if not isinstance(d, dict) or not d:
            return None
        return cls(value=d.get("value"), label=d.get("label"))


def _label_list(items: list | None) -> list[LabelValue]:
    return [lv for lv in (LabelValue.from_dict(i) for i in items or []) if lv]


@dataclass
class RichText:
    """A node of myScheme's rich text tree (paragraph, ul_list, list_item, link, table...)."""

    type: str | None = None
    text: str | None = None
    link: str | None = None
    bold: bool = False
    children: list[RichText] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict) -> RichText:
        return cls(
            type=d.get("type"),
            text=d.get("text"),
            link=d.get("link"),
            bold=bool(d.get("bold", False)),
            children=[cls.from_dict(c) for c in d.get("children", []) if isinstance(c, dict)],
        )

    def to_text(self) -> str:
        """Plain text; list items and paragraphs go on their own lines."""
        if self.text is not None and not self.children:
            return self.text
        if self.type == "table_row":
            return " | ".join(c.to_text().strip() for c in self.children) + "\n"
        inner = "".join(c.to_text() for c in self.children)
        if self.type in ("paragraph", "list_item", "heading", "ol_list", "ul_list", "block_quote", "table"):
            return inner.strip() + "\n"
        return inner


def _rich(items: list | None) -> list[RichText]:
    return [RichText.from_dict(i) for i in items or [] if isinstance(i, dict)]


def rich_to_text(nodes: list[RichText]) -> str:
    lines = "".join(n.to_text() for n in nodes).splitlines()
    return "\n".join(line.strip() for line in lines if line.strip())


# --- one full scheme -------------------------------------------------------------------
@dataclass
class Reference:
    title: str | None
    url: str | None


@dataclass
class ApplicationProcess:
    mode: str | None  # "Online", "Offline", "Online - via CSC"
    url: str | None
    process: list[RichText]
    process_md: str | None = None

    @classmethod
    def from_dict(cls, d: dict) -> ApplicationProcess:
        return cls(mode=d.get("mode"), url=d.get("url") or None,
                   process=_rich(d.get("process")), process_md=d.get("process_md"))


@dataclass
class BasicDetails:
    scheme_name: str | None
    scheme_short_title: str | None
    level: LabelValue | None  # central / state
    state: LabelValue | None
    nodal_ministry: LabelValue | None
    nodal_department: LabelValue | None
    other_ministry: LabelValue | None
    other_departments: list[LabelValue]
    implementing_agency: str | None
    scheme_for: str | None  # "Individual", "Family", ...
    scheme_type: LabelValue | None  # Central Sector / Centrally Sponsored
    target_beneficiaries: list[LabelValue]
    scheme_category: list[LabelValue]
    scheme_sub_category: list[LabelValue]
    dbt_scheme: bool | None
    tags: list[str]
    scheme_open_date: str | None  # "YYYY-MM-DD"
    scheme_close_date: str | None

    @classmethod
    def from_dict(cls, d: dict) -> BasicDetails:
        return cls(
            scheme_name=d.get("schemeName"),
            scheme_short_title=d.get("schemeShortTitle"),
            level=LabelValue.from_dict(d.get("level")),
            state=LabelValue.from_dict(d.get("state")),
            nodal_ministry=LabelValue.from_dict(d.get("nodalMinistryName")),
            nodal_department=LabelValue.from_dict(d.get("nodalDepartmentName")),
            other_ministry=LabelValue.from_dict(d.get("otherMinistryName")),
            other_departments=_label_list(d.get("otherDepartmentNames")),
            implementing_agency=d.get("implementingAgency"),
            scheme_for=d.get("schemeFor"),
            scheme_type=LabelValue.from_dict(d.get("schemeType")),
            target_beneficiaries=_label_list(d.get("targetBeneficiaries")),
            scheme_category=_label_list(d.get("schemeCategory")),
            scheme_sub_category=_label_list(d.get("schemeSubCategory")),
            dbt_scheme=d.get("dbtScheme"),
            tags=list(d.get("tags") or []),
            scheme_open_date=d.get("schemeOpenDate"),
            scheme_close_date=d.get("schemeCloseDate"),
        )


@dataclass
class SchemeContent:
    brief_description: str | None
    detailed_description: list[RichText]
    detailed_description_md: str | None
    benefit_type: LabelValue | None  # Cash / In Kind / Composite
    benefits: list[RichText]
    benefits_md: str | None
    exclusions: list[RichText]
    exclusions_md: str | None
    references: list[Reference]
    image_url: str | None

    @classmethod
    def from_dict(cls, d: dict) -> SchemeContent:
        return cls(
            brief_description=d.get("briefDescription"),
            detailed_description=_rich(d.get("detailedDescription")),
            detailed_description_md=d.get("detailedDescription_md"),
            benefit_type=LabelValue.from_dict(d.get("benefitTypes")),
            benefits=_rich(d.get("benefits")),
            benefits_md=d.get("benefits_md"),
            exclusions=_rich(d.get("exclusions")),
            exclusions_md=d.get("exclusions_md"),
            references=[Reference(title=r.get("title"), url=r.get("url") or None) for r in d.get("references") or []],
            image_url=d.get("schemeImageUrl") or None,
        )


@dataclass
class Faq:
    question: str | None
    answer: list[RichText]
    answer_md: str | None = None

    @property
    def answer_text(self) -> str:
        return rich_to_text(self.answer)


@dataclass
class Scheme:
    scheme_id: str | None
    slug: str | None
    basic: BasicDetails
    content: SchemeContent
    eligibility: list[RichText]
    eligibility_md: str | None
    application_process: list[ApplicationProcess]
    documents_required: list[RichText]
    documents_md: str | None
    faqs: list[Faq]
    definitions: list[dict] = field(default_factory=list)  # schemeDefinitions, kept raw (empty in our samples)
    source_url: str | None = None
    fetched_at: str | None = None
    incomplete_sections: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict[str, Any], lang: str = "en") -> Scheme:
        scheme = d.get("scheme") or {}
        loc = scheme.get(lang) or {}
        content = loc.get("schemeContent") or {}
        # Live data has these next to schemeContent; the v6 spec has them inside it.
        elig = loc.get("eligibilityCriteria") or content.get("eligibilityCriteria") or {}
        process = loc.get("applicationProcess") or content.get("applicationProcess") or []
        docs = (d.get("documents") or {}).get(lang) or {}
        faqs = ((d.get("faqs") or {}).get(lang) or {}).get("faqs") or []
        source = d.get("_source") if isinstance(d.get("_source"), dict) else {}
        return cls(
            scheme_id=scheme.get("_id") or scheme.get("schemeId"),
            slug=scheme.get("slug"),
            basic=BasicDetails.from_dict(loc.get("basicDetails") or {}),
            content=SchemeContent.from_dict(content),
            eligibility=_rich(elig.get("eligibilityDescription")),
            eligibility_md=elig.get("eligibilityDescription_md"),
            application_process=[ApplicationProcess.from_dict(a) for a in process if isinstance(a, dict)],
            documents_required=_rich(docs.get("documents_required")),
            documents_md=docs.get("documentsRequired_md"),
            faqs=[Faq(question=f.get("question"), answer=_rich(f.get("answer")), answer_md=f.get("answer_md"))
                  for f in faqs],
            definitions=list(loc.get("schemeDefinitions") or []),
            source_url=source.get("url"),
            fetched_at=source.get("fetched_at"),
            incomplete_sections=list(source.get("incomplete_sections") or []),
        )

    # Convenience views ------------------------------------------------------
    @property
    def name(self) -> str | None:
        return self.basic.scheme_name

    @property
    def eligibility_text(self) -> str:
        return rich_to_text(self.eligibility) or (self.eligibility_md or "").strip()

    @property
    def documents_text(self) -> str:
        return rich_to_text(self.documents_required)


def load_scheme(path: str | Path, lang: str = "en") -> Scheme:
    with open(path, encoding="utf-8") as f:
        return Scheme.from_dict(json.load(f), lang=lang)


def load_all(folder: str | Path, lang: str = "en") -> list[Scheme]:
    # Files starting with "_" (e.g. fetch-all's _index.json) are bookkeeping, not schemes.
    return [load_scheme(p, lang) for p in sorted(Path(folder).glob("*.json")) if not p.name.startswith("_")]


# --- search listing and filters (GET /api/apisetu/search/schemes) ------------------------
@dataclass
class AgeRange:
    gte: int | None  # minimum age, inclusive
    lte: int | None  # maximum age, inclusive


@dataclass
class SchemeSummary:
    """One search hit: the short card myScheme shows in its search results."""

    id: str | None  # search-index id, not the scheme _id
    slug: str | None
    scheme_name: str | None
    scheme_short_title: str | None
    brief_description: str | None
    level: str | None  # "Central" / "State"
    beneficiary_states: list[str]  # ["All"] for central schemes
    nodal_ministry: str | None
    nodal_department: str | None
    categories: list[str]
    tags: list[str]
    scheme_for: str | None
    scheme_close_date: str | None
    # Age limits per group, e.g. {"female": AgeRange(14, 40)}; groups are genders/castes
    # such as "male", "female", "sc", "obc", "person with disability", "widow".
    age: dict[str, AgeRange]
    priority: int | None

    @classmethod
    def from_hit(cls, hit: dict) -> SchemeSummary:
        f = hit.get("fields") or {}
        return cls(
            id=hit.get("id"),
            slug=f.get("slug"),
            scheme_name=f.get("schemeName"),
            scheme_short_title=f.get("schemeShortTitle"),
            brief_description=f.get("briefDescription"),
            level=f.get("level"),
            beneficiary_states=list(f.get("beneficiaryState") or []),
            nodal_ministry=f.get("nodalMinistryName"),
            nodal_department=f.get("nodalDepartmentName"),
            categories=list(f.get("schemeCategory") or []),
            tags=list(f.get("tags") or []),
            scheme_for=f.get("schemeFor"),
            scheme_close_date=f.get("schemeCloseDate"),
            age={k: AgeRange(v.get("gte"), v.get("lte")) for k, v in (f.get("age") or {}).items() if isinstance(v, dict)},
            priority=f.get("priority"),
        )


@dataclass
class FacetEntry:
    label: str  # the value to filter on, e.g. "Rajasthan"
    count: int  # schemes matching it under the current filters


@dataclass
class Facet:
    """One filter group on the search page, e.g. State, Gender, Caste, Benefit Type."""

    identifier: str  # use in SearchFilter, e.g. "beneficiaryState"
    label: str  # shown to users, e.g. "State"
    type: str | None  # RefinementSelectFacet (pick values), RangeFacet (numbers), CustomFacet (Yes/No)
    entries: list[FacetEntry]

    @classmethod
    def from_dict(cls, d: dict) -> Facet:
        return cls(identifier=d.get("identifier"), label=d.get("label"), type=d.get("type"),
                   entries=[FacetEntry(e.get("label"), e.get("count")) for e in d.get("entries") or []])


@dataclass
class SearchFilter:
    """A filter to send in the search request's `q` parameter (a JSON list of these)."""

    identifier: str  # a Facet.identifier
    value: str  # a FacetEntry.label

    def to_dict(self) -> dict:
        return {"identifier": self.identifier, "value": self.value}


@dataclass
class SearchPage:
    total: int  # schemes matching the filters, across all pages
    start: int  # `from` offset of this page
    size: int
    items: list[SchemeSummary]
    facets: list[Facet]
    applied_filters: list[SearchFilter]
    sort_options: list[LabelValue]  # value = id to send as `sort`

    @classmethod
    def from_response(cls, body: dict) -> SearchPage:
        data = body.get("data", body)
        hits = data.get("hits") or {}
        page = hits.get("page") or {}
        summary = data.get("summary") or {}
        return cls(
            total=page.get("total") or summary.get("total") or 0,
            start=page.get("from") or 0,
            size=page.get("size") or 0,
            items=[SchemeSummary.from_hit(h) for h in hits.get("items") or []],
            facets=[Facet.from_dict(f) for f in data.get("facets") or []],
            applied_filters=[SearchFilter(f.get("identifier"), f.get("value")) for f in summary.get("appliedFilters") or []],
            sort_options=[LabelValue(o.get("id"), o.get("label")) for o in summary.get("sortOptions") or []],
        )

    def facet(self, identifier: str) -> Facet | None:
        return next((f for f in self.facets if f.identifier == identifier), None)
