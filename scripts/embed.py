"""Embed every scheme's search chunk with one embedding model and store the vectors in Postgres.

    .venv/bin/python scripts/embed.py                    # default model (config/models.toml)
    .venv/bin/python scripts/embed.py --model e5-large   # another configured model, own table

Re-runnable: only chunks whose text changed (text_hash) or that have no vector yet are embedded.
Local only: the model runs on this Mac, nothing is sent anywhere. Run scripts/load_db.py first.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from schemes import db  # noqa: E402
from schemes.models import get_embedder  # noqa: E402


def ensure_table(conn, emb) -> None:
    conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    conn.execute(f"""CREATE TABLE IF NOT EXISTS {emb.table} (
        scheme_id   text PRIMARY KEY REFERENCES schemes(id) ON DELETE CASCADE,
        text_hash   text NOT NULL,
        embedding   vector({emb.dims}) NOT NULL,
        embedded_at timestamptz NOT NULL DEFAULT now())""")


def to_vector(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", default=None, help="a key from config/models.toml (default: its default)")
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--db", default=None)
    args = ap.parse_args()

    emb = get_embedder(args.model)
    with db.connect(args.db) as conn:
        ensure_table(conn, emb)
        conn.commit()
        todo = conn.execute(
            f"SELECT c.scheme_id, c.text, c.text_hash FROM search_chunks c "
            f"LEFT JOIN {emb.table} v ON v.scheme_id = c.scheme_id "
            f"WHERE v.text_hash IS DISTINCT FROM c.text_hash ORDER BY length(c.text)").fetchall()
        print(f"{emb.key} ({emb.name}) -> {emb.table}: {len(todo)} chunks to embed", flush=True)
        start = time.time()
        for i in range(0, len(todo), args.batch):
            batch = todo[i:i + args.batch]
            vecs = emb.embed_documents([t for _, t, _ in batch], batch_size=args.batch)
            with conn.transaction():
                for (sid, _, h), v in zip(batch, vecs):
                    conn.execute(
                        f"INSERT INTO {emb.table} (scheme_id, text_hash, embedding) VALUES (%s, %s, %s::vector) "
                        f"ON CONFLICT (scheme_id) DO UPDATE SET text_hash = EXCLUDED.text_hash, "
                        f"embedding = EXCLUDED.embedding, embedded_at = now()", (sid, h, to_vector(v)))
            conn.commit()
            done = min(i + args.batch, len(todo))
            if done % 400 < args.batch or done == len(todo):
                print(f"  {done}/{len(todo)} in {time.time() - start:.0f}s", flush=True)
        total = conn.execute(f"SELECT count(*) FROM {emb.table}").fetchone()[0]
    print(f"done: {total} vectors in {emb.table}")


if __name__ == "__main__":
    main()
