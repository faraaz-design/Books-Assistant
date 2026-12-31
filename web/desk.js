// The panel on the right: type what happened, answer what is missing, check the preview, confirm.
import { $, act, add, btn, day, dl, get, h, icon, input, linkBtn, menu, more, note, own, post, rupee, toast, values } from "/ui.js";

let state = {}, changed = () => {};
const slips = new Map();
const thread = () => $("#thread");
const TRIES = ["Sold 10 kg almonds to Noor Stores, Lal Chowk, Srinagar at 700 per kg plus GST", "Received 5000 from Noor Stores by UPI", "Bought 50 kg walnuts from Dar Traders at 450, bill no 112", "Spent 300 on tea, cash"];
const FORMS = [["receipt-indian-rupee", "Sale invoice", "sale"], ["shopping-cart", "Purchase bill", "purchase"], ["arrow-down-left", "Money received", "receipt"], ["arrow-up-right", "Money paid", "payment"], ["wallet", "Expense", "expense"], ["arrow-left-right", "Transfer between accounts", "journal"]];

export function start(s, onchange) {
  state = s;
  changed = onchange;
  $("#composer").addEventListener("submit", e => { e.preventDefault(); say(); });
  const box = $("#say");
  box.addEventListener("input", grow);
  box.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); say(); } });
  $("#form-menu").addEventListener("click", e => formMenu(e.target));
  $("#scan-bill").addEventListener("click", () => { location.hash = "#/scan"; $("#desk").classList.remove("on"); });
  $("#desk-close").addEventListener("click", close);
  s.open.forEach(c => { said(c.message); show(c, true); });
  if (!s.open.length) hello();
}
export const update = s => { state = s; };
export function reset(s) { state = s; slips.clear(); thread().replaceChildren(); s.open.forEach(c => { said(c.message); show(c, true); }); if (!s.open.length) hello(); }
export function open() { $("#desk").classList.add("on"); }
export function close() {
  const d = $("#desk");
  if (d.classList.contains("on") && getComputedStyle(d).position === "fixed") ($("main .only-small") || $("#main")).focus();  // on a wide screen the panel is always there
  d.classList.remove("on");
}
export function formMenu(at) {
  menu(at, [...FORMS.map(([i, t, k]) => [i, t, () => form(k)]), null, ["scale", "Opening balances", () => { location.hash = "#/opening"; $("#desk").classList.remove("on"); }]]);
}

function grow() { const b = $("#say"); b.style.height = "auto"; b.style.height = b.scrollHeight + "px"; }
function hello() {
  thread().append(h("div", { cls: "tries", id: "tries" }, state.recent.length ? h("div", { cls: "last" }, h("p", { cls: "muted small", style: "padding:0 12px 4px" }, "Latest in the books"), state.recent.map(r => h("a", { href: `#/entries/${r.id}`, cls: "posted" }, h("span", {}, r.name || r.title), h("span", { cls: "num" }, "₹" + r.total), h("span", { cls: "sub" }, `${r.title}, ${day(r.date)}`)))) : null, h("p", { cls: "second", style: "padding:0 12px 8px" }, "Type it the way you would say it, in English or Hinglish. You check every entry before it goes in the books."),
    TRIES.map(t => h("button", { type: "button", onclick: () => { $("#say").value = t; grow(); $("#say").focus(); } }, t))));
}
function said(text) { $("#tries")?.remove(); thread().append(h("p", { cls: "said" }, text)); }
function put(el) { $("#tries")?.remove(); el.classList.add("in"); thread().append(el); bottom(); }
function bottom() { const t = thread(); t.scrollTop = t.scrollHeight; }

async function say(kind = "", again) {
  const box = $("#say"), text = again || box.value.trim();
  if (!text || $("#send").disabled) return;
  if (!again) { said(text); box.value = ""; grow(); }
  const wait = h("p", { cls: "wait", role: "status" }, h("i"), "Reading");
  const slow = setTimeout(() => { wait.lastChild.textContent = "Still reading. The first message after starting takes longer."; }, 8000);
  put(wait);
  $("#send").disabled = true;
  try {
    const r = await post("chat", { message: text, kind });
    wait.remove();
    if (r.card) show(r.card);
    if (r.report) report(r.report);
    if (r.choose) choose(r.choose);
  } catch (e) {
    wait.remove();
    put(h("div", { cls: "slip" }, note(e.message, true), h("div", { cls: "buttons" }, btn("Try again", ev => { ev.target.closest(".slip").remove(); say(kind, text); }), btn("Fill in a form", ev => formMenu(ev.target)))));
  } finally {
    clearTimeout(slow);
    $("#send").disabled = false;
    if (matchMedia("(pointer:fine)").matches && !thread().contains(document.activeElement)) box.focus();
  }
}

function choose(c) {
  const el = h("div", { cls: "slip" }, h("p", { cls: "ask" }, c.text), h("div", { cls: "choices" }, c.choices.map(([k, t]) => btn(t, () => { el.remove(); say(k, c.message); }))));
  put(el);
}

function report(r) {
  put(h("div", { cls: "slip" }, h("p", { cls: "ask" }, r.text), r.rows.length ? h("ul", { cls: "goods" }, r.rows.slice(0, 12).map(([a, b]) => h("li", {}, h("span", {}, a), h("span", { cls: "num" }, b)))) : null,
    r.rows.length > 12 && h("p", { cls: "muted small" }, `And ${r.rows.length - 12} more`),
    r.lookup && rateFinder(r.lookup), r.go && h("div", { cls: "buttons" }, linkBtn("Open the full page", `#/${r.go}`, { onclick: () => $("#desk").classList.remove("on") }))));
}

/* Shows one entry. A card for the same entry replaces the old one, in place. */
export function show(card, quiet) {
  const old = slips.get(card.draft), el = slip(card);
  slips.set(card.draft, el);
  if (old?.isConnected) { old.replaceWith(el); el.classList.add("in"); } else { put(el); if (quiet) el.classList.remove("in"); }
  if (!quiet) {
    open();
    el.scrollIntoView({ block: "nearest" });
    const focus = () => (el.querySelector("input:not([type=checkbox]),select") || el.querySelector(".btn:not(:disabled)") || $("#say")).focus({ preventScroll: true });
    focus();
    $("dialog[open]")?.addEventListener("close", focus);  // a return starts in a dialog, which holds the focus until it closes
    if (card.posted && card.kind === "opening") $("#main [data-part]")?.closest("form").reset();  // these rows are in the books now
    if (card.posted && card.kind === "salary") $(`#main form[data-draft="${card.draft}"]`)?.reset();
    if (card.posted || card.status === "cancelled") changed();
  }
}

function slip(card) {
  if (card.status === "cancelled") return h("p", { cls: "muted small" }, "Cancelled. No entry was made. New names and items stay on your lists.");
  if (card.posted) return posted(card);
  return card.question ? ask(card) : preview(card);
}

/* The kind was read from the words. If it was read wrong, one press asks for the right one and starts the entry again. */
function readAs(card) {
  const kind = FORMS.find(f => f[2] === card.kind);
  if (!kind || !card.message || /^(Typed: |Bill read from )/.test(card.message)) return null;
  const line = h("p", { cls: "muted small" }, `Read as ${kind[1].toLowerCase()} · `, h("button", { type: "button", cls: "link small", onclick: e => act(e.currentTarget, async () => {
    await post("cancel", { draft: card.draft });
    line.closest(".slip").remove();
    choose({ text: "What kind of entry is it?", message: card.message, choices: FORMS.map(([, t, k]) => [k, t]) });
    thread().lastChild.querySelector("button").focus();
  }) }, "Change"));
  return line;
}

const send = (path, card, body, err) => el => act(el, async () => show((await post(path, { draft: card.draft, ...body() })).card), err);

function ask(card) {
  const q = card.question, err = h("p", { cls: "err", role: "alert" });
  const el = h("div", { cls: "slip" }, readAs(card), h("p", { cls: "ask" }, q.text));
  if (q.choices.length) el.append(h("div", { cls: "choices" }, q.choices.map(([v, t]) => btn(t, e => send("answer", card, () => ({ ask: q.ask, choice: v }), err)(e.currentTarget)))));
  if (q.fields.length) {
    const ok = h("button", { cls: "btn main" }, "Continue");
    const f = h("form", { cls: "fields" + (q.fields.length > 2 ? " two" : ""), onsubmit: e => { e.preventDefault(); send("answer", card, () => ({ ask: q.ask, fields: values(f) }), err)(ok); } },
      q.fields.map(x => input({ ...x, cls: q.fields.length > 2 && ["name", "address"].includes(x.name) ? "wide" : "" }, state)));
    if (q.fields.some(x => x.name === "hsn")) f.append(h("div", { cls: "wide" }, rateFinder(q.fields.find(x => x.name === "name")?.value || q.text.split(" has no HSN")[0], (hsn, rate) => { if (hsn) f.elements.hsn.value = hsn; f.elements.rate.value = rate; f.elements.hsn.focus(); })));
    f.append(h("div", { cls: "buttons wide" }, ok, btn("Cancel entry", e => send("cancel", card, () => ({}), err)(e.currentTarget))));
    el.append(f);
  } else if (!q.choices.some(c => c[0] === "cancel")) el.append(h("div", {}, h("button", { type: "button", cls: "link small", onclick: e => send("cancel", card, () => ({}), err)(e.currentTarget) }, "Cancel entry")));
  add(el, err);
  return el;
}

/* The official rate table. It only ever suggests: the user picks a row and the CA confirms it. */
export function rateFinder(words, use) {
  const out = h("div", { cls: "notes" }), box = h("input", { value: words, "aria-label": "Goods or HSN", type: "search" });
  const look = async () => {
    if (!box.value.trim()) return;
    try {
      const r = await get("rates", { q: box.value });
      out.replaceChildren(...add(h("div"), [r.note && note(r.note), r.rows.length ? h("ul", { cls: "goods" }, r.rows.slice(0, 8).map(x => h("li", {}, h("span", {}, x.part && [h("b", {}, x.part), h("br")], x.text), h("span", { cls: "num" }, x.rate === "0" ? "Exempt" : `${x.rate}%`),
        h("small", {}, `HSN ${x.hsn} · `, h("a", { href: x.link, target: "_blank", rel: "noreferrer" }, `${x.notification}, ${x.serial}`), use && [" · ", h("button", { type: "button", cls: "link", style: "padding:0", onclick: () => use(code(x.hsn), x.rate) }, "Use this")])))) : h("p", { cls: "muted small" }, "Nothing found. Try the plain name of the goods, or an HSN."),
        h("p", { cls: "muted small" }, `Official table read on ${r.made}. Your CA should confirm the choice.`)]).childNodes);
    } catch (e) { out.replaceChildren(note(e.message, true)); }
  };
  box.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); look(); } });
  const d = more("Find the HSN and GST rate", h("div", { cls: "notes", style: "padding-top:8px" }, h("div", { cls: "find" }, icon("search"), box), out));
  d.addEventListener("toggle", () => { if (d.open && !out.firstChild) look(); });
  return d;
}
const code = text => { const all = text.replace(/[[(][^\])]*[\])]/g, "").match(/\d{4}(?:\s?\d\d){0,2}/g) || []; return new Set(all).size === 1 ? all[0].replace(/\s/g, "") : ""; };

export const goods = (lines, taxed = true) => h("ul", { cls: "goods" }, lines.map(([name, hsn, qty, price, rate, value]) => h("li", {}, h("span", {}, name), h("span", { cls: "num" }, "₹" + value), h("small", {}, [`${qty} at ₹${price}`, hsn && `HSN ${hsn}`, taxed && `GST ${rate}`].filter(Boolean).join(" · ")))));
export const accounting = entries => more("Accounting entry", h("table", { cls: "small" }, h("thead", {}, h("tr", {}, h("th", { style: "padding-left:0" }, "Account"), h("th", { cls: "r" }, "Debit"), h("th", { cls: "r", style: "padding-right:0" }, "Credit"))),
  h("tbody", {}, entries.map(([a, d, c]) => h("tr", {}, h("td", { style: "padding-left:0" }, a), h("td", { cls: "num r" }, d), h("td", { cls: "num r", style: "padding-right:0" }, c))))));

function preview(card) {
  const p = card.preview, err = h("p", { cls: "err", role: "alert" });
  const el = h("div", { cls: "slip" }, h("div", { cls: "total" }, h("b", {}, p.title), h("strong", { cls: "num" }, "₹" + p.total)), dl(p.rows.filter(r => r[0] !== "Type")), p.lines.length ? goods(p.lines, card.kind !== "opening") : null, p.people?.length ? h("ul", { cls: "goods" }, p.people.map(([n, how, net]) => h("li", {}, h("span", {}, n), h("span", { cls: "num" }, "₹" + net), h("small", {}, how)))) : null,
    p.blocked.length || p.warnings.length ? h("div", { cls: "notes" }, p.blocked.map(t => note(t, true)), p.warnings.map(t => note(t))) : null, accounting(p.entries), readAs(card), err);
  const ok = btn("Confirm", e => ok.ariaDisabled !== "true" && send("confirm", card, () => ({ hash: p.hash }), err)(e.currentTarget), { cls: "main", disabled: p.blocked.length > 0 });
  ok.ariaDisabled = "true";  // the Enter or click that opened the preview must not also confirm it, and nor must a key held down
  setTimeout(() => { ok.ariaDisabled = null; }, 600);
  ok.addEventListener("keydown", e => { if (e.repeat) e.preventDefault(); });
  el.append(h("div", { cls: "buttons" }, ok, btn(card.kind === "reverse" && p.lines.length ? "Change quantity" : "Edit", () => { el.replaceChildren(...edit(card, el).childNodes); el.querySelector("input,select").focus(); }, { ic: "pencil" }),
    btn("Cancel", e => send("cancel", card, () => ({}), err)(e.currentTarget))));
  return el;
}

function edit(card, el) {
  const err = h("p", { cls: "err", role: "alert" }), ok = h("button", { cls: "btn main" }, "Update");
  const groups = new Map();
  for (const x of card.preview.edits) groups.set(x.group, [...(groups.get(x.group) || []), x]);
  const wide = /^(party|item|address|ship_to|note|back|gst_mode)/;
  return h("div", {}, h("form", { onsubmit: e => { e.preventDefault(); send("edit", card, () => ({ changes: values(e.target) }), err)(ok); } },
    [...groups].map(([g, fields], i) => h("div", { style: i ? "margin-top:16px" : "" }, h("p", { cls: g ? "second small" : "ask", style: "margin-bottom:8px" }, g || `Edit ${card.preview.title.toLowerCase()}`), h("div", { cls: "fields two" }, fields.map(x => input({ ...x, cls: wide.test(x.name) ? "wide" : "" }, state))))),
    err, h("div", { cls: "buttons", style: "margin-top:16px" }, ok, btn("Back", () => { const s = slip(card); slips.set(card.draft, s); el.replaceWith(s); s.querySelector(".btn:not(:disabled)").focus(); }))));
}

function posted(card) {
  const p = card.posted, err = h("p", { cls: "err", role: "alert" });
  return h("div", { cls: "slip done posted" }, h("div", { cls: "total" }, h("b", {}, p.number), h("strong", { cls: "num" }, "₹" + p.total)), h("p", { cls: "second" }, `${p.title} saved in the books`),
    h("div", { cls: "buttons" }, p.is_invoice && linkBtn("Open to print", own(`/invoice/${p.id}`), { target: "_blank", ic: "printer" }), linkBtn("See entry", `#/entries/${p.id}`)),
    card.offers.length ? h("div", { cls: "notes" }, h("p", { cls: "second small" }, "Remember this for next time?"), card.offers.map(([i, t]) => h("div", { style: "display:flex;gap:8px;align-items:center" }, h("span", { style: "flex:1", cls: "small" }, t), btn("Remember", e => send("remember", card, () => ({ index: i }), err)(e.currentTarget))))) : null, err);
}

/* The same entry without the AI: typed into boxes, then the same questions and preview. */
export function form(kind, preset = {}) {
  open();
  const goodsKind = kind === "sale" || kind === "purchase", title = FORMS.find(f => f[2] === kind)[1];
  const err = h("p", { cls: "err", role: "alert" }), ok = h("button", { cls: "btn main" }, "Check entry");
  const money = state.money.map(a => [a, a]), all = [["", "Choose"], ...money, ...state.other.map(a => [a, a])];
  const f = (name, label, more = {}) => input({ name, label, value: preset[name] ?? "", ...more }, state);
  const rows = h("div", { cls: "fields" });
  const row = () => h("div", { cls: "goods-row" }, input({ name: "item", label: "Item", suggest: "items", cls: "wide" }, state), input({ name: "qty", label: "Quantity" }), input({ name: "unit", label: "Unit", options: [["", "As saved"], ...state.units.map(u => [u, u])] }), input({ name: "price", label: "Price of one" }));
  if (goodsKind) rows.append(row());
  const body = goodsKind ? [f("party", kind === "sale" ? "Customer" : "Vendor", { suggest: "parties", cls: "wide" }), f("date", kind === "sale" ? "Date" : "Bill date", { value: preset.date || state.today }), kind === "purchase" ? f("bill_no", "Bill number") : f("discount", "Discount %", { required: false }),
    h("div", { cls: "wide" }, rows), h("div", { cls: "wide" }, h("button", { type: "button", cls: "link small", onclick: () => { rows.append(row()); rows.lastChild.querySelector("input").focus(); } }, "Add another item")),
    f("gst_mode", "GST", { cls: "wide", options: [["", "Choose"], ["extra", "Added on top of the price"], ["included", "Already in the price"], ...(kind === "purchase" ? [["none", "No GST on this bill"]] : [])] })]
    : kind === "journal" ? [f("credit", "From", { options: all }), f("debit", "To", { options: all }), f("amount", "Amount"), f("date", "Date", { value: preset.date || state.today }), f("note", "Note", { required: false, cls: "wide" })]
      : kind === "expense" ? [f("amount", "Amount"), f("date", "Date", { value: preset.date || state.today }), f("category", "Category", { options: [["", "Choose"], ...state.categories.map(c => [c, c])] }), f("account", "Paid from", { options: [["", "Choose"], ...money] }), f("note", "Note", { required: false, cls: "wide" })]
        : [f("party", kind === "receipt" ? "From" : "To", { suggest: "parties", cls: "wide" }), f("amount", "Amount"), f("date", "Date", { value: preset.date || state.today }), f("account", kind === "receipt" ? "Into" : "Paid from", { options: [["", "Choose"], ...money] }), f("note", "Note", { required: false })];
  const el = h("div", { cls: "slip" }, h("p", { cls: "ask" }, title), h("form", { cls: "fields two", onsubmit: e => {
    e.preventDefault();
    act(ok, async () => {
      const v = values(e.target);
      const items = [...rows.children].map(r => Object.fromEntries([...r.querySelectorAll("input,select")].map(i => [i.name === "item" ? "name" : i.name, i.value.trim()]))).filter(i => i.name || i.qty || i.price).map(i => ({ ...i, price_unit: i.unit }));
      const card = (await post("new", { fields: { ...v, intent: kind, items, bank_row: preset.bank_row, file: preset.file, purpose: preset.purpose } })).card;
      el.remove();
      show(card);
    }, err);
  } }, body, h("div", { cls: "wide" }, err), h("div", { cls: "buttons wide" }, ok, btn("Close", () => { el.remove(); if (!thread().children.length) hello(); }))));
  put(el);
  el.querySelector("input,select").focus();
}

export function undo(entry) {
  const goodsKind = entry.type === "sale" || entry.type === "purchase";
  return { title: goodsKind ? "Return or undo" : "Undo this entry", text: goodsKind ? "The original stays in the books. You choose how much comes back, all of it or a part, and a " + (entry.type === "sale" ? "credit" : "debit") + " note is made." : "The original stays in the books and an opposite entry is added.",
    go: async reason => { const r = await post("reverse", { voucher: entry.id, reason }); said(`${goodsKind ? "Return" : "Undo"} ${entry.number}: ${reason}`); show(r.card); toast("Check it in the panel, then confirm"); } };
}
export { rupee };
