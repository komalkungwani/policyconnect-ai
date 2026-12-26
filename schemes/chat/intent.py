"""Turn a user message into an intent JSON, with rules only (no LLM, no cost).

    parse("Main kisan hoon, mere liye kya yojana hai?")
    → Intent(type="persona", search_query="farmer", occupation="Farmer", need=None, ...)

Types (see docs/decisions): persona ("I am a farmer"), persona_need ("farmer needs a solar
pump"), open ("loan without collateral"), scheme_name ("KSS scheme kya hai"), followup
("which gives the most money?"), empty. The search query is always English: Postgres keyword
search uses the English dictionary, so known Hinglish words are mapped to English here.
A later LLM step can replace `parse` with the same output shape; nothing else changes.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field

# occupation value in scheme_filters → words that mean it (English + common Hinglish)
OCCUPATIONS = {
    "Farmer": ["farmer", "farming", "kisan", "kisaan", "krishak", "kheti", "agriculture"],
    "Dairy Farmer": ["dairy", "milch", "cattle", "buffalo", "pashupalan"],
    "Fishermen": ["fisherman", "fishermen", "fisher", "fishing", "machhuara", "machhli"],
    "Construction Worker": ["construction worker", "construction labour", "building worker", "mistri"],
    "Street Vendor": ["street vendor", "vendor", "hawker", "rehdi", "thela", "pheriwala"],
    "Artisans, Spinners & Weavers": ["weaver", "handloom", "artisan", "karigar", "spinner", "bunkar"],
    "Ex Servicemen": ["ex-servicem", "ex servicem", "veteran", "retired army", "fauji"],
    "Journalist": ["journalist", "reporter", "patrakar"],
    "Sportsperson": ["sportsperson", "sports person", "athlete", "khiladi", "player"],
    "Safai Karamchari": ["safai karamchari", "sanitation worker", "sweeper"],
    "Teacher / Faculty": ["teacher", "lecturer", "professor", "shikshak"],
    "Health Worker": ["health worker", "asha worker", "anganwadi", "nurse"],
    "Lawyer / Law Graduate / Advocate": ["lawyer", "advocate", "law graduate", "vakil"],
    "Artists": ["artist", "kalakar", "musician", "painter"],
    "Unorganized Worker": ["daily wage", "labourer", "laborer", "mazdoor", "unorganised worker", "unorganized worker"],
}
RELATIVES = {
    "son": ["son", "beta", "bete"], "daughter": ["daughter", "beti"], "mother": ["mother", "maa", "mummy", "mata"],
    "father": ["father", "papa", "pita", "pitaji"], "wife": ["wife", "patni"], "husband": ["husband", "pati"],
    "brother": ["brother", "bhai"], "sister": ["sister", "behen", "bahan"], "grandparent": ["grandfather", "grandmother", "dada", "dadi", "nana", "nani"],
}
# Hinglish → English for the search query (small on purpose; an LLM rewrite replaces it later)
HINGLISH = {
    "kisan": "farmer", "kisaan": "farmer", "kheti": "farming", "shaadi": "marriage", "vivah": "marriage",
    "ilaj": "treatment", "ilaaj": "treatment", "bimari": "illness", "padhai": "studies", "ghar": "house",
    "makaan": "house", "naukri": "job", "rozgar": "employment", "karza": "loan", "karj": "loan", "paisa": "money",
    "paise": "money", "beti": "daughter", "beta": "son", "vidhwa": "widow", "budhapa": "old age",
    "chhatravritti": "scholarship", "berozgar": "unemployed", "dukaan": "shop", "fasal": "crop",
    "beej": "seed", "khad": "fertilizer", "sinchai": "irrigation", "pashu": "livestock", "machhli": "fish",
}
# words that carry no need: "I am a farmer, what schemes are there for me?" leaves nothing
FILLER = set("""i im i'm am a an the is are was be my me mine for of to in on at and or with what which
any there here some scheme schemes yojana yojna yojanas plan plans government govt sarkari help helps
can could get give tell please pls show list all about main mai hoon hun hu mera meri mere liye ke ki ka
kya koi hai hain se ko kaun kaunsi kaunse batao bataiye chahiye available eligible i'd i'll want need
we our us you your hello hi namaste ji do does have has from as by this that these those it its
""".split())
FOLLOWUP_DATES = ["still valid", "valid", "last date", "deadline", "kab tak", "still open", "band ho", "closing", "expire"]
FOLLOWUP_MONEY = ["most money", "more money", "highest", "maximum", "zyada paisa", "jyada paisa", "sabse zyada", "biggest"]
FOLLOWUP_CHANCES = ["chance", "chances", "eligible for which", "which can i get", "kaunsa milega", "best chance"]
NAME_CUES = ["kya hai", "what is", "tell me about", "details of", "about the", "scheme", "yojana", "yojna"]


@dataclass
class Intent:
    type: str                      # persona | persona_need | open | scheme_name | followup | empty
    text: str                      # the original message
    search_query: str = ""         # English, for retrieval
    occupation: str | None = None  # a scheme_filters.occupation value, only if the words say it
    need: str | None = None        # the need words left after removing persona and filler
    for_whom: str | None = None    # "self", a relative ("son"), or None if not said
    followup: str | None = None    # "money" | "chances" | "dates" | "refine"
    only: str | None = None        # refine by place: "own_state" | "central"
    from_shown: bool = False       # refine inside the schemes already shown ("inme se ...")
    scheme_query: str | None = None
    keywords: list[str] = field(default_factory=list)  # related words for keyword search (LLM only)
    ideal_scheme: str = ""  # HyDE: an imagined ideal scheme text, searched by meaning (LLM only)
    signals: list[str] = field(default_factory=list)  # why each field was set (debug panel)

    def to_dict(self) -> dict:
        return asdict(self)


def _has(text: str, word: str) -> bool:
    return re.search(rf"(?<![a-z]){re.escape(word)}", text) is not None


def parse(text: str, *, has_results: bool = False) -> Intent:
    raw = text.strip()
    t = raw.lower()
    it = Intent(type="empty", text=raw)
    if not t:
        return it

    if has_results:
        if any(w in t for w in FOLLOWUP_MONEY):
            it.type, it.followup = "followup", "money"
            it.signals.append("follow-up: most money")
            return it
        if any(w in t for w in FOLLOWUP_DATES):
            it.type, it.followup = "followup", "dates"
            it.signals.append("follow-up: dates / still open")
            return it
        if any(w in t for w in FOLLOWUP_CHANCES):
            it.type, it.followup = "followup", "chances"
            it.signals.append("follow-up: best chances")
            return it

    for occ, words in OCCUPATIONS.items():
        hit = next((w for w in words if _has(t, w)), None)
        if hit:
            it.occupation = occ
            it.signals.append(f"occupation {occ!r} from {hit!r}")
            break
    for rel, words in RELATIVES.items():
        hit = next((w for w in words if re.search(rf"\b(my|mere|meri|mera)\s+{w}\b", t)), None)
        if hit:
            it.for_whom = rel
            it.signals.append(f"for {rel!r} from 'my {hit}'")
            break
    if it.for_whom is None and re.search(r"\b(for me|mere liye|i am|i'm|main|mai)\b", t):
        it.for_whom = "self"

    # English search words: map Hinglish, drop filler, persona and relative words
    words = re.findall(r"[a-z][a-z'\-]*", t)
    english = [HINGLISH.get(w, w) for w in words]
    persona_words = {x for ws in OCCUPATIONS.values() for p in ws for x in p.split()}
    persona_words |= {HINGLISH.get(x, x) for x in persona_words}
    rel_words = {x for ws in RELATIVES.values() for x in ws}
    need_words = [w for w, e in zip(words, english)
                  if w not in FILLER and e not in FILLER and w not in persona_words and e not in persona_words
                  and w not in rel_words and e not in rel_words and len(w) > 1]
    need_en = [HINGLISH.get(w, w) for w in need_words]
    it.need = " ".join(need_en) or None
    occ_en = (it.occupation or "").split("/")[0].split(",")[0].strip().lower()
    it.search_query = " ".join(x for x in [occ_en and f"I am a {occ_en}", it.need and f"I need {it.need}"] if x) \
        or " ".join(english)

    if it.occupation and it.need:
        it.type = "persona_need"
    elif it.occupation:
        it.type = "persona"
    elif it.need:
        it.type = "open"
    # a scheme name is decided by the caller with a database lookup (see tools.find_scheme_by_name),
    # because only the database knows the names; we only say whether the words look like one.
    if any(c in t for c in NAME_CUES) or len(words) <= 4:
        it.scheme_query = name_words(t)
    return it


def name_words(text: str) -> str | None:
    """The message minus question words: "PM Kisan kya hai" → "pm kisan" (a name to look up)."""
    t = re.sub(r"\b(kya hai|what is|tell me about|details of|scheme|yojana|yojna|ke bare mein|ke baare mein|batao|bataiye|about)\b", " ", text.lower())
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\- ]", " ", t)).strip() or None


# ---- LLM version (local model by default; see config/models.toml) ----------------------

TYPES = ["persona", "persona_need", "open", "scheme_name", "followup", "empty"]
SCHEMA = {
    "type": "object",
    "properties": {
        "type": {"type": "string", "enum": TYPES},
        "search_query": {"type": "string"},
        "occupation": {"type": ["string", "null"]},
        "need": {"type": ["string", "null"]},
        "for_whom": {"type": ["string", "null"]},
        "followup": {"type": ["string", "null"], "enum": ["money", "chances", "dates", "refine", None]},
        "only": {"type": ["string", "null"], "enum": ["own_state", "central", None]},
        "from_shown": {"type": "boolean"},
        "scheme_name": {"type": ["string", "null"]},
        "keywords": {"type": "array", "items": {"type": "string"}},
        "ideal_scheme": {"type": "string"},
    },
    "required": ["type", "search_query", "occupation", "need", "for_whom", "followup", "only", "from_shown", "scheme_name", "keywords", "ideal_scheme"],
}
SYSTEM = f"""You turn one chat message about Indian government schemes into JSON. The message may be
English, Hindi, Hinglish or another Indian language. Rules:
- type: "persona" = only who they are ("I am a farmer"); "persona_need" = who they are + what they
  need; "open" = a need or topic with no persona ("loan without collateral"); "scheme_name" = asks
  about one named scheme ("PM Kisan kya hai"); "followup" = asks about schemes already shown
  (only possible if shown_results is true); "empty" = greeting or nothing to search.
- search_query: ALWAYS in English, one natural sentence that keeps the person, the need AND every
  concrete detail the message gives: class or education level ("passed class 10", "in college"),
  age, crop, animal, item, illness, purpose, cause ("crops damaged by rain"), relation ("for my
  son"). These details decide which schemes fit, so never drop them. Never add details the message
  doesn't say. Examples:
  "main 10th class mein hoon, aage padhne ke liye scholarship chahiye" → "I am a student who passed
  class 10, I need a scholarship to continue my studies in class 11 and 12"
  "baarish se fasal kharab ho gayi" → "my crops were damaged by heavy rain, I need compensation or crop insurance"
  "papa ka heart operation hai, paise nahi hain" → "my father needs money for a heart operation"
- occupation: exactly one of {list(OCCUPATIONS)} or null. Only if the message says it.
- need: the SPECIFIC thing they need, in short English ("crop loss compensation", "scholarship for
  class 11", "money for daughter's wedding"). Never just "scheme", "help" or "benefits". null if
  they only say who they are ("I am a farmer, what schemes are there?").
- for_whom: "self", or the relative the help is for ("son", "daughter", "mother", "father", "wife",
  "husband", "brother", "sister", "grandparent"), or null if not said.
- followup: "money" (which gives most money), "chances" (only "am I eligible / where are my chances
  best", with NO new need), "dates"
  (are they still open / valid in 2026 / last date / deadline: answered from data, never a search), or
  "refine" (narrow or change the schemes already shown: "inme se Haryana wali", "only central ones",
  "sirf loan wale", "and for dairy?", "esmai se kaunsi coaching fees mai help karegi" → refine,
  from_shown true, need "coaching fees"), else null. A "followup" never names a scheme.
- only: for "refine" by place: "own_state" (only the person's state's schemes, e.g. "specific to
  Haryana", "state wali"), "central" (only central/national schemes), else null.
- from_shown: true when a "refine" narrows the schemes already shown ("inme se", "esmai se", "from
  these", "in these"), false otherwise.
- asking_about: the one scheme the user was just asking questions about. If the message is still about
  it ("isme kitna milega", "documents?"), type is "scheme_name" with that scheme_name. If it is about
  the list ("inme se", "enmai se koi", "sab", "kaunsi scheme") it is a "followup".
- earlier_messages are the user's previous messages in this chat, oldest first: use them to understand
  short follow-ups ("aur dairy ke liye?"). previous_search already holds every earlier refine.
- For a "refine", search_query must COMBINE previous_search with the new request (keep its person,
  need and details): previous "I am a small farmer from Haryana, I need schemes for small farmers" +
  "sirf loan wale" → "I am a small farmer from Haryana, I need a loan".
- If the message names ONE scheme (full name, short form like "PMFBY", or "PM Kisan"), type is
  "scheme_name" even if it asks a question about it ("PMFBY benefits kya hai" → scheme_name).
- scheme_name: the scheme name exactly as written in the message, if one is named, else null.
- keywords: 3 to 8 short English words or phrases a scheme's official text might use for the SAME
  need, that are NOT already in search_query: synonyms and close terms ("smartphone" → "mobile phone",
  "tablet", "digital device"; "crops support" → "agriculture", "crop insurance", "irrigation";
  "khana" → "food grain", "ration"). Never names of schemes, states or castes. [] if no need.
- ideal_scheme: when there is a need, 2–3 sentences (under 60 words) describing the government scheme
  that would best help this person, written the way official scheme pages are written: who it is for,
  what it gives (money, subsidy, loan, free item, service). E.g. "A scheme for small farmers that
  provides crop insurance against crop loss, low-interest crop loans, and subsidies for irrigation,
  seeds and fertilizer." Never name a real scheme; no state names. "" if there is no need.
Return only the JSON."""


NOT_A_NEED = FILLER | {"benefit", "benefits", "scheme", "schemes", "government", "govt", "sarkari", "help",
                       "support", "assistance", "details", "information", "info", "eligibility", "options"}


def _real_need(need) -> str | None:
    """A need made only of filler ("government schemes", "help") is no need: the question stays broad."""
    words = re.findall(r"[a-z]+", (need or "").lower())
    return (need or "").strip() if any(w not in NOT_A_NEED for w in words) else None


def parse_llm(text: str, *, has_results: bool = False, previous: str | None = None,
              history: list[str] | None = None, asking_about: str | None = None, llm=None) -> Intent:
    """Intent from the LLM, checked against allowed values; falls back to the rules.
    previous = the current search query (it already holds every earlier refine); history = the
    user's last few messages. Together they let any number of follow-ups build on each other."""
    rules = parse(text, has_results=has_results)
    try:
        from schemes.models import get_llm
        llm = llm or get_llm()
        d = llm.chat_json(SYSTEM, (f"shown_results: {str(has_results).lower()}\nprevious_search: {previous or 'none'}\n"
                                     f"earlier_messages: {json.dumps(history or [], ensure_ascii=False)}\n"
                                     f"asking_about: {asking_about or 'none'}\nmessage: {text}"), schema=SCHEMA)
    except Exception as e:  # Ollama off, timeout, bad JSON: the rules answer instead
        rules.signals.append(f"llm failed ({str(e)[:160]}); rules used")
        return rules
    it = Intent(type=d.get("type") if d.get("type") in TYPES else rules.type, text=text.strip())
    it.search_query = (d.get("search_query") or "").strip() or rules.search_query
    occ = d.get("occupation")
    it.occupation = occ if occ in OCCUPATIONS else None
    it.need = _real_need(d.get("need"))
    fw = (d.get("for_whom") or "").strip().lower() or None
    it.for_whom = fw if fw in {"self", *RELATIVES} else None
    it.followup = d.get("followup") if d.get("followup") in ("money", "chances", "dates", "refine") else None
    it.only = d.get("only") if d.get("only") in ("own_state", "central") else None
    it.from_shown = d.get("from_shown") is True
    kws = d.get("keywords") if isinstance(d.get("keywords"), list) else []
    it.keywords = [k.strip()[:40] for k in kws if isinstance(k, str) and k.strip()][:8]
    ideal = d.get("ideal_scheme")
    it.ideal_scheme = ideal.strip()[:600] if isinstance(ideal, str) else ""
    if it.type == "followup" and not it.followup:
        it.followup = "refine"  # about the shown list, but not money or chances: narrowing it
    if it.followup == "chances" and it.need:
        # "esmai se kaunsi coaching fees mai help karegi": a need inside the list, not an eligibility question
        it.followup, it.from_shown = "refine", True
    if it.type == "followup" and not has_results:
        it.type = "open"
    if it.type in ("persona", "persona_need", "open"):  # the type must agree with the fields
        said_need = d.get("type") in ("persona_need", "open")  # the model saw a need, even if it named it badly
        has_need = bool(it.need) or (said_need and it.search_query != rules.search_query)
        it.type = ("persona_need" if has_need else "persona") if it.occupation else ("open" if has_need or it.type == "open" else it.type)
    sq = d.get("scheme_name")
    it.scheme_query = sq.strip() if isinstance(sq, str) and sq.strip() else None  # only the model's name, never a guess
    if it.type == "scheme_name" and not it.scheme_query:
        # the model said "a scheme name" but left the name out ("PM Kisan kya hai"): take it from the
        # user's own words; the database lookup still decides whether such a scheme exists
        it.scheme_query = rules.scheme_query or name_words(text)
    if it.from_shown and has_results and it.type in ("persona", "persona_need", "open") and it.for_whom in (None, "self"):
        # "inme se sirf loan wale": the model saw it narrows the shown list (from_shown) but typed a
        # new search; the fields win over the label, as for "chances" above
        it.type, it.followup = "followup", it.followup or "refine"
    it.signals = [f"llm {getattr(llm, 'used', '') or getattr(llm, 'name', '')}: {d}"]
    return it
