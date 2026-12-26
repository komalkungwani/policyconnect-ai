"""Score the intent step (user message → intent JSON) on eval/intent_cases.jsonl, for any LLM.

    .venv/bin/python scripts/run_intent_eval.py                      # the default LLM in config/models.toml
    .venv/bin/python scripts/run_intent_eval.py --model groq-gpt-oss-20b
    .venv/bin/python scripts/run_intent_eval.py --retrieval --save   # also score search with the LLM's query

One model at a time, no fallbacks, so the score belongs to that model. Each case is one LLM call
(22 in all). If the model fails (rate limit, bad JSON) the chat would fall back to rules; here that
case is retried after a pause, then counted as "llm failed".

Checks per case (only the ones the case lists):
  expect      exact fields: type (any of a list), followup, for_whom, occupation, only, from_shown, need=None
  need_has    the need mentions this ("a|b" = either)
  query_has   the English search query keeps each of these details ("a|b" = either)
  scheme_has  the scheme name it pulled out contains this
--retrieval: for cases linked to the retrieval set (golden), run the chat's search with the LLM's own
query and occupation, and compare nDCG@10 with the stored hand-written query. Shows whether intent
mistakes actually change which schemes people see.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from schemes.chat.intent import parse_llm  # noqa: E402
from schemes.models import get_one_llm, load_config  # noqa: E402

CASES = ROOT / "eval" / "intent_cases.jsonl"
OUT = ROOT / "eval" / "results"


def has(text: str | None, alts: str) -> bool:
    t = (text or "").lower()
    return any(a.lower() in t for a in alts.split("|"))


def check(case: dict, it) -> list[str]:
    """The failed checks for one case (empty = pass)."""
    bad = []
    for k, want in case.get("expect", {}).items():
        got = getattr(it, k)
        ok = got in want if isinstance(want, list) else got == want
        if not ok:
            bad.append(f"{k}: got {got!r}, want {want!r}")
    for alts in case.get("need_has", []):
        if not has(it.need, alts):
            bad.append(f"need {it.need!r} lacks {alts!r}")
    for alts in case.get("query_has", []):
        if not has(it.search_query, alts):
            bad.append(f"query lacks {alts!r}")
    if case.get("scheme_has") and not has(it.scheme_query, case["scheme_has"]):
        bad.append(f"scheme {it.scheme_query!r} lacks {case['scheme_has']!r}")
    return bad


def run_case(case: dict, llm, pause: float):
    for attempt in range(4):
        t = time.time()
        it = parse_llm(case["msg"], has_results=case["has_results"], previous=case["previous"],
                       history=case["history"], asking_about=case["asking_about"], llm=llm)
        ms = round((time.time() - t) * 1000)
        failed = next((s for s in it.signals if s.startswith("llm failed")), None)
        if not failed:
            return it, ms, None
        time.sleep(30 if ("429" in failed or "rate" in failed.lower()) else pause)
    return it, ms, failed


def retrieval(rows: list[dict]) -> list[dict]:
    """nDCG@10 with the stored query vs with the LLM's query, for golden-linked cases."""
    import run_eval
    from schemes import db
    golden = {json.loads(l)["id"]: json.loads(l) for l in (ROOT / "eval" / "golden_core5.jsonl").read_text().splitlines() if l.strip()}
    out = []
    with db.connect() as conn:
        for r in rows:
            g = golden.get(r["golden"] or "")
            if not g:
                continue
            mine = dict(g, search_query=r["search_query"],
                        person={**{k: v for k, v in g["person"].items() if k != "occupation"},
                                **({"occupation": r["occupation"]} if r["occupation"] else {})})
            base = run_eval.score(g, run_eval.run_one(conn, g))
            llm = run_eval.score(mine, run_eval.run_one(conn, mine))
            out.append({"id": r["id"], "golden": g["id"], "ndcg_stored": base["ndcg10"], "ndcg_llm": llm["ndcg10"],
                        "no_match_ok_llm": llm["no_match_ok"], "hidden_llm": llm["hidden10"]})
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=None, help="an [llm.models] key; default: config default")
    ap.add_argument("--pause", type=float, default=3.0, help="seconds between calls (free-tier rate limits)")
    ap.add_argument("--retrieval", action="store_true")
    ap.add_argument("--save", action="store_true")
    a = ap.parse_args()
    key = a.model or load_config()["llm"]["default"]
    llm = get_one_llm(key)
    cases = [json.loads(l) for l in CASES.read_text().splitlines() if l.strip()]
    print(f"Intent eval · model {key} ({llm.name}) · {len(cases)} cases\n")
    rows = []
    for c in cases:
        it, ms, failed = run_case(c, llm, a.pause)
        bad = ["llm failed"] if failed else check(c, it)
        rows.append({"id": c["id"], "golden": c.get("golden"), "pass": not bad, "failed_checks": bad, "ms": ms,
                     "type": it.type, "followup": it.followup, "need": it.need, "occupation": it.occupation,
                     "for_whom": it.for_whom, "only": it.only, "from_shown": it.from_shown,
                     "scheme_query": it.scheme_query, "search_query": it.search_query})
        print(f"{c['id']}  {'PASS' if not bad else 'FAIL'}  {ms:>6} ms  {c['msg'][:60]}")
        for b in bad:
            print(f"        - {b}")
        time.sleep(a.pause)
    n_pass = sum(r["pass"] for r in rows)
    ms = sorted(r["ms"] for r in rows)
    print(f"\nPassed {n_pass}/{len(rows)} · median {ms[len(ms) // 2]} ms · llm failed {sum('llm failed' in r['failed_checks'] for r in rows)}")
    ret = []
    if a.retrieval:
        ret = retrieval(rows)
        print("\nSearch with the LLM's own query (nDCG@10; stored = hand-written English query)")
        for r in ret:
            fmt = lambda x: " -  " if x is None else f"{x:.2f}"  # noqa: E731
            print(f"  {r['id']} ({r['golden']}): stored {fmt(r['ndcg_stored'])}  LLM {fmt(r['ndcg_llm'])}"
                  f"  no-match ok {r['no_match_ok_llm']}  hidden {len(r['hidden_llm'])}")
    if a.save:
        OUT.mkdir(parents=True, exist_ok=True)
        path = OUT / f"intent-{key}-{datetime.now():%Y-%m-%d-%H%M}.json"
        path.write_text(json.dumps({"model": key, "name": llm.name, "cases": rows, "retrieval": ret}, indent=1, ensure_ascii=False))
        print(f"\nsaved {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
