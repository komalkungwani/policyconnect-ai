"""Check the chat model works: key found, model exists, one tiny call, and how long it takes.

    .venv/bin/python scripts/llm_check.py                 # the default model
    .venv/bin/python scripts/llm_check.py groq-qwen3-32b  # another one from config/models.toml

For an OpenAI-compatible provider (Groq) it also lists the models your key can use, because
the provider's list changes over time. Sends one short test message; prints no secrets.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from schemes.models import get_llm, get_one_llm, load_env, ssl_context  # noqa: E402


def check(llm) -> None:
    print(f"\nmodel: {llm.key} → {llm.name} ({llm.provider})")
    if llm.provider == "openai":
        key = os.environ.get(llm.api_key_env, "")
        print(f"{llm.api_key_env}: {'found' if key else 'MISSING (put it in .env)'}")
        if not key:
            return
        req = urllib.request.Request(f"{llm.base_url}/models", headers={"Authorization": f"Bearer {key}", "User-Agent": "policyconnect-test/0.1"})
        ids = sorted(m["id"] for m in json.loads(urllib.request.urlopen(req, timeout=30, context=ssl_context()).read())["data"])
        if llm.name not in ids:
            print(f"!! {llm.name} is not available to your key. Available: {', '.join(ids)}")
            return
    t = time.time()
    try:
        out = llm.chat_json("Reply with JSON only.", 'Return {"ok": true, "lang": "hindi word for farmer in Roman letters"}')
        print(f"test call: {out} in {time.time() - t:.1f}s")
    except Exception as e:
        print(f"test call failed: {e}")


def main() -> None:
    load_env()
    if len(sys.argv) > 1:
        check(get_one_llm(sys.argv[1]))
    else:
        for m in get_llm().models:  # the default and its fallbacks
            check(m)


if __name__ == "__main__":
    main()
