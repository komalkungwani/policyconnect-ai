"""Compare today's relevance cut-off with the cross-encoder reranker on the same candidates.

    .venv/bin/python scripts/compare_rerank.py            # the 5 built-in examples
    .venv/bin/python scripts/compare_rerank.py --top 20   # show more rows

For each question: search's top 50 inside the person's filters (as the chat does), then
  cut-off  = keep meaning-similarity within RELEVANCE_MARGIN of the best (today)
  reranker = bge-reranker-v2-m3 reads question + scheme text together; keep score ≥ --threshold
Prints both decisions side by side and how long the reranker took. Local only, no paid calls.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from schemes import db  # noqa: E402
from schemes.models import get_reranker  # noqa: E402
from schemes.search import RELEVANCE_MARGIN, search_schemes  # noqa: E402

OBC, GEN = "Other Backward Class (OBC)", "General"
EXAMPLES = [
    ("I am a farmer, my crops get damaged by rain again and again", "Farmer",
     dict(state="Punjab", gender="Male", caste=OBC, student=False)),
    ("I am a farmer, I need a solar pump", "Farmer", dict(state="Rajasthan", gender="Male", caste=GEN, student=False)),
    ("I need a loan without collateral", None, dict(state="Gujarat", gender="Male", caste=GEN, student=False)),
    ("I need help paying coaching fees for competitive exams", None,
     dict(state="Rajasthan", gender="Male", caste=OBC, student=True)),
    ("I am a widow, I need financial help", None, dict(state="Tamil Nadu", gender="Female", caste=GEN, student=False)),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=15, help="rows to print per question")
    ap.add_argument("--threshold", type=float, default=0.1, help="reranker score to keep a scheme")
    a = ap.parse_args()
    rr = get_reranker()
    rr.score("warm up", ["warm up"])  # load once, not inside the timing
    with db.connect() as conn:
        for q, occ, person in EXAMPLES:
            hits = search_schemes(conn, q, occupation=occ, k=50, candidates=50, **person)
            best = max(h["similarity"] or 0 for h in hits)
            texts = dict(conn.execute("SELECT s.slug, c.text FROM search_chunks c JOIN schemes s ON s.id = c.scheme_id "
                                      "WHERE s.slug = ANY(%s)", ([h["slug"] for h in hits],)).fetchall())
            t = time.time()
            scores = rr.score(q, [texts[h["slug"]] for h in hits])
            took = time.time() - t
            for h, s in zip(hits, scores):
                h["rerank"] = s
                h["cut_keep"] = (h["similarity"] or 0) >= best - RELEVANCE_MARGIN
            by_rr = sorted(hits, key=lambda h: -h["rerank"])
            kept_cut = sum(h["cut_keep"] for h in hits)
            kept_rr = sum(h["rerank"] >= a.threshold for h in hits)
            print(f"\n### {q}  ({person['state']})")
            print(f"    reranker: 50 schemes in {took:.1f}s · kept by cut-off: {kept_cut} · kept by reranker (≥{a.threshold}): {kept_rr}")
            print(f"    {'rerank':>6} {'sim':>5} {'cut':>4} {'rr':>3}  scheme")
            for h in by_rr[:a.top]:
                print(f"    {h['rerank']:6.3f} {h['similarity'] or 0:5.3f} {'keep' if h['cut_keep'] else '  - ':>4} "
                      f"{'✓' if h['rerank'] >= a.threshold else '-':>3}  {h['name'][:70]}")
            dropped_by_cut = [h for h in by_rr if h["rerank"] >= a.threshold and not h["cut_keep"]]
            kept_wrongly = [h for h in hits if h["cut_keep"] and h["rerank"] < a.threshold]
            if dropped_by_cut:
                print("    cut-off dropped but reranker keeps:", "; ".join(h["name"][:40] for h in dropped_by_cut[:6]))
            if kept_wrongly:
                print("    cut-off kept but reranker drops:   ", "; ".join(h["name"][:40] for h in kept_wrongly[:6]))


if __name__ == "__main__":
    main()
