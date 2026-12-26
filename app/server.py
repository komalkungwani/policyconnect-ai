"""Local test server: the chat API + the web page.

    .venv/bin/python -m uvicorn app.server:app --port 8000      # then open http://localhost:8000

Local only (binds to 127.0.0.1 by default), no sign-in, sessions in memory: for testing, not for
the public website. Models: config/models.toml (bge-m3 for search, local Qwen via Ollama for
language). No paid calls.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from schemes import db, evalset
from schemes.chat import tools
from schemes.chat.engine import handle, new_state
from schemes.models import get_embedder, get_llm, get_reranker

WEB = Path(__file__).resolve().parent.parent / "web"
SESSIONS: dict[str, dict] = {}
LOCK = threading.Lock()


@asynccontextmanager
async def lifespan(_app):
    get_embedder().embed_query("warm up")  # load the embedding model once, not on the first message
    if tools.rerank_settings():
        get_reranker().score("warm up", ["warm up"])  # and the cross-encoder
    yield


app = FastAPI(title="PolicyConnect AI (local test)", lifespan=lifespan)


class ChatIn(BaseModel):
    session_id: str | None = None
    text: str | None = None
    action: str | None = None
    value: object | None = None
    field: str | None = None


@app.post("/api/chat")
def chat(body: ChatIn):
    sid = body.session_id or uuid.uuid4().hex
    with LOCK:
        state = SESSIONS.setdefault(sid, new_state())
    t = time.time()
    with db.connect() as conn:
        out = handle(conn, state, body.model_dump(exclude={"session_id"}, exclude_none=True))
    out["session_id"] = sid
    out["debug"]["ms"] = round((time.time() - t) * 1000)
    out["debug"]["state"] = {k: state[k] for k in ["for_whom", "person", "awaiting"]} | {
        "pool": len(state["pool"]), "list": len(state["list"]), "need": (state["need"] or {}).get("label")}
    return out


@app.get("/api/scheme/{slug}")
def scheme(slug: str):
    with db.connect() as conn:
        d = tools.get_scheme(conn, slug)
    if not d:
        raise HTTPException(404, "no such scheme")
    return d


@app.get("/api/health")
def health():
    llm = get_llm()
    try:
        llm.chat("Reply OK.", "ping", timeout=20)
        llm_ok = True
    except Exception:
        llm_ok = False
    return {"embedding": get_embedder().key, "llm": llm.name, "llm_ok": llm_ok}


EVAL_SET = Path(__file__).resolve().parent.parent / "eval" / "golden_core5.jsonl"


@app.get("/api/eval")
def eval_set():
    """The core eval set, read-only, with each slug's name, state, closing date and myScheme link,
    so the questions can be read and reviewed on /eval.html."""
    rows = [json.loads(line) for line in EVAL_SET.read_text().splitlines() if line.strip()]
    slugs = {s for r in rows for s in [*r["grades"], *r["must_not"], *r["hidden_not"]]}
    with db.connect() as conn:
        info = {slug: {"name": name.strip(), "state": state or "Central", "url": url,
                       "closed": str(closes) if closes else None}
                for slug, name, state, url, closes in conn.execute(
                    "SELECT slug, name, state, url, close_date FROM schemes WHERE slug = ANY(%s)", (list(slugs),))}
    return {"rows": rows, "schemes": info}


@app.get("/api/eval/{qid}/results")
def eval_results(qid: str):
    """What the chat shows for one eval question right now (best matches, then "Also worth a look"),
    merged with the schemes already labelled, so each can be graded on /eval.html."""
    row = next((r for r in evalset.load() if r["id"] == qid), None)
    if row is None:
        raise HTTPException(404, "no such question")
    with db.connect() as conn:
        got = evalset.run_one(conn, row)
        order = got["best"] + got["extra"]
        labelled = [s for s in [*row["grades"], *row["must_not"], *row["hidden_not"]] if s not in order]
        slugs = order + labelled
        info = {slug: (name.strip(), state or "Central", url) for slug, name, state, url in conn.execute(
            "SELECT slug, name, state, url FROM schemes WHERE slug = ANY(%s)", (slugs,))}
    items = []
    for i, s in enumerate(slugs):
        name, state, url = info.get(s, (s, "?", None))
        shown = i < len(order)
        items.append({"slug": s, "name": name, "state": state, "url": url,
                      "pos": i + 1 if shown else None,
                      "tier": ("best" if i < len(got["best"]) else "extra") if shown else "not shown",
                      "score": got["scores"].get(s), "label": evalset.label_of(row, s),
                      "reason": row.get("why", {}).get(s, ""), "priority": row.get("priority", {}).get(s)})
    return {"id": qid, "no_match": got["no_match"], "ms": got["ms"], "items": items}


RESULTS = Path(__file__).resolve().parent.parent / "eval" / "results"


@app.post("/api/eval/run")
def eval_run(label: str = ""):
    """Run all eval questions as the chat would (reranker as configured), score them, save the run
    to eval/results/page-<time>.json and return it for the compare view on /eval.html."""
    from datetime import datetime
    t = time.time()
    with db.connect() as conn:
        res = evalset.run_all(conn)
    res["ran_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    res["reranker"] = bool(tools.rerank_settings())
    res["seconds"] = round(time.time() - t)
    from schemes.search import keyword_ranker
    rr = tools.rerank_settings()
    res["config"] = {"keyword_ranker": keyword_ranker(), "llm_keywords": evalset.llm_keywords_on(),
                     "reranker": res["reranker"], "candidates": rr["candidates"] if rr else None,
                     "hyde": evalset.hyde_on()}
    res["label"] = label.strip()[:80] or f"Run {res['ran_at']}"
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"page-{datetime.now():%Y-%m-%d-%H%M%S}.json").write_text(json.dumps(res, indent=1, ensure_ascii=False))
    return res


@app.get("/api/eval/runs")
def eval_runs():
    """Every saved page run, oldest first, without the per-scheme detail: for the comparison table."""
    out = []
    for f in sorted(RESULTS.glob("page-*.json")) if RESULTS.exists() else []:
        d = json.loads(f.read_text())
        # "found in list": share of grade 2-3 schemes shown anywhere (best matches or "also worth a look"),
        # computed from the saved positions so old runs get it too; ms = mean search time per question
        found = [x["pos"] is not None for q in d["questions"] for x in q["expected"] if x["grade"] >= 2]
        # recall@25 from the saved positions too (per question, then the mean), so old runs get it
        per25 = {q["id"]: (sum(1 for x in q["expected"] if x["grade"] >= 2 and x["pos"] and x["pos"] <= evalset.DEEP) /
                           max(1, sum(1 for x in q["expected"] if x["grade"] >= 2))) if any(x["grade"] >= 2 for x in q["expected"]) else None
                 for q in d["questions"]}
        vals = [v for v in per25.values() if v is not None]
        summary = dict(d["summary"], r_all=round(sum(found) / len(found), 3) if found else None,
                       r25=round(sum(vals) / len(vals), 3) if vals else None,
                       ms=round(sum(q["ms"] for q in d["questions"]) / len(d["questions"])))
        out.append({"file": f.name, "label": d.get("label") or f"Run {d.get('ran_at')}", "ran_at": d.get("ran_at"),
                    "config": d.get("config", {}), "note": d.get("note", ""), "summary": summary,
                    "per_q": {q["id"]: {"ndcg10": q["ndcg10"], "r10": q["r10"], "r25": per25[q["id"]],
                                        "missed": [x["slug"] for x in q["expected"] if x["grade"] >= 2 and (x["pos"] or 99) > 10]}
                              for q in d["questions"]}})
    return out


@app.get("/api/eval/setup")
def eval_setup():
    """The search settings live right now (config/models.toml), shown at the top of /eval.html."""
    from schemes.chat.engine import PAGE
    from schemes.models import load_config
    from schemes.search import keyword_ranker, llm_keywords_on
    rr, cfg = tools.rerank_settings(), load_config()
    return {"llm": cfg["llm"]["default"], "embedding": cfg["embedding"]["default"],
            "keyword_ranker": keyword_ranker(), "llm_keywords": llm_keywords_on(), "hyde": evalset.hyde_on(),
            "reranker": cfg["reranker"]["default"] if rr else None, "candidates": rr["candidates"] if rr else None,
            "keep_above": rr["keep_above"] if rr else None, "page_size": PAGE, "questions": len(evalset.load())}


@app.get("/api/eval/summary")
def eval_summary():
    """The written summary of the latest experiments (eval/results/summary.json), if any."""
    f = RESULTS / "summary.json"
    if not f.exists():
        raise HTTPException(404, "no summary yet")
    return json.loads(f.read_text())


@app.get("/api/eval/last")
def eval_last():
    """The latest run saved from the eval page, or 404 if there is none yet."""
    runs = sorted(RESULTS.glob("page-*.json")) if RESULTS.exists() else []
    if not runs:
        raise HTTPException(404, "no run yet")
    return json.loads(runs[-1].read_text())


class LabelsIn(BaseModel):
    labels: dict[str, dict]


@app.post("/api/eval/{qid}/labels")
def eval_save(qid: str, body: LabelsIn):
    """Save grades, reasons and priorities edited on /eval.html into eval/golden_core5.jsonl."""
    with db.connect() as conn:
        known = {s for (s,) in conn.execute("SELECT slug FROM schemes WHERE slug = ANY(%s)", (list(body.labels),))}
    with LOCK:
        try:
            row = evalset.save_labels(qid, body.labels, known)
        except ValueError as e:
            raise HTTPException(400, str(e))
    return {"ok": True, "grades": row["grades"], "must_not": row["must_not"], "hidden_not": row["hidden_not"]}


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


@app.middleware("http")
async def no_cache(request, call_next):
    """Local test app: the browser must always load the latest app.js / style.css after an edit."""
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


app.mount("/", StaticFiles(directory=WEB), name="web")
