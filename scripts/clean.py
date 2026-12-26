"""Turn raw myScheme API files into clean JSON plus a readable Markdown page per scheme.

    python scripts/clean.py                                   # the 8 schemes in Documents/SchemesJson
    python scripts/clean.py --src Documents/SchemasAll        # every fetched scheme

Writes <slug>.json, <slug>.md, one _chunks.jsonl (all RAG chunks, one JSON per line) and
_new_values.json (enum values seen that aren't in schemes/enums.py yet) into --out
(default Documents/SchemesClean).
Runs locally only: no network, no tokens. Raw files are never changed.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from schemes.enums import NEW_VALUES  # noqa: E402
from schemes.record import SchemeRecord  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--src", default=str(ROOT / "Documents/SchemesJson"))
    ap.add_argument("--out", default=str(ROOT / "Documents/SchemesClean"))
    ap.add_argument("--filters", default=str(ROOT / "Documents/SchemasAll/_filters.json"),
                    help="per-scheme filter values from `myscheme.py fetch-filters` (skipped if missing)")
    ap.add_argument("--questions", default=str(ROOT / "Documents/SchemasAll/_eligibility"),
                    help="Check Eligibility questions from `myscheme.py fetch-questions`, <slug>.json "
                         "(a scheme without a file gets eligibility_questions=null)")
    args = ap.parse_args()

    src, out = Path(args.src), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    fpath = Path(args.filters)
    filters = json.loads(fpath.read_text(encoding="utf-8"))["schemes"] if fpath.exists() else {}
    if not filters:
        print(f"no filter values at {fpath}; records get filters=null")
    qdir = Path(args.questions)
    done = failed = with_q = 0
    no_filters = []
    chunks = []
    for path in sorted(src.glob("*.json")):
        if path.name.startswith("_"):
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            slug = (raw.get("scheme") or {}).get("slug") or path.stem
            qfile = qdir / f"{slug}.json"
            questions = json.loads(qfile.read_text(encoding="utf-8")) if qfile.exists() else None
            rec = SchemeRecord.from_raw(raw, filters=filters.get(slug), questions=questions)
            with_q += rec.eligibility_questions is not None
            if filters and slug not in filters:
                no_filters.append(slug)
            stem = rec.slug or path.stem
            (out / f"{stem}.json").write_text(json.dumps(rec.to_dict(), ensure_ascii=False, indent=2) + "\n",
                                              encoding="utf-8")
            (out / f"{stem}.md").write_text(rec.to_markdown(), encoding="utf-8")
            chunks += rec.chunks()
            done += 1
        except Exception as e:  # keep going; report at the end
            failed += 1
            print(f"FAILED {path.name}: {e!r}", file=sys.stderr)
    with open(out / "_chunks.jsonl", "w", encoding="utf-8") as f:
        for c in chunks:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    print(f"{len(chunks)} chunks in {out / '_chunks.jsonl'}")
    if no_filters:
        print(f"{len(no_filters)} schemes not in the search index's filter data: {no_filters[:10]}")
    new = {enum: dict(c.most_common()) for enum, c in NEW_VALUES.items()}
    (out / "_new_values.json").write_text(json.dumps(new, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if new:
        print(f"NEW enum values (kept as Other; review and add to schemes/enums.py): {new}")
    print(f"{with_q} schemes have fetched eligibility questions (from {qdir})")
    print(f"cleaned {done} schemes into {out} ({failed} failed)")


if __name__ == "__main__":
    main()
