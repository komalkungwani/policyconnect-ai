"""Small client for myScheme's data endpoint: fetch full schemes, and search with filters.

These are the same requests the myScheme website makes in the browser:

    /api/apisetu/schemes?slug=<slug>&lang=en             -> scheme details
    /api/apisetu/schemes/<schemeId>/documents?lang=en    -> documents required
    /api/apisetu/schemes/<schemeId>/faqs?lang=en         -> FAQs
    /api/apisetu/search/schemes?lang=en&q=<filters>&keyword=&sort=&from=0&size=10
                                                          -> one page of search results + filter groups

Requests go one at a time with a pause between them. myScheme's terms restrict
automated access, so keep runs small.

    python scripts/myscheme.py fetch rcmrf-mh itg            # save to Documents/SchemesJson/<slug>.json
    python scripts/myscheme.py search --keyword girls --filter beneficiaryState=Rajasthan --size 5
    python scripts/myscheme.py fetch-all                     # every scheme -> Documents/SchemasAll (resumable)
    python scripts/myscheme.py fetch-filters                 # each scheme's filter values -> SchemasAll/_filters.json
    python scripts/myscheme.py fetch-questions               # "Check Eligibility" questions -> SchemasAll/_eligibility/<slug>.json

The eligibility questions come from the checker page
https://rules.myscheme.gov.in/en/check-eligibility/<slug> (its __NEXT_DATA__ holds
`questionData`). Only the questions are fetched; the verdict endpoint is not called.
"""

from __future__ import annotations

import argparse
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import certifi

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from schemes.model import SearchFilter, SearchPage  # noqa: E402

BASE = "https://www.myscheme.gov.in/api/apisetu"
OUT_DIR = ROOT / "Documents" / "SchemesJson"
PAUSE_SECONDS = 2.0
HEADERS = {"Accept": "application/json", "User-Agent": "schemesai-learning-project/0.1"}
_SSL = ssl.create_default_context(cafile=certifi.where())


class FetchError(RuntimeError):
    pass


def get(path: str, **params) -> dict:
    """GET one endpoint and return the whole response body."""
    url = f"{BASE}{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30, context=_SSL) as resp:
        body = json.load(resp)
    time.sleep(PAUSE_SECONDS)
    if body.get("statusCode") != 200 or "data" not in body:
        raise FetchError(f"{url}: {body.get('statusCode')} {body.get('errorDescription') or body.get('error')}")
    return body


def fetch_scheme(slug: str, lang: str = "en") -> dict:
    """Details + documents + FAQs for one scheme, in the file format schemes.model.Scheme reads."""
    scheme = get("/schemes", slug=slug, lang=lang)["data"]
    scheme_id = scheme["_id"]
    return {
        "_source": {
            "site": "myScheme (www.myscheme.gov.in) data endpoint",
            "url": f"https://www.myscheme.gov.in/schemes/{slug}",
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "incomplete_sections": [],
        },
        "scheme": scheme,
        "documents": get(f"/schemes/{scheme_id}/documents", lang=lang)["data"],
        "faqs": get(f"/schemes/{scheme_id}/faqs", lang=lang)["data"],
    }


def search(filters: list[SearchFilter] = (), keyword: str = "", start: int = 0, size: int = 10,
           sort: str = "", lang: str = "en") -> dict:
    """One page of search results; parse it with SearchPage.from_response."""
    q = json.dumps([f.to_dict() for f in filters])
    return get("/search/schemes", lang=lang, q=q, keyword=keyword, sort=sort, **{"from": start, "size": size})


def _cmd_fetch(args) -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    failed = 0
    for slug in args.slugs:
        try:
            data = fetch_scheme(slug)
        except Exception as e:  # report and keep going with the rest
            print(f"{slug}: FAILED - {e}")
            failed += 1
            continue
        out = OUT_DIR / f"{slug}.json"
        out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{slug} -> {out.relative_to(ROOT)}")
    return 1 if failed else 0


def _cmd_search(args) -> int:
    filters = [SearchFilter(*f.split("=", 1)) for f in args.filter]
    page = SearchPage.from_response(search(filters, args.keyword, args.start, args.size))
    print(f"{page.total} schemes match; showing {page.start + 1}-{page.start + len(page.items)}")
    for s in page.items:
        print(f"  {s.slug:14} {s.level or '':8} {s.scheme_name}")
    return 0


PAGE_SIZE = 100  # largest the search endpoint accepts (200 and up -> HTTP 412)
BACKOFF_SECONDS = (30, 120, 300)  # waits before retries 1-3 on 429/5xx/network errors
MAX_CONSECUTIVE_FAILURES = 20


def _list_all(out: Path) -> list[dict]:
    """Every scheme's slug/name/level/states, cached in <out>/_index.json."""
    index_file = out / "_index.json"
    if index_file.exists():
        return json.loads(index_file.read_text(encoding="utf-8"))
    seen, unique, total = set(), [], 0
    # Pages can overlap if the index shifts mid-listing, so a scheme can be missed;
    # if the first pass comes up short, a second pass in reverse order fills the gap.
    for sort in ("schemename-asc", "schemename-desc"):
        start, total = 0, None
        while total is None or start < total:
            page = SearchPage.from_response(search(start=start, size=PAGE_SIZE, sort=sort))
            total = page.total
            for s in page.items:
                if s.slug and s.slug not in seen:
                    seen.add(s.slug)
                    unique.append({"slug": s.slug, "name": s.scheme_name, "level": s.level,
                                   "states": s.beneficiary_states})
            print(f"listed {len(unique)}/{total} ({sort}, from {start})", flush=True)
            if not page.items:
                break
            start += PAGE_SIZE
        if len(unique) >= total:
            break
    unique.sort(key=lambda it: ((it["name"] or "").lower(), it["slug"]))
    index_file.write_text(json.dumps(unique, ensure_ascii=False, indent=1), encoding="utf-8")
    return unique


def _retryable(e: Exception) -> bool:
    if isinstance(e, urllib.error.HTTPError):
        return e.code == 429 or e.code >= 500
    return isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError, OSError))


def _cmd_fetch_all(args) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    index = _list_all(out)
    todo = [it["slug"] for it in index if not (out / f"{it['slug']}.json").exists()]
    print(f"{len(index)} schemes listed, {len(index) - len(todo)} already saved, {len(todo)} to fetch", flush=True)
    if args.limit:
        todo = todo[: args.limit]
        print(f"--limit: fetching only {len(todo)} this run", flush=True)
    t0, done, failed, streak = time.monotonic(), 0, 0, 0
    for n, slug in enumerate(todo, 1):
        for attempt in range(len(BACKOFF_SECONDS) + 1):
            try:
                data = fetch_scheme(slug)
                tmp = out / f".{slug}.json.tmp"
                tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                tmp.replace(out / f"{slug}.json")
                done, streak = done + 1, 0
                break
            except Exception as e:
                if _retryable(e) and attempt < len(BACKOFF_SECONDS):
                    print(f"{slug}: {e!r}; retrying in {BACKOFF_SECONDS[attempt]}s", flush=True)
                    time.sleep(BACKOFF_SECONDS[attempt])
                    continue
                failed, streak = failed + 1, streak + 1
                with open(out / "_failed.txt", "a", encoding="utf-8") as fh:
                    fh.write(f"{datetime.now(timezone.utc).isoformat(timespec='seconds')}\t{slug}\t{e!r}\n")
                print(f"{slug}: FAILED - {e!r}", flush=True)
                break
        if streak >= MAX_CONSECUTIVE_FAILURES:
            print(f"STOPPING: {streak} failures in a row; see {out / '_failed.txt'}", flush=True)
            return 2
        if n % 50 == 0 or n == len(todo):
            mins = (time.monotonic() - t0) / 60
            print(f"[{n}/{len(todo)}] saved {done}, failed {failed}, {mins:.1f} min", flush=True)
    return 1 if failed else 0


# Filter groups whose values are only in the search index, not in the scheme files.
LIST_FILTERS = ("gender", "caste", "residence", "maritalStatus", "employmentStatus", "occupation")
YES_NO_FILTERS = ("minority", "disability", "isBpl", "isEconomicDistress", "isGovEmployee", "isStudent")


def _search_retry(**kw) -> SearchPage:
    for attempt in range(len(BACKOFF_SECONDS) + 1):
        try:
            return SearchPage.from_response(search(**kw))
        except Exception as e:
            if _retryable(e) and attempt < len(BACKOFF_SECONDS):
                print(f"search {kw.get('filters')}: {e!r}; retrying in {BACKOFF_SECONDS[attempt]}s", flush=True)
                time.sleep(BACKOFF_SECONDS[attempt])
                continue
            raise


def _collect(filters: list[SearchFilter]) -> tuple[list, int]:
    """Every search hit for these filters (all pages), deduplicated by slug; and the reported total."""
    seen: dict[str, object] = {}
    total = 0
    for sort in ("schemename-asc", "schemename-desc"):
        start = 0
        while True:
            page = _search_retry(filters=filters, start=start, size=PAGE_SIZE, sort=sort)
            total = page.total
            for h in page.items:
                if h.slug:
                    seen.setdefault(h.slug, h)
            start += PAGE_SIZE
            if not page.items or start >= total:
                break
        if len(seen) >= total:
            break
    return list(seen.values()), total


def _cmd_fetch_filters(args) -> int:
    out = Path(args.out)
    buckets_file, result_file = out / "_filter_buckets.json", out / "_filters.json"
    buckets = json.loads(buckets_file.read_text()) if buckets_file.exists() else {}
    first = _search_retry(size=1)
    jobs = [("_all", None)]
    for f in first.facets:
        if f.identifier in LIST_FILTERS:
            jobs += [(f.identifier, e.label) for e in f.entries]
        elif f.identifier in YES_NO_FILTERS:
            jobs.append((f.identifier, "Yes"))
    print(f"{len(jobs)} filter values; {sum(f'{i}={v}' in buckets for i, v in jobs)} already done", flush=True)
    listing = json.loads((out / "_filter_listing.json").read_text()) if (out / "_filter_listing.json").exists() else None
    for ident, value in jobs:
        key = f"{ident}={value}"
        if key in buckets or (ident == "_all" and listing is not None):
            continue
        hits, total = _collect([] if ident == "_all" else [SearchFilter(ident, value)])
        if ident == "_all":
            listing = {h.slug: {"states": h.beneficiary_states, "age": {g: {"gte": a.gte, "lte": a.lte}
                                for g, a in h.age.items()}} for h in hits}
            (out / "_filter_listing.json").write_text(json.dumps(listing, ensure_ascii=False))
        else:
            buckets[key] = sorted(h.slug for h in hits)
            buckets_file.write_text(json.dumps(buckets, ensure_ascii=False, indent=0))
        print(f"{key}: {len(hits)}/{total}" + ("  (SHORT)" if len(hits) < total else ""), flush=True)

    # Invert the buckets: slug -> its filter values.
    per: dict[str, dict] = {slug: {"states": v["states"], "age": v["age"]} for slug, v in (listing or {}).items()}
    for key, slugs in buckets.items():
        ident, value = key.split("=", 1)
        for slug in slugs:
            d = per.setdefault(slug, {})
            if ident in YES_NO_FILTERS:
                d[ident] = True
            else:
                d.setdefault(ident, []).append(value)
    for d in per.values():  # every scheme sits in exactly one of Yes/No, so not-Yes means No
        for ident in YES_NO_FILTERS:
            d.setdefault(ident, False)
    meta = {"fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "filters": [k for k in buckets], "schemes": len(per)}
    result_file.write_text(json.dumps({"_meta": meta, "schemes": per}, ensure_ascii=False, indent=1))
    print(f"wrote {result_file} for {len(per)} schemes", flush=True)
    return 0


RULES_PAGE = "https://rules.myscheme.gov.in/en/check-eligibility/{slug}?source=myscheme&theme=light"
_NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__" type="application/json"[^>]*>(.*?)</script>', re.S)
WORKING_SLUGS = ("imspeksyrc", "imspesy", "itg", "nstdtd", "rcmrf-mh", "rpkpcy", "sfsa", "wise-pdf")


def fetch_questions(slug: str) -> dict:
    """The scheme's eligibility-checker question tree: `props.pageProps.questionData` from the page.

    Returns it as myScheme sent it ({"status", "error", "data": {"slug", "schema", "uiSchema", ...}}).
    A 404 or a page without questionData comes back as {"status": "not_found"/"no_question_data", ...}
    so the scheme is recorded (and skipped on resume) instead of failing.
    """
    url = RULES_PAGE.format(slug=urllib.parse.quote(slug))
    req = urllib.request.Request(url, headers={**HEADERS, "Accept": "text/html"})
    try:
        with urllib.request.urlopen(req, timeout=30, context=_SSL) as resp:
            page = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            time.sleep(PAUSE_SECONDS)
            return {"status": "not_found", "error": True, "http_status": 404}
        raise
    time.sleep(PAUSE_SECONDS)
    m = _NEXT_DATA.search(page)
    if not m:
        raise FetchError(f"{url}: no __NEXT_DATA__ in page")
    qd = (json.loads(m.group(1)).get("props") or {}).get("pageProps", {}).get("questionData")
    if qd is None:
        return {"status": "no_question_data", "error": True}
    return qd


def _cmd_fetch_questions(args) -> int:
    out = Path(args.out)
    qdir = out / "_eligibility"
    qdir.mkdir(parents=True, exist_ok=True)
    if args.slugs:
        slugs = list(args.slugs)
    else:
        index_file = out / "_index.json"
        if index_file.exists():
            slugs = [it["slug"] for it in json.loads(index_file.read_text(encoding="utf-8"))]
        else:
            slugs = sorted(p.stem for p in out.glob("*.json") if not p.name.startswith("_"))
        # our 8 working schemes first, so their questions are ready early
        slugs = [s for s in WORKING_SLUGS if s in slugs] + [s for s in slugs if s not in WORKING_SLUGS]
    todo = [s for s in slugs if not (qdir / f"{s}.json").exists()]
    print(f"{len(slugs)} schemes, {len(slugs) - len(todo)} already saved, {len(todo)} to fetch", flush=True)
    if args.limit:
        todo = todo[: args.limit]
        print(f"--limit: fetching only {len(todo)} this run", flush=True)
    t0, done, failed, streak, with_q = time.monotonic(), 0, 0, 0, 0
    for n, slug in enumerate(todo, 1):
        for attempt in range(len(BACKOFF_SECONDS) + 1):
            try:
                qd = fetch_questions(slug)
                tmp = qdir / f".{slug}.json.tmp"
                tmp.write_text(json.dumps(qd, ensure_ascii=False, indent=1), encoding="utf-8")
                tmp.replace(qdir / f"{slug}.json")
                done, streak = done + 1, 0
                schema = ((qd.get("data") or {}) if isinstance(qd.get("data"), dict) else {}).get("schema") or {}
                with_q += bool(schema.get("properties"))
                break
            except Exception as e:
                if _retryable(e) and attempt < len(BACKOFF_SECONDS):
                    print(f"{slug}: {e!r}; retrying in {BACKOFF_SECONDS[attempt]}s", flush=True)
                    time.sleep(BACKOFF_SECONDS[attempt])
                    continue
                failed, streak = failed + 1, streak + 1
                with open(out / "_questions_failed.txt", "a", encoding="utf-8") as fh:
                    fh.write(f"{datetime.now(timezone.utc).isoformat(timespec='seconds')}\t{slug}\t{e!r}\n")
                print(f"{slug}: FAILED - {e!r}", flush=True)
                break
        if streak >= MAX_CONSECUTIVE_FAILURES:
            print(f"STOPPING: {streak} failures in a row; see {out / '_questions_failed.txt'}", flush=True)
            return 2
        if n % 50 == 0 or n == len(todo) or (args.slugs and n <= len(todo)):
            mins = (time.monotonic() - t0) / 60
            print(f"[{n}/{len(todo)}] saved {done} ({with_q} with questions), failed {failed}, {mins:.1f} min",
                  flush=True)
    return 1 if failed else 0


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="save full schemes as JSON")
    f.add_argument("slugs", nargs="+")
    f.set_defaults(run=_cmd_fetch)
    s = sub.add_parser("search", help="list schemes matching a keyword/filters")
    s.add_argument("--keyword", default="")
    s.add_argument("--filter", action="append", default=[], metavar="IDENTIFIER=VALUE",
                   help="e.g. beneficiaryState=Rajasthan, gender=Female, schemeCategory='Health & Wellness'")
    s.add_argument("--start", type=int, default=0)
    s.add_argument("--size", type=int, default=10)
    s.set_defaults(run=_cmd_search)
    a = sub.add_parser("fetch-all", help="save every scheme (resumable: skips files that exist)")
    a.add_argument("--out", default=str(ROOT / "Documents" / "SchemasAll"))
    a.add_argument("--limit", type=int, default=0, help="fetch at most N new schemes (for testing)")
    a.set_defaults(run=_cmd_fetch_all)
    ff = sub.add_parser("fetch-filters", help="each scheme's filter values (gender, caste, ...) from the search index")
    ff.add_argument("--out", default=str(ROOT / "Documents" / "SchemasAll"))
    ff.set_defaults(run=_cmd_fetch_filters)
    fq = sub.add_parser("fetch-questions", help="each scheme's Check Eligibility questions (resumable)")
    fq.add_argument("--out", default=str(ROOT / "Documents" / "SchemasAll"),
                    help="reads _index.json here; writes _eligibility/<slug>.json, _questions_failed.txt")
    fq.add_argument("--slugs", nargs="+", default=None, help="only these schemes (default: all, 8 working ones first)")
    fq.add_argument("--limit", type=int, default=0, help="fetch at most N new schemes (for testing)")
    fq.set_defaults(run=_cmd_fetch_questions)
    args = p.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
