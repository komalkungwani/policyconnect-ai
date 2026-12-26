"""The chatbot's tools. Each is plain code over the database: deterministic and testable.

    ask_basics(person)                      → the next of state / gender / caste / student to ask
    find_schemes(conn, query, person, occ)  → the pool: search (+ cross-encoder rerank), or occupation-tagged ∪ search
    need_buttons(conn, pool)                → "what kind of help?" buttons with real counts
    rank(conn, slugs, query, person, need)  → slugs ordered by search, optionally one need only
    cards(conn, slugs, why)                 → what a result card shows (all from the database)
    find_scheme_by_name(conn, text)         → schemes whose name matches ("PM Kisan", "KSSK")
    get_scheme(conn, slug)                  → the whole scheme, for details and grounded answers
    eligibility_next(conn, slug, answers)   → the next official question, or done. NOT used by the
                                              chat since 2026-12-23 (no in-chat check: pass answers
                                              aren't labelled); kept with the stored questions for later.
The LLM never picks schemes: it only words answers about the ones these tools return.
"""

from __future__ import annotations

import os
import re
import time

from schemes.models import get_reranker, load_config
from schemes.search import RELEVANCE_MARGIN, _filter_sql, search_schemes

BASICS = ["state", "gender", "caste", "student"]
GENDERS = ["Female", "Male", "Transgender"]
CASTES = ["General", "Other Backward Class (OBC)", "Scheduled Caste (SC)", "Scheduled Tribe (ST)",
          "Particularly Vulnerable Tribal Group (PVTG)", "De-Notified, Nomadic, and Semi-Nomadic (DNT) communities"]
CASTE_SHORT = {"Other Backward Class (OBC)": "OBC", "Scheduled Caste (SC)": "SC", "Scheduled Tribe (ST)": "ST",
               "Particularly Vulnerable Tribal Group (PVTG)": "PVTG",
               "De-Notified, Nomadic, and Semi-Nomadic (DNT) communities": "DNT", "General": "General"}
# sub_category → button label (friendlier names; anything missing shows as it is)
NEED_LABELS = {
    "Agricultural Inputs- seeds, fertilizer etc.": "Seeds & fertilizer", "Financial assistance": "Financial help",
    "Financial Assistance": "Financial help", "Animal husbandry": "Animals & dairy",
    "Land and water resources": "Land & water", "Mechanization- solar power, farming systems": "Machinery & solar",
    "Scholarships and student finance": "Scholarships", "Setting up / start-up / entrepreneurship": "Start a business",
    "Entrepreneurship development": "Start a business", "Education and training grants, fellowship, stipend": "Fellowship & stipend",
    "Training and Skill Up-gradation": "Skill training", "Crisis/Disaster/Accident": "Accident & disaster",
    "Universities and higher education": "Higher education", "Fishing and hunting": "Fishing",
    "Health care providers and access": "Health care", "Disease and conditions": "Illness & treatment",
    "Employment services and jobs": "Jobs", "Shelter": "Housing", "Credit Linked Subsidy": "Loan subsidy",
}
ABBREV = {"Dept", "Govt", "No", "Dr", "Mr", "Ms", "Mrs", "Sr", "Jr", "St", "Ltd", "Co", "etc", "viz", "vs", "Rs", "Smt", "Shri"}
POOL_SEARCH = 50       # search top-k that joins the pool
ASK_NEED_ABOVE = 12    # a pool bigger than this gets the "what kind of help?" question
MAX_BUTTONS = 6


def ask_basics(person: dict) -> str | None:
    """The first basic not answered yet (always asked in chat, never filled from a profile)."""
    return next((f for f in BASICS if person.get(f) is None), None)


def states(conn) -> list[str]:
    return [r[0] for r in conn.execute("SELECT DISTINCT state FROM schemes WHERE state IS NOT NULL ORDER BY 1")]


def with_state(query: str, state: str | None, all_states: list[str]) -> str:
    """The state the user picked wins over one named in the message: "farmer in Punjab" + picked
    Haryana → "farmer in Haryana"; no state named → "..., I live in Haryana". The reranker reads
    states (it scored Haryana schemes 0.015 for "in Punjab" vs 0.90 for "in Haryana")."""
    if not state or not query:
        return query
    out = query
    for other in sorted(all_states, key=len, reverse=True):  # "Jammu and Kashmir" before shorter names
        if other != state:
            out = re.sub(rf"\b{re.escape(other)}\b", state, out, flags=re.I)
    if not re.search(rf"\b{re.escape(state)}\b", out, flags=re.I):
        out = f"{out.rstrip(' .')}. I live in {state}."
    return out


def hyde_query(query: str, ideal_scheme: str | None) -> str | None:
    """HyDE: meaning search compares schemes with an imagined ideal scheme text instead of the question
    (schemes are written in that language), keeping the question too. None = use the question alone."""
    from schemes.search import hyde_on
    if not ideal_scheme or not hyde_on():
        return None
    return f"{query.rstrip(' .')}. {ideal_scheme}"


def _person_args(person: dict) -> dict:
    return {k: person.get(k) for k in BASICS}


def rerank_settings() -> dict | None:
    """The [reranker] settings, or None when it is switched off (config, or RERANK=0)."""
    cfg = load_config()["reranker"]
    if not cfg.get("enabled", False) or os.environ.get("RERANK", "1") == "0":
        return None
    return cfg


def rerank(conn, query: str, slugs: list[str], cfg: dict, info: dict | None = None) -> list[str]:
    """Cross-encoder pass: reads the question and each scheme's text together, scores 0..1,
    orders by that score and keeps those at or above keep_above (at least min_keep).
    The ones below are not thrown away: info["rest"] gets them, in score order, for the
    "Also worth a look" tier (0.05-0.10 mixes good and bad, so no cut-off is safe to drop at).
    It fixes relevance order (even class ranges), not eligibility: hidden conditions stay."""
    if not slugs:
        return []
    texts = dict(conn.execute("SELECT s.slug, c.text FROM search_chunks c JOIN schemes s ON s.id = c.scheme_id "
                              "WHERE s.slug = ANY(%s)", (slugs,)).fetchall())
    todo = [s for s in slugs if s in texts]
    t = time.time()
    scores = get_reranker().score(query, [texts[s] for s in todo])
    order = sorted(zip(todo, scores), key=lambda x: -x[1])
    keep = [s for s, sc in order if sc >= cfg["keep_above"]] or []
    if len(keep) < cfg["min_keep"]:
        keep = [s for s, _ in order[:cfg["min_keep"]]]
    if info is not None:
        info.update(ms=round((time.time() - t) * 1000), scored=len(todo), kept=len(keep),
                    clear=bool(order) and order[0][1] >= cfg["keep_above"],
                    scores={s: round(sc, 3) for s, sc in order}, rest=[s for s, _ in order if s not in keep])
    return keep


def find_schemes(conn, query: str, person: dict, occupation: str | None, broad: bool = False,
                 info: dict | None = None, keywords: list[str] | None = None,
                 ideal_scheme: str | None = None) -> tuple[list[str], dict]:
    """Pool for a question, inside the person's filters.
    With a need ("crop damage"): search top `candidates`, then the cross-encoder re-scores them and
    keeps the relevant ones. Without the reranker: keep results within RELEVANCE_MARGIN of the best.
    broad=True ("I am a farmer"): no rerank (there's no need to judge relevance against yet); the
    pool is the search results plus every scheme tagged with the occupation, since the need
    buttons are built from it. Returns (slugs, {slug: why}); `info` gets the rerank details,
    and info["rest"] the lower-scored candidates (shown later as "Also worth a look")."""
    cfg = None if broad else rerank_settings()
    if cfg:
        hits = search_schemes(conn, query, occupation=occupation, k=cfg["candidates"],
                              candidates=max(cfg["candidates"], POOL_SEARCH), extra_keywords=keywords,
                              vector_query=hyde_query(query, ideal_scheme), **_person_args(person))
    else:
        hits = search_schemes(conn, query, occupation=occupation, k=POOL_SEARCH, candidates=POOL_SEARCH,
                              margin=RELEVANCE_MARGIN, extra_keywords=keywords,
                              vector_query=hyde_query(query, ideal_scheme), **_person_args(person))
    order = [h["slug"] for h in hits]
    why = {h["slug"]: h["why"] for h in hits}
    if cfg:
        if info is None:
            info = {}
        order = rerank(conn, query, order, cfg, info)
        why = {s: why[s] for s in order + info.get("rest", [])}
    if occupation and broad:
        where, params = _filter_sql(person.get("state"), person.get("gender"), person.get("caste"), person.get("student"))
        params["occ"] = occupation
        for slug, st in conn.execute(
                f"SELECT s.slug, s.state FROM schemes s JOIN scheme_filters f ON f.scheme_id = s.id "
                f"WHERE {where} AND %(occ)s = ANY(f.occupation) ORDER BY (s.state IS NULL), s.name", params):
            if slug not in why:
                order.append(slug)
                why[slug] = (["own state"] if st and st == person.get("state") else []) + [f"for {occupation}"]
    return order, why


def need_buttons(conn, slugs: list[str]) -> list[dict]:
    """Count the pool's sub-categories → the top buttons, each with its real count."""
    rows = conn.execute("SELECT x, count(*) FROM schemes, unnest(sub_categories) x WHERE slug = ANY(%s) "
                        "GROUP BY 1 ORDER BY 2 DESC, 1", (slugs,)).fetchall()
    merged: dict[str, dict] = {}
    for sub, n in rows:
        label = NEED_LABELS.get(sub, sub)
        b = merged.setdefault(label, {"label": label, "subs": [], "count": 0})
        b["subs"].append(sub)
        b["count"] += n  # a scheme in two merged subs counts twice: recount below
    for b in merged.values():
        b["count"] = conn.execute("SELECT count(*) FROM schemes WHERE slug = ANY(%s) AND sub_categories && %s",
                                  (slugs, b["subs"])).fetchone()[0]
    return sorted(merged.values(), key=lambda b: -b["count"])[:MAX_BUTTONS]


def in_need(conn, slugs: list[str], subs: list[str]) -> list[str]:
    keep = {r[0] for r in conn.execute("SELECT slug FROM schemes WHERE slug = ANY(%s) AND sub_categories && %s",
                                       (slugs, subs))}
    return [s for s in slugs if s in keep]


def rank(conn, slugs: list[str], query: str, person: dict, occupation: str | None) -> tuple[list[str], dict]:
    """Order a given set of slugs by search for this query (ones search didn't reach go last)."""
    hits = search_schemes(conn, query, occupation=occupation, k=400, candidates=400, **_person_args(person))
    pos = {h["slug"]: i for i, h in enumerate(hits)}
    why = {h["slug"]: h["why"] for h in hits}
    return sorted(slugs, key=lambda s: pos.get(s, 10**6)), why


def _summary(brief: str | None, limit: int = 220) -> str:
    text = re.sub(r"\s+", " ", (brief or "").strip())
    # first sentence; abbreviations like "Dept." or "Govt." don't end it
    first = text
    for m in re.finditer(r"[.!?](?=\s+[A-Z“\"])", text):
        word = re.findall(r"[A-Za-z]+$", text[:m.start()])
        if not word or word[0] not in ABBREV:
            first = text[:m.end()]
            break
    return first if len(first) <= limit else first[:limit].rsplit(" ", 1)[0] + "…"


def open_status(closes) -> str:
    """Closed schemes never reach a card (SQL filter), so every card is open: with its end date if
    myScheme lists one, else plain "Open" (no end date = still valid, decided 2026-12-23)."""
    return f"Open until {closes:%d %b %Y}" if closes else "Open"


def cards(conn, slugs: list[str], why: dict | None = None) -> list[dict]:
    """Result cards, in the given order. Every field comes from the database."""
    if not slugs:
        return []
    rows = conn.execute(
        "SELECT s.slug, s.name, s.state, s.brief_description, s.url, s.eligibility_check_url, s.close_date "
        "FROM schemes s WHERE s.slug = ANY(%s)", (slugs,)).fetchall()
    by = {r[0]: r for r in rows}
    out = []
    for s in slugs:
        if s not in by:
            continue
        slug, name, state, brief, url, check_url, closes = by[s]
        out.append({"slug": slug, "name": name.strip(), "state": state or "Central", "summary": _summary(brief),
                    "why": (why or {}).get(slug, []), "url": url, "check_url": check_url,
                    "open": open_status(closes)})
    return out


def find_scheme_by_name(conn, text: str, limit: int = 3) -> list[dict]:
    """Schemes whose short title or name matches the words (trigram similarity), best first."""
    q = re.sub(r"[^a-z0-9 ]", " ", (text or "").lower()).strip()
    if len(q) < 2:
        return []
    compact = q.replace(" ", "")
    rows = conn.execute(
        """SELECT slug, name, score FROM (
             SELECT slug, name, greatest(
               CASE WHEN lower(regexp_replace(short_title, '[^A-Za-z0-9]', '', 'g')) = %(c)s THEN 1.0 ELSE 0 END,
               CASE WHEN slug = %(c)s THEN 1.0 ELSE 0 END,
               word_similarity(%(q)s, lower(name)),
               similarity(%(q)s, lower(short_title))) AS score
             FROM schemes) x WHERE score >= 0.6 ORDER BY score DESC, length(name) LIMIT %(n)s""",
        {"q": q, "c": compact, "n": limit}).fetchall()
    return [{"slug": s, "name": n.strip(), "score": round(float(sc), 2)} for s, n, sc in rows]


def get_scheme(conn, slug: str) -> dict | None:
    r = conn.execute(
        "SELECT slug, name, state, url, brief_description, description, benefits, eligibility, exclusions, "
        "documents_required, application, eligibility_check_url FROM schemes s WHERE slug = %s",
        (slug,)).fetchone()
    if not r:
        return None
    keys = ["slug", "name", "state", "url", "brief", "description", "benefits", "eligibility", "exclusions",
            "documents", "application", "check_url"]
    d = dict(zip(keys, r))
    d["name"], d["state"] = d["name"].strip(), d["state"] or "Central"
    return d


def eligibility_next(conn, slug: str, answers: dict) -> dict:
    """The scheme's next official question given the answers so far (follows its shown_if
    branching), or {"done": True}. Each scheme is checked on its own, in its own order."""
    rows = conn.execute(
        "SELECT q.position, q.question_id, q.question, q.type, q.options, q.shown_if FROM eligibility_questions q "
        "JOIN schemes s ON s.id = q.scheme_id WHERE s.slug = %s ORDER BY q.position", (slug,)).fetchall()
    total = 0
    for pos, qid, text, typ, options, shown_if in rows:
        if shown_if and any(answers.get(k) != v for k, v in shown_if.items()):
            continue  # this branch is not taken
        total += 1
        if qid in answers:
            continue
        opts = list(options or [])
        if typ == "boolean":
            opts = ["true", "false"]
        return {"done": False, "id": qid, "question": text, "options": opts, "number": total}
    return {"done": True, "answered": len(answers), "total": len(rows)}


def named_in_list(conn, msg: str, slugs: list[str]) -> str | None:
    """A scheme on screen that the message names, by short title ("PMFBY") or full name."""
    if not slugs:
        return None
    m = " " + re.sub(r"[^a-z0-9]+", " ", msg.lower()) + " "
    compact = m.replace(" ", "")
    best = None
    for slug, name, short in conn.execute("SELECT slug, name, short_title FROM schemes WHERE slug = ANY(%s)", (slugs,)):
        st = re.sub(r"[^a-z0-9]", "", (short or "").lower())
        nm = " " + re.sub(r"[^a-z0-9]+", " ", name.lower()).strip() + " "
        if (len(st) >= 3 and re.search(rf"(?<![a-z0-9]){st}(?![a-z0-9])", m.replace(" ", " "))) or nm in m:
            if best is None or len(nm) > best[1]:
                best = (slug, len(nm))
        elif len(st) >= 4 and st in compact and best is None:
            best = (slug, 0)
    return best[0] if best else None


# words that don't make a question: "PM Kisan kya hai" only names a scheme
NAME_ONLY = set("""kya hai kaun sa scheme yojana yojna what is the about tell me details of ke bare mein bhai
bhaiya ji eske iske uske ye yeh is this that please pls batao bataiye a an""".split())


def only_a_name(msg: str, scheme_query: str | None) -> bool:
    words = re.findall(r"[a-z0-9]+", msg.lower())
    name_words = set(re.findall(r"[a-z0-9]+", (scheme_query or "").lower()))
    left = [w for w in words if w not in name_words and w not in NAME_ONLY]
    return len(left) == 0
