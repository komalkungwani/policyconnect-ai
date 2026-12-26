"""Tag each scheme's hidden conditions with Claude, once, offline.

    .venv/bin/python scripts/tag_conditions.py --pilot                 # ~40 known schemes, prints each result
    .venv/bin/python scripts/tag_conditions.py --all                   # every scheme not yet tagged (or changed)
    .venv/bin/python scripts/tag_conditions.py --slugs dlbe ses snpb   # chosen schemes
    .venv/bin/python scripts/tag_conditions.py --dry-run --pilot       # show the prompt and size, no API call

"Hidden conditions" are rules written only in the eligibility text that our filters (state, gender,
caste, student) can't see: religious minority, disability, widow, leather artisans, ex-servicemen's
families, organisations only… The chat shows them as "Only if …" tags; the eval uses them to tell
"might be true" from "can't get it".

Paid: Claude Haiku 5.5 (config/models.toml [tagging], approved by the owner for this job). Reads the
key from ANTHROPIC_API_KEY (.env) or an `ant auth login` sign-in; never prints it. Stops before
max_dollars. Results go to the scheme_conditions table and to data/conditions/<model>-<date>.jsonl.
No citizen data is sent: only public scheme text from myScheme.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from schemes import db  # noqa: E402
from schemes.models import load_config, load_env  # noqa: E402

OUT = ROOT / "data" / "conditions"

KINDS = {
    "religious_minority": "only for religious minorities (Muslim, Christian, Sikh, Buddhist, Jain, Parsi)",
    "disability": "only for persons with a disability (or a minimum % disability)",
    "widow_or_single_woman": "only for widows, divorced, deserted or unmarried women",
    "ex_servicemen_family": "only for ex-servicemen, soldiers, martyrs or their families",
    "death_in_family": "only after a death in the family (breadwinner, accident)",
    "specific_occupation": "only for one trade or job group (leather artisans, weavers, fishers, construction workers…)",
    "land_owning_farmer": "only for farmers who own or lease land",
    "organisation_only": "only organisations can apply (companies, NGOs, trusts, institutions, cooperatives), not a person",
    "self_help_group": "only for members of a self-help group (SHG)",
    "refugee_or_foreign_national": "only for refugees or citizens of another country",
    "children_or_mothers": "only for young children, pregnant women or new mothers",
    "student_course": "only for students of a specific class, course or exam",
    "top_merit": "only for toppers or a merit rank (first position, top N)",
    "income_or_bpl": "only below an income limit or for BPL / ration-card households",
    "other": "any other 'only for' condition a person must meet",
}

SYSTEM = f"""You read the eligibility text of one Indian government scheme and list the conditions a
person must meet that are NOT about state, gender, caste category or simply being a student
(those are handled elsewhere). Use only the text given; never add what it doesn't say.

Kinds of condition:
{chr(10).join(f'- {k}: {v}' for k, v in KINDS.items())}

Rules:
- Tag a kind only if the scheme is ONLY for that group. "SC/ST/OBC/minority students" or "priority
  to widows" does not make it minority-only or widow-only.
- detail: under 15 words, plain English, saying exactly what is needed ("40% or more disability",
  "leather artisans from listed SC sub-castes").
- quote: the exact words from the text that show it (under 25 words).
- who_applies: "person", "organisation" or "either".
- min_age / max_age / income_limit_rupees (yearly family income): numbers if the text states them,
  else null. income_limit_rupees also gets its own income_or_bpl condition.
- unsure: true if the text is vague, contradictory or cut off.
- No conditions beyond state/gender/caste/student: return an empty list."""

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["who_applies", "conditions", "min_age", "max_age", "income_limit_rupees", "unsure"],
    "properties": {
        "who_applies": {"type": "string", "enum": ["person", "organisation", "either"]},
        "conditions": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["kind", "detail", "quote"],
            "properties": {"kind": {"type": "string", "enum": list(KINDS)},
                           "detail": {"type": "string"}, "quote": {"type": "string"}}}},
        "min_age": {"type": ["integer", "null"]},
        "max_age": {"type": ["integer", "null"]},
        "income_limit_rupees": {"type": ["integer", "null"]},
        "unsure": {"type": "boolean"},
    },
}

# Known cases from the eval set (conditions checked by hand against the official text): the pilot
# prints these first so the result can be judged at a glance.
PILOT = ["dlbe", "ses", "sss", "ssws", "ssshgm", "ssmm", "dlsk", "kssk", "pksk", "us", "issscste", "cbssc-msy",
         "mcfnsfdc", "nssw", "sfestd", "cgsces", "pscbsbc", "mmncygen", "cmacs", "rflvy", "aapd", "mfs-cl1mc",
         "bvby", "ihdpsscf", "pmfby", "pm-kisan", "kcc", "rraslrrc", "sby", "snpb", "nfbsb", "cmfbs", "pm-gkay",
         "sjy", "mgnrega", "sapsf", "tascs12s", "nets", "aspfts12ps", "aspsg"]


def scheme_text(name: str, state: str | None, elig: str | None, excl: str | None) -> str:
    text = f"# {name.strip()} ({state or 'Central'})\n\n## Eligibility\n{elig or '(none given)'}"
    if excl:
        text += f"\n\n## Exclusions\n{excl}"
    return text[:4000]


def rows_to_tag(conn, args) -> list[tuple]:
    sql = ("SELECT s.id, s.slug, s.name, s.state, s.eligibility, s.exclusions, c.text_hash FROM schemes s "
           "LEFT JOIN scheme_conditions c ON c.scheme_id = s.id")
    rows = conn.execute(sql).fetchall()
    out = []
    for sid, slug, name, state, elig, excl, old_hash in rows:
        text = scheme_text(name, state, elig, excl)
        h = hashlib.sha256(text.encode()).hexdigest()[:16]
        if args.slugs and slug not in args.slugs:
            continue
        if args.all and old_hash == h and not args.force:
            continue  # already tagged and the text hasn't changed
        out.append((sid, slug, text, h))
    if args.slugs:
        out.sort(key=lambda r: args.slugs.index(r[1]))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--pilot", action="store_true")
    g.add_argument("--all", action="store_true")
    g.add_argument("--slugs", nargs="+")
    ap.add_argument("--force", action="store_true", help="re-tag even if the text hasn't changed")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if a.pilot:
        a.slugs = PILOT
    cfg = load_config()["tagging"]
    with db.connect() as conn:
        todo = rows_to_tag(conn, a)
    chars = sum(len(t) for _, _, t, _ in todo)
    est_in = (len(SYSTEM) * len(todo) + chars) / 4 / 1e6
    print(f"{len(todo)} schemes to tag with {cfg['model']} · ~{est_in:.2f}M input tokens · "
          f"est. ${est_in * cfg['price_in_per_m'] + len(todo) * 200 / 1e6 * cfg['price_out_per_m']:.2f}")
    if a.dry_run or not todo:
        if todo:
            print("\n--- system prompt ---\n" + SYSTEM + "\n\n--- first scheme ---\n" + todo[0][2][:1500])
        return

    load_env()
    import anthropic
    client = anthropic.Anthropic(max_retries=6)  # API key from ANTHROPIC_API_KEY, else an `ant auth login` profile

    OUT.mkdir(parents=True, exist_ok=True)
    log_path = OUT / f"{cfg['model']}-{datetime.now():%Y-%m-%d-%H%M}.jsonl"
    lock = threading.Lock()
    spent = {"in": 0, "out": 0, "done": 0, "failed": 0}

    def dollars() -> float:
        return spent["in"] / 1e6 * cfg["price_in_per_m"] + spent["out"] / 1e6 * cfg["price_out_per_m"]

    def tag(item):
        sid, slug, text, h = item
        if dollars() >= cfg["max_dollars"]:
            return slug, None, "budget reached"
        msg = client.messages.create(
            model=cfg["model"], max_tokens=1200, system=SYSTEM,
            messages=[{"role": "user", "content": text}],
            thinking={"type": "disabled"},
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        )
        if msg.stop_reason in ("refusal", "max_tokens"):
            return slug, None, f"stop_reason {msg.stop_reason}"
        raw = next((b.text for b in msg.content if b.type == "text"), "")
        data = json.loads(raw)
        return slug, (sid, h, data, msg.usage.input_tokens, msg.usage.output_tokens), None

    with db.connect() as conn, open(log_path, "a") as log, ThreadPoolExecutor(cfg["workers"]) as pool:
        futures = [pool.submit(tag, it) for it in todo]
        for f in as_completed(futures):
            try:
                slug, res, err = f.result()
            except Exception as e:  # network, auth, bad JSON: record and go on
                slug, res, err = "?", None, f"{type(e).__name__}: {str(e)[:200]}"
            with lock:
                if err:
                    spent["failed"] += 1
                    print(f"  ! {slug}: {err}")
                    if "authentication" in err.lower() or "api_key" in err.lower():
                        print("Stopping: no working Anthropic credentials (see the script's docstring).")
                        pool.shutdown(cancel_futures=True)
                        break
                    continue
                sid, h, data, tin, tout = res
                spent["in"] += tin; spent["out"] += tout; spent["done"] += 1
                conn.execute(
                    "INSERT INTO scheme_conditions (scheme_id, data, model, text_hash, input_tokens, output_tokens) "
                    "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (scheme_id) DO UPDATE SET data = EXCLUDED.data, "
                    "model = EXCLUDED.model, text_hash = EXCLUDED.text_hash, input_tokens = EXCLUDED.input_tokens, "
                    "output_tokens = EXCLUDED.output_tokens, tagged_at = now(), review = 'unreviewed'",
                    (sid, json.dumps(data), cfg["model"], h, tin, tout))
                conn.commit()
                log.write(json.dumps({"slug": slug, **data}, ensure_ascii=False) + "\n")
                if a.slugs:
                    conds = "; ".join(f"{c['kind']}: {c['detail']}" for c in data["conditions"]) or "(none)"
                    print(f"  {slug:12} {data['who_applies']:12} {conds}" + ("  [unsure]" if data["unsure"] else ""))
                elif spent["done"] % 200 == 0:
                    print(f"  {spent['done']}/{len(todo)} · ${dollars():.3f}")
    print(f"\nTagged {spent['done']}, failed {spent['failed']} · {spent['in']:,} in / {spent['out']:,} out tokens · "
          f"${dollars():.3f} · log {log_path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
