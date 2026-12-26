I'm building a learning project and want a critical review from an experienced search / applied-AI engineer. Please read the whole description, then answer the questions at the end. Be specific and challenge my decisions where you think they are wrong.

# Project: PolicyConnect AI (government scheme finder for India)

## Goal
A chatbot that helps ordinary Indian citizens find government schemes (scholarships, loans, pensions, farm subsidies, food support…) that fit them. Users write in English, Hindi or Hinglish ("mai ek student hu, IIT JEE coaching ke liye scheme hai?"). The bot must show relevant schemes in a sensible order and never claim someone is eligible: final eligibility is decided by the department, so every scheme links to the official checker on myScheme.gov.in.

## Constraints I set
- No real Aadhaar numbers, documents or citizen data; only public scheme text.
- No secrets in code (keys only in a git-ignored .env).
- Prefer free / local / open-source models; paid APIs only with explicit approval.
- Don't over-engineer; never fabricate evaluation results.

## Data
- 5,264 schemes copied from myScheme.gov.in (central + all states): name, description, benefits, eligibility text, documents, open/close dates, tags (state, gender, caste, occupation, student, minority…).
- Stored in Postgres 18 + pgvector. One search chunk per scheme (name + state + description + benefits + eligibility).
- Known data problems: tags are unreliable (e.g. "minority" tag means "mentions minorities", not "only for minorities"; some SC/ST scholarships tagged caste "All"); many eligibility rules exist only in free text (religious minority only, leather artisans only, 40% disability, ex-servicemen's children, a death in the family, organisations only); coverage is uneven (376 Rajasthan schemes vs 54 Delhi; e.g. Delhi's new free JEE coaching scheme is missing); one scheme's description is copied from another scheme.

## Pipeline (per user message)
1. **Intent (LLM)**: Groq free tier, gpt-oss-120b (fallbacks qwen3-27b, gpt-oss-20b). Returns JSON: type (new search / follow-up / one scheme / persona), an English search query that keeps all details, need, occupation, for_whom (self/son/mother…), follow-up kind (refine / dates / money / eligibility links), place filter (own state / central), scheme name. Code then checks that fields agree (e.g. a "chances" follow-up that names a need becomes a refine; an empty scheme name is taken from the user's words). Input is fixed-size: current search query + last 4 messages + scheme in focus (no context bloat).
2. **Basic questions without an LLM**: state, gender, category (caste), student, as buttons. The picked state overrides a state named in the message.
3. **Hard filters (SQL)**: own state or central; gender; caste; student-only schemes hidden for non-students; closed schemes (close date passed) never shown.
4. **Hybrid search**: bge-m3 embeddings (1024-d, exact cosine scan) + Postgres full-text (ts_rank_cd over OR-ed stemmed words, generic words removed), fused with Reciprocal Rank Fusion (k = 60), plus a small boost for own-state and persona-specific schemes.
5. **Cross-encoder rerank**: bge-reranker-v2-m3 re-scores the top 50 search results against the question. Score ≥ 0.10 → "Best matches"; below → "Also worth a look" (shown behind a button, not dropped). If nothing reaches 0.10 → "I couldn't find a scheme that clearly matches…" plus the closest 2.
6. **Reply**: scheme cards, 5 per page, in priority order; each with "Ask about this" (an LLM answers ONLY from that scheme's official text) and "Check eligibility on myScheme ↗". Fixed bot sentences are hand-written in English and Hinglish (no LLM translation). Follow-ups chain (refine inside shown list, "which are still valid in 2026" answered from dates in the data, never the LLM).

Speed: ~9 s per search on a laptop CPU, almost all of it the cross-encoder (~0.16 s per scheme).

## Evaluation
- **Retrieval eval set**: 6 real test questions with a persona each (e.g. Karnataka SC woman wanting to start a business; Rajasthan girl finishing class 10 wanting JEE coaching; small SC farmer in Haryana wanting crop support; a poor man in Bihar asking for food money; an SC man in Gujarat wanting a smartphone subsidy, as non-student and as student).
- Grades from each scheme's official eligibility text, with a written reason per scheme: 3 = specific to the need and own state, 2 = specific and central, 1 = helps a little OR "only if" an unstated condition is true (minority, widow, disability…: fine to show, lower priority), "wrong" = breaks a filter or closed, "can't get it" = contradicts what the person said (adult man vs children-only scheme, organisations only).
- Metrics on the top 10: nDCG@10 (gain 2^grade − 1), recall@10 of grade 2–3, wrong count, can't-get count; plus "found in list" = share of grade 2–3 schemes shown anywhere (~50 results).
- **Intent eval**: 22 messages (Hinglish/English/Hindi) with expected intent fields: gpt-oss-120b passes 21/22, ~1 s median.

## Results so far (13 runs, all measured)
| Change | nDCG@10 | Recall@10 | Found in list | Time |
|---|---|---|---|---|
| Baseline (ts_rank_cd keywords, 30 reranker candidates) | 0.77 | 0.69 | 0.76 | 5.7 s |
| BM25 instead of ts_rank_cd | 0.75 | 0.65 | 0.72 | 5.2 s |
| BM25 + LLM-generated related keywords | 0.76 | 0.68 | 0.80 | 5.3 s |
| ts_rank_cd + LLM related keywords | 0.77 | 0.69 | 0.76 | 6.2 s |
| 45 / 50 / 60 reranker candidates | 0.76 | 0.69 | 0.80 / 0.84 / 0.92 | 7.9 / 9.3 / 10.7 s |
| LLM "sub-needs" expansion (crops → insurance, loans, irrigation, fertilizer…) read by search + reranker | 0.69 | 0.65 | 0.88 | 9.1 s |
| Same, read by search only | 0.76 | 0.69 | 0.88 | 9.4 s (removed: top 10 unchanged) |
| Current (50 candidates, no expansion; c05 now also expects tablet schemes) | 0.74 | 0.69 | 0.84 | ~9–13 s |

What the per-scheme diagnostics show:
- Filters remove none of the expected schemes; wrong results are 0.
- Several good central schemes are found but ranked low by the cross-encoder: e.g. for "small farmer in Haryana, support for crops", Kisan Credit Card #14, PM-Kisan #22, drip irrigation #24, machinery #29; free food grain (PM-GKAY) is #18 for the poor man in Bihar while a student-loan scheme is #1.
- Wording gaps: "smartphone" vs a scheme that gives "tablets"; "crops" vs "organic farming (Paramparagat)".
- The cross-encoder reads only the literal question; when I gave it an expanded need it rewarded generic farm schemes (dairy, poultry) and ranking got worse.

## Planned but not done
- One-time LLM tagging (Claude Haiku, ~$1) of each scheme's hidden eligibility conditions into fixed fields (religious_minority, disability, widow, occupation group, organisations only, children/mothers, income limit, age…) with quotes, human review of unsure ones; then show "Only if: …" tags on cards, rank conditional schemes lower, and ask a follow-up question when many results share a condition.
- A central-scheme boost or other ranking change after the reranker.

## Questions for you
1. **Improvements**: what are the 3–5 changes most likely to raise top-10 quality (nDCG@10) for this kind of data and query? Rank them by expected impact and effort. Be concrete (e.g. which reranker, what query to give it, which fusion weights, LLM-as-reranker, learning-to-rank, per-need category routing…).
2. **Is my diagnosis right?** I think the limit is now the cross-encoder ranking, not retrieval. What else could explain the results, and what experiment would prove it?
3. **Correctness**: what would you have done separately to make sure the system is correct and trustworthy? Think about: eligibility safety (never mislead someone about what they can get), data quality checks, hallucination prevention in answers, tag/condition extraction accuracy, evaluation design (is 6 questions enough? how many, how to sample, inter-annotator agreement, judging with an LLM vs humans), regression testing, monitoring in production, and multilingual users.
4. **Ways to build it**: describe 2–3 different architectures someone could use for this product (e.g. pure LLM with tools, structured eligibility engine + RAG, agentic flow that asks questions, knowledge graph of conditions), with pros and cons versus mine, for (a) a small free prototype and (b) a production service for millions of users.
5. **Evaluation set**: how should I grow it from 6 to a useful size without spending weeks labelling? What's a good mix of question types?
6. **What would you cut?** Anything in my design that is over-engineered or not worth it.
