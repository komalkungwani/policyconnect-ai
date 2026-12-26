"""Find schemes for a person and a question: SQL filters first, then hybrid search, then merge.

    hits = search_schemes(conn, "I am a farmer", state="Rajasthan", gender="Male",
                          caste="General", occupation="Farmer", student=False)

1. Filter (exact, in SQL). "All" or an empty list never excludes anyone.
   - state, caste: the scheme's list must contain the user's value or "All".
   - gender: a scheme only for other genders is hidden (Female-only from men, Transgender-only
     from everyone else). Male-only lists are not trusted, so they exclude no one.
   - student=False hides student-only schemes; None (not asked yet) hides nothing.
2. Search inside what's left, two ways: meaning (vectors of the chosen model) and words
   (Postgres full-text on the same chunk).
3. Merge both rankings with reciprocal rank fusion: score = sum of 1 / (60 + rank).
4. Boost (soft, never hides anything): the user's own state, and schemes made for this kind of
   person (their occupation, students, women, transgender people, their caste). Each hit says why.
"""

from __future__ import annotations

import math
import os
import re

from schemes.models import get_embedder, load_config

RRF_K = 60
# Relevance cut-off (meaning-similarity within this of the best result). Our bge-m3 scores are flat:
# relevant and unrelated schemes often sit 0.05 apart, so this is rough on purpose; the golden set
# (or a reranker) should replace it. Measured 2026-12-21 on 6 questions.
RELEVANCE_MARGIN = 0.10
# Boosts are in the same units as RRF. 1 / (RRF_K + 1) is what the #1 hit of one list earns, so a
# boost of 0.2 of that lifts a scheme past close neighbours (RRF scores are packed tightly) but
# not past a much better match. Tried on 5 queries: 0.5 and 0.3 let weak own-state schemes crowd
# out good central ones; 0.2 kept them. The evaluation set decides the real values.
STATE_BOOST = 0.2 / (RRF_K + 1)
SPECIFIC_BOOST = 0.2 / (RRF_K + 1)


OPEN_SQL = "NOT EXISTS (SELECT 1 FROM schemes cs WHERE cs.id = f.scheme_id AND cs.close_date < current_date)"


def _filter_sql(state: str | None, gender: str | None, caste: str | None,
                student: bool | None = None) -> tuple[str, dict]:
    # closed schemes (close_date in the past) never show: like a wrong state, it's a hard rule
    where, params = [OPEN_SQL], {}
    if state:
        where.append("(f.states && %(states)s OR f.states = '{}')")
        params["states"] = [state, "All"]
    if caste:
        where.append("(f.caste && %(castes)s OR f.caste = '{}')")
        params["castes"] = [caste, "All"]
    if gender:
        where.append("(f.gender && %(genders)s OR f.gender = '{}')")
        params["genders"] = [gender, "All", "Male"]
    if student is False:
        where.append("NOT f.student")
    return " AND ".join(where), params


def _why(row: dict, *, state, gender, caste, occupation, student) -> list[str]:
    """Reasons a scheme fits this person more than a general scheme would."""
    why = []
    if state and row["state"] == state:
        why.append("own state")
    if occupation and occupation in row["occupation"]:
        why.append(f"for {occupation}")
    if student and row["student"]:
        why.append("for students")
    if gender in ("Female", "Transgender") and row["gender"] == [gender]:
        why.append(f"for {gender}")
    if caste and caste in row["caste"] and "All" not in row["caste"]:
        why.append(f"for {caste}")
    return why


# Request words that say nothing about the need ("I need a scheme for…"). Stems, as Postgres stores them.
GENERIC_WORDS = {"need", "want", "help", "pleas", "tell", "give", "get", "know", "yojana", "yojna", "scheme",
                 "kya", "hai", "chahiy", "mujh", "mere", "liy", "koi"}
COMMON_SHARE = 0.40   # a word in more than 40% of schemes ("benefit", "scheme", "financi") can't tell them apart;
                      # 30% wrongly dropped "educ" (32%), a real topic word
_COMMON: set[str] | None = None


def common_words(conn) -> set[str]:
    """Stems found in more than COMMON_SHARE (40%) of all scheme chunks (computed once from the data)."""
    global _COMMON
    if _COMMON is None:
        n = conn.execute("SELECT count(*) FROM search_chunks").fetchone()[0]
        _COMMON = {w for (w,) in conn.execute(
            "SELECT word FROM ts_stat('SELECT tsv FROM search_chunks') WHERE ndoc > %s", (n * COMMON_SHARE,))}
    return _COMMON


def keyword_query(conn, query: str) -> str:
    """The OR keyword query with generic and too-common words removed, e.g.
    'I am a farmer, I need a scheme for crop damage' → 'farmer | crop | damag'. Empty if nothing is left."""
    words = conn.execute("SELECT lexeme FROM unnest(to_tsvector('english', %s))", (query,)).fetchall()
    drop = GENERIC_WORDS | common_words(conn)
    keep = [w for (w,) in words if w not in drop and len(w) > 1]
    return " | ".join(f"'{w}'" for w in keep)


# ---- BM25 keyword ranking ---------------------------------------------------------------------
# ts_rank_cd counts how often and how close the words are, but every word weighs the same: "farmer"
# (in hundreds of schemes) counts as much as "smartphon" (in 5). BM25 weighs a word by how rare it is
# (IDF) and dampens long texts. Words and stems are Postgres's own (the same tsvector), so only the
# ranking changes. The index is built once per process from search_chunks (5,264 rows, ~1 s).
BM25_K1, BM25_B = 1.2, 0.75
_BM25: dict | None = None
_LEX = re.compile(r"'((?:[^']|'')+)':([0-9A-D,]+)")


def hyde_on() -> bool:
    """Meaning search with the intent LLM's imagined ideal scheme (HyDE)? [search] hyde, or HYDE=0/1."""
    env = os.environ.get("HYDE")
    return env == "1" if env in ("0", "1") else bool(load_config().get("search", {}).get("hyde", False))


def llm_keywords_on() -> bool:
    """Add the intent LLM's related words to keyword search? [search] llm_keywords, or LLM_KEYWORDS=0/1."""
    env = os.environ.get("LLM_KEYWORDS")
    return env == "1" if env in ("0", "1") else bool(load_config().get("search", {}).get("llm_keywords", False))


def keyword_ranker() -> str:
    """'bm25' or 'ts_rank_cd': [search] keyword_ranker in config/models.toml, or KEYWORD_RANKER."""
    return os.environ.get("KEYWORD_RANKER") or load_config().get("search", {}).get("keyword_ranker", "ts_rank_cd")


def bm25_index(conn) -> dict:
    global _BM25
    if _BM25 is None:
        docs, df = {}, {}
        for sid, tsv in conn.execute("SELECT scheme_id, tsv::text FROM search_chunks"):
            tf = {m.group(1).replace("''", "'"): m.group(2).count(",") + 1 for m in _LEX.finditer(tsv)}
            docs[sid] = (tf, sum(tf.values()))
            for w in tf:
                df[w] = df.get(w, 0) + 1
        n = len(docs)
        _BM25 = {"docs": docs, "avgdl": sum(l for _, l in docs.values()) / max(n, 1),
                 "idf": {w: math.log((n - d + 0.5) / (d + 0.5) + 1) for w, d in df.items()}}
    return _BM25


def bm25_rank(conn, words: list[str], allowed: set[str], n: int) -> list[tuple[str, float]]:
    """Top n (scheme_id, BM25 score) among `allowed` schemes for these stemmed words."""
    idx = bm25_index(conn)
    idf, avgdl, out = idx["idf"], idx["avgdl"], []
    words = [w for w in dict.fromkeys(words) if w in idf]
    for sid in allowed:
        doc = idx["docs"].get(sid)
        if not doc:
            continue
        tf, dl = doc
        s = 0.0
        for w in words:
            f = tf.get(w)
            if f:
                s += idf[w] * f * (BM25_K1 + 1) / (f + BM25_K1 * (1 - BM25_B + BM25_B * dl / avgdl))
        if s > 0:
            out.append((sid, s))
    out.sort(key=lambda x: -x[1])
    return out[:n]


def search_schemes(conn, query: str, *, state: str | None = None, gender: str | None = None,
                   caste: str | None = None, occupation: str | None = None,
                   student: bool | None = None, model: str | None = None, k: int = 10,
                   candidates: int = 50, boost: bool = True, margin: float | None = None,
                   min_keep: int = 5, extra_keywords: list[str] | None = None,
                   vector_query: str | None = None) -> list[dict]:
    """Ranked schemes for the query inside the person's filters.
    margin: keep only schemes whose meaning-similarity is within `margin` of the best one (at least
    `min_keep`), instead of a fixed top-k. Keyword-only hits get the same check, so a scheme that
    merely shares a word but means something else is dropped."""
    emb = get_embedder(model)
    where, params = _filter_sql(state, gender, caste, student)
    params |= {"q": query, "n": candidates}

    # exact nearest-neighbour scan: 5,264 rows is fast, and filters never cut results short
    # meaning search reads vector_query when given (HyDE: an imagined ideal scheme), else the question
    params["qvec"] = "[" + ",".join(f"{x:.6f}" for x in emb.embed_query(vector_query or query)) + "]"
    vec = conn.execute(
        f"SELECT v.scheme_id, 1 - (v.embedding <=> %(qvec)s::vector) AS sim FROM {emb.table} v "
        f"JOIN scheme_filters f ON f.scheme_id = v.scheme_id WHERE {where} "
        f"ORDER BY v.embedding <=> %(qvec)s::vector LIMIT %(n)s", params).fetchall()
    # any of the meaningful words (OR), ranked by how well they match; generic words are dropped
    params["kwq"] = keyword_query(conn, query)
    if extra_keywords and llm_keywords_on():
        # the intent LLM's related words ("smartphone" → "tablet"), stemmed the same way, keyword half only
        more = keyword_query(conn, " ".join(extra_keywords))
        have = set(re.findall(r"'([^']+)'", params["kwq"]))
        add = [w for w in re.findall(r"'([^']+)'", more) if w not in have]
        params["kwq"] = " | ".join(filter(None, [params["kwq"], " | ".join(f"'{w}'" for w in add)]))
    if not params["kwq"]:
        kw = []
    elif keyword_ranker() == "bm25":
        allowed = {sid for (sid,) in conn.execute(f"SELECT f.scheme_id FROM scheme_filters f WHERE {where}", params)}
        kw = bm25_rank(conn, re.findall(r"'([^']+)'", params["kwq"]), allowed, candidates)
    else:
        kw = conn.execute(
            f"SELECT c.scheme_id, ts_rank_cd(c.tsv, %(kwq)s::tsquery) AS r FROM search_chunks c "
            f"JOIN scheme_filters f ON f.scheme_id = c.scheme_id WHERE {where} AND c.tsv @@ %(kwq)s::tsquery "
            f"ORDER BY r DESC LIMIT %(n)s", params).fetchall()

    scores: dict[str, dict] = {}
    for rank, (sid, sim) in enumerate(vec, 1):
        scores.setdefault(sid, {"score": 0.0})
        scores[sid] |= {"vector_rank": rank, "similarity": round(float(sim), 4)}
        scores[sid]["score"] += 1 / (RRF_K + rank)
    for rank, (sid, _) in enumerate(kw, 1):
        scores.setdefault(sid, {"score": 0.0})
        scores[sid]["keyword_rank"] = rank
        scores[sid]["score"] += 1 / (RRF_K + rank)
    if not scores:
        return []
    missing = [sid for sid, s in scores.items() if "similarity" not in s]
    if missing:  # keyword-only hits: measure their meaning too, so the cut-off can judge them
        for sid, sim in conn.execute(f"SELECT scheme_id, 1 - (embedding <=> %(qvec)s::vector) FROM {emb.table} "
                                     f"WHERE scheme_id = ANY(%(ids)s)", params | {"ids": missing}):
            scores[sid]["similarity"] = round(float(sim), 4)
    if margin is not None:
        best = max(s.get("similarity", 0) for s in scores.values())
        by_sim = sorted(scores, key=lambda sid: -scores[sid].get("similarity", 0))
        keep = {sid for sid in by_sim if scores[sid].get("similarity", 0) >= best - margin} | set(by_sim[:min_keep])
        scores = {sid: s for sid, s in scores.items() if sid in keep}

    rows = conn.execute(
        "SELECT s.id, s.slug, s.name, s.state, f.gender, f.caste, f.occupation, f.student "
        "FROM schemes s JOIN scheme_filters f ON f.scheme_id = s.id WHERE s.id = ANY(%s)",
        (list(scores),)).fetchall()
    info = {r[0]: dict(zip(["slug", "name", "state", "gender", "caste", "occupation", "student"], r[1:]))
            for r in rows}
    for sid, s in scores.items():
        s["why"] = _why(info[sid], state=state, gender=gender, caste=caste,
                        occupation=occupation, student=student)
        s["match"] = s["score"]
        if boost:
            s["score"] += STATE_BOOST * ("own state" in s["why"])
            s["score"] += SPECIFIC_BOOST * any(w != "own state" for w in s["why"])

    top = sorted(scores.items(), key=lambda x: -x[1]["score"])[:k]
    return [{"slug": info[sid]["slug"], "name": info[sid]["name"].strip(),
             "state": info[sid]["state"] or "Central", "score": round(s["score"], 5),
             "match": round(s["match"], 5), "why": s["why"], "vector_rank": s.get("vector_rank"),
             "keyword_rank": s.get("keyword_rank"), "similarity": s.get("similarity")} for sid, s in top]
