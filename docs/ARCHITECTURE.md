# PolicyConnect AI: architecture

Status: **proposal**. Nothing beyond the data layer (sections 1–2) is built yet. A visual version with the options, decisions, problems and interview notes is in `docs/decisions.html` (built by `docs/build_decisions.py`). Section 8 lists the decisions to approve before building.

**Top priority: answers must be correct and reliable.** Most choices below put that ahead of speed or cleverness. When a fact can be checked with data (state, gender, closing date), we use data rather than the language model, and every answer must cite the scheme section it came from.

---

## 1. Data layer (built)

```
myScheme API ──fetch──▶ raw JSON ──clean──▶ SchemeRecord ──▶ <slug>.json   (app data)
 (scripts/myscheme.py)   SchemasAll/        (schemes/record.py)  <slug>.md     (people, front matter)
                         SchemesJson/                             _chunks.jsonl (RAG)
```

- **Raw files** are kept untouched as the source of truth, so we never need to fetch them again.
- **SchemeRecord** is the one clean model. Fixed value sets are **enums** (`schemes/enums.py`): Level, State, Category, TargetBeneficiary, SchemeFor, SchemeType, BenefitType, ApplicationMode, plus the filter enums (Gender, Caste, Residence, MaritalStatus, EmploymentStatus, Occupation). All 5,264 schemes parse with 0 unknown values.
- **A new value never breaks anything.** `parse()` returns the member if it's known; otherwise it returns `Other("value")`, a plain string that remembers its enum, saved in JSON as the plain label. New values are counted in `_new_values.json` for review, and real ones get added to `enums.py`. Once the app has a database, an `enum_values` lookup table (`type, value, status: new/approved`) lets admins add values without a code change. Python enums can't safely gain members at runtime, so the table is the real dynamic store.
- **content_hash** is a hash of a scheme's content that ignores the fetch time. It changes only when the content changes, so updates re-embed only what changed.

### Filters

myScheme's search filters (gender, caste, residence, marital status, employment status, occupation, minority, disability, BPL, economic distress, government employee, student, age, states) are **not in the scheme files**; they exist only in its search index. `myscheme.py fetch-filters` pages through every filter value, inverts the lists into scheme → values, and saves `SchemasAll/_filters.json`. `clean.py` puts them in each record as `filters`: in the clean JSON, in a "Filters" section of the `.md` page and its front matter, and in every chunk's metadata. They turn "is this scheme for me?" into a data lookup instead of an LLM guess.

---

## 2. Chunking and metadata for RAG (built)

### Options considered

| Approach | Verdict |
|---|---|
| Whole scheme as one document | Too big. One embedding blurs benefits, eligibility and documents together, so "what documents do I need" matches poorly. |
| Fixed-size token windows (e.g. 512 with overlap) | Simple, but cuts lists and steps in half and mixes sections. A half-list of eligibility rules is dangerous. |
| **Section-aware chunks + context header** (chosen) | One topic per chunk, split only between lines or sentences, so lists stay whole. |
| + LLM-written context per chunk ("contextual retrieval") | Possible later if evaluation shows misses. Costs one LLM call per chunk (~93k chunks), so it needs approval. |
| + Parent expansion at answer time | Retrieve small chunks, then give the model the **whole section** (or scheme) they belong to. Planned for answering (section 3). |

### What we produce

- One chunk per section: overview, details, benefits, eligibility, exclusions, one per application mode, documents. Each FAQ is its own chunk (a ready-made question-and-answer pair).
- Long sections are split at about 300 words, only at line or sentence boundaries.
- Every chunk's text starts with a **context header**, such as `Incentive To Girls (ITG) | Rajasthan | Eligibility`. A chunk then makes sense on its own, and the embedding knows which scheme and state it belongs to.
- Every chunk carries **metadata** for filtering and citing: `scheme_id, slug, name, url, level, state, categories, target_beneficiaries, scheme_for, benefit_type, application_modes, dbt, open/close dates, tags, content_hash, fetched_at, filters`.
- **Stable ids** have the form `itg:eligibility:1` and `itg:faq:3:1`, so an update replaces exactly that scheme's chunks.
- The `.md` pages start with the same metadata as YAML front matter. Any indexer (LlamaIndex, LangChain, a markdown splitter) can read it, and `##` headings mark the section boundaries.

Size check on all 5,264 schemes: **92,676 chunks**, median 52 words, 99th percentile 306, max 349, about 6.5M words in total.

---

## 3. Retrieval and answering (to build)

Users ask two kinds of question, and each takes a different path:

1. **"Which schemes are for me?"** This path uses structured data first:
   - filter by the user's profile (state, plus the filters: gender, caste, occupation, age, and so on);
   - drop closed schemes (close date);
   - rank the remaining schemes' overview chunks against the query.

   The LLM only explains the results; it never decides eligibility on its own.
2. **"Tell me about / how do I apply for X?"** Here the scheme is known (from a click or by name), so retrieval is limited to that scheme's chunks.

The pipeline:

```
query ─▶ metadata filter ─▶ hybrid search (keyword BM25 + vector) ─▶ rerank ─▶ top chunks
      ─▶ expand to full sections ─▶ LLM answer with citations ─▶ checks ─▶ user
```

- **Hybrid search.** Scheme names, acronyms (PMKVY, ITG) and amounts (₹25,000) are matched exactly by keyword search. Paraphrases ("money for girl students") are matched by vectors. Using both beats either alone.
- **Multilingual embeddings.** Users will type Hindi and Hinglish. myScheme also serves Hindi (`lang=hi`), which we could fetch later.
- **Grounded answers.** The model answers only from the given sections and cites `slug + section` with the myScheme link. Amounts, dates and documents are quoted exactly. If the sections don't contain the answer, it says "I don't know" and links the scheme page.
- **Freshness.** Every answer shows the date the scheme was last fetched. Closed schemes are labelled as closed.

### Reliability checks

- **Evaluation set before any tuning.** We'd write about 50 questions with known answers on the 8 schemes, paraphrased rather than copied from the FAQs, plus about 10 questions with no answer that the bot must refuse. We measure:
  - retrieval recall@5;
  - answer correctness;
  - whether citations are right;
  - whether the bot refuses correctly.

  We'd rerun this on every change, and only report numbers we actually measured.
- **Citation check.** Every number in an answer must appear in a cited chunk; an automated check flags any that don't.
- **Profile-based matches are rules, not guesses**, and their reasons are shown ("Rajasthan ✓, female ✓, age 18–40 ✓").

---

## 4. Keeping it updated

Every way a scheme can change goes through **the same path**:

```
source ─▶ SchemeRecord (strict enums) ─▶ validate ─▶ content_hash changed?
   │                                                     │ no → only update fetched_at
   │                                                     ▼ yes
   │                    re-chunk ─▶ embed only this scheme's chunks ─▶ in one transaction:
   │                    delete old chunks (by slug) + insert new + new version row
   │                                                     ▼
   └─ sources:                                  publish ─▶ notify matching users
      • myScheme sync (weekly job: list all, fetch new/changed, mark removed as inactive)
      • admin form (new scheme, or edit)
```

- **Admin-added schemes** fill a form built from the same SchemeRecord fields, with dropdowns from the same enums. A scheme goes through *draft → preview* (the admin sees the chunks and asks test questions) *→ publish*. Nothing reaches users without that preview.
- **Version history.** Each published change is stored, so "what changed" can be shown, and a bad edit can be rolled back.
- **Removed or closed schemes** are hidden from discovery but kept for history.

---

## 5. Platform

```mermaid
flowchart LR
  U[User: web / mobile] --> API[Backend API]
  A[Admin UI] --> API
  API --> DB[(Postgres: users, profiles, schemes, versions, chunks + pgvector, notifications)]
  API --> LLM[Claude API: answer from retrieved sections]
  API --> EMB[Embedding model]
  SYNC[Sync job, weekly] --> DB
  PUB[Publish event] --> N[Notifier: in-app first, email later]
```

- **Registration and profile.** Login by email or phone OTP. The profile holds only what matching needs: state, age, gender, caste category, residence, occupation, student/BPL/disability flags, and income band, using the same enums as the schemes.
  - **No Aadhaar, documents or DigiLocker**, as the project brief requires.
  - Users give consent, can see and delete their data, and only test profiles are used during development.
- **Notifications.** When a scheme is published or changed, match it against stored profiles using its filters (data, not LLM), and notify those users. In-app notifications first, because they're free. Email, SMS and WhatsApp cost money, so they need approval.
- **Chatbot.** The user is routed to the chat with their profile as context, so filters apply automatically. It's a fixed pipeline (section 3) with two tools at most, `search_schemes(filters)` and `get_scheme(slug)`, rather than a free-roaming agent. A fixed pipeline is easier to test and more predictable.
- **One database.** Postgres with pgvector keeps users, schemes, versions and vectors together, so an update is a single transaction and the index never half-updates.

---

## 6. Proposed build order

1. **Fill the filters.** Done with `fetch-filters`.
2. **Local index for the 8 schemes plus the evaluation set.** Measure retrieval only (no LLM yet). Compare plain vector search with hybrid, and with and without the context header.
3. **Answering with citations, on the 8 schemes.** Evaluate correctness and refusals.
4. **Scale to 5,264 schemes.** Add the sync job and the content_hash-based re-embedding.
5. **Users, profiles, notifications, admin form.**

Each step is small, testable, and ends with measured results.

---

## 7. Cost notes

- Embedding all chunks once is about 6.5M words, or roughly 8–9M tokens. A local open-source multilingual model (e.g. bge-m3 or multilingual-e5) costs nothing but takes CPU time on the laptop. A hosted embedding API is a small one-off cost, but every query also calls it. Check current pricing before choosing.
- LLM calls happen only at answer time. Caching common questions and limiting retrieval to the selected scheme keep prompts small.
- Postgres with pgvector runs locally in Docker for free.

## 8. Decisions to approve

1. Embedding model: **local open-source, free (recommended for learning)** or a hosted API (paid).
2. Vector store: **Postgres + pgvector, local (recommended)**, or a lighter embedded store (LanceDB or Chroma) just for the experiments in steps 2–3.
3. Answer model: Claude through the API (paid per use). Needs an API key, which is set up by you and never committed.
4. Notification channels beyond in-app (paid), and any public deployment.
