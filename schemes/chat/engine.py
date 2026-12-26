"""The chat flow we decided (docs/decisions.html#flow), as a small state machine.

    state = new_state()
    reply = handle(conn, state, {"text": "I am a farmer"})          # → blocks to render
    reply = handle(conn, state, {"action": "who", "value": "self"})  # a button tap

1. Read the message → intent JSON (local LLM, rules as fallback).
2. Scheme name → show that scheme. No basics needed.
3. Finding schemes → who is it for? → the 4 basics (state, gender, caste, student), always asked.
4. Pool = occupation-tagged ∪ search top 50. Broad persona with a big pool → "what kind of help?".
5. Cards come from the database; the LLM only answers questions about schemes on screen.
6. Eligibility is never judged in the chat (decided 2026-12-23): every scheme links to myScheme's
   official checker (or its page), and "Who can apply" shows the official rules.
"""

from __future__ import annotations

import json

from schemes.chat import tools
from schemes.chat.intent import parse_llm

PAGE = 5  # schemes per page; all relevant ones follow in priority order (owner, 2026-12-24)


def new_state() -> dict:
    return {"person": {}, "for_whom": None, "intent": None, "pool": [], "why": {}, "list": [],
            "list_title": "", "shown": 0, "need": None, "awaiting": None, "focus": None,
            "only": None, "refines": [], "history": [], "extra": []}


def text(t: str, **kw) -> dict:
    return {"type": "text", "text": t, **kw}


def buttons(items: list[dict]) -> dict:
    return {"type": "buttons", "items": items}


def btn(label: str, action: str, value=None, **kw) -> dict:
    return {"label": label, "action": action, "value": value, **kw}


HINGLISH_WORDS = set("""kya hai hain ke ki ka liye mujhe mera meri mere chahiye bhai kaise kitna kitne eske
iske uske kaun kab kahan nahi nahin hoon hun main aur bhi ko se mein milega milegi batao bataiye
mai hu ek mjhe chye chahie kr krna karna krni karni koi kuch lye lie wala wali wale esmai isme inme enmai
sirf abhi paise padhai padne kaunsi kaunsa skti sakti sakta rhti rehti rehta ghar gareeb bht bahut haan
nh nhi aage hoga hogi chahti chahta""".split())


def language(msg: str) -> str:
    """The reply language, decided in code (the model's own guess was unreliable)."""
    import re
    if re.search(r"[\u0900-\u097F]", msg):
        return "Hindi in Devanagari script"
    words = re.findall(r"[a-z]+", msg.lower())
    if sum(w in HINGLISH_WORDS for w in words) >= 2 or (words and sum(w in HINGLISH_WORDS for w in words) / len(words) > 0.25):
        return "Hinglish (Hindi written in Roman letters)"
    return "English"


def hi(state: dict) -> bool:
    """Reply in Hinglish? Set from the user's last typed message (Hindi in Devanagari gets Hinglish too:
    the fixed sentences exist in English and Hinglish only)."""
    return state.get("lang", "English") != "English"


def say(state: dict, en: str, hg: str) -> str:
    """A fixed bot sentence in the user's language. Written by hand, never translated by the LLM, so a
    rule like "I can't decide eligibility" keeps its exact meaning."""
    return hg if hi(state) else en


RELATIVE_HG = {"son": "bete", "daughter": "beti", "mother": "maa", "father": "papa", "wife": "wife",
               "husband": "pati", "brother": "bhai", "sister": "behen", "grandparent": "dada/dadi",
               "family member": "family member"}


def who_label(fw: str | None) -> str:
    return "you" if fw in (None, "self") else f"your {fw}"


def who_for(state: dict, fw: str | None) -> str:
    """'for you' / 'for your son', or 'aapke liye' / 'bete ke liye'."""
    if not hi(state):
        return f"for {who_label(fw)}"
    return "aapke liye" if fw in (None, "self") else f"{RELATIVE_HG.get(fw, fw)} ke liye"


def person_chips(state: dict) -> dict:
    p = state["person"]
    items = [{"label": "For", "value": who_label(state["for_whom"]).capitalize(), "kind": "filter", "field": "who"}]
    for f, lab in [("state", "State"), ("gender", "Gender"), ("caste", "Category"), ("student", "Student")]:
        if p.get(f) is not None:
            v = p[f]
            v = ("Yes" if v else "No") if f == "student" else tools.CASTE_SHORT.get(v, v)
            items.append({"label": lab, "value": v, "kind": "filter", "field": f})
    it = state["intent"] or {}
    if it.get("occupation"):
        items.append({"label": "Job", "value": it["occupation"], "kind": "order"})
    if state["need"]:
        items.append({"label": "Help", "value": state["need"]["label"], "kind": "order"})
    if state.get("only"):
        where = f"{state['person'].get('state')} only" if state["only"] == "own_state" else "Central only"
        items.append({"label": "Showing", "value": where, "kind": "order"})
    return {"type": "chips", "items": items}


# ---- asking -----------------------------------------------------------------------------

def ask_who(state: dict) -> list[dict]:
    state["awaiting"] = "who"
    if hi(state):
        return [text("Ye schemes kiske liye dhoondhun?", strong=True),
                buttons([btn("Mere liye", "who", "self", primary=True), btn("Bete ke liye", "who", "son"),
                         btn("Beti ke liye", "who", "daughter"), btn("Maa ke liye", "who", "mother"),
                         btn("Papa ke liye", "who", "father"), btn("Kisi aur ke liye", "who", "someone")])]
    return [text("Who are these schemes for?", strong=True),
            buttons([btn("Me", "who", "self", primary=True), btn("My son", "who", "son"), btn("My daughter", "who", "daughter"),
                     btn("My mother", "who", "mother"), btn("My father", "who", "father"), btn("Someone else", "who", "someone")])]


def ask_basic(conn, state: dict) -> list[dict]:
    f = tools.ask_basics(state["person"])
    state["awaiting"] = f"basic:{f}"
    whose = "your" if state["for_whom"] in (None, "self") else f"your {state['for_whom']}'s"
    if hi(state):
        return ask_basic_hg(conn, state, f)
    if f == "state":
        q = "Which state do you live in?" if whose == "your" else f"Which state does {who_label(state['for_whom'])} live in?"
        return [text(q, strong=True),
                {"type": "select", "action": "basic", "field": "state", "label": "State", "options": tools.states(conn)}]
    if f == "gender":
        q = "Your gender?" if whose == "your" else f"{whose.capitalize()} gender?"
        return [text(q, strong=True), buttons([btn(g, "basic", g) for g in tools.GENDERS])]
    if f == "caste":
        q = "Your category?" if whose == "your" else f"{whose.capitalize()} category?"
        return [text(q, strong=True), buttons([btn(tools.CASTE_SHORT[c], "basic", c) for c in tools.CASTES])]
    q = "Are you a student?" if whose == "your" else f"Is {who_label(state['for_whom'])} a student?"
    return [text(q, strong=True), buttons([btn("Yes", "basic", True), btn("No", "basic", False)])]


def ask_basic_hg(conn, state: dict, f: str) -> list[dict]:
    me = state["for_whom"] in (None, "self")
    rel = RELATIVE_HG.get(state["for_whom"], state["for_whom"])
    if f == "state":
        q = "Aap kis state mein rehte ho?" if me else f"Aapke {rel} kis state mein rehte hain?"
        return [text(q, strong=True),
                {"type": "select", "action": "basic", "field": "state", "label": "State", "options": tools.states(conn)}]
    if f == "gender":
        q = "Aapka gender?" if me else f"Aapke {rel} ka gender?"
        return [text(q, strong=True), buttons([btn(g, "basic", g) for g in tools.GENDERS])]
    if f == "caste":
        q = "Aapki category?" if me else f"Aapke {rel} ki category?"
        return [text(q, strong=True), buttons([btn(tools.CASTE_SHORT[c], "basic", c) for c in tools.CASTES])]
    q = "Kya aap student ho?" if me else f"Kya aapke {rel} student hain?"
    return [text(q, strong=True), buttons([btn("Haan", "basic", True), btn("Nahi", "basic", False)])]


def next_step(conn, state: dict) -> list[dict]:
    """After any answer: ask what's missing, else search."""
    if state["for_whom"] is None:
        return ask_who(state)
    if tools.ask_basics(state["person"]):
        return ask_basic(conn, state)
    state["awaiting"] = None
    return run_search(conn, state)


# ---- searching --------------------------------------------------------------------------

def run_search(conn, state: dict) -> list[dict]:
    it = state["intent"]
    it["search_query"] = tools.with_state(it.get("search_query", ""), state["person"].get("state"), tools.states(conn))
    broad = it["type"] == "persona"
    info: dict = {}
    pool, why = tools.find_schemes(conn, it["search_query"], state["person"], it.get("occupation"), broad=broad, info=info,
                                   keywords=it.get("keywords"), ideal_scheme=it.get("ideal_scheme"))
    pool = by_place(conn, pool, state)
    extra = by_place(conn, info.pop("rest", []), state)  # reranker's lower scores: the second tier
    state.update(pool=pool, why=why, need=None, rerank=info or None, extra=[])
    out = [person_chips(state)]
    if it["type"] == "persona" and len(pool) > tools.ASK_NEED_ABOVE:
        needs = tools.need_buttons(conn, pool)
        state["needs"] = needs
        state["awaiting"] = "need"
        out += [text(say(state, f"I found {len(pool)} schemes {who_for(state, state['for_whom'])}. What kind of help do you need?",
                         f"{who_for(state, state['for_whom']).capitalize()} {len(pool)} schemes mili hain. Kis tarah ki madad chahiye?"), strong=True),
                {"type": "needs", "items": [btn(n["label"], "need", i, count=n["count"]) for i, n in enumerate(needs)],
                 "all": btn(say(state, f"Show all {len(pool)}", f"Saari {len(pool)} dikhao"), "need", "all")},
                text(say(state, "Or type it, e.g. “I need a tractor”.", "Ya likh do, jaise “mujhe tractor chahiye”."), muted=True)]
        return out
    # the count is "best matches", never "N schemes for you": a relevance cut-off decides it
    about = it.get("need") or it.get("search_query") or ""
    if pool and info.get("clear") is False:
        # the reranker found nothing that clearly fits ("subsidy for a smartphone"): say so, and show
        # the closest few as that, never as "best matches"
        out.append(text(say(state, f"I couldn't find a scheme that clearly matches “{about}”. These are the closest I found; "
                                   "they may not cover it directly, so read what each one offers.",
                            f"“{about}” se seedha match karti koi scheme nahi mili. Ye sabse kareeb wali hain; "
                            "ho sakta hai ye isme seedha madad na karein, isliye har ek mein kya milta hai zaroor padhein."), strong=True))
        return out + show_list(conn, state, pool, say(state, f"Closest I found · {len(pool)}", f"Sabse kareeb · {len(pool)}"), extra)
    title = say(state, f"Best matches for “{about}” · {len(pool)}", f"“{about}” ke liye sabse sahi · {len(pool)}") if pool else ""
    return out + show_list(conn, state, pool, title, extra)


def show_list(conn, state: dict, slugs: list[str], title: str, extra: list[str] | None = None) -> list[dict]:
    """Show a list, a page at a time. `extra`: schemes the reranker scored lower; offered after the
    list as "Also worth a look" instead of dropped, since its low scores mix good and bad."""
    state.update(list=slugs, list_title=title, shown=min(PAGE, len(slugs)), extra=extra or [])
    if not slugs:
        return [text(say(state, "I couldn't find a scheme for this with your answers. Try other words, or change an answer above.",
                         "Aapke jawabon ke saath iske liye koi scheme nahi mili. Doosre shabd try karo, ya upar koi jawab badlo."))]
    return [cards_block(conn, state, 0)]


def cards_block(conn, state: dict, start: int, title: str | None = None, note: str | None = None) -> dict:
    page = state["list"][start:state["shown"]]
    more = len(state["list"]) - state["shown"]
    return {"type": "cards", "title": title if title is not None else (state["list_title"] if start == 0 else ""),
            "items": tools.cards(conn, page, state["why"]), "more": more, "page": PAGE,
            "extra": len(state.get("extra", [])) if more == 0 else 0,
            "note": note or say(state, "Names, amounts and links come from myScheme data.",
                                "Naam, rakam aur links myScheme ke data se hain.")}


def show_extra(conn, state: dict) -> list[dict]:
    """'Also worth a look': the lower-scored schemes join the end of the list (so follow-ups like
    dates cover them too) and are shown under their own heading, a page at a time."""
    extra, start = state.get("extra", []), len(state["list"])
    if not extra:
        return []
    state["list"] = state["list"] + extra
    state["extra"] = []
    state["shown"] = min(start + PAGE, len(state["list"]))
    return [cards_block(conn, state, start, title=say(state, f"Also worth a look · {len(extra)}", f"Ye bhi dekh lo · {len(extra)}"),
                        note=say(state, "These match your words less closely. Read “Who can apply” before you count on one.",
                                 "Ye aapki baat se kam match karti hain. Bharosa karne se pehle “Who can apply” padh lo."))]


def pick_need(conn, state: dict, value) -> list[dict]:
    it = state["intent"]
    if value == "all":
        state["need"] = None
        n = len(state['pool'])
        return [text(say(state, f"All {n} schemes, best matches first.", f"Saari {n} schemes, sabse sahi pehle."))] + \
            show_list(conn, state, state["pool"], say(state, f"All {n} schemes", f"Saari {n} schemes"))
    n = state["needs"][int(value)]
    state["need"] = n
    slugs = tools.in_need(conn, state["pool"], n["subs"])
    q = f"{it['search_query']}, I need help with {n['label'].lower()}"
    slugs, why = tools.rank(conn, slugs, q, state["person"], it.get("occupation"))
    state["why"].update(why)
    state["awaiting"] = None
    return [person_chips(state)] + show_list(conn, state, slugs, f"{n['label']} · {len(slugs)} schemes")


# ---- one scheme -------------------------------------------------------------------------

def scheme_block(conn, slug: str) -> dict:
    d = tools.get_scheme(conn, slug)
    return {"type": "scheme", "detail": {k: d[k] for k in ["slug", "name", "state", "url", "brief", "benefits",
                                                          "eligibility", "documents", "check_url"]}}


def check_link(d: dict, short: bool = False, state: dict | None = None) -> dict:
    """The official place to check eligibility: myScheme's checker if the scheme has one, else its page."""
    s = state or {}
    name = "" if not short else f": {d['name'][:40]}"
    if d.get("check_url"):
        return btn(say(s, f"Check eligibility on myScheme{name} ↗", f"myScheme par eligibility check karo{name} ↗"),
                   "link", d["check_url"], primary=not short)
    return btn(say(s, f"Read the rules on myScheme{name} ↗", f"myScheme par niyam padho{name} ↗"), "link", d["url"], primary=not short)


def scheme_actions(d: dict, state: dict | None = None) -> dict:
    return buttons([btn(say(state or {}, "Ask about this", "Iske baare mein poocho"), "ask", d["slug"]), check_link(d, state=state)])


GROUNDED = """You answer questions about ONE Indian government scheme, using ONLY the scheme text given.
- Quote amounts, ages and limits exactly as written. Never calculate or guess numbers.
- If the text doesn't say, reply that the scheme's official text doesn't mention it.
- Never say someone is eligible or not eligible; point to the official eligibility check on myScheme.
- Keep it short: 2-6 sentences or bullet points.
- Reply in the user's language AND script: Hinglish (Hindi in Roman letters) gets Hinglish in Roman
letters, English gets English, Devanagari gets Devanagari. Never switch script."""


def scheme_context(d: dict, limit: int = 6000) -> str:
    """Most-asked sections first, so a cut (free-tier token limits) drops the least useful text."""
    parts = [f"# {d['name']} ({d['state']})"]
    for k in ["brief", "benefits", "eligibility", "documents", "exclusions", "description"]:
        if d.get(k):
            parts.append(f"## {k.capitalize()}\n{d[k]}")
    if d.get("application"):
        parts.append("## How to apply\n" + json.dumps(d["application"], ensure_ascii=False)[:1500])
    return "\n\n".join(parts)[:limit]


def answer_about(conn, slug: str, question: str, lang: str = "English") -> list[dict]:
    d = tools.get_scheme(conn, slug)
    try:
        from schemes.models import get_llm
        ans = get_llm().chat(GROUNDED + f"\n- This reply MUST be in {lang}.", f"Scheme text:\n{scheme_context(d)}\n\nQuestion: {question}\n\nReply in {lang}.")
    except Exception as e:
        return [text(say({"lang": lang}, f"The language model isn't reachable right now ({type(e).__name__}). Here is the scheme's text instead.",
                         f"Abhi language model se baat nahi ho pa rahi ({type(e).__name__}). Scheme ka official text ye raha."),),
                scheme_block(conn, slug)]
    s = {"lang": lang}
    return [text(ans.strip(), md=True, source=f"From: {d['name']} · official text"),
            buttons([btn(say(s, "Ask another question", "Aur kuch poocho"), "ask", slug),
                     btn(say(s, "Show full details", "Poori details dikhao"), "details", slug),
                     check_link(d, state=s),
                     btn(say(s, "Back to the list", "List par wapas"), "back")])]


COMPARE = """You list what money or benefit each Indian government scheme gives, using ONLY the Benefits
text given for each. Quote amounts exactly as written; never calculate, convert or guess.
Do NOT say which scheme gives the most or rank them: amounts come in different forms (percent of
cost, fixed rupees, loan limits, insurance cover) and comparing them is the user's choice.
One bullet per scheme: **name**: what it gives, in one line. If a scheme's text gives no amount,
say "no amount given". Under 160 words."""


def compare_money(conn, state: dict, question: str) -> list[dict]:
    slugs = state["list"][:state["shown"]][:6]
    if not slugs:
        return [text(say(state, "Find some schemes first, then I can compare them.", "Pehle kuch schemes dhoondho, phir main compare kar dunga."))]
    rows = conn.execute("SELECT slug, name, benefits FROM schemes WHERE slug = ANY(%s)", (slugs,)).fetchall()
    by = {r[0]: r for r in rows}
    ctx = "\n\n".join(f"### {by[s][1].strip()}\n{(by[s][2] or 'No benefits text.')[:1000]}" for s in slugs if s in by)
    try:
        from schemes.models import get_llm
        ans = get_llm().chat(COMPARE + f"\nThis reply MUST be in {state.get('lang', 'English')}.", f"{ctx}\n\nQuestion: {question}\n\nReply in {state.get('lang', 'English')}.", timeout=120)
    except Exception as e:
        return [text(say(state, f"The language model isn't reachable right now ({type(e).__name__}).",
                         f"Abhi language model se baat nahi ho pa rahi ({type(e).__name__})."))]
    return [text(ans.strip(), md=True, source=f"From: the Benefits section of the {len(slugs)} schemes on screen"),
            text(say(state, "Amounts are copied from each scheme's official text. They come in different forms, so I don't rank them.",
                     "Rakam har scheme ke official text se li gayi hai. Sab alag tarah ki hain, isliye main inhe rank nahi karta."), muted=True)]


def by_place(conn, slugs: list[str], state: dict) -> list[str]:
    """Apply a lasting "only Haryana" / "only central" refine (kept until a new search)."""
    only = state.get("only")
    if not only or not slugs:
        return slugs
    rows = dict(conn.execute("SELECT slug, state FROM schemes WHERE slug = ANY(%s)", (slugs,)).fetchall())
    own = state["person"].get("state")
    return [s for s in slugs if (rows.get(s) == own if only == "own_state" else rows.get(s) is None)]


def refine(conn, state: dict, it) -> list[dict]:
    """A follow-up that narrows or changes the schemes found, keeping the person, the need and every
    earlier follow-up (state["refines"]; the intent's search_query accumulates them).
    Place only ("inme se Haryana wali"): filter what's shown, no new search; the filter lasts.
    Anything else ("sirf loan wale"): search again with the combined query, same person and filters;
    "inme se ..." keeps only schemes that were already shown."""
    state["refines"].append(it.text)
    base = state["list"] or state["pool"]
    place_only = it.only and not it.need
    if it.only:
        state["only"] = it.only
    if place_only and base:
        keep = by_place(conn, base, state)
        if not keep:
            state["only"] = None
            st = state['person'].get('state')
            where = f"{st}'s own" if it.only == "own_state" else "central"
            return [text(say(state, f"None of these {len(base)} schemes are {where} schemes.",
                             f"In {len(base)} schemes mein se koi bhi {st if it.only == 'own_state' else 'central'} ki scheme nahi hai."))]
        label = f"{state['person'].get('state')} schemes" if it.only == "own_state" else "Central schemes"
        title = say(state, f"{label} from this list · {len(keep)}", f"Is list mein se {label} · {len(keep)}")
        return [person_chips(state)] + show_list(conn, state, keep, title)
    prev = state["intent"] or {}
    new = dict(prev, search_query=it.search_query or prev.get("search_query", ""),
               need=it.need or prev.get("need"), occupation=it.occupation or prev.get("occupation"))
    new["type"] = "persona_need" if new.get("occupation") else "open"  # a refine always has a need
    state["intent"] = new
    out = run_search(conn, state)
    if it.from_shown and base:
        inside = [s for s in state["list"] if s in set(base)]
        if inside:
            state["list"] = inside
            about = new.get('need') or new['search_query']
            title = say(state, f"From the schemes shown: best matches for “{about}” · {len(inside)}",
                        f"Dikhayi gayi schemes mein se “{about}” ke liye sabse sahi · {len(inside)}")
            return [person_chips(state)] + show_list(conn, state, inside, title)
        out.insert(0, text(say(state, "None of the schemes shown so far fit this, so here are new matches.",
                               "Ab tak dikhayi schemes mein se koi isme fit nahi hui, isliye ye nayi schemes hain."), muted=True))
    return out


def dates_answer(conn, state: dict) -> list[dict]:
    """'Are these still valid in 2026?' / 'last date?': straight from myScheme's dates, for every scheme
    on screen. Never a search (a search can't know dates) and never the LLM (it could invent one)."""
    slugs = state["list"][:state["shown"]] or state["list"][:PAGE]
    if not slugs:
        return [text(say(state, "Find some schemes first; then I can tell you their dates.", "Pehle kuch schemes dhoondho, phir main unki dates bata dunga."))]
    rows = {r[0]: r[1:] for r in conn.execute(
        "SELECT slug, name, open_date, close_date FROM schemes WHERE slug = ANY(%s)", (slugs,)).fetchall()}
    today = __import__("datetime").date.today()
    lines = []
    for s in slugs:
        if s not in rows:
            continue
        name, opened, closes = rows[s]
        if closes and closes < today:
            lines.append(f"- ❌ **{name.strip()}**: " + say(state, f"closed on {closes:%d %b %Y}", f"{closes:%d %b %Y} ko band ho gayi"))
        elif hi(state):  # no end date = still valid
            lines.append(f"- ✅ **{name.strip()}**: " + (f"{closes:%d %b %Y} tak khuli" if closes else "khuli, koi end date nahi")
                         + (f" ({opened:%b %Y} se chal rahi)" if opened else ""))
        else:
            lines.append(f"- ✅ **{name.strip()}**: {tools.open_status(closes).replace('Open until', 'open until')}"
                         + ("" if closes else ", no end date") + (f" (running since {opened:%b %Y})" if opened else ""))
    n_open = sum("✅" in l for l in lines)
    head = say(state, f"All {n_open} are valid now.", f"Saari {n_open} abhi valid hain.") if n_open == len(lines) else \
        say(state, f"{n_open} of {len(lines)} are valid now.", f"{len(lines)} mein se {n_open} abhi valid hain.")
    return [text(head + "\n\n" + "\n".join(lines), md=True, source=f"From: myScheme's dates for the {len(lines)} schemes shown")]


def where_to_check(conn, state: dict) -> list[dict]:
    """'Am I eligible?' / 'where are my chances best?': we don't judge eligibility in the chat, so each
    scheme on screen gets its official myScheme check (or its rules page)."""
    items = tools.cards(conn, state["list"][:state["shown"]][:8], state["why"])
    if not items:
        return [text(say(state, "Find some schemes first; then each one links to its official eligibility check.",
                         "Pehle kuch schemes dhoondho; phir har ek ka official eligibility check link milega."))]
    return [text(say(state, "I can't decide eligibility: only the department can. myScheme's official checker asks "
                            "each scheme's own questions. Open the ones you like:",
                     "Eligibility main tay nahi kar sakta: ye sirf department karta hai. myScheme ka official checker "
                     "har scheme ke apne sawaal poochta hai. Jo pasand ho wo kholo:"), strong=True),
            buttons([check_link(c, short=True, state=state) for c in items]),
            text(say(state, "Tip: open Details → “Who can apply” to read the rules first.",
                     "Tip: pehle Details → “Who can apply” mein niyam padh lo."), muted=True)]


def _speaker_job(msg: str) -> bool:
    """True when the job in the message is said about the speaker ("main/I am a fisherman")."""
    import re
    return re.search(r"\b(main|mai|i am|i'm|im)\b", msg.lower()) is not None


# ---- main entry -------------------------------------------------------------------------

def handle(conn, state: dict, event: dict) -> dict:
    """One user event (typed text or a button) → {"blocks": [...], "debug": {...}}."""
    debug: dict = {}
    blocks = _handle(conn, state, event, debug)
    if state.get("rerank"):
        debug["rerank"] = state.pop("rerank")  # shown once, for the turn that searched
    return {"blocks": blocks, "debug": debug, "awaiting": state["awaiting"], "hinglish": hi(state)}


def _handle(conn, state: dict, ev: dict, debug: dict) -> list[dict]:
    a, v = ev.get("action"), ev.get("value")
    if a == "restart":
        state.clear(); state.update(new_state())
        return [text("Okay, starting fresh. Tell me about yourself or ask about a scheme.")]  # state was just cleared
    if a == "who":
        if v == "someone":
            state["for_whom"] = "family member"
        else:
            state["for_whom"] = v
        state["person"] = {}
        return next_step(conn, state)
    if a == "basic":
        f = state["awaiting"].split(":", 1)[1] if (state["awaiting"] or "").startswith("basic:") else ev.get("field")
        state["person"][f] = v
        return next_step(conn, state)
    if a == "change":
        state["person"].pop(v, None) if v != "who" else state.update(for_whom=None, person={})
        return next_step(conn, state)
    if a == "need":
        return pick_need(conn, state, v)
    if a == "more":
        start = state["shown"]
        state["shown"] = min(start + PAGE, len(state["list"]))
        return [cards_block(conn, state, start)]
    if a == "extra":
        return show_extra(conn, state)
    if a == "details":
        d = tools.get_scheme(conn, v)
        state["focus"] = v
        return [scheme_block(conn, v), scheme_actions(d, state)]
    if a == "ask":
        state["focus"], state["awaiting"] = v, f"ask:{v}"
        d = tools.get_scheme(conn, v)
        if hi(state):
            qs = ["Kitna milega?", "Kaunse documents chahiye?", "Apply kaise karun?"]
            head = f"{d['name']} ke baare mein kuch bhi poocho. Main sirf iske official text se jawab dunga."
        else:
            qs = ["How much will I get?", "What documents are needed?", "How do I apply?"]
            head = f"Ask me anything about {d['name']}. I answer only from its official text."
        return [text(head, strong=True), buttons([btn(q, "ask_q", q) for q in qs])]
    if a == "ask_q":
        return answer_about(conn, state["focus"], v, state.get("lang", "English"))
    if a == "back":
        state["awaiting"] = None
        if not state["list"]:
            return [text(say(state, "Tell me about yourself or ask about a scheme.", "Apne baare mein batao, ya kisi scheme ke baare mein poocho."))]
        state["shown"] = min(PAGE, len(state["list"]))
        return [person_chips(state), cards_block(conn, state, 0)]
    if a == "chances":
        return where_to_check(conn, state)

    msg = (ev.get("text") or "").strip()
    if not msg:
        return []
    state["lang"] = language(msg)
    aw = state["awaiting"] or ""
    if aw == "basic:state":
        hit = next((s for s in tools.states(conn) if s.lower() == msg.lower()), None)
        if hit:
            state["person"]["state"] = hit
            return next_step(conn, state)

    focus = aw[4:] if aw.startswith("ask:") else None
    focus_name = tools.get_scheme(conn, focus)["name"] if focus else None
    it = parse_llm(msg, has_results=bool(state["list"] or state["pool"]),
                   previous=(state["intent"] or {}).get("search_query"), history=state["history"][-4:],
                   asking_about=focus_name)
    state["history"] = (state["history"] + [msg])[-6:]
    debug["intent"] = it.to_dict()
    if focus:
        # "Ask about this" mode: stay on that scheme, unless the message is about the list
        # ("enmai se koi 2026 mein valid?"), a new search for someone, or names another scheme.
        other_scheme = it.type == "scheme_name" and it.scheme_query and not tools.only_a_name(it.scheme_query, focus_name) \
            and focus_name.lower() not in it.scheme_query.lower() and it.scheme_query.lower() not in focus_name.lower()
        new_search = it.type in ("persona", "persona_need") or it.for_whom not in (None, "self")
        if it.type != "followup" and not new_search and not other_scheme:
            return answer_about(conn, focus, msg, state["lang"])
        state["awaiting"] = None
        debug["left_ask_mode"] = True
    # A message that names a scheme is about THAT scheme only (never a comparison of the list).
    named = tools.named_in_list(conn, msg, state["list"]) if state["list"] else None
    if not named and (it.type in ("scheme_name", "followup", "empty") and it.scheme_query):
        found = tools.find_scheme_by_name(conn, it.scheme_query)
        debug["name_matches"] = found
        if found and len(found) > 1 and found[0]["score"] - found[1]["score"] < 0.1 and found[0]["score"] < 1:
            return [text(say(state, "Which scheme do you mean?", "Aap kaunsi scheme ki baat kar rahe ho?"), strong=True),
                    buttons([btn(f["name"], "details", f["slug"]) for f in found])]
        named = found[0]["slug"] if found else None
    if named:
        debug["named_scheme"] = named
        state["focus"] = named
        d = tools.get_scheme(conn, named)
        name_words = d["name"] + " " + (conn.execute("SELECT short_title FROM schemes WHERE slug=%s", (named,)).fetchone()[0] or "")
        if tools.only_a_name(msg, name_words):  # "PM Kisan kya hai" → show the scheme
            return [scheme_block(conn, named), scheme_actions(d, state)]
        return answer_about(conn, named, msg, state["lang"])  # "PMFBY benefits kya hai" → answer from it
    if it.type == "scheme_name":
        return [text(say(state, "I couldn't find a scheme with that name. Try its full name, or tell me what help you need.",
                         "Is naam ki koi scheme nahi mili. Poora naam likho, ya batao kis cheez ki madad chahiye."))]
    if it.type == "followup":
        if it.followup == "money":
            return compare_money(conn, state, msg)
        if it.followup == "chances":
            return where_to_check(conn, state)
        if it.followup == "dates":
            return dates_answer(conn, state)
        return refine(conn, state, it)
    if it.type == "empty":
        return [text(say(state, "Namaste! Tell me about yourself (“I am a farmer”), what you need (“loan without collateral”), "
                                "or ask about a scheme (“PM Kisan kya hai”).",
                         "Namaste! Apne baare mein batao (“main kisan hoon”), kya chahiye (“bina guarantee loan”), "
                         "ya kisi scheme ke baare mein poocho (“PM Kisan kya hai”)."))]

    # finding schemes
    new_person = it.for_whom not in (None, "self") and it.for_whom != state["for_whom"]
    state.update(intent=it.to_dict(), list=[], need=None, only=None, refines=[])  # a new search starts clean
    out = []
    if new_person:
        state["for_whom"], state["person"] = it.for_whom, {}
        out.append(text(say(state, f"This is for {who_label(it.for_whom)}, so I'll ask about them, not you.",
                            f"Ye {who_for(state, it.for_whom)} hai, isliye main unke baare mein poochunga, aapke nahi.")))
        if it.occupation and it.need and _speaker_job(msg):
            # "main machhuara hoon" is the speaker's job, not the son's: search only the need
            state["intent"].update(occupation=None, search_query=f"I need {it.need}", type="open")
            out.append(text(say(state, f"Your own job isn't used here, because the schemes are for {who_label(it.for_whom)}.",
                                f"Aapka apna kaam yahan use nahi hua, kyunki schemes {who_for(state, it.for_whom)} hain."), muted=True))
    elif it.for_whom == "self" and state["for_whom"] not in (None, "self"):
        state["for_whom"], state["person"] = "self", {}
    return out + next_step(conn, state)
