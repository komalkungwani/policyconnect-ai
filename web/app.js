// Chat page: sends text or button actions to /api/chat and renders the blocks it gets back.
// All text from the server goes in with textContent, or through md() which escapes it first.
const chat = document.getElementById("chat");
const form = document.getElementById("form");
const input = document.getElementById("input");
const debugBox = document.getElementById("debug");
const debugBody = document.getElementById("debugBody");
let sessionId = null;
let busy = false;

const AVATAR = '<svg width="20" height="13" viewBox="168 298 664 404" aria-hidden="true"><path fill="#2F3C46" d="M192 308h52q14 0 14 14v140Q336 525 415 455V322q0-14 14-14h52q14 0 14 14v356q0 14-14 14h-52q-14 0-14-14V527Q336 595 258 535v143q0 14-14 14h-52q-14 0-14-14V322q0-14 14-14zM523 680V415C523 352 590 308 672 308S822 352 822 415V680Q822 692 806 692H729Q713 692 713 680V513H755Q770 510 760 499L681 419Q672 410 663 419L584 499Q574 510 589 513H632V680Q632 692 616 692H539Q523 692 523 680Z"/></svg>';
const WHY = { "own state": "Your state", "for students": "For students", "for Female": "For women", "for Transgender": "For transgender people" };

function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k === "text") e.textContent = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null && v !== false) e.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k) e.append(k);
  return e;
}

function esc(s) { return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }

// Tiny Markdown: headings, bullets, numbered lists, bold, italics, tables, quotes. Escapes first.
function md(src) {
  const lines = esc(src).split(/\r?\n/);
  let html = "", list = null, table = [];
  const inline = s => s.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/(^|\W)\*(?!\s)(.+?)\*(?=\W|$)/g, "$1<em>$2</em>");
  const flushTable = () => {
    if (!table.length) return;
    html += "<table>" + table.filter(r => !/^\|?\s*-{2,}/.test(r)).map(r => "<tr>" + r.replace(/^\||\|$/g, "").split("|").map(c => `<td>${inline(c.trim())}</td>`).join("") + "</tr>").join("") + "</table>";
    table = [];
  };
  const close = () => { if (list) { html += `</${list}>`; list = null; } };
  for (let raw of lines) {
    const l = raw.trim();
    if (l.startsWith("|")) { close(); table.push(l); continue; }
    flushTable();
    let m;
    if ((m = l.match(/^#{1,6}\s+(.*)/))) { close(); html += `<h4>${inline(m[1])}</h4>`; }
    else if ((m = l.match(/^[-*•]\s+(.*)/))) { if (list !== "ul") { close(); html += "<ul>"; list = "ul"; } html += `<li>${inline(m[1])}</li>`; }
    else if ((m = l.match(/^\d+[.)]\s+(.*)/))) { if (list !== "ol") { close(); html += "<ol>"; list = "ol"; } html += `<li>${inline(m[1])}</li>`; }
    else if ((m = l.match(/^&gt;\s*(.*)/))) { close(); html += `<p><strong>${inline(m[1])}</strong></p>`; }
    else if (l) { close(); html += `<p>${inline(l)}</p>`; }
  }
  close(); flushTable();
  const d = el("div", { class: "md" }); d.innerHTML = html; return d;
}

function scroll() { window.scrollTo({ top: document.body.scrollHeight, behavior: "smooth" }); }

function addMe(text) { chat.append(el("div", { class: "me", text })); scroll(); }

function addBot(nodes) {
  const av = el("span", { class: "avatar", "aria-hidden": "true" }); av.innerHTML = AVATAR;
  const b = el("div", { class: "bot" }, av, el("div", { class: "bubble" }, nodes));
  chat.append(b); scroll(); return b;
}

// A tapped button disables its group and stays highlighted, like a chosen answer.
function actionButton(item, extraClass = "opt") {
  const b = el("button", { class: extraClass + (item.primary ? " primary" : ""), type: "button" });
  b.append(item.label);
  if (item.count !== undefined) b.append(" ", el("span", { class: "n", text: item.count }));
  b.addEventListener("click", () => {
    if (item.action === "link") { window.open(item.href || item.value, "_blank", "noopener"); return; }
    const group = b.closest(".row, .needs, .card-actions");
    if (group && !["details", "ask", "more", "extra", "link"].includes(item.action)) {
      group.querySelectorAll("button").forEach(x => x.disabled = true); b.disabled = false; b.classList.add("chosen");
    }
    send({ action: item.action, value: item.value }, item.label);
  });
  return b;
}

function chipsBlock(b) {
  const row = el("div", { class: "row" });
  for (const c of b.items) {
    const label = [el("span", { class: "k", text: c.label + ":" }), el("strong", { text: c.value })];
    if (c.field) row.append(el("button", { class: "chip", type: "button", title: "Tap to change", onclick: () => send({ action: "change", value: c.field }, `Change ${c.label.toLowerCase()}`) }, label));
    else row.append(el("span", { class: "chip order", title: "Only changes the order" }, label));
  }
  const hasOrder = b.items.some(c => !c.field);
  return [row, el("p", { class: "legend", text: L("Green: only schemes open to this person (tap to change).", "Green: sirf is vyakti ke liye khuli schemes (badalne ke liye tap karo).") + (hasOrder ? L(" Dashed: only changes the order.", " Dashed: sirf order badalta hai.") : "") })];
}

// Reply language for the page's own labels: the server says if the user writes Hinglish.
let HG = false;
const L = (en, hg) => (HG ? hg : en);

function card(c) {
  const tags = el("div", { class: "tags" },
    el("span", { class: "tag " + (c.state === "Central" ? "central" : "state"), text: c.state }),
    c.open ? el("span", { class: "tag open", text: "✓ " + c.open }) : null,
    c.why.map(w => el("span", { class: "tag", text: WHY[w] || (w.startsWith("for ") ? "For " + w.slice(4).toLowerCase() + (/(er|man|person|ist|or)$/i.test(w) ? "s" : "") : w) })));
  const actions = el("div", { class: "row card-actions" },
    actionButton({ label: L("Ask about this", "Iske baare mein poocho"), action: "ask", value: c.slug }),
    actionButton({ label: L("Details", "Details dekho"), action: "details", value: c.slug }),
    checkLink(c));
  return el("article", { class: "card" }, tags, el("h3", { text: c.name }), el("p", { text: c.summary }), actions);
}

// Eligibility is checked on myScheme, never in the chat: its official checker, else the scheme page.
function checkLink(c) {
  return c.check_url
    ? actionButton({ label: L("Check eligibility on myScheme ↗", "myScheme par eligibility check karo ↗"), action: "link", value: c.check_url, primary: true })
    : actionButton({ label: L("Read the rules on myScheme ↗", "myScheme par niyam padho ↗"), action: "link", value: c.url });
}

function detailBlock(d) {
  const sec = (title, body, open) => body ? el("details", { open }, el("summary", { text: title }), md(body)) : null;
  return el("div", { class: "detail" },
    el("div", { class: "tags" }, el("span", { class: "tag " + (d.state === "Central" ? "central" : "state"), text: d.state })),
    el("h2", { text: d.name }),
    d.brief ? el("p", { text: d.brief }) : null,
    sec("What you get", d.benefits, true), sec("Who can apply", d.eligibility, true), sec("Documents", d.documents, false),
    el("p", { class: "source" }, "“Who can apply” is the scheme's official text. Only the department decides eligibility. Official page: ",
      el("a", { href: d.url, target: "_blank", rel: "noopener", text: "myScheme" })));
}

function render(blocks) {
  const nodes = [];
  for (const b of blocks) {
    if (b.type === "text") {
      nodes.push(b.md ? md(b.text) : el("p", { class: b.strong ? "t-strong" : b.muted ? "muted" : "", text: b.text }));
      if (b.source) nodes.push(el("p", { class: "source", text: b.source }));
    } else if (b.type === "buttons") {
      nodes.push(el("div", { class: "row" }, b.items.map(i => actionButton(i))));
    } else if (b.type === "select") {
      const sel = el("select", { class: "opt", "aria-label": b.label }, el("option", { value: "", text: L(`Choose ${b.label.toLowerCase()}…`, `${b.label} chuno…`) }), b.options.map(o => el("option", { value: o, text: o })));
      const go = el("button", { class: "opt primary", type: "button", text: L("Next", "Aage") });
      go.addEventListener("click", () => { if (!sel.value) return sel.focus(); sel.disabled = go.disabled = true; send({ action: b.action, value: sel.value }, sel.value); });
      nodes.push(el("div", { class: "row" }, sel, go));
    } else if (b.type === "chips") {
      nodes.push(...chipsBlock(b));
    } else if (b.type === "needs") {
      const grid = el("div", { class: "needs" }, b.items.map(i => actionButton(i, "need")));
      grid.querySelectorAll(".need").forEach(n => { const t = n.firstChild; const l = el("span", { class: "l", text: t.textContent }); n.replaceChild(l, t); });
      grid.append(actionButton(b.all, "need all"));
      nodes.push(grid);
    } else if (b.type === "cards") {
      const box = el("div", { class: "cards" }, b.title ? el("h2", { text: b.title }) : null, b.items.map(card));
      if (b.more > 0) box.append(actionButton({ label: L(`Show ${Math.min(b.page || 5, b.more)} more (${b.more} left)`, `${Math.min(b.page || 5, b.more)} aur dikhao (${b.more} baaki)`), action: "more" }, "more"));
      if (b.extra > 0) box.append(actionButton({ label: L(`Also worth a look (${b.extra})`, `Ye bhi dekh lo (${b.extra})`), action: "extra" }, "more"));
      if (b.note) box.append(el("p", { class: "source", text: b.note }));
      nodes.push(box);
    } else if (b.type === "scheme") {
      nodes.push(detailBlock(b.detail));
    }
  }
  if (nodes.length) addBot(nodes);
}

function showDebug(d) {
  debugBody.replaceChildren(...[
    el("h3", { text: `Reply time: ${d.ms} ms` }),
    d.intent ? el("h3", { text: "Intent JSON" }) : null, d.intent ? el("pre", { text: JSON.stringify(d.intent, null, 2) }) : null,
    d.rerank ? el("h3", { text: `Cross-encoder rerank: ${d.rerank.scored} scored in ${d.rerank.ms} ms, ${d.rerank.kept} kept` }) : null,
    d.rerank ? el("pre", { text: Object.entries(d.rerank.scores).map(([s, v]) => `${v.toFixed(2)}  ${s}`).join("\n") }) : null,
    d.name_matches ? el("h3", { text: "Scheme name matches" }) : null, d.name_matches ? el("pre", { text: JSON.stringify(d.name_matches, null, 2) }) : null,
    el("h3", { text: "Chat state" }), el("pre", { text: JSON.stringify(d.state, null, 2) })].filter(Boolean));
}

async function send(payload, echo) {
  if (busy) return;
  busy = true;
  if (echo) addMe(echo);
  const wait = addBot([el("p", { class: "typing", text: payload.text ? "Reading your message…" : "One moment…" })]);
  try {
    const r = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ session_id: sessionId, ...payload }) });
    if (!r.ok) throw new Error(`server said ${r.status}`);
    const data = await r.json();
    sessionId = data.session_id;
    HG = !!data.hinglish;
    wait.remove();
    render(data.blocks);
    showDebug(data.debug);
  } catch (e) {
    wait.remove();
    addBot([el("p", { text: `Something went wrong (${e.message}). Is the server running?` })]);
  } finally { busy = false; input.focus(); }
}

form.addEventListener("submit", e => { e.preventDefault(); const t = input.value.trim(); if (!t) return; input.value = ""; send({ text: t }, t); });
document.querySelectorAll(".starter").forEach(b => b.addEventListener("click", () => send({ text: b.textContent }, b.textContent)));
document.getElementById("restart").addEventListener("click", () => { location.reload(); });
const dt = document.getElementById("debugToggle");
dt.addEventListener("click", () => { const on = debugBox.hidden; debugBox.hidden = !on; dt.setAttribute("aria-pressed", String(on)); });
