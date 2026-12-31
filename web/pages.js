// Home, entries, customers and vendors, items.
import { $, act, btn, day, dialog, dl, empty, get, h, icon, input, linkBtn, menu, money, month, more, note, own, post, round, shortMonth, toast, values } from "/ui.js";
import { accounting, form, goods, open, rateFinder, undo } from "/desk.js";

export const head = (title, sub, actions, back) => h("header", { cls: "head" }, h("div", {}, back && h("a", { cls: "back", href: `#/${back[0]}` }, icon("chevron-left"), back[1]), h("h1", {}, title), sub && h("p", {}, sub)), h("div", { cls: "actions" }, actions));
export const newBtn = () => btn("New entry", () => { open(); $("#say").focus(); }, { cls: "main only-small", ic: "plus" });
/* A table. cols: [label, class]; rows: {go, cells, cls} */
export function table(cols, rows, { cls = "", foot } = {}) {
  return h("div", { cls: "scroll" }, h("table", { cls }, h("thead", {}, h("tr", {}, cols.map(([t, c]) => h("th", { cls: c, scope: "col" }, t)))),
    h("tbody", {}, rows.map(r => h("tr", { cls: (r.go ? "go " : "") + (r.cls || ""), onclick: r.go && (e => e.target.closest("a,button,input") || (location.hash = `#/${r.go}`)) }, r.cells.map((c, i) => h("td", { cls: cols[i][1] }, c))))),
    foot && h("tfoot", {}, h("tr", {}, foot.map((c, i) => h("td", { cls: cols[i][1] }, c))))));
}

/* Keeps the filters in the address, so they are still there after an entry is confirmed or on the way back. */
export const keep = (path, f) => history.replaceState(null, "", `#/${path}?${new URLSearchParams(Object.entries(f).filter(([, v]) => v))}`);

// ---- home
export async function home(app) {
  const d = await get("home"), s = app.state, m = d.month, l = d.last_month;
  const against = (now, then, up) => {
    if (!then) return now ? "Nothing by this day last month" : "Nothing yet this month";
    const p = Math.round((now - then) / Math.abs(then) * 100);
    return h("span", { cls: "second", style: "font-size:12px" }, `${p > 0 ? "+" : p < 0 ? "−" : ""}${Math.abs(p)}% vs same days last month`);
  };
  const late = (x, who) => x.over_30 ? `${round(x.over_30)} late by over 30 days` : x.total ? "Nothing late by over 30 days" : who;
  const cash = d.money.reduce((a, x) => a + x.balance, 0);
  const stat = (label, value, small, href) => h("a", { href: `#/${href}` }, h("span", {}, label), h("strong", {}, round(value)), h("small", {}, small));
  const start = s.empty && h("div", { cls: "card", style: "margin-bottom:16px" }, empty("These books are empty", "Bring in what you have today, such as cash, dues and stock, or just type your first entry in the panel.", linkBtn("Enter opening balances", "#/opening", { cls: "main" })));
  return [head(month(s.today), `${s.company.name}, financial year ${d.fy}`, newBtn()), start,
    h("div", { cls: `card stats${[m.sales, d.receivables.total, d.payables.total, cash].some(x => round(x).length > 12) ? " long" : ""}` }, stat("Sales", m.sales, against(m.sales, l.sales), "reports/sales_register"), stat("Owed to you", d.receivables.total, late(d.receivables, "Nobody owes you"), "reports/receivables"),
      stat("You owe", d.payables.total, late(d.payables, "No unpaid bills"), "reports/payables"), stat("Cash and bank", cash, d.money.map(x => `${x.account} ${round(x.balance)}`).join(", "), "reports/cash_book")),
    chart(d.months, s.today),
    h("div", { cls: "row2" }, h("section", { cls: "card" }, h("h2", {}, "To look at"), todo(d)), h("section", { cls: "card" }, h("h2", {}, "Best customers this year"),
      d.top_customers.length ? h("ul", { cls: "list rank" }, d.top_customers.map(c => h("li", {}, h("div", {}, c.name, h("i", { style: `width:${Math.max(2, c.sales / d.top_customers[0].sales * 100)}%` })), h("span", { cls: "num" }, round(c.sales))))) : h("p", { cls: "muted", style: "padding:8px var(--pad) 20px" }, "Shows once you have sales"))),
    h("div", { cls: "row2" }, h("section", { cls: "card pad" }, h("h2", {}, "GST this month"), dl([["Charged on sales", h("span", { cls: "num" }, money(d.gst.output))], ["Paid on purchases", h("span", { cls: "num" }, money(d.gst.input))], [d.gst.net >= 0 ? "To pay, before CA's check" : "Left over, before CA's check", h("span", { cls: "num" }, money(Math.abs(d.gst.net)))]])),
      h("section", { cls: "card pad" }, h("h2", {}, "Turnover this year"), h("p", { cls: "num", style: "font-size:20px;line-height:28px" }, round(d.turnover)), h("p", { cls: "muted small" }, "Sales before GST, less returns")))];
}

function todo(d) {
  const rows = [
    d.no_backup ? [[h("span", { cls: "bad" }, d.no_backup), null, "settings"]] : [],
    d.due_dates.map(x => [h("div", {}, `${x.name} for ${x.covers}`, h("span", { cls: "sub" }, "Check for an extension on the GST portal")), h("span", { cls: "num" }, day(x.date)), "month"]),
    d.ca_to_confirm ? [[`${d.ca_to_confirm} GST rate${d.ca_to_confirm > 1 ? "s" : ""} waiting for your CA's yes`, null, "items?show=ca"]] : [],
    d.low_stock.length ? [[h("div", {}, d.low_stock.length === 1 ? `${d.low_stock[0].name} is out of stock` : `${d.low_stock.length} items are out of stock`, d.low_stock.length > 1 && h("span", { cls: "sub" }, d.low_stock.slice(0, 4).map(i => i.name).join(", ") + (d.low_stock.length > 4 ? " and more" : ""))), null, "items?show=low"]] : [],
  ].flat();
  return h("ul", { cls: "list" }, rows.map(([t, right, href]) => h("li", {}, h("a", { cls: "line", href: `#/${href}` }, t), right, h("span", { cls: "muted" }, icon("chevron-right")))));
}

/* Sales against purchases, 12 months. Two bars a month, one scale, the running month labelled. */
const svg = (tag, a, ...kids) => { const e = document.createElementNS("http://www.w3.org/2000/svg", tag); for (const k in a) e.setAttribute(k, a[k]); kids.flat().forEach(k => k != null && e.append(k)); return e; };
const short = p => { const r = p / 100; return r >= 1e7 ? `₹${+(r / 1e7).toFixed(1)} cr` : r >= 1e5 ? `₹${+(r / 1e5).toFixed(1)} lakh` : r >= 1000 ? `₹${+(r / 1000).toFixed(1)}K` : `₹${Math.round(r)}`; };
function chart(months, today) {
  const most = Math.max(...months.flatMap(x => [x.sales, x.purchases]), 0);
  const box = h("section", { cls: "card" });
  const bars = h("div", { cls: "seg" }), key = (cls, t) => h("span", {}, h("i", { style: `background:var(${cls})` }), t);
  const area = h("div", { cls: "chart" });
  const showChart = () => { area.replaceChildren(draw()); press(0); }, showTable = () => { area.replaceChildren(table([["Month", ""], ["Sales", "num r"], ["Purchases", "num r"], ["Expenses", "num r"]], [...months].reverse().map(x => ({ cells: [month(x.month + "-01"), money(x.sales), money(x.purchases), money(x.expenses)] })))); press(1); };
  const press = i => [...bars.children].forEach((b, n) => b.setAttribute("aria-pressed", n === i));
  bars.append(h("button", { type: "button", onclick: showChart }, "Chart"), h("button", { type: "button", onclick: showTable }, "Table"));
  box.append(h("div", { cls: "chart-head" }, h("div", {}, h("h2", { cls: "title" }, "Sales and purchases"), h("p", { cls: "muted small" }, "Last 12 months, before GST")), h("div", { cls: "actions", style: "gap:20px" }, h("div", { cls: "key" }, key("--fill", "Sales"), key("--quiet-bar", "Purchases")), bars)), area);

  function draw() {
    if (!most) return h("p", { cls: "muted", style: "padding:96px var(--pad);text-align:center" }, "The chart starts with your first sale or purchase");
    const W = area.clientWidth ? area.clientWidth - 32 : 640, H = 300, left = 72, bottom = 28, top = 24;
    const step = [1, 2, 2.5, 5, 10].map(n => n * 10 ** Math.floor(Math.log10(most / 4))).find(n => n * 4 >= most), steps = Math.ceil(most / step), peak = step * steps;
    const y = v => top + (H - top - bottom) * (1 - Math.max(0, v) / peak), band = (W - left) / 12, bar = Math.min(16, band / 2 - 4);
    const tip = h("div", { cls: "tip", hidden: true });
    const g = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "group", "aria-label": "Sales and purchases for each of the last 12 months" });
    for (let i = 0; i <= steps; i++) g.append(svg("line", { class: i ? "grid" : "base", x1: left, x2: W, y1: y(step * i), y2: y(step * i) }), svg("text", { x: left - 12, y: y(step * i) + 4, "text-anchor": "end" }, i ? short(step * i) : "0"));
    const col = (x, v, fill) => { if (v <= 0) return null; const t = y(v), b = y(0), r = Math.min(4, b - t); return svg("path", { d: `M${x} ${b}V${t + r}q0 ${-r} ${r} ${-r}h${bar - 2 * r}q${r} 0 ${r} ${r}V${b}z`, style: `fill:var(${fill})` }); };
    months.forEach((x, i) => {
      const cx = left + band * (i + .5), last = i === 11, name = month(x.month + "-01");
      g.append(...[col(cx - bar - 1, x.sales, "--fill"), col(cx + 1, x.purchases, "--quiet-bar"), svg("text", { x: cx, y: H - 6, "text-anchor": "middle", ...(last && { class: "on" }) }, band < 34 ? shortMonth(x.month + "-01")[0] : shortMonth(x.month + "-01"))].filter(Boolean));
      const hit = svg("rect", { class: "band", x: cx - band / 2, y: top - 8, width: band, height: H - top - bottom + 8, rx: 8, tabindex: 0, role: "img", "aria-label": `${name}: sales ${round(x.sales)}, purchases ${round(x.purchases)}` });
      const on = () => { tip.replaceChildren(h("b", {}, name), ...[["Sales", x.sales], ["Purchases", x.purchases], ["Expenses", x.expenses]].map(([k, v]) => h("div", {}, h("span", { cls: "second" }, k), h("span", { cls: "num" }, round(v))))); tip.hidden = false; const at = cx * (area.clientWidth - 32) / W + 16; tip.style.left = Math.min(area.clientWidth - 196, Math.max(8, at + (i > 7 ? -190 : 16))) + "px"; tip.style.top = "24px"; };
      const off = () => { tip.hidden = true; };
      hit.addEventListener("pointerenter", on); hit.addEventListener("pointerleave", off); hit.addEventListener("focus", on); hit.addEventListener("blur", off);
      g.append(hit);
    });
    return h("div", {}, g, tip);
  }
  showChart();
  requestAnimationFrame(() => most && bars.firstChild.getAttribute("aria-pressed") === "true" && showChart());  // again, now that the width is known
  new ResizeObserver(() => most && area.querySelector("svg.x,svg[role=group]") && Math.abs(area.querySelector("svg[role=group]").viewBox.baseVal.width - area.clientWidth + 32) > 8 && showChart()).observe(area);
  return box;
}

// ---- entries
const TYPES = [["", "All types"], ["sale", "Sales"], ["purchase", "Purchases"], ["receipt", "Money received"], ["payment", "Money paid"], ["expense", "Expenses"], ["journal", "Transfers"], ["salary", "Salaries"], ["credit_note", "Credit notes"], ["debit_note", "Debit notes"], ["reversal", "Reversals"], ["opening", "Opening balances"]];
export async function entries(app, [id], q) {
  if (id) return entry(app, id);
  const body = h("div", { cls: "card" });
  const f = { q: q.get("q") || "", type: q.get("type") || "", from: q.get("from") || "", to: q.get("to") || "", party: q.get("party") || "", item: q.get("item") || "" };
  const row = r => ({ go: `entries/${r.id}`, cls: r.undone ? "undone" : "", cells: [day(r.date), h("a", { href: `#/entries/${r.id}` }, r.number), h("span", {}, r.name || r.title, h("span", { cls: "sub" }, r.title + (r.undone ? ", undone" : ""))), h("span", { cls: "amount" }, "₹" + r.total)] });
  const cols = [["Date", "num"], ["Number", "num"], ["Name", ""], ["Total", "num r"]];
  let asked = 0;
  async function load() {
    const mine = ++asked, d = await get("entries", { ...f, q: f.q.replace("₹", "") }), any = Object.values(f).some(Boolean);
    if (mine !== asked) return;  // the filter was changed again while this one was on its way
    if (!d.rows.length) return body.replaceChildren(empty(any ? "Nothing matches" : "No entries yet", any ? "Try another word, amount or date" : "Type what happened in the panel, such as “Sold 5 kg almonds to Noor Stores at 700”"));
    const t = table(cols, d.rows.map(row), { cls: "folio" });
    body.replaceChildren(t);
    if (d.more) body.append(h("div", { style: "padding:12px var(--pad);border-top:1px solid var(--hair)" }, btn("Show more", async e => act(e.currentTarget, async () => {
      const next = await get("entries", { ...f, q: f.q.replace("₹", ""), before: `${d.rows.at(-1).date} ${d.rows.at(-1).id}` });
      d.rows.push(...next.rows);
      t.querySelector("tbody").append(...table(cols, next.rows.map(row)).querySelectorAll("tbody tr"));
      if (!next.more) body.lastChild.remove();
    }))));
  }
  let timer;
  const change = e => { f[e.target.name] = e.target.value; keep("entries", f); clearTimeout(timer); timer = setTimeout(() => load().catch(x => toast(x.message)), e.target.name === "q" ? 250 : 0); };
  await load();
  return [head("Entries", "Everything in the books. Nothing here can be changed or deleted, only corrected with a new entry", newBtn()),
    h("div", { cls: "bar", oninput: change }, h("div", { cls: "find grow" }, icon("search"), h("input", { type: "search", name: "q", value: f.q, placeholder: "Name, number, item or amount", "aria-label": "Search entries" })),
      h("select", { name: "type", "aria-label": "Type" }, TYPES.map(([v, t]) => h("option", { value: v, selected: v === f.type }, t))), h("span", { cls: "dates" }, h("input", { type: "date", name: "from", value: f.from, "aria-label": "From" }), h("span", { cls: "muted" }, "to"), h("input", { type: "date", name: "to", value: f.to, "aria-label": "To" }))), body];
}

async function entry(app, id) {
  const e = await get("entry", { id }), u = undo(e);
  const ask = () => dialog(u.title, h("div", { cls: "fields" }, h("p", { cls: "second" }, u.text), input({ name: "reason", label: "Reason" })), async v => { if (!v.reason) throw Error("Please give a reason"); await u.go(v.reason); }, "Continue");
  return [head(e.number, e.title + (e.undone ? ", undone" : ""), [e.printable && linkBtn("Open to print", own(`/invoice/${e.id}`), { target: "_blank", ic: "printer" }), e.picture && linkBtn("Bill picture", own(`/bill/${e.id}`), { target: "_blank", ic: "camera" }), e.slips && linkBtn("Wage slips", own(`/slips/${e.id}`), { target: "_blank", ic: "printer" }), e.can_reverse && btn(u.title, ask, { ic: "undo-2" })], ["entries", "Entries"]),
    h("div", { cls: "card pad" }, h("p", { style: "font-size:24px;line-height:32px;font-weight:500;margin-bottom:16px" }, "₹" + e.total), dl(e.rows), e.lines.length ? h("div", { style: "margin-top:20px" }, goods(e.lines, e.type !== "opening")) : null, h("div", { style: "margin-top:12px" }, accounting(e.entries))),
    e.linked.length ? h("div", { cls: "card" }, h("h2", {}, "Linked entries"), table([["Date", "num"], ["Number", "num"], ["Type", ""], ["Total", "num r"]], e.linked.map(x => ({ go: `entries/${x.id}`, cells: [day(x.date), h("a", { href: `#/entries/${x.id}` }, x.number), x.title, "₹" + x.total] })))) : null,
    e.sent.length ? h("div", { cls: "card pad" }, h("h2", {}, "In other programs"), dl(e.sent.map(([n, s, d]) => [n, STATUS[s] + (d ? `. ${d}` : "")]))) : null];
}
export const STATUS = { "": "Not sent yet", sending: "Not sure, check there", sent: "Recorded", refused: "Refused", unsure: "Not sure, check there", file: "Sent as a file" };

// ---- customers and vendors
export async function parties(app, [id], q) {
  if (id) return party(app, id);
  const { rows } = await get("parties"), body = h("div", { cls: "card" });
  const load = (word = "", who = "") => {
    const hit = rows.filter(r => r.name.toLowerCase().includes(word.toLowerCase()) || r.gstin.includes(word.toUpperCase()) && word).filter(r => !who || (who === "owes" ? r.owes > 0 : r.owed > 0));
    body.replaceChildren(hit.length ? table([["Name", ""], ["GSTIN", "num hide-s"], ["Last entry", "num hide-s"], ["They owe you", "num r"], ["You owe", "num r"]], hit.map(r => ({ go: `parties/${r.id}`, cells: [h("a", { href: `#/parties/${r.id}` }, r.name, h("span", { cls: "sub" }, r.state)), r.gstin || h("span", { cls: "muted" }, "Not registered"), day(r.last), r.owes < 0 ? h("span", {}, money(-r.owes), h("span", { cls: "sub" }, "Paid ahead")) : r.owes ? money(r.owes) : "", r.owed < 0 ? h("span", {}, money(-r.owed), h("span", { cls: "sub" }, "You paid ahead")) : r.owed ? money(r.owed) : ""] })))
      : empty(rows.length ? "Nobody matches" : "No names yet", rows.length ? "Try another part of the name" : "A name is saved the first time you use it in an entry"));
  };
  let word = q.get("q") || "", who = q.get("show") || "";
  load(word, who);
  const seg = h("div", { cls: "seg", role: "group", "aria-label": "Show" }, [["", "All"], ["owes", "Owe you"], ["owed", "You owe"]].map(([v, t]) => h("button", { type: "button", "aria-pressed": String(v === who), onclick: e => { who = v; [...seg.children].forEach(b => b.setAttribute("aria-pressed", b === e.currentTarget)); keep("parties", { q: word, show: who }); load(word, who); } }, t)));
  return [head("Customers and vendors", `${rows.length} name${rows.length === 1 ? "" : "s"}`, newBtn()), h("div", { cls: "bar" }, h("div", { cls: "find grow" }, icon("search"), h("input", { type: "search", placeholder: "Name or GSTIN", "aria-label": "Search names", value: word, oninput: e => { word = e.target.value.trim(); keep("parties", { q: word, show: who }); load(word, who); } })), seg), body];
}

async function party(app, id) {
  const d = await get("party", { id }), p = d.party, net = d.owes - d.owed;
  const change = () => dialog("Edit details", h("div", { cls: "fields" }, h("p", { cls: "second" }, "Entries already made keep the details they were made with."), [{ name: "name", label: "Name", value: p.name }, { name: "gstin", label: "GSTIN", value: p.gstin, required: false }, { name: "address", label: "Address", value: p.address, required: false },
    { name: "state_code", label: "State", value: p.state_code, options: app.state.states }, { name: "days", label: "Days to pay", value: d.terms ?? "", required: false }].map(f => input(f))),
    async ({ days, ...v }) => { try { await post("party", { id: p.id, changes: v }); if (days !== String(d.terms ?? "")) await post("terms", { id: p.id, days }); } finally { await app.refresh(); } toast("Saved"); });
  const from = app.state.fy_start, bills = kind => d.open.filter(b => b[0] === kind);
  const due = (kind, title) => bills(kind).length ? h("div", { cls: "card" }, h("h2", {}, title), table([["Bill", ""], ["Date", "num"], ["Age", "num"], ["Left to pay", "num r"]], bills(kind).map(b => ({ cells: [b[1], day(b[2]), `${b[4]} day${b[4] === 1 ? "" : "s"}`, money(b[3])] })))) : null;
  return [head(p.name, p.gstin ? `GSTIN ${p.gstin}` : "Not registered under GST", [linkBtn("Statement", own(`/statement/${p.id}?from=${from}&to=${app.state.today}`), { target: "_blank", ic: "printer" }), btn("Edit details", change, { ic: "pencil" }),
    btn(net < 0 ? "Pay" : "Receive", () => form(net < 0 ? "payment" : "receipt", { party: p.name, amount: net ? (Math.abs(net) / 100).toFixed(2) : "" }), { cls: "main" })], ["parties", "Customers and vendors"]),
    h("div", { cls: "card pad" }, h("p", { cls: "second small" }, net > 0 ? "Owes you" : net < 0 ? "You owe" : "Nothing due"), h("p", { style: "font-size:24px;line-height:32px;font-weight:500;margin-bottom:16px" }, money(Math.abs(net))), dl([["Address", p.address || "None saved"], ["State", d.state], ["Days to pay", d.terms == null ? "Not set" : d.terms]])),
    due("sale", "Unpaid invoices"), due("purchase", "Unpaid bills"),
    h("div", { cls: "card" }, h("h2", {}, "Account"), d.ledger.length ? table([["Date", "num"], ["Number", "num"], ["Type", ""], ["They owe +, you owe −", "num r"], ["Balance", "num r"]], d.ledger.map(r => ({ go: `entries/${r.id}`, cells: [day(r.date), h("a", { href: `#/entries/${r.id}` }, r.number), r.title + (r.bill_no ? `, bill ${r.bill_no}` : ""), money(r.amount), money(r.balance)] })), { cls: "folio" }) : empty("No entries yet", ""))];
}

// ---- items
export async function items(app, [id], q) {
  if (id) return item(app, id);
  const { rows } = await get("items"), body = h("div", { cls: "card" });
  let word = q.get("q") || "", show = q.get("show") || "";
  const load = () => {
    const hit = rows.filter(r => r.name.toLowerCase().includes(word) || word && r.hsn.startsWith(word)).filter(r => !show || (show === "low" ? r.low : r.hsn && !r.ca));
    body.replaceChildren(hit.length ? table([["Item", ""], ["In stock", "num r"], ["Value at cost", "num r hide-s"], ["HSN", "num hide-s"], ["GST", "num r"], ["CA", ""]], hit.map(r => ({ go: `items/${r.id}`, cells: [h("a", { href: `#/items/${r.id}` }, r.name), r.service ? h("span", { cls: "muted" }, "Service") : h("span", { cls: r.low ? "bad" : "" }, `${r.stock} ${r.unit}`), r.service ? "" : money(r.value), r.hsn, r.rate && `${r.rate}%`, r.hsn && h("span", { cls: "tag " + (r.ca ? "good" : "warn") }, r.ca ? "Confirmed" : "To confirm")] })))
      : empty(rows.length ? "Nothing matches" : "No items yet", rows.length ? "Try another part of the name" : "An item is saved the first time you use it. You can also bring in the stock you have today", !rows.length && linkBtn("Enter opening stock", "#/opening")));
  };
  load();
  const seg = h("div", { cls: "seg", role: "group", "aria-label": "Show" }, [["", "All"], ["low", "Out of stock"], ["ca", "CA to confirm"]].map(([v, t]) => h("button", { type: "button", "aria-pressed": String(v === show), onclick: e => { show = v; [...seg.children].forEach(b => b.setAttribute("aria-pressed", b === e.currentTarget)); keep("items", { q: word, show }); load(); } }, t)));
  return [head("Items", `${rows.length} item${rows.length === 1 ? "" : "s"}, stock worth ${round(rows.reduce((a, r) => a + r.value, 0))} at average cost`, [linkBtn("Opening balances", "#/opening"), newBtn()]), h("div", { cls: "bar" }, h("div", { cls: "find grow" }, icon("search"), h("input", { type: "search", placeholder: "Item or HSN", "aria-label": "Search items", value: word, oninput: e => { word = e.target.value.trim().toLowerCase(); keep("items", { q: word, show }); load(); } })), seg), body];
}

async function item(app, id) {
  const d = await get("item", { id }), i = d.item, t = d.tax[0];
  const tax = () => {
    const f = h("div", { cls: "fields" }, h("p", { cls: "second" }, "The new rate counts from the date you give. Older invoices never change."), h("div", { cls: "fields two" }, input({ name: "hsn", label: "HSN or SAC", value: t?.hsn }), input({ name: "rate", label: "GST rate, total %", value: t?.rate })), input({ name: "from", label: "From", value: app.state.today }),
      rateFinder(i.name, (hsn, rate) => { if (hsn) $("[name=hsn]", f).value = hsn; $("[name=rate]", f).value = rate; }));
    dialog("Change HSN or GST rate", f, async v => { await post("tax", { item: i.id, ...v }); await app.refresh(); toast("Saved. Ask your CA to confirm it"); });
  };
  const ok = () => dialog("Your CA confirmed this rate", h("div", { cls: "fields" }, h("p", { cls: "second" }, `${i.name}: HSN ${t.hsn} at ${t.rate}%`), input({ name: "note", label: "Who confirmed it, and when" })), async v => { if (!v.note) throw Error("Please write who confirmed it"); await post("ca_ok", { item: i.id, note: v.note }); await app.refresh(); }, "Record");
  return [head(i.name, `Kept in ${i.unit}`, [btn("Change HSN or GST rate", tax, { ic: "pencil" }), t && !t.ca_note && btn("CA confirmed", ok, { cls: "main" })], ["items", "Items"]),
    h("div", { cls: "card stats three" }, [["In stock", `${d.stock} ${i.unit}`, ""], ["Average cost", d.cost == null ? "None yet" : money(d.cost), d.cost == null ? "" : `per ${i.unit}`], ["Value at cost", money(d.value), ""]].map(([a, b, c]) => h("div", {}, h("span", {}, a), h("strong", {}, b), h("small", {}, c)))),
    h("div", { cls: "card" }, h("h2", {}, "HSN and GST rate"), d.tax.length ? table([["From", "num"], ["HSN", "num"], ["GST", "num r"], ["CA", ""]], d.tax.map(x => ({ cells: [x.from_date < "2017-07-02" ? "The start" : day(x.from_date), x.hsn, `${x.rate}%`, x.ca_note || h("span", { cls: "tag warn" }, "To confirm")] }))) : empty("No HSN or rate yet", "The app asks for them before the first invoice")),
    h("div", { cls: "card" }, h("h2", {}, "Movements"), d.moves.length ? table([["Date", "num"], ["Number", "num"], ["Name", ""], ["Quantity", "num r"], ["Price", "num r"]], d.moves.map(m => ({ go: `entries/${m.id}`, cells: [day(m.date), h("a", { href: `#/entries/${m.id}` }, m.number), h("span", {}, m.name || m.title, m.name && h("span", { cls: "sub" }, m.title)), `${m.qty > 0 ? "+" : ""}${m.qty} ${i.unit}`.replace("-", "−"), "₹" + m.price] })), { cls: "folio" }) : empty("No movements yet", ""))];
}
