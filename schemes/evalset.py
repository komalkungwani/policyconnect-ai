"""The retrieval eval set (eval/golden_core5.jsonl): read it, run the chat's search for a question,
and save labels edited on the eval page (localhost only).

Labels on the page map to the file like this:
    "3" / "2" / "1"  → grades[slug]
    "wrong"          → must_not   (breaks a filter or is closed)
    "hidden"         → hidden_not (breaks a rule written only in the eligibility text)
    "none"           → not labelled (neutral)
    reason           → why[slug]      (required for every labelled scheme)
    priority         → priority[slug] (optional: the position the owner expects it at, 1 = top)
"""

from __future__ import annotations

import json
import math
import os
import tempfile
from datetime import date
from pathlib import Path

from schemes.chat import engine
from schemes.search import hyde_on, llm_keywords_on  # noqa: F401  (re-exported for the server)

SET = Path(__file__).resolve().parent.parent / "eval" / "golden_core5.jsonl"
LABELS = {"3", "2", "1", "none", "wrong", "hidden"}
K = 10  # nDCG and recall@10: the first 2 pages, where order matters most
DEEP = 25  # recall@25: about as far as people read (owner: 5 pages of 5)


def load(path: Path = SET) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def write(rows: list[dict], path: Path = SET) -> None:
    """Write all rows at once (temp file + rename), so a crash never leaves half a file."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    os.replace(tmp, path)


KW_CACHE = SET.parent / "results" / "llm-keywords.json"


def llm_keywords(q: dict) -> list[str]:
    """The intent LLM's related words for this question's real message, cached in
    eval/results/llm-keywords.json so every run compares the same words (delete the file to refresh)."""
    cache = json.loads(KW_CACHE.read_text()) if KW_CACHE.exists() else {}
    key = f"{q['id']}|{q['query']}"
    if key not in cache:
        from schemes.chat.intent import parse_llm
        it = parse_llm(q["query"], has_results=False, previous=None, history=[], asking_about=None)
        cache[key] = it.keywords
        KW_CACHE.parent.mkdir(parents=True, exist_ok=True)
        KW_CACHE.write_text(json.dumps(cache, indent=1, ensure_ascii=False))
    return cache[key]


HYDE_CACHE = SET.parent / "results" / "llm-hyde.json"


def llm_hyde(q: dict) -> str:
    """The intent LLM's imagined ideal scheme (HyDE) for this question's real message, cached in
    eval/results/llm-hyde.json so every run compares the same text (delete the file to refresh)."""
    cache = json.loads(HYDE_CACHE.read_text()) if HYDE_CACHE.exists() else {}
    key = f"{q['id']}|{q['query']}"
    if key not in cache:
        from schemes.chat.intent import parse_llm
        it = parse_llm(q["query"], has_results=False, previous=None, history=[], asking_about=None)
        cache[key] = it.ideal_scheme
        HYDE_CACHE.parent.mkdir(parents=True, exist_ok=True)
        HYDE_CACHE.write_text(json.dumps(cache, indent=1, ensure_ascii=False))
    return cache[key]


def run_one(conn, q: dict) -> dict:
    """The chat's search for one question → what it would show, in order, with reranker scores."""
    import time
    occ = q["person"].get("occupation")
    state = engine.new_state()
    state.update(for_whom="self", person={k: v for k, v in q["person"].items() if k != "occupation"},
                 intent={"type": "persona_need" if occ else "open", "search_query": q["search_query"],
                         "need": None, "occupation": occ,
                         "keywords": llm_keywords(q) if llm_keywords_on() else [],
                         "ideal_scheme": llm_hyde(q) if hyde_on() else ""})
    t = time.time()
    blocks = engine.run_search(conn, state)
    ms = round((time.time() - t) * 1000)
    said_no_match = any("clearly matches" in b.get("text", "") for b in blocks if b["type"] == "text")
    scores = (state.get("rerank") or {}).get("scores", {})
    return {"best": list(state["list"]), "extra": list(state.get("extra", [])), "no_match": said_no_match,
            "ms": ms, "scores": scores, "keywords": state["intent"].get("keywords") or [],
            "ideal_scheme": state["intent"].get("ideal_scheme") or ""}


def label_of(row: dict, slug: str) -> str:
    if slug in row["grades"]:
        return str(row["grades"][slug])
    if slug in row["must_not"]:
        return "wrong"
    if slug in row["hidden_not"]:
        return "hidden"
    return "none"


def save_labels(qid: str, labels: dict[str, dict], known_slugs: set[str], path: Path = SET) -> dict:
    """Apply the page's labels to one question and write the file. Only the slugs sent change.
    labels: {slug: {"label": "3"|"2"|"1"|"none"|"wrong"|"hidden", "reason": str, "priority": int|None}}.
    Raises ValueError with a readable message when something is wrong; nothing is written then."""
    rows = load(path)
    row = next((r for r in rows if r["id"] == qid), None)
    if row is None:
        raise ValueError(f"no question {qid}")
    problems = []
    for slug, v in labels.items():
        lab, reason = str(v.get("label", "none")), (v.get("reason") or "").strip()
        pr = v.get("priority")
        if slug not in known_slugs:
            problems.append(f"{slug}: not a scheme in the database")
        if lab not in LABELS:
            problems.append(f"{slug}: unknown label {lab!r}")
        if lab != "none" and not reason:
            problems.append(f"{slug}: add a reason")
        if len(reason) > 500:
            problems.append(f"{slug}: reason is longer than 500 characters")
        if pr not in (None, "") and not (str(pr).isdigit() and 1 <= int(pr) <= 50):
            problems.append(f"{slug}: priority must be a number from 1 to 50")
    if problems:
        raise ValueError("; ".join(problems))
    row.setdefault("why", {})
    row.setdefault("priority", {})
    for slug, v in labels.items():
        lab, reason, pr = str(v["label"]), (v.get("reason") or "").strip(), v.get("priority")
        row["grades"].pop(slug, None)
        row["must_not"] = [s for s in row["must_not"] if s != slug]
        row["hidden_not"] = [s for s in row["hidden_not"] if s != slug]
        row["why"].pop(slug, None)
        row["priority"].pop(slug, None)
        if lab == "none":
            continue
        if lab in ("3", "2", "1"):
            row["grades"][slug] = int(lab)
        elif lab == "wrong":
            row["must_not"].append(slug)
        else:
            row["hidden_not"].append(slug)
        row["why"][slug] = reason
        if pr not in (None, ""):
            row["priority"][slug] = int(pr)
    row["expect_no_clear_match"] = not row["grades"]
    row["labeled_by"] = f"owner edited on the eval page ({date.today():%Y-%m-%d}); earlier labels drafted by Claude"
    write(rows, path)
    return row


def ndcg(order: list[str], grades: dict[str, int], k: int = K) -> float | None:
    if not grades:
        return None
    dcg = sum((2 ** grades.get(s, 0) - 1) / math.log2(i + 2) for i, s in enumerate(order[:k]))
    ideal = sorted(grades.values(), reverse=True)[:k]
    idcg = sum((2 ** g - 1) / math.log2(i + 2) for i, g in enumerate(ideal))
    return dcg / idcg


def score(q: dict, got: dict) -> dict:
    order = got["best"] + got["extra"]
    top = order[:K]
    good = {s for s, g in q["grades"].items() if g >= 2}
    return {
        "id": q["id"],
        "ndcg10": ndcg(order, q["grades"]),
        "r10": len(good & set(top)) / len(good) if good else None,
        "r25": len(good & set(order[:DEEP])) / len(good) if good else None,
        "r_best": len(good & set(got["best"])) / len(good) if good else None,
        "wrong10": sorted(set(q["must_not"]) & set(top)),
        "hidden10": sorted(set(q["hidden_not"]) & set(top)),
        "no_match_ok": (got["no_match"] if q["expect_no_clear_match"] else not got["no_match"]),
        "n_best": len(got["best"]), "n_extra": len(got["extra"]), "ms": got["ms"],
        "missed_good": sorted(good - set(order)),
        "top10": top,
    }


def run_all(conn) -> dict:
    """Run every question as the chat would and score it; also return what was shown, labelled,
    so the eval page can put "bot showed" next to "expected"."""
    rows = load()
    out = []
    for q in rows:
        got = run_one(conn, q)
        sc = score(q, got)
        order = got["best"] + got["extra"]
        sc["shown"] = [{"slug": s, "pos": i + 1, "tier": "best" if i < len(got["best"]) else "extra",
                        "score": got["scores"].get(s), "label": label_of(q, s)} for i, s in enumerate(order)]  # the whole list
        pos = {s: i + 1 for i, s in enumerate(order)}
        sc["expected"] = [{"slug": s, "grade": g, "pos": pos.get(s)}
                          for s, g in sorted(q["grades"].items(), key=lambda x: (-x[1], pos.get(x[0], 999)))]
        sc["query"], sc["person"], sc["expect_no_clear_match"], sc["no_match"] = q["query"], q["person"], q["expect_no_clear_match"], got["no_match"]
        sc["keywords"], sc["ideal_scheme"] = got.get("keywords", []), got.get("ideal_scheme", "")
        sc["found"] = sum(1 for x in sc["expected"] if x["pos"] is not None)  # graded schemes shown anywhere
        reasons = explain(conn, q, got)
        for x in sc["expected"]:
            x["reason"] = reasons.get(x["slug"])
        out.append(sc)
    slugs = list({x["slug"] for r in out for x in r["shown"] + r["expected"]})
    names = {s: {"name": n.strip(), "state": st or "Central", "url": u} for s, n, st, u in conn.execute(
        "SELECT slug, name, state, url FROM schemes WHERE slug = ANY(%s)", (slugs,))}
    graded = [r for r in out if r["ndcg10"] is not None]
    mean = lambda k: round(sum(r[k] for r in graded) / len(graded), 3) if graded else None  # noqa: E731
    summary = {"ndcg10": mean("ndcg10"), "r10": mean("r10"), "r25": mean("r25"), "wrong10": sum(len(r["wrong10"]) for r in out),
               "hidden10": sum(len(r["hidden10"]) for r in out), "no_match_ok": sum(r["no_match_ok"] for r in out),
               "n": len(out)}
    return {"summary": summary, "questions": out, "schemes": names}


def explain(conn, q: dict, got: dict) -> dict[str, str]:
    """Why each expected scheme is missing from the top 10, step by step through the chat's pipeline:
    SQL filters → hybrid search (only the top 30 reach the reranker) → reranker score and tier."""
    from schemes.chat import tools
    from schemes.search import _filter_sql, keyword_query, search_schemes
    person = {k: v for k, v in q["person"].items() if k != "occupation"}
    occ = q["person"].get("occupation")
    query = tools.with_state(q["search_query"], person.get("state"), tools.states(conn))
    order = got["best"] + got["extra"]
    pos = {s: i + 1 for i, s in enumerate(order)}
    todo = [s for s in q["grades"] if pos.get(s, 99) > K]
    if not todo:
        return {}
    cfg = tools.rerank_settings()
    n_cand = cfg["candidates"] if cfg else tools.POOL_SEARCH
    args = {k: person.get(k) for k in ("state", "gender", "caste", "student")}
    # the same search the chat ran, and a deep one to see where everything else landed
    pool_n = max(n_cand, tools.POOL_SEARCH)  # each list (meaning, keywords) gives this many candidates
    kws = got.get("keywords") or None
    vq = tools.hyde_query(query, got.get("ideal_scheme"))
    real_all = [h["slug"] for h in search_schemes(conn, query, occupation=occ, k=1000, candidates=pool_n,
                                                  extra_keywords=kws, vector_query=vq, **args)]
    real = real_all[:n_cand]
    deep = {h["slug"]: (i + 1, h) for i, h in enumerate(search_schemes(conn, query, occupation=occ, k=1000,
                                                                       candidates=1000, extra_keywords=kws,
                                                                       vector_query=vq, **args))}
    best_sim = max((h["similarity"] or 0) for _, h in deep.values()) if deep else 0
    kwq = (keyword_query(conn, query) or "(none)") + (f" + LLM words: {', '.join(kws)}" if kws and llm_keywords_on() else "")
    out = {}
    for slug in todo:
        # 1. hard filters
        where, params = _filter_sql(args["state"], args["gender"], args["caste"], args["student"])
        sid = conn.execute("SELECT id FROM schemes WHERE slug = %s", (slug,)).fetchone()[0]
        ok = conn.execute(f"SELECT 1 FROM scheme_filters f WHERE f.scheme_id = %(sid)s AND {where}",
                          params | {"sid": sid}).fetchone()
        if not ok:
            f = conn.execute("SELECT f.states, f.gender, f.caste, f.student, s.close_date FROM scheme_filters f "
                             "JOIN schemes s ON s.id = f.scheme_id WHERE f.scheme_id = %s", (sid,)).fetchone()
            bits = []
            if f[4] is not None and str(f[4]) < str(date.today()):
                bits.append(f"closed on {f[4]}")
            if args["student"] is False and f[3]:
                bits.append("tagged 'students only' but the person is not a student")
            if args["caste"] and f[2] and not ({args["caste"], "All"} & set(f[2])):
                bits.append(f"tagged caste {', '.join(f[2])}")
            if args["state"] and f[0] and not ({args["state"], "All"} & set(f[0])):
                bits.append(f"tagged state {', '.join(f[0])}")
            if args["gender"] and f[1] and not ({args["gender"], "All", "Male"} & set(f[1])):
                bits.append(f"tagged gender {', '.join(f[1])}")
            out[slug] = "Removed by the filters before search: " + ("; ".join(bits) or "its tags don't match this person") + \
                        ". Fix: check the scheme's tags."
            continue
        _, h = deep.get(slug, (None, None))
        sc = got["scores"].get(slug)
        if slug not in real:
            sim = h["similarity"] if h else None
            kw = f"keyword rank #{h['keyword_rank']}" if h and h.get("keyword_rank") else "no match for the keywords"
            where_txt = (f"search ranked it #{real_all.index(slug) + 1}" if slug in real_all else
                         f"it wasn't among the {pool_n} closest by meaning or the {pool_n} best keyword matches that search takes "
                         f"(the ranks below come from a deeper search; equal keyword scores are cut in no fixed order)")
            out[slug] = (f"Never reached the reranker: {where_txt}, and only the top {n_cand} go on. "
                         f"Meaning similarity {sim if sim is not None else '?'} vs best {best_sim:.2f}; {kw} "
                         f"(keywords used: {kwq.replace(chr(39), '')}). Fix: search (query wording, keywords, more candidates).")
            continue
        if sc is not None and cfg and sc < cfg["keep_above"]:
            out[slug] = (f"Reached the reranker (search #{real.index(slug) + 1}) but it scored {sc:.2f}, below {cfg['keep_above']}, "
                         f"so it went to 'Also worth a look' at #{pos.get(slug, '?')}. Fix: reranker or the scheme's text.")
            continue
        higher = sum(1 for s in order if (got["scores"].get(s) or 0) > (sc or 0))
        out[slug] = (f"Shown, but at #{pos.get(slug, '?')}: reranker scored it {sc:.2f} and {higher} schemes scored higher. "
                     f"Fix: ranking (reranker or boosts)." if sc is not None else
                     f"Shown at #{pos.get(slug, '?')}, below the top {K}.")
    return out
