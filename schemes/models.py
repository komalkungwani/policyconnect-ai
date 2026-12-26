"""Model registry: every model the app uses is chosen by name from config/models.toml.

    emb = get_embedder()            # default (or EMBEDDING_MODEL env var)
    emb = get_embedder("e5-large")  # pick one at run time, e.g. to compare models
    emb.embed_documents([...]); emb.embed_query("...")
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

CONFIG = Path(__file__).resolve().parent.parent / "config" / "models.toml"


@lru_cache(maxsize=1)
def load_config(path: str | None = None) -> dict:
    with open(path or CONFIG, "rb") as f:
        return tomllib.load(f)


def embedding_names() -> list[str]:
    return list(load_config()["embedding"]["models"])


@dataclass
class Embedder:
    key: str                 # our name, e.g. "bge-m3"
    name: str                # the model's own id, e.g. "BAAI/bge-m3"
    provider: str
    dims: int
    max_tokens: int
    query_prefix: str = ""
    doc_prefix: str = ""
    _model: object = field(default=None, repr=False)

    @property
    def table(self) -> str:
        """The vector table for this model: scheme_vectors_bge_m3."""
        return "scheme_vectors_" + re.sub(r"[^a-z0-9]+", "_", self.key.lower()).strip("_")

    def _load(self):
        if self._model is None:
            if self.provider != "sentence-transformers":
                raise ValueError(f"provider {self.provider!r} is not supported yet")
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(self.name)
            self._model.max_seq_length = self.max_tokens
        return self._model

    def embed_documents(self, texts: list[str], batch_size: int = 8) -> list[list[float]]:
        vecs = self._load().encode([self.doc_prefix + t for t in texts], batch_size=batch_size,
                                   normalize_embeddings=True, show_progress_bar=False)
        return [v.tolist() for v in vecs]

    def embed_query(self, text: str) -> list[float]:
        return self._load().encode([self.query_prefix + text], normalize_embeddings=True)[0].tolist()


_EMBEDDERS: dict[str, Embedder] = {}


def get_embedder(name: str | None = None) -> Embedder:
    """The named embedding model (loaded once and reused); default from env or config."""
    cfg = load_config()["embedding"]
    key = name or os.environ.get("EMBEDDING_MODEL") or cfg["default"]
    if key not in cfg["models"]:
        raise KeyError(f"unknown embedding model {key!r}; configured: {', '.join(cfg['models'])}")
    if key not in _EMBEDDERS:
        m = cfg["models"][key]
        _EMBEDDERS[key] = Embedder(key=key, name=m["name"], provider=m["provider"], dims=int(m["dims"]),
                                   max_tokens=int(m["max_tokens"]), query_prefix=m.get("query_prefix", ""),
                                   doc_prefix=m.get("doc_prefix", ""))
    return _EMBEDDERS[key]


# ---- reranker (cross-encoder) ----------------------------------------------------------

@dataclass
class Reranker:
    key: str
    name: str
    max_tokens: int
    _model: object = field(default=None, repr=False)

    def _load(self):
        if self._model is None:
            from sentence_transformers import CrossEncoder
            self._model = CrossEncoder(self.name, max_length=self.max_tokens)
        return self._model

    def score(self, query: str, texts: list[str], batch_size: int = 8) -> list[float]:
        """Relevance of each text to the query, 0..1 (higher = more relevant)."""
        if not texts:
            return []
        out = self._load().predict([(query, t) for t in texts], batch_size=batch_size,
                                   activation_fn=__import__("torch").nn.Sigmoid(), show_progress_bar=False)
        return [float(x) for x in out]


_RERANKERS: dict[str, Reranker] = {}


def get_reranker(name: str | None = None) -> Reranker:
    cfg = load_config()["reranker"]
    key = name or os.environ.get("RERANKER_MODEL") or cfg["default"]
    if key not in _RERANKERS:
        m = cfg["models"][key]
        _RERANKERS[key] = Reranker(key=key, name=m["name"], max_tokens=int(m["max_tokens"]))
    return _RERANKERS[key]


# ---- language model (chat) -------------------------------------------------------------

ROOT = Path(__file__).resolve().parent.parent
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")


def load_env(path: Path = ROOT / ".env") -> None:
    """Read KEY=VALUE lines from .env into the environment (keys stay out of code and chat).
    A variable already set in the real environment wins."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


class LLMError(RuntimeError):
    pass


def ssl_context():
    """HTTPS that works with python.org's Python on macOS, which ships no root certificates."""
    import ssl
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


@dataclass
class LLM:
    key: str
    name: str
    provider: str                  # "ollama" (local) or "openai" (any OpenAI-compatible API: Groq, …)
    base_url: str = ""
    api_key_env: str = ""          # the NAME of the variable holding the key, never the key

    def chat_json(self, system: str, user: str, schema: dict | None = None, timeout: float = 60) -> dict:
        """One call that must return a JSON object (validated by the caller)."""
        import json
        text = self.chat(system, user, fmt=schema or "json", timeout=timeout)
        m = re.search(r"\{.*\}", text, re.S)  # tolerate stray words around the object
        return json.loads(m.group(0) if m else text)

    def chat(self, system: str, user: str, fmt=None, timeout: float = 90) -> str:
        if self.provider == "ollama":
            return self._ollama(system, user, fmt, timeout)
        if self.provider == "openai":
            return self._openai(system, user, fmt, timeout)
        raise LLMError(f"provider {self.provider!r} is not enabled (paid models need approval)")

    def _post(self, url: str, body: dict, headers: dict, timeout: float) -> dict:
        import json
        import urllib.error
        import urllib.request
        req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "User-Agent": "policyconnect-test/0.1", **headers})
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ssl_context()) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:  # show the provider's message (rate limit, bad model…), never the key
            raise LLMError(f"{self.key}: HTTP {e.code}: {e.read().decode(errors='replace')[:300]}") from None

    def _ollama(self, system, user, fmt, timeout) -> str:
        body = {"model": self.name, "stream": False, "think": False, "options": {"temperature": 0},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if fmt is not None:
            body["format"] = fmt
        return self._post(f"{OLLAMA_URL}/api/chat", body, {}, timeout)["message"]["content"]

    def _openai(self, system, user, fmt, timeout) -> str:
        load_env()
        api_key = os.environ.get(self.api_key_env, "")
        if not api_key:
            raise LLMError(f"{self.key}: set {self.api_key_env} in .env (see .env.example)")
        body = {"model": self.name, "temperature": 0,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if fmt is not None:  # JSON mode; the schema itself is described in the system prompt
            body["response_format"] = {"type": "json_object"}
        d = self._post(f"{self.base_url.rstrip('/')}/chat/completions", body,
                       {"Authorization": f"Bearer {api_key}"}, timeout)
        text = d["choices"][0]["message"].get("content") or ""
        return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()  # reasoning models may think aloud


@dataclass
class LLMChain:
    """The default model plus fallbacks: a rate limit or outage on one sends the same call to the
    next (free tiers have per-minute token limits, each model its own)."""
    models: list
    used: str = ""

    @property
    def name(self) -> str:
        return self.models[0].name

    def _try(self, method: str, *args, **kw):
        errors = []
        for m in self.models:
            try:
                out = getattr(m, method)(*args, **kw)
                self.used = m.key
                return out
            except (LLMError, OSError, ValueError) as e:  # rate limit, network, bad JSON → next model
                errors.append(f"{m.key}: {str(e)[:120]}")
        raise LLMError("all models failed: " + " | ".join(errors))

    def chat(self, *args, **kw) -> str:
        return self._try("chat", *args, **kw)

    def chat_json(self, *args, **kw) -> dict:
        return self._try("chat_json", *args, **kw)


def get_llm(name: str | None = None):
    """The named model; with no name, the default plus its fallbacks (an LLMChain)."""
    if name is None:
        load_env()
        cfg = load_config()["llm"]
        first = os.environ.get("LLM_MODEL") or cfg["default"]
        keys = [first] + [k for k in cfg.get("fallbacks", []) if k != first]
        return LLMChain([get_one_llm(k) for k in keys])
    return get_one_llm(name)


def get_one_llm(name: str | None = None) -> LLM:
    load_env()
    cfg = load_config()["llm"]
    key = name or os.environ.get("LLM_MODEL") or cfg["default"]
    if key not in cfg["models"]:
        raise KeyError(f"unknown llm {key!r}; configured: {', '.join(cfg['models'])}")
    m = cfg["models"][key]
    return LLM(key=key, name=m["name"], provider=m["provider"], base_url=m.get("base_url", ""),
               api_key_env=m.get("api_key_env", ""))
