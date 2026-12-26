"""Convert saved myScheme pages (Documents/Schemes/*.html) into JSON (Documents/SchemesFromHtml/*.json).

The input is a page saved from https://www.myscheme.gov.in/schemes/<slug> with the
browser's "Save Page As". The output has the same shape as the myScheme API, so
`schemes.model.Scheme` parses it:

    {"scheme": {"_id", "slug", "en": {"basicDetails", "schemeContent", "eligibilityCriteria", "applicationProcess"}},
     "documents": {"en": {"documents_required": [...]}},
     "faqs": {"en": {"faqs": [...]}},
     "_source": {...}}

myScheme renders its long text with the Slate editor, so the page keeps the
paragraph/list/link structure. This script turns that back into Slate-style
nodes: {"type": "paragraph", "children": [{"text": "..."}]}.

Only what the page shows is recorded; nothing is guessed. The saved file is read
as text and never run.

    python scripts/html_to_json.py
"""

from __future__ import annotations

import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML_DIR = ROOT / "Documents" / "Schemes"
JSON_DIR = ROOT / "Documents" / "SchemesFromHtml"

VOID = {"br", "img", "hr", "input", "meta", "link", "source", "wbr", "area", "col", "embed", "param", "track"}
SKIP = {"script", "style", "svg", "noscript", "iframe", "button"}

# HTML tag -> Slate node type used by myScheme
BLOCK_TYPES = {
    "div": "paragraph", "p": "paragraph", "blockquote": "block_quote",
    "ol": "ol_list", "ul": "ul_list", "li": "list_item",
    "h1": "heading", "h2": "heading", "h3": "heading", "h4": "heading", "h5": "heading", "h6": "heading",
    "table": "table", "tbody": "table", "thead": "table", "tr": "table_row", "td": "table_cell", "th": "table_cell",
}
MODES = ("Online", "Offline")


# --- tiny DOM ------------------------------------------------------------------
class Node:
    def __init__(self, tag: str, attrs: dict | None = None, parent: "Node | None" = None):
        self.tag, self.attrs, self.parent = tag, attrs or {}, parent
        self.children: list[Node | str] = []

    def elements(self) -> list["Node"]:
        return [c for c in self.children if isinstance(c, Node)]

    def walk(self):
        """Every descendant element, in document order."""
        for c in self.elements():
            yield c
            yield from c.walk()

    def text(self) -> str:
        if self.tag in SKIP:
            return ""
        return clean("".join(c if isinstance(c, str) else c.text() for c in self.children))

    def is_slate_value(self) -> bool:
        return self.attrs.get("data-slate-node") == "value"

    def inside(self, pred) -> bool:
        n = self.parent
        while n is not None:
            if pred(n):
                return True
            n = n.parent
        return False


def clean(s: str) -> str:
    return " ".join(s.replace("﻿", "").split())


class TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("root")
        self.cur = self.root
        self.comments: list[str] = []

    def handle_starttag(self, tag, attrs):
        node = Node(tag, {k: v or "" for k, v in attrs}, self.cur)
        self.cur.children.append(node)
        if tag not in VOID:
            self.cur = node

    def handle_startendtag(self, tag, attrs):
        self.cur.children.append(Node(tag, {k: v or "" for k, v in attrs}, self.cur))

    def handle_endtag(self, tag):
        n = self.cur
        while n is not self.root and n.tag != tag:
            n = n.parent
        if n is not self.root:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.children.append(data)

    def handle_comment(self, data):
        self.comments.append(data.strip())


# --- Slate DOM -> Slate JSON ------------------------------------------------------
def inline(node: Node, bold: bool = False) -> list[dict]:
    out: list[dict] = []
    for c in node.children:
        if isinstance(c, str):
            t = c.replace("﻿", "")
            if t.strip():
                out.append({"text": t, "bold": True} if bold else {"text": t})
        elif c.tag in SKIP or c.tag == "br":
            continue
        elif c.tag == "a":
            out.append({"type": "link", "link": c.attrs.get("href") or None, "children": inline(c, bold)})
        elif c.tag in ("strong", "b"):
            out.extend(inline(c, True))
        elif c.attrs.get("data-slate-node") == "element" or c.tag in ("li", "ol", "ul", "tr", "td", "th", "table", "tbody", "thead"):
            if (b := block(c)) is not None:
                out.append(b)
        else:
            out.extend(inline(c, bold))
    return out


def block(node: Node) -> dict | None:
    if not node.text():
        return None  # empty spacer lines
    children = inline(node)
    # a paragraph wrapping a single block is just that block
    if node.tag in ("div", "p") and len(children) == 1 and children[0].get("type") not in (None, "link"):
        return children[0]
    return {"type": BLOCK_TYPES.get(node.tag, "paragraph"), "children": children}


def slate_values(node: Node) -> list[Node]:
    return [n for n in node.walk() if n.is_slate_value()]


def rich(node: Node | None) -> list[dict]:
    if node is None:
        return []
    out = []
    for value in slate_values(node):
        out.extend(b for c in value.elements() if (b := block(c)) is not None)
    return out


# --- page -> scheme JSON -------------------------------------------------------------
def convert(html: str, path: Path) -> dict:
    tb = TreeBuilder()
    tb.feed(html)
    root = tb.root
    by_id = {n.attrs["id"]: n for n in root.walk() if n.attrs.get("id")}

    saved = next((m.group(1) for c in tb.comments if (m := re.search(r"saved from url=\(\d+\)(\S+)", c))), None)
    slug = saved.rstrip("/").rsplit("/", 1)[-1] if saved else path.stem

    # Header: <h3>state or ministry</h3><h1>name</h1>, then the tag chips, then the details section.
    h1 = next((n for n in root.walk() if n.tag == "h1" and n.text()), None)
    owner_h3 = None
    if h1 is not None:
        sibs = h1.parent.elements()
        i = sibs.index(h1)
        owner_h3 = sibs[i - 1] if i > 0 and sibs[i - 1].tag == "h3" else None
    tags = []
    if h1 is not None and "details" in by_id:
        started = False
        for n in root.walk():
            if n is h1:
                started = True
            elif n is by_id["details"]:
                break
            elif (started and n.tag == "div" and not n.elements() and n.text()
                  and not n.inside(lambda p: p.tag in SKIP)):
                tags.append(n.text())

    owner = owner_h3.text() if owner_h3 else None
    central = bool(owner and re.match(r"(?i)^(ministry|department)\b", owner))
    basic: dict = {"schemeName": h1.text() if h1 else None, "tags": tags}
    if owner:
        basic["level"] = {"value": "central" if central else "state", "label": "Central" if central else "State"}
        basic["nodalMinistryName" if central else "state"] = {"value": None, "label": owner}

    content: dict = {}
    localized: dict = {}  # eligibilityCriteria, applicationProcess (beside schemeContent, as in live data)
    # The one-line summary isn't shown on the page; it is in <meta name="description">.
    brief = next((n.attrs.get("content") for n in root.walk()
                  if n.tag == "meta" and n.attrs.get("name") == "description"), None)
    if brief and clean(brief):
        content["briefDescription"] = clean(brief)
    for sec, key in [("details", "detailedDescription"), ("benefits", "benefits"), ("exclusions", "exclusions")]:
        if sec in by_id:
            content[key] = rich(by_id[sec])
    if "eligibility" in by_id:
        localized["eligibilityCriteria"] = {"eligibilityDescription": rich(by_id["eligibility"])}

    not_captured: list[str] = []
    if "application-process" in by_id:
        sec = by_id["application-process"]
        modes = [n.text() for n in sec.walk() if not n.elements() and n.text() in MODES
                 and not n.inside(Node.is_slate_value)]
        steps = rich(sec)
        if not modes:
            localized["applicationProcess"] = [{"mode": None, "url": None, "process": steps}]
        else:
            # The modes are tabs; a saved page holds only the open tab (the first one).
            localized["applicationProcess"] = [{"mode": m, "url": None, "process": steps if i == 0 else []}
                                             for i, m in enumerate(modes)]
            not_captured += [f"applicationProcess.{m}" for m in modes[1:]]

    if "sources" in by_id:
        content["references"] = [{"title": a.text(), "url": a.attrs.get("href") or None}
                                 for a in by_id["sources"].walk() if a.tag == "a" and a.text()]

    faqs: list[dict] = []
    if "faqs" in by_id:
        for n in by_id["faqs"].walk():
            if n.tag == "p" and n.text() and not n.inside(Node.is_slate_value):
                faqs.append({"question": n.text(), "answer": []})
            elif n.is_slate_value() and faqs:
                faqs[-1]["answer"].extend(b for c in n.elements() if (b := block(c)) is not None)

    return {
        "_source": {
            "site": "myScheme (www.myscheme.gov.in), page saved with the browser",
            "url": saved,
            "html_file": f"Documents/Schemes/{path.name}",
            "incomplete_sections": not_captured,
        },
        "scheme": {"_id": None, "slug": slug, "en": {"basicDetails": basic, "schemeContent": content, **localized}},
        "documents": {"en": {"documents_required": rich(by_id.get("documents-required"))}},
        "faqs": {"en": {"faqs": faqs}},
    }


def main() -> int:
    JSON_DIR.mkdir(parents=True, exist_ok=True)
    files = sorted(HTML_DIR.glob("*.html"))
    for path in files:
        data = convert(path.read_text(encoding="utf-8"), path)
        out = JSON_DIR / f"{data['scheme']['slug']}.json"
        out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{path.name} -> {out.relative_to(ROOT)}")
    print(f"converted {len(files)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
