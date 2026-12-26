"""Build docs/decisions.html from decisions.template.html + the ITG scheme's real chunks.

    .venv/bin/python docs/build_decisions.py
"""

import html
import json
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLEAN = ROOT / "Documents" / "SchemesClean"

DECISIONS = [
    ("Go one step at a time: data first, AI later", "Wrong data makes every later step wrong; easier to learn and verify", "Building the whole platform first (Phase 1, discarded)"),
    ("Source: myScheme's own data endpoint (the one its website calls)", "Complete, structured, has ids, FAQs, documents; no key needed", "UMANG pages; scraping saved HTML (kept only as a backup); waiting for an API Setu key"),
    ("Keep raw API responses untouched; clean in a separate step", "Never re-fetch to fix a bug in cleaning; raw is the source of truth", "Cleaning during fetch"),
    ("Polite fetching: 1 request every 2 s, retries with backoff, resumable, atomic writes", "Respect the site; a 9-hour run must survive sleep and errors", "Parallel fast fetching"),
    ("Model the live data, not the published v6 spec", "Live responses differ (field locations, _id, _md fields)", "Trusting the spec"),
    ("Build Markdown from the rich-text tree; use myScheme's _md only as fallback", "Their _md glues list items in ~4% of schemes and mangles tables; the tree loses no text (checked on 86,303 sections)", "Using _md as-is"),
    ("Fixed value sets are enums; unknown values kept as Other + review list", "Typed filters without ever blocking an update or losing a value", "Strict errors; a single OTHER; runtime enum mutation"),
    ("Fetch the filter values (gender, caste, …) from myScheme's search index, per scheme; done for 5,269 schemes", "They aren't in the scheme files, and they turn matching into a data lookup", "Asking the LLM to infer them from text"),
    ("Notifications are a deterministic filter match (profile vs scheme filters), no AI", "Testable, free, instant, explainable", "LLM or embedding-based matching"),
    ("Chat about the selected scheme sends the whole scheme to the LLM, no search", "Schemes are small (~1,000 words), so nothing can be missed and answers are fast", "RAG for every question"),
    ("RAG (chunks + embeddings) only for open, cross-scheme questions", "The only case where we don't know which scheme the answer is in", "Skipping RAG entirely"),
    ("Section-level chunks + context header + metadata + stable ids", "One topic per chunk, lists never cut, precise updates", "Fixed-size windows; whole-scheme chunks"),
    ("content_hash per scheme", "Re-embed only what actually changed", "Re-embedding everything on each sync"),
    ("Store myScheme's Check Eligibility questions in each scheme (eligibility_questions)", "The official follow-up questions, with their branching; one GET per scheme from the checker page's data", "Clicking every Yes/No path; writing our own questions with an LLM"),
    ("Always ask the eligibility questions; never fill them silently from the profile", "Users ask for relatives too, so the profile may describe someone else; a wrong pre-filled answer gives a wrong status", "Pre-filling from the profile and asking only the rest"),
    ("Never call the checker's verdict endpoint directly", "It rejects direct calls (Forbidden); working around that is not acceptable", "Reusing the page's credential"),
    ("Eligibility answer is a status with reasons, never a final yes", "Checker and text sometimes disagree; only the department decides", "A single 'You are eligible'"),
    ("Correctness first: data decides eligibility; answers cite sources; refuse when unsure", "A wrong 'you are eligible' costs a citizen time and money", "Letting the LLM judge eligibility"),
    ("One update path for sync and admin, with draft → preview → publish", "The same validation for every change; no unreviewed content reaches users", "Separate admin pipeline"),
    ("No Aadhaar, documents or DigiLocker; minimal profile", "Privacy and the project brief", "Storing identity documents"),
]

PROBLEMS = [
    ("Saved HTML pages had an empty data block (__NEXT_DATA__)", "Parsed the rendered page instead; later switched to the data endpoint", "Solved"),
    ("Published v6 spec didn't match live responses", "Checked real responses and modelled those", "Solved"),
    ("python.org Python on macOS has no CA certificates (TLS errors)", "Used certifi's certificate bundle", "Solved"),
    ("Search page size above 100 returns HTTP 412; pages can overlap while paging", "Page at 100; if short, a second pass in reverse order", "Solved"),
    ("A 9-hour fetch on a laptop that sleeps", "caffeinate + nohup, resumable, skips saved files", "Solved"),
    ("5 schemes returned empty data", "Logged in _failed.txt; can be retried", "Open"),
    ("myScheme's own Markdown glues list items after links (206 schemes), double-escapes entities and glues table cells", "Built our own tree → Markdown converter and compared on every section", "Solved"),
    ("Some sections have no Markdown copy at all (e.g. 378 document lists)", "Same converter covers them", "Solved"),
    ("A few paragraphs were 1,000+ words on one line", "Split at sentence boundaries; max chunk now 349 words", "Solved"),
    ("Same value, different labels (\"State\" vs \"State/ UT\"), placeholders like \"#N/A\"", "Normalised in enum parsing", "Solved"),
    ("Filter values (gender, caste, BPL, …) are not in the scheme files", "Fetched from the search index (51 filter values) and inverted per scheme", "Solved"),
    ("The largest \"All\" filter lists come back 3–4 schemes short of their reported count", "Same index drift as the listing; 13 schemes lack marital status, 4 lack residence; treated as unknown", "Open"),
    ("The checker's passing answer for each question isn't published", "Plan: LLM suggests pass_answer once per question, a person reviews", "Open"),
    ("The official checker contradicts some scheme texts (imspesy, rcmrf-mh)", "Show both and flag the conflict; don't pick silently", "Open"),
    ("True/false questions saved with no options and Python's 'False'; $%term%$ glossary markers shown to users", "Store 'true'/'false' as options; strip the markers (42 tests pass)", "Solved"),
    ("City-level rules and income limits exist only in free text", "Plan: one-off LLM extraction into fields, reviewed by a person", "Open"),
    ("Search index lists 5,273 schemes; 5,264 fetched", "Small drift between index and details; sync job should reconcile", "Open"),
    ("myScheme's terms restrict automated access", "Slow, one-off fetch for learning, with your approval; use API Setu for production", "Open"),
    ("No measured quality yet", "Evaluation set is the next step", "Open"),
]

# Decisions explained for the interview: (topic, question they may ask, decision, why, rejected, evidence)
WHY = [
    ("Search", "How does your search work? Is it BM25?",
     "Hybrid: bge-m3 cosine similarity (exact scan in pgvector) + Postgres full-text (ts_rank_cd), merged with Reciprocal Rank Fusion (k=60), then small boosts for own state and persona-specific schemes.",
     "Vectors catch meaning ('padhai ke liye paisa' ~ 'scholarship'); keywords catch exact rare words (scheme names, 'drip'). RRF merges by rank, so the two different score scales never need tuning.",
     "Vectors only; keywords only; tuned weighted sum of scores.",
     "Honest point: ts_rank_cd is not BM25 (no IDF). Measured on 24 Dec (6 eval questions, reranker on): ts_rank_cd 0.77 nDCG@10, BM25 0.75, BM25 + LLM related words 0.76, ts_rank_cd + LLM words 0.77: no real gain, so the baseline stays and both are config switches. The reason: missed schemes are lost after keyword search (KCC is #4 by keywords but #32 after fusing with meaning and the own-state boost). BM25 + LLM words did bring the SC student tablet scheme from outside the top 50 to search #12, but the reranker, reading 'smartphone', still ranks it low. Run 5, 60 reranker candidates instead of 30: KCC, PM-Kisan, solar pump and NSFDC now reach the reranker and appear at #15–#36, but the top 10 doesn't change (0.76) and search takes ~11 s instead of ~6 s, so it went back to 30. The limit is the reranker reading only the literal question. Then measured coverage (share of grade 2–3 schemes shown anywhere in the list) against speed: 30 candidates → 0.76 at 5.7 s, 45 → 0.80 at 7.9 s, 50 → 0.84 at 9.3 s, 60 → 0.92 at 10.7 s. Chose 50: KCC and PM-Kisan appear (on page 3–5), under ~10 s. Then query expansion: the intent LLM spells out broad needs (crops → crop insurance, agricultural loan, fertilizer, seeds, irrigation, soil testing). Used by search AND the reranker it hurt the top 10 (0.76 → 0.69; crops 0.64 → 0.39, as dairy and poultry schemes looked 'relevant'); used by search only it kept 0.76 and raised found-in-list to 0.88 (solar pump appears), at no extra cost. Removed anyway: one more scheme in the list wasn't worth a longer prompt when the top 10 didn't move. Then HyDE: the intent LLM writes a short imagined 'ideal scheme' page for the need, and meaning search reads question + that text (keywords and reranker unchanged). Top 10 the same (0.74), found in list 0.84 → 0.92, the best so far, same speed: solar pump and NSFDC appear, KCC and PM-Kisan move up. Works because the imagined text uses the same language as real scheme pages; its invented amounts are never shown. Added Recall@20 (people read about 4 pages): 0.83 with HyDE vs 0.81 baseline. BM25 + LLM keywords on top of HyDE (run 16) brought the student tablet schemes in (#27–28) but pushed others out of the top 20 (Recall@20 0.79), so it stays off. Then the window moved to the top 25 (5 pages of 5, how far people read): Recall@25 0.83 baseline → 0.86 with HyDE; HyDE + BM25 scored the same as HyDE alone (0.86), so the simpler Postgres keyword ranking stays. Exact scan, no HNSW: ~5k vectors take milliseconds."),
    ("Search", "Why do you remove words like 'scheme' from keyword search?",
     "Generic words are dropped: a fixed list (need, help, yojana, scheme, Hinglish fillers) plus any stem found in more than 40% of all schemes.",
     "'I need a scheme' matched almost every scheme on 'scheme', pushing noise up. A data-driven cut adapts to the corpus.",
     "No stop-words; a 30% cut.",
     "The 30% cut wrongly dropped 'educ' (in 32% of schemes) and broke education queries, so 40%. Tests guard both cases."),
    ("Search", "How many results do you show? Why not top 10?",
     "All relevant ones: keep schemes whose similarity is within 0.10 of the best match (min 5, max 50). Broad persona with more than 12 results gets one 'what kind of help?' question first.",
     "A fixed top-50 showed '58 schemes for you' for a farmer, mostly noise. A fixed top-10 hides real options. Relevance decides the size.",
     "Fixed top-k.",
     "bge-m3 scores are flat (most schemes 0.45-0.65), so the margin is coarse; this is why the reranker is being evaluated."),
    ("Filters", "Why filters in SQL and not let the LLM decide eligibility?",
     "State, gender, caste, student and 'not closed' are exact SQL filters. Filter meaning = eligible (a scheme for 'All' counts), not myScheme's tag match.",
     "Correctness: a man must never see a women-only scheme; a filter can't hallucinate and is testable.",
     "LLM judging eligibility; myScheme's tag-only match (a male farmer in Rajasthan saw 1 scheme without 'All', 62 with it).",
     "Checked against myScheme: Rajasthan farmer 62 = 43 + 19; Punjab 790 on the site vs 786 in our DB (site has newer schemes)."),
    ("Filters", "Why not ask the occupation?",
     "Occupation is never asked and never filters. It's taken from the message only ('main kisan hoon') and used only for a boost and for the broad-persona pool.",
     "Occupation tags are incomplete: Kisan Credit Card isn't tagged Farmer. Filtering on it would hide the best scheme.",
     "An occupation question; occupation as a hard filter.",
     "KCC untagged was found while labelling."),
    ("Filters", "Why do you hide closed schemes?",
     "close_date in the past = never shown. Same level as a wrong state.",
     "Showing Stand-Up India (closed March 2025) to a woman wanting to start a business wastes her time and our credibility.",
     "Showing it ranked low.",
     "41 closed schemes. Found by the Karnataka SC woman business example in the golden set."),
    ("LLM", "What does the LLM decide, and what doesn't it?",
     "The LLM only understands the message (intent JSON) and writes: descriptions, grounded answers from one scheme's text, lists of amounts. It never picks or ranks schemes and never says 'not eligible'.",
     "Picking schemes is retrieval + data, which is testable and repeatable. LLMs rank badly: it once called ₹2 lakh 'highest' next to ₹200 lakh.",
     "LLM re-ranking or choosing from a list.",
     "Prompt now says 'list amounts, never rank'."),
    ("LLM", "How do you handle Hinglish and other languages?",
     "The intent always produces an English search query; replies use the user's language and script, detected in code (Devanagari = Hindi, common Hinglish words = Hinglish). The bot's own fixed sentences and buttons (about 35) have a hand-written Hinglish copy; LLM answers are told the language; scheme names and official text stay English.",
     "Scheme text is English, so an English query matches best; bge-m3 is multilingual as a safety net. Code detection is deterministic; the LLM once replied in Devanagari to Hinglish. Hand-written copies keep exact meaning ('I can't decide eligibility' must not soften) at no cost or delay.",
     "Letting the LLM guess the reply language; LLM-translating every reply (an extra call per turn and meaning can drift); translating official scheme text (could change the rules).",
     "Before: a Hinglish user got only LLM answers in Hinglish; every question, list title, no-match and eligibility message was English. After (API run, Rajasthan student): who/state/gender/category/student questions, the list title, the follow-up title and card buttons all come in Hinglish. Devanagari users get Hinglish for fixed sentences (no Devanagari copy yet)."),
    ("LLM", "What went wrong with the intent step?",
     "The search query must keep every concrete detail (class, age, crop, illness, cause) and never add any; the need must be specific ('crop loss compensation', not 'scheme').",
     "The LLM summarised '10th class, aage padhna' into 'scholarship', so PG scholarships ranked high and the class 11-12 ones low.",
     "Raw message as the query; a short need only.",
     "Measured: UP post-matric (OBC) #45 to #12; Delhi Lakhpati Bitiya #125 to #24; CBSE Single Girl into the top 5."),
    ("LLM", "Do you trust the LLM's routing label?",
     "Not on its own. After the LLM answers, code checks that its fields agree: a 'chances' (eligibility) follow-up that also names a need becomes a 'refine' within the shown list. The prompt got the same rule plus an example.",
     "The label and the fields can disagree. A wrong label gives a wrong kind of answer: a list of eligibility links instead of the filtered schemes.",
     "Prompt-only fix (the model can slip again); keyword rules (Hinglish wording varies too much).",
     "'esmai se kaunsi 11th class studies mai help kr skti hai coaching fees mai', after a class 10 / IIT JEE search: the LLM said followup 'chances', so the bot answered 'I can't decide eligibility…' with links. After the fix, the real LLM returns refine, from_shown true, need 'coaching fees for 11th class' (1 run)."),
    ("LLM", "Which LLM and why? Where does memory live?",
     "Groq free tier, OpenAI-compatible: gpt-oss-120b with fallbacks qwen3 27B and gpt-oss-20b. Conversation memory lives in our server; every LLM call is stateless.",
     "Local Qwen via Ollama froze the laptop. Groq is free and fast (0.1-0.8 s). A fallback chain survives rate limits (~8k tokens/min). Our own state means no provider lock-in.",
     "Local model; paid API (needs approval).",
     "llm_check.py verifies each model. A 429 on 120b is why the chain exists."),
    ("Reranker", "Do you use a cross-encoder reranker? Why, and what does it cost?",
     "Yes, since 2026-12-23: bge-reranker-v2-m3 re-scores search's top 30 for need questions; those scoring at least 0.10 are shown as best matches, the rest stay one tap away under 'Also worth a look'. Not for a bare persona ('I am a farmer'), which goes to need buttons. Switchable (RERANK=0) so the eval set can compare with and without.",
     "A cross-encoder reads question + scheme together, so it's sharper than a bi-encoder's similarity. But it's slow, and it missed some good schemes.",
     "Shipping it on 5 examples judged by eye; reranker-only (no first stage: 5,000 pairs per query is far too slow).",
     "Great: solar pump 0.94/0.90 vs others below 0.03; crop damage PMFBY on top. Missed: OBC free coaching (0.04), KCC, widow pension. ~12 s for 50 schemes; shorter input faster but PMFBY 0.68 to 0.26. Next: a short focused text per scheme, then measure. Hidden-condition test (2 queries, 50 each, ~8 s): it fixed class level (Pre-Matric class 6-8 went #4 to #38) and put the right schemes on top, but kept ex-servicemen's daughters at #3 (0.96) and minority-only loans in the top 6 (0.90): relevance is not eligibility. It also can't bring back schemes the first stage missed. In the chatbot: 5-7 s per search for 30 schemes on a laptop (the main latency cost); top results now: Rajasthan class 10 = State Talent Search, Pratibha Khoj; Karnataka business = Udyogini, issscste; Punjab crop damage = PMFBY, NAI."),
    ("Reranker", "Why not just lower the reranker cut-off when it drops good schemes?",
     "Two tiers instead of a cut: scores of 0.10 and up are 'Best matches'; the rest of the top 30 sit behind an 'Also worth a look (N)' button, still in score order, with a note to read who can apply. Nothing is thrown away; the threshold only decides the tier. The exact line gets set on the eval set.",
     "Between 0.05 and 0.10 the good and the bad are mixed, so any single cut-off only swaps which mistakes you make. A second tier keeps the first screen clean and nothing relevant is lost.",
     "Lowering to 0.05 (brings back KCC and Per Drop More Crop, but also Pre-Matric class 6-8 and sheep/goat/biofloc schemes); no cut-off at all (first screen full of ice plants and fish feed); calling it 'weaker matches' (sounds like bad results).",
     "Kept at 0.10 / 0.05 / 0.02, out of 30 scored: Haryana crops 12 / 17 / 22, Punjab crop damage 4 / 7 / 12, Rajasthan class 10 26 / 30 / 30. In 0.05-0.10: good = KCC 0.094, Per Drop More Crop 0.068-0.077, Mechanization 0.053; bad = Pre-Matric class 6-8 0.078, Martyred Soldiers' children 0.064, sheep/goat 0.056. Organic farming (0.018) and Solar pump (0.045) don't come back even at 0.05; with two tiers all of them are one tap away."),
    ("Reranker", "What happens when nothing in your data fits the question?",
     "If no scheme reaches 0.10, the bot says so ('I couldn't find a scheme that clearly matches ...'), shows the closest 2 under 'Closest I found', never 'Best matches', and keeps the rest behind 'Also worth a look'. The message is a fixed template, not LLM-written.",
     "A forced minimum (min_keep 5) put 5 random Delhi schemes under 'Best matches' for 'subsidy for smartphone purchase'. Saying 'no clear match' is honest; still showing 2 keeps the user moving. A template can't invent a story about how a scheme helps.",
     "Always show 5 (confident-looking noise); show nothing (dead end); an LLM-written bridge like 'build skills, earn, then buy a phone' (sounds helpful, but it's advice the data doesn't back, plus an extra LLM call).",
     "'Subsidy for smartphone purchase' (Delhi, female student): top reranker scores 0.035, 0.031, 0.010, 0.008, 0.007, none of the 30 reach 0.10. Compare the best score for Haryana crops 0.938 and Rajasthan class 10 0.89. The 'closest' can still be ineligible: #1 at 0.035 was a scheme for students with disabilities."),
    ("Embeddings", "Can't you just add 'I am not a minority' to the query?",
     "No. A 'yes' answer goes into the query text (helps ranking). A 'no' answer can only work as a filter: remove schemes that are only for that group.",
     "Embeddings don't understand negation: the word 'minority' pulls minority schemes closer whether or not 'not' is there.",
     "Putting every answer into the query.",
     "Measured with bge-m3, Karnataka woman business loan: adding 'I am NOT from a religious minority' raised the minority-only schemes (ses 0.594 to 0.634, dlbe 0.656 to 0.673) and lowered the right ones (issscste 0.615 to 0.586, Udyogini 0.660 to 0.638)."),
    ("Data quality", "Can you trust myScheme's tags?",
     "Not blindly. Measure a tag before filtering on it. Plan: an offline LLM pass extracts 'only for' fields (minority, occupation, BPL, new vs existing business) with a fixed schema, a person reviews the unsure ones, and then filtering is deterministic.",
     "Tag errors cause wrong filters: SC/ST scholarships tagged caste 'All'; a students-only scheme tagged not-student.",
     "Trusting tags; asking the LLM at query time.",
     "Minority spot check: 75 schemes tagged minority; 42 more mention minorities in eligibility but aren't tagged (most are 'SC/ST/OBC/minority' lists, but some are minority-only, e.g. Kerala and MP minority schemes); one tagged minority is for Hindu couples only. The tag means 'mentions minorities', not 'only for minorities'."),
    ("UX", "How do you narrow 30+ results?",
     "Fixed follow-up questions chosen by data, not written by an LLM: ask a question only if it splits the current pool (e.g. 8 of 33 are minority-only), at most 2-3.",
     "Deterministic, testable, and never asks a question we can't act on. A long upfront form makes most users quit.",
     "LLM-generated questions; asking everything upfront; 'state only or central too?' (users don't know the difference, and good central schemes would be lost).",
     "Planned; tag reliability check comes first."),
    ("UX", "Does your chatbot tell people if they're eligible?",
     "No. The in-chat eligibility check was removed (2026-12-23). Every card and every scheme's details have 'Check eligibility on myScheme', which opens myScheme's official checker (3,646 schemes have one) or the scheme's page. 'Who can apply' shows the official eligibility text, open by default. 'Am I eligible?' in chat lists those links.",
     "The check asked the official questions, but we don't know which answers pass (not published), so it could only say 'All questions answered' or 'Can't tell yet'. Making a user answer 5-8 questions for no verdict wastes their time, and a wrong verdict is worse. The official checker is the source of truth anyway.",
     "Keeping the question-only check; guessing pass answers with an LLM; a probability score.",
     "The 18,635 stored questions stay in the database, so the check can return if the pass answers are labelled and reviewed."),
    ("Ranking", "Why did a niche scheme (ex-servicemen's daughters) rank first for an ordinary girl student?",
     "Planned: tag each scheme's hidden conditions offline (parent's job, sub-caste, minority, disability, EWS/BPL, class range). Unstated condition = rank lower, or ask a narrowing question; a stated 'no' or a wrong class level = filter out.",
     "Embeddings match topic words ('talented daughters', 'class 11', 'scholarship'), not preconditions, and can't compare numbers: 'class 6 to 8' looks close to 'class 10/11'. Same weakness as negation.",
     "Relying on similarity alone; the LLM re-ranking at query time.",
     "Rajasthan class-10 girl, 'paise nahi for 11th': Ex-Soldier's Daughters ranked #1 (similarity 0.684); Pre-Matric for Special Backward Classes (class 6-8 only, and tagged caste 'All') at #4; Free Laptop scheme fell below the cut-off (0.581 vs best 0.695)."),
    ("Chat memory", "How do follow-ups work, and won't the context window bloat?",
     "Conversation state lives in our server as fields: person, current search query, place filter ('Haryana only'), list shown, every follow-up. Each LLM call gets a fixed-size input: the current search query (the LLM rewrites it each turn to include the new follow-up, so it's a one-sentence rolling summary), the last 4 messages, and the new message. 'Inme se X' searches again but keeps only schemes already shown; a place filter lasts until a new search.",
     "The input size stays the same at turn 3 or turn 30, so there's no bloat and no compaction step. Structured fields can't lose a detail the way a prose summary can (a summary might drop 'class 10' or 'SC').",
     "Sending the whole chat history every turn; summarising history only when it gets long (compaction): a good pattern for free-form chat, unnecessary when the state is structured.",
     "Haryana small farmer: 'esmai se Haryana wali' gave 37 of the 65 (no new search), 'inme se loan wala' gave 9 of those 37, 'aur tractor ke liye' built on the loan query. Before this fix the 2nd message became a new search and lost the farmer context."),
    ("Routing", "How do you decide what answers a follow-up: search, data or the LLM?",
     "Each follow-up kind has one owner. A refine ('sirf loan wale') goes to search. Dates ('2026 mein valid?', 'last date') come straight from the database for every scheme on screen. Money is listed by the LLM from each scheme's Benefits text. Eligibility gets myScheme links. In 'Ask about this' mode the LLM is told which scheme is in focus, so 'isme kitna milta hai' stays on it, and 'enmai se koi…' leaves it.",
     "A search can't know dates: 'schemes valid in 2026' matched only 1 of 5 shown schemes. The LLM could invent a date. The database has the dates (52 schemes have an end date, 1,123 a start date).",
     "Treating every follow-up as a new search; letting the LLM answer date questions.",
     "Bihar beggar example: before, the date question returned only PMGKAY. Now all 5 come back: PMGKAY runs until 01 Sep 2027, the other 4 have no end date on record."),
    ("Search", "The user wrote 'Punjab' but picked Haryana. Which wins?",
     "The picked state. Before every search the code replaces any other state named in the query with the chosen one, or adds 'I live in <state>' if none is named. The SQL filter already used the picked state; now the query text agrees with it.",
     "The cross-encoder reads states: with 'farmer in Punjab' it scored Haryana's own schemes almost 0 and cut them, even though hybrid search had found them (#3, #6).",
     "Trusting the message's state; leaving the state out of the query (Haryana schemes then scored only 0.22 and 0.05).",
     "Haryana farmer, message says Punjab. Before: Bhavantar Bharpai 0.015 and Horticulture for SC families 0.006, both cut. After: Bhavantar #1 (0.89), and for an SC farmer Horticulture SC #2 (0.69)."),
    ("Evaluation", "What if a scheme needs something the user didn't say?",
     "Two cases. Might be true but not said (minority, widow, disability, leather artisan, a death in the family): fine to show, lower priority, grade 1 with an 'Only if …' reason; the product should show that condition as a tag or ask about it. Contradicts what they said (an adult man and a 'children under 6' scheme, 'not a student' and a student-only scheme, organisations only): 'can't get it', counted as hidden wrong.",
     "The person may belong to the group; hiding the scheme loses a real option, ranking it first misleads. Grading by what was said keeps the eval honest and points at the real fix: ask, or label the condition.",
     "Calling every unstated condition wrong (too strict: drops options the person may have); grading them as good as unconditional schemes (rewards the bot for leading with schemes most people can't get).",
     "Reclassified 14 schemes across 4 questions to grade 1; 7 stay 'can't get it'. Score with the reranker, 6 questions: mean nDCG@10 0.77, 0 wrong, 2 can't-get-it in the top 10 (both the mis-copied Agro Service Provider page)."),
    ("Evaluation", "Why build the eval set before tuning?",
     "Golden set first (grades 3/2/1, must_not), then a baseline, then each fix measured. myScheme is a source of candidates, not the answer key. The first scored set is 5 questions taken from real test chats, one per failure we saw. At my request Claude drafted the grades from each scheme's official eligibility text, with a reason per grade, and I review them. Two kinds of wrong are counted apart: must_not (breaks a tagged filter or is closed: SQL's job) and hidden_not (breaks a condition only in the eligibility text: today's blind spot).",
     "Without it every change is judged on 1-2 examples by eye, and fixes for one query break another (the 30% word cut broke 'education').",
     "Tuning by feel; labels with no written reason or source (an LLM grading from memory); one 'wrong' count that mixes filter bugs with data gaps.",
     "Each new example already finds bugs: the Karnataka business case found closed schemes, minority-only noise and two missed SC loan schemes. Core set: 5 questions, 28 graded schemes, 9 must_not, 21 hidden_not, one honest-no-match case (smartphone). Two questions also show data gaps no ranking can fix: no Delhi JEE-coaching scheme and no begging-rehabilitation scheme in our myScheme copy. Baseline (2026-12-24, scripts/run_eval.py, stored English queries, no LLM): reranker OFF mean nDCG@10 0.66, recall@10 0.60, 0 wrong, 5 hidden wrong, no-match 4/5; reranker ON 0.71, 0.68, 0 wrong, 7 hidden wrong, 5/5. ON helps Karnataka (0.64 to 0.87) and Rajasthan coaching (0.59 to 0.86) but hurts Haryana crops (0.71 to 0.65: dairy/poultry/piggery climb; KCC, organic, PM-Kisan, solar pump never reach the 30 candidates) and Bihar food (0.71 to 0.45). Bihar cause: the state fix appends 'I live in Bihar', which lifts Bihar Student Credit Card to 0.66 and drops PM-GKAY from #1 to #14; without the append PM-GKAY is #1 but the Bihar SJY (grade 3) falls out of the top 10 (0.34), so no clear winner yet. ~6 s per search with the reranker. Intent eval (22 Hinglish/English/Hindi messages, eval/intent_cases.jsonl, scripts/run_intent_eval.py) on Groq gpt-oss-120b: 19/22 pass, median 1.0 s, 0 failed calls. Misses: 'PM Kisan kya hai' typed scheme_name with no name (the bot then says it can't find it), 'inme se sirf loan wale' typed a new search although from_shown was true, 'kya mai inme se kisi ke liye eligible hu' read as refine instead of eligibility. Search with the LLM's own query vs the hand-written one, mean nDCG@10 over 4 graded questions: 0.75 vs 0.71, so the intent step is not what limits results today. After two code checks (an empty scheme name is taken from the user's words; from_shown on a shown list makes it a refine): 21/22 on the re-run, median 0.9 s. The one left, 'eligible hu?' read as refine, is a true understanding miss: the case a stronger LLM could be tested on."),
]


QA = [
    ("Walk me through the architecture.", "Fetch raw JSON → clean into one typed record (enums, Markdown sections, filter values) → section chunks with a context header and metadata → embed → index in Postgres + pgvector → at query time: an LLM turns the message into an English search query (keeping every detail), code asks 4 basics (state, gender, caste, student), SQL filters by eligibility, hybrid search (bge-m3 vectors + Postgres full-text, merged with RRF, small boosts for own state and persona) ranks, a relevance cut-off keeps only close matches, and the LLM only describes the schemes search chose. Admin edits and the weekly sync go through the same validate → content-hash → re-embed → publish path."),
    ("Why not fixed-size chunks like most tutorials?", "Our data already has clear sections. Fixed windows cut eligibility lists in half, and half a list can produce a wrong 'yes'. Section chunks keep one topic each; the header ('ITG | Rajasthan | Eligibility') gives a chunk its context when read alone."),
    ("How do you make answers correct and reliable?", "Facts that can be data are data: state, gender, caste, age and closing date are exact filters, not LLM guesses. The LLM answers only from retrieved sections and cites each one; numbers must appear in a cited chunk; it says 'I don't know' when the sources are silent; and every answer shows when the data was fetched. And we measure all of this on an evaluation set before tuning."),
    ("What was the hardest bug?", "myScheme's own Markdown copies silently glued list items together after a link, so step 2 disappeared into step 1. I found it by comparing, word by word, my tree-based Markdown with theirs across all 86,303 sections: ~4% of schemes were affected, and my version lost no text."),
    ("How do updates work?", "Every change, from the sync or the admin form, becomes a SchemeRecord. If the content hash changed, we re-chunk that one scheme and, in one transaction, replace its chunks (ids are stable, like itg:eligibility:1) and store a version. Then we notify users whose profile matches the scheme's filters."),
    ("What happens with a new category or value?", "It is kept as Other('value'), saved as the plain label, counted in a review list, and never blocks the update. Approved values become enum members; later, a database lookup table lets admins add them."),
    ("Do notifications need AI?", "No. They're a database match between the user's profile and the scheme's filters, both using the same enums. AI could only help offline, extracting extra fields (like income limits) from eligibility text once, with human review."),
    ("Why not use RAG for every chat question?", "Most users arrive from a notification about one scheme. A scheme is about 1,000 words, so we give the LLM the whole scheme: no retrieval step that can miss the right chunk, and it's faster. RAG is only for open questions across schemes."),
    ("Explain embeddings and matching simply.", "An embedding model turns text into a list of numbers that captures meaning. We embed every chunk once, and each question at query time with the same model, then return the chunks whose vectors point in the most similar direction (cosine similarity). It matches meaning, not words, so 'ladkiyon ko padhai ke liye paisa' finds '₹25,000 per year to girl students'."),
    ("How will you evaluate?", "Two layers. Layer A, retrieval: a golden set of real-style questions (Hinglish included), each with a person (state, gender, caste, student) and my own graded labels: 3 = specific + own state, 2 = specific central, 1 = general but helpful, plus must_not (would be wrong to show). Scores: nDCG@10, recall of grade 2-3, wrong count (must be 0). I label it myself, using myScheme as a source of candidates. Layer B, answers, comes later. Every change (reranker, query enrichment) is measured against it; I don't quote numbers I haven't measured."),
    ("How do you answer 'am I eligible?'", "I don't decide it in the chat. myScheme's Check Eligibility page has the official question tree (I stored it: 3,646 schemes, 18,635 questions), but which answers pass isn't published, so my check could only say 'all questions answered'. I removed it: each scheme links to the official checker, and 'Who can apply' shows the official rules. The stored questions can bring the check back once pass answers are labelled and reviewed."),
    ("What kinds of questions does the bot handle?", "13 types, each with a path and a safety rule: questions about the selected scheme and 'am I eligible?' (the common case, from notifications), schemes by name, persona, problem or need, persona + need, browse, compare, eligibility over a list, follow-ups, deadlines, general help and out of scope. An LLM router with a fixed JSON output sorts each question and pulls out profile facts and scheme names."),
    ("What's the hardest query type?", "Need-based ones like 'mera loan bahut badh gaya hai'. Users describe a problem, schemes describe a solution, so words don't match. Options: hybrid search with a reranker, a per-scheme 'problems this solves' text written once by an LLM, or a hypothetical-answer search. I'd measure on the evaluation set before choosing."),
    ("Which embedding model and why?", "bge-m3, run locally: free, private, multilingual (Hindi/Hinglish questions land near English scheme text), 1024 dimensions, long input. Hosted APIs could be stronger but cost per call; the evaluation set will tell if a switch is worth it."),
    ("Why Postgres + pgvector and not a vector DB?", "Users, schemes, versions and vectors live in one database, so an update is atomic and the index never half-updates. 93k vectors is small for pgvector."),
    ("What about privacy?", "No Aadhaar, documents or DigiLocker. The profile stores only what matching needs, with consent and deletion; development uses only test profiles."),
    ("Is scraping myScheme okay?", "Its terms restrict bots. For learning, I fetched once and slowly (one request every 2 s). For production, the right route is the official API Setu access."),
    ("What would you do differently at scale?", "Get official API access; run the sync on a schedule with monitoring; add the cross-encoder reranker only if the evaluation shows it helps enough to pay for its latency; an HNSW index once vectors grow; cache common questions; tag schemes offline with an LLM plus human review."),
]


def rows(items, status=False):
    out = []
    for a, b, c in items:
        tag = ""
        if status:
            tag = f'<span class="tag {"ok" if c == "Solved" else "warn"}">{html.escape(c)}</span>'
        out.append(f"<tr><td>{html.escape(a)}</td><td>{html.escape(b)}</td><td>{tag or html.escape(c)}</td></tr>")
    return "\n".join(out)


def main():
    itg = json.loads((CLEAN / "itg.json").read_text())
    chunks = [json.loads(line) for line in (CLEAN / "_chunks.jsonl").read_text().splitlines()]
    itg_chunks = [{"id": c["id"], "text": c["text"]} for c in chunks if c["metadata"]["slug"] == "itg"]
    full = "\n\n".join(x for x in [itg["description"], itg["benefits"], itg["eligibility"],
                                   *(a["steps"] for a in itg["application"]), itg["documents_required"],
                                   *(f"Q: {f['q']}\nA: {f['a']}" for f in itg["faqs"])] if x)
    fpath = ROOT / "Documents" / "SchemasAll" / "_filters.json"
    filtered = json.loads(fpath.read_text())["_meta"]["schemes"] if fpath.exists() else 0
    why = "\n".join(
        f"<details class='why'><summary><span class='tag'>{html.escape(t)}</span> {html.escape(q)}</summary>"
        f"<p><b>Decision.</b> {html.escape(d)}</p><p><b>Why.</b> {html.escape(w)}</p>"
        f"<p><b>Rejected.</b> {html.escape(r)}</p>" + (f"<p><b>Evidence.</b> {html.escape(e)}</p>" if e else "") + "</details>"
        for t, q, d, w, r, e in WHY)
    qa = "\n".join(f"<details><summary>{html.escape(q)}</summary><p>{html.escape(a)}</p></details>" for q, a in QA)
    page = (Path(__file__).parent / "decisions.template.html").read_text()
    page = (page.replace("/*DATA*/", json.dumps({"full": full, "chunks": itg_chunks}, ensure_ascii=False).replace("</", "<\\/"))
            .replace("/*DECISIONS*/", rows(DECISIONS)).replace("/*PROBLEMS*/", rows(PROBLEMS, status=True))
            .replace("/*QA*/", qa).replace("/*WHY*/", why).replace("/*FILTERED*/", f"{filtered:,}").replace("/*DATE*/", date.today().isoformat()))
    (Path(__file__).parent / "decisions.html").write_text(page)
    print("wrote docs/decisions.html")


if __name__ == "__main__":
    main()
