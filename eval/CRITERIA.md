# Evaluation criteria (decided by the project owner, 2026-12-20)

## 1. Hard fit (SQL filters, before any search)
A result must fit the person: their state (or a central scheme), and any group a scheme is
specifically for (women-only, transgender-only, students-only, caste). Showing a scheme that
breaks these is **wrong**. These are enforced by SQL, so search only ranks schemes that fit.

## 2. How direct a match must be
General schemes that can still help are allowed (e.g. a medical help fund for a farmer), but
schemes **specific to the person's situation come first** (farmer-specific before general).

## 3. Central vs state
Both appear. The person's **own state's schemes rank above central ones**.

## 4. Wrong vs not good
- **Wrong**: breaks a hard filter (another state's scheme, women-only for a man, …).
- **Not good**: fits the filters but is weakly related. It lowers the score; it is not an error.

## Labels per question (graded)
| Grade | Meaning | Example (farmer, Rajasthan) |
|---|---|---|
| 3 | Specific to the need/persona AND the person's state | Rajasthan farmer schemes |
| 2 | Specific to the need/persona, central | PM-KISAN, PMFBY |
| 1 | General but can help | a Rajasthan medical help fund |
| (unlabelled) | weakly related: "not good" | — |
| must_not_include | breaks a hard filter: "wrong" | a Karnataka scheme |

## Scores
- **nDCG@10**: uses the grades, so it rewards the agreed order (state-specific first, then central
  specific, then general). Main number.
- **Recall@10 of grade 2–3**: did the specific schemes appear at all.
- **Wrong results**: count of must_not_include in the top 10. Must be 0.

## File: eval/golden.jsonl (decided 2026-12-21)
One line per question. Starts with 15 (5 persona, 5 persona + need, 5 open); grows to 50 later.
```json
{"id": "p01", "type": 1, "query": "I am a farmer, what schemes are there for me?",
 "person": {"state": "Rajasthan", "gender": "Male", "caste": "General", "student": false, "occupation": "Farmer"},
 "label_terms": ["farmer"], "grades": {"nhmmih": 3, "pm-kisan": 2, "ae": 1, "nswf": 0},
 "must_not": [], "notes": ""}
```
- **person**: what the chatbot asks (state, gender, caste, student). Every question has one, open
  questions too. `occupation` is optional: set only when the question itself says it ("I am a farmer").
- **grades**: slug → 3 / 2 / 1 / 0. A slug not listed counts as 0. Written by the project owner only.
- **must_not**: slugs that break a hard filter and must never show for this person.
- **label_terms**: words for the lookup helper's plain text match (finding schemes search missed).
- This set tests **retrieval only** (layer A). The final-answer checklist (layer B) comes after the
  chat brain exists, on the same questions.

Labelling helper: `.venv/bin/python scripts/lookup.py --id p01` (search top 20, tagged schemes,
plain word matches marked "missed"), `--show <slug>` for one scheme.

## Core set: eval/golden_core5.jsonl (2026-12-24)
Five questions from real test chats, each testing a different failure seen while building:
c01 Karnataka SC woman business (hidden conditions), c02 Rajasthan class 10 JEE coaching (ranking),
c03 Haryana SC small farmer crops (own state + reranker tiers), c04 Bihar food/poverty in plain words
(hidden conditions), c05 smartphone subsidy (honest "no clear match").

Drafted by Claude at the owner's request, every grade checked against the scheme's official
eligibility text in our database (`labeled_by` says so). The owner reviews and can change any grade.

Fields added to the golden format:
- **query**: the user's real message (Hinglish). **search_query**: the English query the intent step
  should produce, so retrieval can be scored offline without an LLM call.
- **must_not**: breaks a tagged filter or is closed: SQL should already stop it. Counted as **wrong**.
- **hidden_not**: breaks a condition written only in the eligibility text (minority-only,
  leather artisans only, ex-servicemen's children, Sri Lankan refugees). Tags can't stop these today;
  counted separately as **hidden wrong**, so the two causes are measured apart.
- **expect_no_clear_match**: true when nothing in our data fits; pass = the bot says so.
- **tests**: one line on what the question checks. **notes**: why each grade was given.

## Conditions the person didn't mention (owner, 2026-12-24)
A scheme whose rules need something the person **didn't say** (religious minority, widow,
disability, leather artisan, ex-serviceman's child, a death in the family…) is **fine to show,
with lower priority**: grade **1**, reason starting "Only if …". They may well belong to that group;
the product should show the condition as a tag on the card, or ask a follow-up question.
A scheme whose rules **contradict what they did say** (an adult man vs "children under 6",
"not a student" vs a student-only scheme, organisations only, another country's refugees) stays
**hidden_not** ("can't get it"). Exception kept on purpose: c01's dlbe and ssws were graded 3 by the owner.
