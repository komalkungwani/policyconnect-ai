"""Score the chatbot's search on the core eval set (eval/golden_core5.jsonl).

    .venv/bin/python scripts/run_eval.py                 # reranker on and off, prints a table
    .venv/bin/python scripts/run_eval.py --mode on       # one mode only
    .venv/bin/python scripts/run_eval.py --save          # also write eval/results/<date>-<time>.json

Runs exactly what the chat runs after the intent step (engine.run_search: state swap, SQL filters,
hybrid search, reranker tiers), using each question's stored English `search_query`, so no LLM is
called and it costs nothing. The intent step itself (Hinglish to JSON) is not scored here.

Scores (eval/CRITERIA.md), on the order the user would scroll through: "Best matches" first, then
"Also worth a look":
  nDCG@10       order quality against the grades (gain 2^grade - 1)
  R@10          share of grade 2-3 schemes in the top 10
  R best        share of grade 2-3 schemes in the "Best matches" tier (the first screen and its pages)
  wrong@10      must_not schemes in the top 10 (filter or closed bugs; must be 0)
  hidden@10     hidden_not schemes in the top 10 (eligibility-text conditions the tags miss)
  no-match      for questions where nothing fits: did the bot say so
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from schemes import db  # noqa: E402
from schemes.evalset import K, ndcg, run_one, score  # noqa: E402,F401  (shared with the eval page)

SET = ROOT / "eval" / "golden_core5.jsonl"
OUT = ROOT / "eval" / "results"


def run(mode: str) -> list[dict]:
    os.environ["RERANK"] = "1" if mode == "on" else "0"
    rows = [json.loads(line) for line in SET.read_text().splitlines() if line.strip()]
    with db.connect() as conn:
        return [score(q, run_one(conn, q)) for q in rows]


def fmt(x) -> str:
    return "  -  " if x is None else f"{x:.2f}"


def table(mode: str, res: list[dict]) -> None:
    print(f"\nReranker {mode.upper()}")
    print(f"{'id':4} {'nDCG@10':>8} {'R@10':>6} {'R best':>7} {'wrong@10':>9} {'hidden@10':>10} {'no-match':>9} {'best+extra':>11} {'ms':>6}")
    for r in res:
        print(f"{r['id']:4} {fmt(r['ndcg10']):>8} {fmt(r['r10']):>6} {fmt(r['r_best']):>7} {len(r['wrong10']):>9} "
              f"{len(r['hidden10']):>10} {'ok' if r['no_match_ok'] else 'FAIL':>9} {r['n_best']:>5}+{r['n_extra']:<5} {r['ms']:>6}")
    graded = [r for r in res if r["ndcg10"] is not None]
    avg = lambda k: sum(r[k] for r in graded) / len(graded)  # noqa: E731
    print(f"{'mean':4} {avg('ndcg10'):>8.2f} {avg('r10'):>6.2f} {avg('r_best'):>7.2f} {sum(len(r['wrong10']) for r in res):>9} "
          f"{sum(len(r['hidden10']) for r in res):>10} {sum(r['no_match_ok'] for r in res):>7}/{len(res)}")
    for r in res:
        bits = []
        if r["wrong10"]:
            bits.append("wrong: " + ", ".join(r["wrong10"]))
        if r["hidden10"]:
            bits.append("hidden: " + ", ".join(r["hidden10"]))
        if r["missed_good"]:
            bits.append("not shown at all: " + ", ".join(r["missed_good"]))
        if bits:
            print(f"  {r['id']}: " + " | ".join(bits))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["on", "off", "both"], default="both")
    ap.add_argument("--save", action="store_true")
    a = ap.parse_args()
    modes = ["off", "on"] if a.mode == "both" else [a.mode]
    out = {}
    for m in modes:
        out[m] = run(m)
        table(m, out[m])
    if a.save:
        OUT.mkdir(parents=True, exist_ok=True)
        path = OUT / f"{datetime.now():%Y-%m-%d-%H%M}.json"
        path.write_text(json.dumps({"set": SET.name, "k": K, "results": out}, indent=1))
        print(f"\nsaved {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
