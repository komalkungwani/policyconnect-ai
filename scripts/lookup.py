"""Help label the evaluation set: list schemes that could answer a question, so you can grade them.

    .venv/bin/python scripts/lookup.py --id p01                   # a question from eval/golden.jsonl (else the draft)
    .venv/bin/python scripts/lookup.py "coaching fees" --state Bihar --gender Male --caste General --student
    .venv/bin/python scripts/lookup.py --id p01 --words "kisan" --words "crop insurance"
    .venv/bin/python scripts/lookup.py --show kcc                 # one scheme: filters, benefits, eligibility

Two lists, so labels don't just copy what our search already finds:
  SEARCH  what search_schemes ranks today (vectors + keywords + boosts), top --k.
  A. TAGGED  (only with an occupation) schemes tagged with that occupation, like myScheme's
             Occupation filter: the main grade 3/2 candidates.
  B. WORDS   other schemes whose text contains any of the words (plain match, no AI, looser),
             after the same filters. Schemes the search missed are marked "missed"; they are what recall is about.
--unfiltered adds schemes that break the person's filters, marked "BREAKS FILTER" (must_not ideas).

Grades (eval/CRITERIA.md): 3 specific + own state, 2 specific central, 1 general but helpful,
must_not breaks a hard filter. This script only lists; the grading is yours.
Local only: no network, no paid calls.
"""

from __future__ import annotations

import argparse
import json
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from schemes import db  # noqa: E402
from schemes.search import _filter_sql, _why, search_schemes  # noqa: E402

GOLDEN = ROOT / "eval" / "golden.jsonl"          # the questions being labelled (looked up first)
DRAFT = ROOT / "eval" / "queries_draft.jsonl"    # all 50 ideas
FIELDS = ["state", "gender", "caste", "occupation", "student"]


def load_draft(qid: str) -> dict:
    for path in (GOLDEN, DRAFT):
        for line in path.read_text().splitlines() if path.exists() else []:
            row = json.loads(line)
            if row["id"] == qid:
                return row
    sys.exit(f"no question {qid!r} in {GOLDEN.name} or {DRAFT.name}")


def word_matches(conn, words: list[str], person: dict, unfiltered: bool) -> list[dict]:
    where, params = _filter_sql(person.get("state"), person.get("gender"), person.get("caste"),
                                person.get("student"))
    params |= {"pats": [f"%{w}%" for w in words] or ["%"], "occ": person.get("occupation")}
    # tagged with the person's occupation (like myScheme's Occupation filter) OR the words in the text
    rows = conn.execute(
        f"SELECT s.slug, s.name, s.state, f.gender, f.caste, f.occupation, f.student, ({where}) AS ok "
        "FROM search_chunks c JOIN schemes s ON s.id = c.scheme_id "
        "JOIN scheme_filters f ON f.scheme_id = c.scheme_id "
        "WHERE (%(occ)s::text = ANY(f.occupation) OR (cardinality(%(pats)s::text[]) > 0 AND c.text ILIKE ANY(%(pats)s))) "
        f"{'' if unfiltered else f'AND {where}'}", params).fetchall()
    out = []
    for slug, name, state, gender, caste, occupation, student, ok in rows:
        row = {"state": state, "gender": gender, "caste": caste, "occupation": occupation, "student": student}
        out.append({"slug": slug, "name": name.strip(), "state": state or "Central", "ok": ok,
                    "why": _why(row, **{k: person.get(k) for k in FIELDS})})
    # filter-breakers last, then own state, then more persona reasons, then name
    return sorted(out, key=lambda h: (not h["ok"], "own state" not in h["why"], -len(h["why"]), h["name"]))


def line(h: dict, extra: str = "") -> str:
    why = f"  [{', '.join(h['why'])}]" if h["why"] else ""
    return f"  {h['slug']:<28} {h['state'][:16]:<16} {h['name'][:70]}{why}{extra}"


def show(conn, slug: str) -> None:
    row = conn.execute(
        "SELECT s.name, coalesce(s.state, 'Central'), s.url, s.brief_description, s.benefits, s.eligibility, "
        "f.states, f.gender, f.caste, f.occupation, f.student, f.age_min, f.age_max "
        "FROM schemes s JOIN scheme_filters f ON f.scheme_id = s.id WHERE s.slug = %s", (slug,)).fetchone()
    if not row:
        sys.exit(f"no scheme {slug!r}")
    name, state, url, brief, benefits, elig, states, gender, caste, occ, student, amin, amax = row
    print(f"{name.strip()}  ({state})\n{url}\n")
    print(f"states={states}  gender={gender}  caste={caste}  occupation={occ}  "
          f"student_only={student}  age={amin}-{amax}\n")
    for title, body in [("Brief", brief), ("Benefits", benefits), ("Eligibility", elig)]:
        if body:
            text = body.strip()
            print(f"## {title}\n{textwrap.shorten(text, 900, placeholder=' …') if title != 'Eligibility' else text[:1500]}\n")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("query", nargs="?", help="the question (or use --id)")
    ap.add_argument("--id", help="question id from eval/queries_draft.jsonl, e.g. p01")
    ap.add_argument("--show", metavar="SLUG", help="print one scheme and stop")
    for f in ["state", "gender", "caste", "occupation"]:
        ap.add_argument(f"--{f}")
    ap.add_argument("--student", action=argparse.BooleanOptionalAction, default=None,
                    help="--student / --no-student; leave out if not asked")
    ap.add_argument("--words", action="append", default=[], help="text to match, repeatable")
    ap.add_argument("--model", help="embedding model from config/models.toml")
    ap.add_argument("--k", type=int, default=20, help="how many search results")
    ap.add_argument("--unfiltered", action="store_true", help="also list schemes that break the filters")
    a = ap.parse_args()

    with db.connect() as conn:
        if a.show:
            return show(conn, a.show)
        draft = load_draft(a.id) if a.id else {}
        query = a.query or draft.get("query") or ap.error("give a query or --id")
        person = dict(draft.get("person", {}))
        person |= {f: getattr(a, f) for f in FIELDS if getattr(a, f) is not None}
        words = a.words or draft.get("label_terms", [])

        print(f"Q: {query}\nPerson: {person}\n")
        hits = search_schemes(conn, query, model=a.model, k=a.k,
                              **{f: person.get(f) for f in FIELDS})
        found = {h["slug"]: i for i, h in enumerate(hits, 1)}
        print(f"SEARCH top {a.k}:")
        for i, h in enumerate(hits, 1):
            print(f"{i:>3}" + line(h)[1:])
        occ = person.get("occupation")
        if words or occ:
            wm = word_matches(conn, words, person, a.unfiltered)
            tagged = [h for h in wm if occ and f"for {occ}" in h["why"]]
            rest = [h for h in wm if h not in tagged]
            groups = ([(f"A. TAGGED occupation={occ} (like the myScheme filter)", tagged)] if occ else []) + \
                     [(f"{'B. NOT TAGGED, ' if occ else ''}WORDS {words} in the text", rest)]
            for title, group in groups:
                missed = sum(1 for h in group if h["ok"] and h["slug"] not in found)
                print(f"\n{title}: {len(group)} schemes, {missed} not in search top {a.k}")
                for h in group:
                    tag = ("  BREAKS FILTER" if not h["ok"] else
                           f"  (search #{found[h['slug']]})" if h["slug"] in found else "  missed")
                    print(line(h, tag))
        print("\nOpen one: scripts/lookup.py --show <slug>")


if __name__ == "__main__":
    main()
