// Opening balances, reports, month-end, transfers, rules, settings, log.
import { $, act, btn, day, dialog, dl, download, empty, get, h, icon, input, lastDay, linkBtn, month as monthName, monthsBack, more, note, post, toast, values } from "/ui.js";
import { show } from "/desk.js";
import { head, keep, STATUS, table } from "/pages.js";

const seg = (items, now, pick, label) => {
  const el = h("div", { cls: "seg", role: "group", "aria-label": label }, items.map(([v, t]) => h("button", { type: "button", "aria-pressed": String(v === now), onclick: () => { [...el.children].forEach((b, i) => b.setAttribute("aria-pressed", String(items[i][0] === v))); pick(v); } }, t)));
  return el;
};
const file = (label, href, cls = "") => linkBtn(label, href, { ic: "download", cls, onclick: e => { e.preventDefault(); act(e.currentTarget, () => download(href)); } });

// ---- opening balances
export async function opening(app) {
  const s = app.state, err = h("p", { cls: "err", role: "alert", style: "padding:0 var(--pad) 16px" }), ok = h("button", { cls: "btn main" }, "Check opening balances");
  const parts = {
    money: { title: "Cash, bank and other accounts", about: "What each account holds on the day. For a loan, what is still left to repay. An overdrawn bank account gets a minus in front", cols: [["account", "Account", s.money.concat(s.other)], ["amount", "Amount"]], start: s.money.map(a => ({ account: a })) },
    parties: { title: "Customers and vendors", about: "Only names with something due", cols: [["name", "Name", null, "parties"], ["owes_me", "Owes you"], ["i_owe", "You owe"], ["gstin", "GSTIN"], ["address", "Address"]], start: [{}, {}] },
    items: { title: "Stock", about: "What is on the shelf, at the price you paid before GST", cols: [["name", "Item", null, "items"], ["qty", "Quantity"], ["unit", "Unit", ["", ...s.units]], ["cost", "Cost of one"], ["hsn", "HSN"], ["rate", "GST %"]], start: [{}, {}] },
  };
  const section = (key, p) => {
    const body = h("tbody");
    const row = (v = {}) => h("tr", {}, p.cols.map(([name, label, options, suggest]) => h("td", { style: "padding-top:6px;padding-bottom:6px" }, options ? h("select", { name, "aria-label": label, style: `width:${name === "unit" ? 104 : 200}px` }, options.map(o => h("option", { value: o, selected: o === v[name] }, o || "Choose"))) : h("input", { name, "aria-label": label, value: v[name] || "", autocomplete: "off", list: suggest ? `known-${suggest}` : null, inputmode: /name|gstin|address/.test(name) ? null : "decimal", style: `width:${{ name: 152, address: 168, gstin: 160, rate: 72 }[name] || 96}px` }))));
    p.start.forEach(v => body.append(row(v)));
    body.addEventListener("paste", e => {  // rows copied from Excel fill the table from the box they are pasted into
      const text = e.clipboardData.getData("text");
      if (!/[\t\n]/.test(text.trim())) return;
      e.preventDefault();
      const cell = e.target.closest("td"), first = cell.cellIndex;
      let tr = cell.parentElement;
      const lines = [[]];  // Excel puts a cell that has a line break in quotes
      for (const [, quoted, plain, end] of text.replace(/\r/g, "").replace(/\n+$/, "").matchAll(/(?:"((?:[^"]|"")*)"(?=\t|\n|$)|([^\t\n]*))(\t|\n|$)/g)) {
        lines.at(-1).push(quoted?.replace(/""/g, '"').replace(/\s*\n\s*/g, ", ") ?? plain);
        if (end === "\n") lines.push([]);
        if (!end) break;
      }
      lines.forEach(line => {
        if (!tr) body.append(tr = row());
        line.forEach((v, i) => {
          const box = tr.children[first + i]?.firstChild;
          if (!box) return;
          v = v.trim().replace(/^₹\s*/, "");
          const same = box.tagName === "SELECT" && [...box.options].find(o => o.value.toLowerCase() === v.toLowerCase());
          if (box.tagName === "SELECT" && !same) box.add(new Option(v, v));  // the books also know "Kgs" or "Pcs.", and name what they don't know
          box.value = same ? same.value : v;
        });
        tr = tr.nextElementSibling;
      });
    });
    return h("section", { cls: "card", "data-part": key }, h("h2", {}, p.title), h("p", { cls: "muted small" }, p.about), h("div", { cls: "scroll" }, h("table", { style: "width:auto" }, h("thead", {}, h("tr", {}, p.cols.map(c => h("th", {}, c[1])))), body)), h("div", { style: "padding:4px var(--pad) 16px" }, h("button", { type: "button", cls: "link", onclick: () => { body.append(row()); body.lastChild.querySelector("input,select").focus(); } }, "Add a row")));
  };
  let before;
  const f = h("form", { onsubmit: e => {
    e.preventDefault();
    act(ok, async () => {
      const rows = Object.fromEntries([...f.querySelectorAll("[data-part]")].map(p => [p.dataset.part, [...p.querySelectorAll("tbody tr")].map(tr => Object.fromEntries([...tr.querySelectorAll("input,select")].map(i => [i.name, i.value.trim()])))]));
      const { card } = await post("opening", { rows, date: f.elements.date.value });
      if (before) await post("cancel", { draft: before }).then(r => show(r.card), () => {});  // checked again after a correction: only one can be confirmed
      show(card);
      before = card.draft;
      toast("Check it in the panel, then confirm");
    }, err);
  } }, h("div", { cls: "bar" }, input({ name: "date", label: "Balances on", value: s.empty ? s.fy_start : s.today })), Object.entries(parts).map(([k, p]) => section(k, p)), ["parties", "items"].map(k => h("datalist", { id: `known-${k}` }, s[k].map(n => h("option", { value: n })))),
    h("div", { style: "margin-top:16px;display:flex;gap:12px;align-items:center" }, ok, h("span", { cls: "muted small" }, "You can come back and add more later")), err);
  return [head("Opening balances", "What the business had on the day these books start. You can copy rows from Excel and paste them into the first box", null, ["items", "Items"]), f];
}

// ---- reports
export async function reports(app, [key], q) {
  const list = app.state.reports;
  if (!key) return [head("Reports", "All figures come straight from the entries"), h("div", { cls: "card" }, ["Money", "GST", "Stock"].map((g, i) => h("section", { style: i ? "border-top:1px solid var(--hair)" : "" }, h("h2", { cls: "title", style: "padding:16px var(--pad) 4px" }, g), h("ul", { cls: "list plain", style: "padding-bottom:8px;display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr))" }, list.filter(r => r.group === g).map(r => h("li", { style: "border:0" }, h("a", { cls: "line", href: `#/reports/${r.key}` }, r.title, h("span", { cls: "sub" }, r.about))))))))];
  const info = list.find(r => r.key === key);
  if (!info) throw Error("There is no such report");
  const today = app.state.today, ym = today.slice(0, 7), prev = monthsBack(ym, 1), fy = app.state.fy_start;
  const spans = { month: ["This month", ym + "-01", today], last: ["Last month", prev + "-01", lastDay(prev)], year: ["This year", fy, today], before: ["Last year", `${fy.slice(0, 4) - 1}-04-01`, `${fy.slice(0, 4)}-03-31`] };
  const f = { key, from: q.get("from") || (/profit_loss|balance|trial|item_profit/.test(key) ? fy : ym + "-01"), to: q.get("to") || today, party: q.get("party") || "", item: q.get("item") || "" };
  const body = h("div"), links = h("div", { cls: "actions" });
  let asked = 0;
  const names = info.pick ? (await get(info.pick === "party" ? "parties" : "items")).rows : [];
  if (info.pick && !f[info.pick] && names.length) f[info.pick] = String(names[0].id);
  async function load() {
    if (info.pick && !names.length) return body.replaceChildren(h("div", { cls: "card" }, empty("Nothing to show yet", "This report starts with your first entry")));
    const mine = ++asked, d = await get("report", f);
    if (mine !== asked) return;  // the dates were changed again while this one was on its way
    const qs = new URLSearchParams(Object.entries(f).filter(([, v]) => v));
    links.replaceChildren(file("Excel", `/download/report.xlsx?${qs}`), file("CSV", `/download/report.csv?${qs}`));
    body.replaceChildren(h("p", { cls: "second", style: "margin-bottom:12px" }, d.period), ...d.sections.map(s => h("section", { cls: "card" }, s.title && h("h2", {}, s.title), s.rows.length ? table(s.columns.map(([t, k]) => [t, k === "text" ? "" : k === "date" ? "num" : "num r"]), s.rows.map(r => ({ cells: r })), { foot: s.total }) : h("p", { cls: "muted", style: "padding:12px var(--pad) 20px" }, "Nothing in this period"))),
      ...(d.notes.length ? [h("div", { style: "padding:16px 4px" }, d.notes.map(n => h("p", { cls: "muted small" }, n)))] : []));
  }
  const dates = h("span", { style: "display:contents" });
  const drawDates = () => dates.replaceChildren(...(info.needs === "date" ? [h("label", { cls: "second", style: "display:flex;gap:8px;align-items:center" }, "As at", h("input", { type: "date", name: "to", value: f.to }))] : [h("input", { type: "date", name: "from", value: f.from, "aria-label": "From" }), h("span", { cls: "muted" }, "to"), h("input", { type: "date", name: "to", value: f.to, "aria-label": "To" })]));
  drawDates();
  const now = () => Object.keys(spans).find(k => spans[k][1] === f.from && spans[k][2] === f.to);
  const periods = seg(Object.entries(spans).map(([k, [t]]) => [k, t]), now(), k => { [, f.from, f.to] = spans[k]; drawDates(); again(); }, "Period");
  const err = h("p", { cls: "err", role: "alert" });
  const again = () => { keep(`reports/${key}`, { ...f, key: "" }); return load().then(() => { err.textContent = ""; }, e => { err.textContent = e.message; }); };
  await load();
  return [head(info.title, info.about, links, ["reports", "Reports"]), h("div", { cls: "bar", onchange: e => { if (e.target.name) { f[e.target.name] = e.target.value; [...periods.children].forEach((b, i) => b.setAttribute("aria-pressed", String(Object.keys(spans)[i] === now()))); again(); } } }, info.pick && h("select", { name: info.pick, "aria-label": info.pick === "party" ? "Name" : "Item" }, names.map(n => h("option", { value: n.id, selected: String(n.id) === f[info.pick] }, n.name))), dates,
    info.needs !== "date" && periods), err, body];
}

// ---- month-end
export async function month(app, _, q) {
  const m = q.get("month") || monthsBack(app.state.today.slice(0, 7), 1), d = await get("month", { month: m });
  const closed = d.locked_until >= d.last_day, name = monthName(m + "-01");
  const close = () => dialog(`Close ${name}`, h("p", { cls: "second" }, `After this, nothing dated on or before ${day(d.last_day)} can be added or corrected. Do it once your CA has filed the returns. You can open it again with a reason, and the log keeps both.`), async () => { await post("month", { until: d.last_day }); await app.refresh(); toast(`${name} is closed`); }, "Close month");
  const reopen = () => dialog(`Open ${name} again`, h("div", { cls: "fields" }, h("p", { cls: "second" }, `This also opens every month after it. If the returns are already filed, ask your CA first.`), input({ name: "reason", label: "Reason" })), async v => { await post("month", { until: lastDay(monthsBack(m, 1)), reason: v.reason }); await app.refresh(); toast(`${name} is open again`); }, "Open month", "danger");
  const groups = new Map();
  d.exceptions.forEach(x => groups.set(x.check, [...(groups.get(x.check) || []), x]));
  const out = h("div");
  const look = btn("Look for new notices", e => act(e.currentTarget, async () => {
    const { rows } = await post("notices", {});
    out.replaceChildren(rows.length ? h("ul", { cls: "list" }, rows.map(x => h("li", {}, h("div", {}, h("a", { href: x.link, target: "_blank", rel: "noreferrer" }, `Notification ${x.number}`), x.due && h("span", { cls: "tag warn", style: "margin-left:8px" }, "About due dates"), h("span", { cls: "sub" }, x.title)), h("span", { cls: "num" }, day(x.date))))) : h("p", { cls: "muted", style: "padding:0 var(--pad) 16px" }, "Nothing new in the last four months"));
  }, err));
  const err = h("p", { cls: "err", role: "alert", style: "padding:0 var(--pad)" });
  return [head(name, closed ? `Closed. Nothing dated on or before ${day(d.locked_until)} can change` : d.ended ? "Open. Close it once your CA has filed the returns" : "Still running", [h("input", { type: "month", value: m, max: app.state.today.slice(0, 7), "aria-label": "Month", style: "width:176px", onchange: e => e.target.value && app.go(`month?month=${e.target.value}`) }),
    closed ? btn("Open again", reopen) : d.ended && btn("Close month", close)]),
    h("div", { cls: "row2", style: "margin-top:0" }, h("section", { cls: "card" }, h("h2", {}, d.exceptions.length ? `${d.exceptions.length} thing${d.exceptions.length > 1 ? "s" : ""} to check` : "Nothing odd found"), h("p", { cls: "muted small" }, "Found by simple rules. They may miss something"),
      [...groups].map(([k, xs]) => h("div", { style: "padding:0 var(--pad) 8px" }, more(`${k} (${xs.length})`, h("ul", { cls: "goods" }, xs.map(x => h("li", {}, h("span", {}, [x.number, x.name].filter(Boolean).join(", ") || x.text), h("span", { cls: "num" }, x.date ? day(x.date) : ""), h("small", {}, x.text))))))), h("div", { style: "height:8px" })),
    h("section", { cls: "card" }, h("h2", {}, "File for your CA"), h("p", { cls: "muted small" }, "One Excel file, every sheet marked as a draft for review"), h("div", { style: "padding:0 var(--pad) 12px" }, file("Download CA pack", `/download/pack.xlsx?month=${m}`, "main")), layoutForm(app, d.sheets))),
    h("section", { cls: "card" }, h("h2", {}, "Next due dates"), h("p", { cls: "muted small" }, "From your settings. This app never files or pays anything"), h("ul", { cls: "list" }, d.due.map(([n, on, covers]) => h("li", {}, h("span", {}, `${n} for ${covers}`), h("span", { cls: "num" }, on)))),
      h("div", { style: "padding:12px var(--pad) 16px;display:flex;gap:16px;align-items:center;flex-wrap:wrap;border-top:1px solid var(--hair)" }, look, h("span", { cls: "muted small" }, "Reads the list on the official CBIC site. Nothing about your business is sent")), err, out)];
}

function layoutForm(app, sheets) {
  const list = h("ul", { cls: "list plain" }), err = h("p", { cls: "err", role: "alert", style: "padding:0 var(--pad)" });
  const draw = () => list.replaceChildren(...sheets.map((s, i) => h("li", { style: "padding-top:4px;padding-bottom:4px;gap:4px" }, h("label", { cls: "check" }, h("input", { type: "checkbox", checked: s.on, disabled: s.core, onchange: e => { s.on = e.target.checked; } }), h("span", {}, s.name, h("span", { cls: "muted small" }, s.core ? ` · always in, ${s.rows} rows` : ` · ${s.rows} rows`))),
    h("button", { type: "button", cls: "icon", "aria-label": `Rename ${s.name}`, onclick: () => dialog("Rename sheet", input({ name: "name", label: "Name", value: s.name }), v => { if (!v.name) throw Error("Please type a name"); s.name = v.name; draw(); }, "Rename").addEventListener("close", () => $("button", list.children[i]).focus()) }, icon("pencil")),
    h("button", { type: "button", cls: "icon", "aria-label": `Move ${s.name} up`, disabled: !i, onclick: () => { [sheets[i - 1], sheets[i]] = [sheets[i], sheets[i - 1]]; draw(); [...list.children[i - 1].querySelectorAll("button:not(:disabled)")].at(-1).focus(); } }, icon("arrow-up")))));
  draw();
  return h("div", { style: "padding:0 var(--pad) 16px" }, more("Choose sheets, names and order", h("div", { style: "margin:0 -24px" }, list, err, h("div", { style: "padding:12px var(--pad) 0" }, btn("Save layout", e => act(e.currentTarget, async () => { await post("layout", { layout: sheets }); toast("Layout saved for every month"); }, err))))));
}

// ---- transfers
const FIELDS = { tally: [["company", "Company name, exactly as in Tally"], ["host", "Computer running Tally"], ["port", "Port"]], busy: [["company", "Company name, exactly as in Busy"], ["host", "Computer running Busy"], ["port", "Port"], ["user", "Busy user name"], ["series", "Voucher series"], ["place", "Material centre"]],
  zoho: [["company", "Organisation name, exactly as in Zoho Books"], ["organisation_id", "Organisation ID"]], marg: [] };
const SETUP = { tally: "Open Tally with this company. In Tally: F1, Settings, Connectivity, set it to act as Both, with this port. Set the numbering of Sales, Credit Note and Debit Note to Manual, or Tally gives its own invoice numbers.", busy: "Open Busy with this company and switch on its web service. Enter the password by running transfers\\set_busy_password.py, never here.",
  zoho: "Make a Self Client in api-console.zoho.in, then run transfers\\zoho_login.py. It asks for the codes there, never here.", marg: "Marg has no open way to post entries, so this makes a file for Marg's own import screen." };
export async function transfers(app, [now = "tally"]) {
  const box = h("div"), d = await get("transfers", { target: now }), p = d.programs.find(x => x.key === now);
  if (!p) throw Error("There is no such program");
  const fileOnly = now === "marg", o = p.options, picked = new Set(), err = h("p", { cls: "err", role: "alert" });
  const call = (what, ids = [...picked], extra = {}) => post("transfer", { target: now, do: what, ids, ...extra });
  const need = () => { if (!picked.size) throw Error("Tick at least one entry first"); };
  const part = () => picked.size > 50 && h("p", { cls: "second", style: "margin-bottom:8px" }, `Only the first 50 of the ${picked.size} you ticked. Do the rest after these`);  // one press handles 50, see app.py
  const result = (title, ...kids) => { box.replaceChildren(h("section", { cls: "card pad", style: "margin-top:16px" }, h("div", { style: "display:flex;justify-content:space-between;align-items:center;margin-bottom:12px" }, h("h2", { cls: "title" }, title), h("button", { type: "button", cls: "icon", "aria-label": "Close", onclick: () => box.replaceChildren() }, icon("x"))), ...kids)); box.scrollIntoView({ block: "nearest", behavior: "smooth" }); };
  const run = fn => e => act(e.currentTarget, fn, err);
  const look = run(async () => { need(); const { rows } = await call("preview"); result("What would be sent", h("p", { cls: "second small", style: "margin-bottom:8px" }, "This is a dry run. Nothing has been sent."), part(), rows.map(r => r.problem ? note(`${r.number}: ${r.problem}`, true) : more(r.number, h("pre", { style: "margin:4px 0 12px;padding:12px;border-radius:10px;background:var(--raised);overflow:auto;max-height:320px;font-size:12px;line-height:18px" }, r.text)))); });
  const missing = run(async () => {
    need();
    const { rows } = await call("missing");
    result(rows.length ? `Not in ${p.name} yet` : `${p.name} has every name these entries need`, part(), rows.length ? [h("ul", { cls: "goods" }, rows.map(r => h("li", {}, h("span", {}, r.name), h("span", { cls: "muted" }, r.kind), r.note && h("small", {}, r.note)))), h("p", { cls: "second small", style: "margin:12px 0" }, `If a name is there under another spelling, link it in Connection instead of adding it again.`),
      btn(`Add these to ${p.name}`, run(async () => { let made; try { made = (await call("create")).rows; } catch (e) { return toast(e.message); }  // the usual line for errors is far above this button
        toast(`Added ${made.length} name${made.length === 1 ? "" : "s"}`); box.replaceChildren(); }), { cls: "main", disabled: !o.live || rows.every(r => r.note) }), !o.live && h("p", { cls: "muted small", style: "margin-top:8px" }, "Switch to live to add them")] : null);
  });
  const send = () => { try { need(); } catch (e) { err.textContent = e.message; return; } dialog(`Send ${Math.min(50, picked.size)} entr${picked.size === 1 ? "y" : "ies"} to ${p.name}`, h("div", {}, part(), h("p", { cls: "second" }, `They will be recorded in “${o.company}”. Each entry goes once, even if you press again.`)), async () => {
    const { rows } = await call("send"), bad = rows.filter(r => !["sent", "file"].includes(r.status));
    await app.refresh();
    toast(bad.length ? `${rows.length - bad.length} recorded, ${bad.length} need a look: ${bad[0].detail}` : `${rows.length} recorded in ${p.name}`);
    const notes = [...new Set(rows.filter(r => r.status === "sent" && r.detail && r.detail !== "Already there").map(r => r.detail))];
    if (notes.length) dialog(`Recorded in ${p.name}, please check`, h("ul", { cls: "goods" }, notes.map(n => h("li", {}, h("span", {}, n)))), null, "Done");
  }, "Send"); };
  const imported = run(async () => { need(); dialog(`Mark ${picked.size} entr${picked.size === 1 ? "y" : "ies"} as imported`, h("p", { cls: "second" }, `Do this once the file is in ${p.name}. They leave this list and are not sent again.`), async () => { await call("filed"); await app.refresh(); }, "Mark as imported"); });
  const save = async changes => { const all = Object.fromEntries(d.programs.map(x => [x.key, x.options])); all[now] = { ...o, ...changes }; await post("settings", { changes: { transfers: all } }); await app.refresh(); };
  const live = h("input", { type: "checkbox", cls: "switch", checked: o.live, "aria-label": `Send to ${p.name} for real`, onchange: e => {
    const on = e.target.checked;
    e.target.checked = o.live;
    if (!on) return save({ live: false }).then(() => toast("Back to dry run"), x => toast(x.message));
    dialog(`Switch ${p.name} to live`, h("p", { cls: "second" }, `Entries you send will really be recorded in “${o.company}”. Try it first with a test company called AI TEST.`), () => save({ live: true }), "Switch to live");
  } });
  const connect = () => dialog(`${p.name} connection`, h("div", { cls: "fields" }, h("p", { cls: "second" }, SETUP[now]), FIELDS[now].map(([name, label]) => input({ name: name === "company" || name === "host" || name === "user" ? `x_${name}` : name, label, value: String(o[name] ?? "") })), input({ name: "from", label: "Only entries from this date", value: o.from, required: false }),
    h("label", { cls: "f" }, h("span", {}, `Names that are different in ${p.name}, one on each line, as: name here = name there`), h("textarea", { name: "names", rows: 4 }, Object.entries(o.names).map(([a, b]) => `${a} = ${b}`).join("\n")))),
    async v => {
      const names = Object.fromEntries(v.names.split("\n").filter(l => l.trim()).map(l => { const i = l.indexOf("="); if (i < 1 || !l.slice(i + 1).trim()) throw Error(`This line needs a name on both sides of “=”: ${l}`); return [l.slice(0, i).trim(), l.slice(i + 1).trim()]; }));
      const c = { from: v.from, names };
      FIELDS[now].forEach(([n]) => { c[n] = v[`x_${n}`] ?? v[n]; });
      if ("port" in c && !(c.port = +c.port)) throw Error("The port must be a number");
      if (o.live && "company" in c && c.company !== o.company) c.live = false;  // a new company always starts on dry run
      await save(c);
      toast("Saved");
    });
  const all = h("input", { type: "checkbox", "aria-label": "Tick all", onchange: e => list.querySelectorAll("tbody input").forEach(b => { if (b.checked !== e.target.checked) b.click(); }) });
  const list = d.rows.length ? table([[all, ""], ["Date", "num"], ["Number", "num"], ["Name", ""], ["Total", "num r"], ["Status", ""]], d.rows.map(r => ({ cells: [h("input", { type: "checkbox", "aria-label": `Tick ${r.number}`, onchange: e => { picked[e.target.checked ? "add" : "delete"](r.id); err.textContent = ""; } }), day(r.date), h("a", { href: `#/entries/${r.id}` }, r.number), h("span", {}, r.name || r.title, r.name && h("span", { cls: "sub" }, r.title)), "₹" + r.total,
    h("span", {}, r.status ? h("span", { cls: "tag bad" }, STATUS[r.status]) : h("span", { cls: "muted" }, "Not sent yet"), r.detail && h("span", { cls: "sub" }, r.detail), ["unsure", "sending"].includes(r.status) && h("span", { style: "display:flex;gap:12px" }, ["It is there", "Not there"].map((t, i) => h("button", { type: "button", cls: "link small", onclick: run(async () => { await call("settle", [r.id], { there: !i }); await app.refresh(); }) }, t))))] })))
    : empty(p.done ? `Everything is in ${p.name}` : "Nothing to send yet", p.done ? "New entries show up here as you confirm them" : "Entries show up here once you confirm them");
  return [head("Transfers", "These books are the main record. Confirmed entries can be copied into the programs you also use"),
    h("div", { cls: "bar" }, seg(d.programs.map(x => [x.key, x.name]), now, k => app.go(`transfers/${k}`), "Program")),
    h("section", { cls: "card pad" }, h("div", { style: "display:flex;gap:16px;align-items:center;flex-wrap:wrap" }, h("div", { style: "flex:1;min-width:240px" }, h("h2", { cls: "title" }, fileOnly ? "File for Marg" : o.live ? `Live: ${o.company}` : "Dry run"), h("p", { cls: "second" }, fileOnly ? SETUP.marg : o.live ? "Entries you send are recorded for real" : "Shows what would be sent, and sends nothing")), !fileOnly && h("label", { cls: "check" }, "Live", live), btn("Connection", connect, { ic: "settings" }), !fileOnly && btn("Test", run(async () => toast((await call("test", [])).text)))),
      h("p", { cls: "muted small", style: "margin-top:8px" }, `${p.waiting} waiting, ${p.done} recorded${p.problems ? `, ${p.problems} need a look` : ""}`)),
    h("section", { cls: "card" }, d.rows.length ? h("div", { cls: "bar", style: "padding:12px var(--pad) 0;margin:0" }, btn("See what would be sent", look), !fileOnly && btn("Check names", missing), btn("Save as file", run(async () => { need(); await download(`/download/transfer?target=${now}&ids=${[...picked].join(",")}`); }), { ic: "download" }),
      btn("Mark as imported", imported), !fileOnly && btn("Send", send, { cls: "main", disabled: !o.live })) : null, h("div", { style: "padding:0 var(--pad)" }, err), list), box];
}

// ---- rules
export async function rules(app) {
  const d = await get("rules"), own = d.rows.filter(r => r.kind === "check"), learned = d.rows.filter(r => r.kind !== "check");
  const set = (r, action) => post("rule", { id: r.id, action }).then(app.refresh, e => toast(e.message));
  const row = r => h("li", {}, h("div", {}, r.text, h("span", { cls: "sub" }, [r.when, `since ${day(r.since)}`].filter(Boolean).join(", "))), h("input", { type: "checkbox", cls: "switch", checked: r.active, "aria-label": `Use: ${r.text}`, onchange: e => { e.target.checked = r.active; set(r, r.active ? "off" : "on"); } }), h("button", { type: "button", cls: "icon", "aria-label": `Remove: ${r.text}`, onclick: () => dialog("Remove this rule", h("p", { cls: "second" }, r.text), () => set(r, "remove"), "Remove", "danger") }, icon("trash-2")));
  const newCheck = () => dialog("Add a check", h("div", { cls: "fields" }, h("p", { cls: "second" }, "Shows your words as a warning before you confirm. Use it for things your CA asks you to watch."), input({ name: "entry", label: "On", options: d.kinds }), input({ name: "when", label: "When", options: d.checks }), input({ name: "value", label: "Amount or name to look for", required: false }), input({ name: "text", label: "Remind me" })), async v => { await post("check", v); await app.refresh(); }, "Add");
  return [head("Rules", "What the app has learned from you. A rule never skips your confirmation, changes a tax rate or touches an old entry", btn("Add a check", newCheck, { ic: "plus" })),
    h("section", { cls: "card" }, h("h2", {}, "Your checks"), own.length ? h("ul", { cls: "list" }, own.map(row)) : h("p", { cls: "muted", style: "padding:4px var(--pad) 20px" }, "None yet")),
    h("section", { cls: "card" }, h("h2", {}, "Learned"), learned.length ? h("ul", { cls: "list" }, learned.map(row)) : h("p", { cls: "muted", style: "padding:4px var(--pad) 20px" }, "After an entry is saved, the app may offer to remember a name, a usual price or a category. It appears here only if you say yes")),
    h("section", { cls: "card pad" }, h("h2", {}, "Messages the app got wrong"), h("p", { cls: "second" }, d.samples.length ? "Kept on this computer when you corrected an entry. They are the test for any new model or wording." : "When you correct something the app misread, the message is kept here as a test for later versions"), d.samples.length ? more(`Show ${d.samples.length}`, h("ul", { cls: "goods" }, d.samples.map(s => h("li", {}, h("span", {}, s.message), h("span", { cls: "muted num" }, day(s.at.slice(0, 10))))))) : null)];
}

// ---- settings
const NAMES = { usual_gst_rates: "Usual GST rates, in %", invoice_number_max_length: "Longest invoice number", unregistered_buyer_address_needed_from: "Address needed for buyers without a GSTIN, from ₹", hsn_minimum_digits: "Fewest HSN digits", eway_bill_between_states_above: "E-way bill between states, above ₹", eway_bill_within_state_above: "E-way bill inside the state, above ₹",
  b2cl_above: "Large invoices to other states listed one by one, above ₹", turnover_warning: "Warn when turnover reaches ₹", gstr1_due_day: "GSTR-1 due, day of the month", gstr3b_due_day: "GSTR-3B due, day of the month", credit_note_months: "Credit notes can lower GST, months after the financial year", purchase_round_off_limit: "Largest round-off on a vendor's bill, in ₹",
  salary_days_in_month: "Days in a month for monthly pay, 0 for the real number", salary_pay_by_day: "Pay due, day of the next month", salary_deductions_up_to_percent: "Most that can be kept back from pay, in %", salary_tds_above_yearly: "Income tax on pay above, ₹ a year", tds_due_day: "TDS due, day of the next month",
  pf_from_workers: "PF from this many workers", pf_wage_limit: "Pay that counts for PF, up to ₹", pf_worker_percent: "PF from the worker, in %", pf_employer_percent: "PF from the business, in %", pf_insurance_percent: "PF insurance (EDLI), in %", pf_admin_percent: "PF administration charge, in %", pf_admin_minimum: "Smallest PF administration charge, ₹ a month",
  esi_from_workers: "ESI from this many workers", esi_wage_limit: "ESI for pay up to, ₹ a month", esi_worker_percent: "ESI from the worker, in %", esi_employer_percent: "ESI from the business, in %", esi_worker_pays_above_daily: "Worker pays ESI above, ₹ a day", pf_esi_due_day: "PF and ESI due, day of the next month" };
export async function settings(app) {
  const c = await get("settings");
  const saved = form => [...form.elements].forEach(x => { x.defaultValue = x.value; });  // not "typed and unsaved" any more
  const save = (title, fields, make) => {
    const err = h("p", { cls: "err", role: "alert" }), ok = h("button", { cls: "btn" }, "Save");
    return h("section", { cls: "card pad" }, h("h2", {}, title), h("form", { onsubmit: e => { e.preventDefault(); act(ok, async () => { await post("settings", { changes: make(values(e.target)) }); saved(e.target); await app.refresh(); toast("Saved"); }, err); } }, h("div", { cls: "fields two" }, fields), h("div", { style: "margin-top:16px" }, ok), err));
  };
  const lines = (name, label, v) => h("label", { cls: "f" }, h("span", {}, label), h("textarea", { name, rows: Math.min(8, v.length + 1) }, v.join("\n")));
  const split = v => v.split("\n").map(x => x.trim()).filter(Boolean);
  const sw = (on, label, go) => h("label", { cls: "check", style: "justify-content:space-between;width:100%" }, h("span", {}, label), h("input", { type: "checkbox", cls: "switch", checked: on, onchange: e => { const v = e.target.checked; post("settings", { changes: go(v) }).then(app.refresh, x => { e.target.checked = !v; toast(x.message); }); } }));
  const co = c.company;
  const rule = ([k, r]) => ({ cells: [h("span", {}, NAMES[k] || k, h("span", { cls: "sub", style: "white-space:normal" }, r.source)), Array.isArray(r.value) ? r.value.join(", ") : r.value.toLocaleString("en-IN"), day(r.checked), h("button", { type: "button", cls: "icon", "aria-label": `Change ${NAMES[k] || k}`, onclick: () => dialog(NAMES[k] || k, h("div", { cls: "fields" }, h("p", { cls: "second" }, "Change this only when your CA says so. Write where the new value comes from."), input({ name: "x", label: "Value", value: Array.isArray(r.value) ? r.value.join(", ") : r.value }), input({ name: "source", label: "Source", value: "" })), async v => { if (!v.source) throw Error("Please write the source, such as “CA, 5 Jan 2027”"); await post("settings", { changes: { rules: { [k]: { value: v.x, source: v.source, checked: app.state.today } } } }); await app.refresh(); }) }, icon("pencil"))] });
  return [head("Settings", co.name),
    save("Company, as printed on invoices", [input({ name: "name", label: "Name", value: co.name }), h("div", { cls: "f" }, h("span", { cls: "second small" }, "GSTIN"), h("p", { cls: "num", style: "padding:8px 0" }, co.gstin)), input({ name: "address", label: "Address", value: co.address, cls: "wide" }), input({ name: "phone", label: "Phone", value: co.phone, required: false }), input({ name: "email", label: "Email", value: co.email, required: false }), input({ name: "bank", label: "Bank details for payment", value: co.bank, required: false, cls: "wide" }), input({ name: "invoice_footer", label: "Line at the foot of the invoice", value: c.invoice_footer, required: false, cls: "wide" })],
      ({ invoice_footer, ...company }) => ({ company, invoice_footer })),
    save("Invoice numbers", [input({ name: "invoice_prefix", label: "Start with", value: c.invoice_prefix }), input({ name: "first_invoice_number", label: "First number", value: c.first_invoice_number }), c.started && h("p", { cls: "muted small wide" }, "You already have invoices, so ask your CA before changing the series")], v => v),
    save("Accounts and categories", [lines("cash_accounts", "Cash accounts, one on each line", c.cash_accounts), lines("bank_accounts", "Bank accounts, one on each line", c.bank_accounts), lines("expense_categories", "Expense categories, one on each line", c.expense_categories)], v => Object.fromEntries(Object.entries(v).map(([k, x]) => [k, split(x)]))),
    h("section", { cls: "card pad" }, h("h2", {}, "How it works"), h("div", { cls: "fields" }, sw(c.round_invoice_to_rupee, "Round invoice totals to the nearest rupee", v => ({ round_invoice_to_rupee: v })), sw(c.web.on, "Look up official GST notices on the web when I ask", v => ({ web: { on: v } })))),
    save("Backups", [input({ name: "backup_folder", label: "Folder", value: c.backup_folder, cls: "wide" }), h("div", { cls: "wide" }, h("p", { cls: "second", style: "margin-bottom:8px" }, c.backups.length ? `${c.backups.length} cop${c.backups.length === 1 ? "y" : "ies"}, newest ${c.backups[0]}` : "No copies yet"), btn("Back up now", e => act(e.currentTarget, async () => { const form = e.target.closest("form"); await post("settings", { changes: values(form) }); saved(form); const r = await post("backup", {}); await app.refresh(); toast(r.text); })))], v => v),
    save("AI model", [input({ name: "model", label: "Name in Ollama", value: c.model })], v => v),
    h("section", { cls: "card" }, h("h2", {}, "Limits, rates and dates for your CA to review"), h("p", { cls: "muted small" }, "The app warns with these. It never picks a tax rate"), h("div", { cls: "scroll" }, table([["Rule and source", ""], ["Value", "num r"], ["Checked on", "num"], ["", ""]], Object.entries(c.rules).map(rule))))];
}

// ---- log
export async function log() {
  const d = await get("log"), body = h("div", { cls: "card" });
  const row = r => h("li", { style: "align-items:flex-start" }, h("div", {}, h("span", {}, r.action[0].toUpperCase() + r.action.slice(1)), r.what && h("span", { cls: "second" }, ` · ${r.what}`), (r.before || r.after) && more("Before and after", dl([["Before", r.before || "Nothing"], ["After", r.after || "Nothing"]]))), h("span", { cls: "num muted small" }, r.at));
  const list = h("ul", { cls: "list" }, d.rows.map(row)), next = btn("Show more", e => act(e.currentTarget, async () => { const m = await get("log", { before: d.rows.at(-1).id }); d.rows.push(...m.rows); m.rows.forEach(r => list.append(row(r))); if (!m.more) next.remove(); }));
  body.append(d.rows.length ? list : empty("Nothing yet", "Every action is written here with its time"));
  if (d.more) body.append(h("div", { style: "padding:12px var(--pad);border-top:1px solid var(--hair)" }, next));
  return [head("Log", "Every action, with what was there before and after. It can't be edited"), body];
}
