# schemesAi

Indian government scheme data from myScheme (www.myscheme.gov.in) as JSON, with a Python model to read it.

## Layout

| Path | What |
|---|---|
| `Documents/SchemasAll/` | Every scheme on myScheme (from `fetch-all`), plus `_index.json` (slug list), `_failed.txt`, `_fetch.log`. |
| `Documents/SchemasAll/_eligibility/` | Each scheme's "Check Eligibility" question tree (`questionData` from rules.myscheme.gov.in), from `fetch-questions`; `_questions.log`, `_questions_failed.txt` beside it. A 404 (no checker) is saved as `{"status": "not_found"}`. |
| `Documents/SchemesJson/` | Raw API files for our 8 working schemes, exactly as myScheme returned them (text twice: rich-text tree + `_md`). |
| `Documents/SchemesClean/` | **Use this.** Per scheme: `<slug>.json` (flat, enums instead of {label, value}, every section as clean markdown), `<slug>.md` (readable page with metadata front matter) and `_chunks.jsonl` (RAG chunks with metadata). Made by `scripts/clean.py`. |
| `Documents/Schemes/` | The same 8 schemes saved as web pages ("Save Page As"). Backup source. |
| `Documents/SchemesFromHtml/` | JSON extracted from those saved pages, same format. |
| `schemes/model.py` | Dataclasses: `Scheme` (one full scheme) and `SearchPage` / `SchemeSummary` / `Facet` / `SearchFilter` (search and filters). |
| `scripts/myscheme.py` | Fetch full schemes, or search with filters. |
| `schemes/record.py` | `SchemeRecord`: the clean format (raw → clean JSON / markdown page with front matter / RAG chunks, and back). |
| `schemes/enums.py` | Fixed value sets (state, category, level, benefit type, application mode, ... and the eligibility filters). |
| `docs/ARCHITECTURE.md` | RAG + platform design (proposal) and the decisions to approve. |
| `scripts/clean.py` | Raw files → `Documents/SchemesClean`. Local only, no network. |
| `scripts/html_to_json.py` | Convert saved pages into JSON. |
| `db/schema.sql` | Postgres tables: `schemes`, `scheme_filters` (array columns), `eligibility_questions`. |
| `schemes/db.py` | Connect (`DATABASE_URL`, default `postgresql:///policyconnect`), row builders, upsert. |
| `scripts/load_db.py` | Cleaned JSON → Postgres. Re-runnable: skips unchanged schemes by `content_hash`. Also writes each scheme's ONE search chunk (`search_chunks`: header + description + benefits + eligibility, never split). |
| `config/models.toml` | Model registry: which embedding model (and later LLM) to use. Switch with `default`, the `EMBEDDING_MODEL` env var, or a name in code. |
| `schemes/models.py` | `get_embedder(name)`: loads a configured model once; each model has its own vector table `scheme_vectors_<key>`. |
| `scripts/embed.py` | Embed the search chunks with one model into its table (local, free). Re-runnable: only changed chunks. |
| `schemes/search.py` | `search_schemes(conn, query, state=, gender=, caste=, occupation=, student=, model=)`: SQL filters (state, caste, gender incl. Transgender-only, student-only) → vector + keyword search → merged ranking → small boost for own state and persona-specific schemes; each hit lists `why`. |
| `scripts/llm_check.py` | Checks the chat model: key found, model exists, one test call and its time. |
| `scripts/lookup.py` | Labelling helper: for a question (`--id p01` or text + filters) lists the search top-k and every plain word match, marking what search missed; `--show <slug>` prints one scheme. Lists only, never grades. |
| `schemes/chat/intent.py` | Message → intent JSON (type, English search query, occupation, need, who it's for, scheme name). Local LLM (`parse_llm`), rules as fallback (`parse`). |
| `schemes/chat/tools.py` | The chatbot's tools, plain code over the database: ask_basics, find_schemes (tagged ∪ search top 50), need_buttons, rank, cards, find_scheme_by_name, get_scheme, eligibility_next. |
| `schemes/chat/engine.py` | The decided chat flow as a state machine: who → 4 basics → pool → need buttons → cards → ask / compare / one-scheme eligibility check. |
| `app/server.py` + `web/` | Local test server (FastAPI) and the chat page in the Happy Aspirants look, with a "Behind the scenes" panel showing the intent JSON and state. |

## Use

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python scripts/myscheme.py fetch itg rcmrf-mh                       # save full schemes
.venv/bin/python scripts/myscheme.py search --filter beneficiaryState=Rajasthan --filter gender=Female
nohup caffeinate -i .venv/bin/python -u scripts/myscheme.py fetch-all >> Documents/SchemasAll/_fetch.log 2>&1 &   # all schemes, ~9 h; rerun the same line to resume (skips saved files)
nohup caffeinate -i .venv/bin/python -u scripts/myscheme.py fetch-questions >> Documents/SchemasAll/_questions.log 2>&1 &   # eligibility questions, ~3 h; rerun the same line to resume
tail -1 Documents/SchemasAll/_questions.log; ls Documents/SchemasAll/_eligibility | wc -l    # progress
.venv/bin/python scripts/clean.py                                            # 8 raw schemes -> Documents/SchemesClean
.venv/bin/python scripts/clean.py --src Documents/SchemasAll --out Documents/SchemesCleanAll   # every scheme
.venv/bin/python scripts/load_db.py                                          # Documents/SchemesCleanAll -> Postgres (4 s; re-runs skip unchanged)
.venv/bin/python scripts/embed.py                                            # bge-m3 vectors for every scheme (first run downloads the model, ~2.3 GB)
.venv/bin/python -m pytest -q
```

Database (local, Homebrew; no password, Unix socket):

```bash
brew install postgresql@18 pgvector          # Homebrew's pgvector is built for Postgres 18/19, not 17
LC_ALL=en_US.UTF-8 /opt/homebrew/opt/postgresql@18/bin/pg_ctl -D /opt/homebrew/var/postgresql@18 -l /opt/homebrew/var/log/postgresql@18.log start
/opt/homebrew/opt/postgresql@18/bin/createdb policyconnect
```

Filter matching rule: a user value matches when the scheme's list contains it or `All`; an empty list means "not specified" and never excludes anyone. Always pass values as query parameters: a literal like `'{Artisans, Spinners & Weavers}'` is split at the commas.

```python
from schemes import load_records
for r in load_records("Documents/SchemesClean"):
    print(r.name, r.state, r.categories, r.eligibility)   # sections are markdown strings
    for q in r.eligibility_questions or []:                # None = not fetched, [] = no checker questions
        print(q.question, q.shown_if, q.profile_field)     # e.g. "Are you 18 years old or above?" {"areYou": "Yes"} age
```

`eligibility_questions` come from myScheme's own eligibility checker, flattened parents-first. `profile_field` is a keyword guess at which profile fact answers the question (gender, age, state, bpl, student, disability, caste, marital_status, occupation). `pass_answer` is always `None`: myScheme computes the verdict on its server and doesn't publish which answer passes, and we don't call that endpoint.

Raw files can still be read with the full model:

```python
from schemes import load_all
for s in load_all("Documents/SchemesJson"):
    print(s.name, [c.label for c in s.basic.scheme_category], s.eligibility_text)
```

## Chat app (local test)

Needs Postgres 18 running and the embeddings built. The language model runs on **Groq's free
cloud tier** by default (open-source Llama 3.3 70B; nothing heavy on the laptop):

1. Create a free key at https://console.groq.com/keys
2. `cp .env.example .env` and put the key after `GROQ_API_KEY=` (.env is git-ignored; never paste keys in chat)
3. Check it: `.venv/bin/python scripts/llm_check.py` (lists the models your key can use)
4. Run:

```bash
.venv/bin/python -m uvicorn app.server:app --host 127.0.0.1 --port 8000
```

Open http://localhost:8000. Chat memory (answers, schemes on screen, checks) lives in this server;
each model call gets only what it needs, so the model keeps nothing. Chat messages do go to Groq:
test with made-up details only. Other models: `LLM_MODEL=groq-qwen3-32b` or the local
`LLM_MODEL=qwen35-9b` (Ollama, heavy on 16 GB). Without a working model the intent falls back to
rules and answers say the model isn't reachable. Sessions are in memory: a restart forgets chats.

## myScheme data endpoint (what the website itself calls)

- `GET /api/apisetu/schemes?slug=<slug>&lang=en` — details (`basicDetails`, `schemeContent`, `eligibilityCriteria`, `applicationProcess`)
- `GET /api/apisetu/schemes/<_id>/documents?lang=en` and `.../faqs?lang=en`
- `GET /api/apisetu/search/schemes?lang=en&q=<filters>&keyword=&sort=&from=0&size=10` — `q` is a JSON list of `{"identifier", "value"}`; `sort` is `schemename-asc`, `schemename-desc` or empty (relevance).

Filter groups (`identifier`): beneficiaryState, schemeCategory, gender, age-general, caste, nodalMinistryName, level, residence, minority, disability, benefitTypes, dbtScheme, maritalStatus, disabilityPercentage, isBpl, isEconomicDistress, isGovEmployee, employmentStatus, isStudent, occupation, applicationMode, schemeType. The search response lists every value with its count.

In Dec 2026 the search reported 5,273 schemes (4,502 state, 771 central).

**Be gentle:** myScheme's terms restrict bots and scrapers. The client sends one request at a time with a 2-second pause. Fetching every scheme means ~16,000 requests (about 9 hours at that pace), so ask before doing it; the official route is an API key from API Setu.
