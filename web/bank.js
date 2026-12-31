// Bank matching: add a statement, then match its rows with entries in the books.
import { act, btn, day, dialog, empty, get, h, icon, input, linkBtn, menu, money, note, post, toast, upload } from "/ui.js";
import { form } from "/desk.js";
import { head, table } from "/pages.js";

const span = f => f.start === f.end ? day(f.start) : `${day(f.start)} to ${day(f.end)}`;
const rowsOf = n => `${n} row${n === 1 ? "" : "s"}`;
const details = r => h("span", { cls: "words" }, r.text, r.ref && !r.text.includes(r.ref) && h("span", { cls: "sub" }, r.ref));

export async function bank(app, [account, all]) {
  const d = await get("bank", { account, all }), go = (path, body) => async () => { const r = await post(path, body); await app.refresh(); if (r.text) toast(r.text); };
  const pick = h("input", { type: "file", hidden: true, "aria-label": "Bank statement file", accept: ".csv,.txt,.xls,.xlsx,.pdf,.htm,.html,.tsv", onchange: async e => { const f = e.target.files[0]; e.target.value = ""; if (f) { const read = await act(add, () => { toast("Reading the statement"); return upload("statement", f); }); if (read) check(app, read, d.account); } } });
  const add = btn("Add a statement", () => pick.click(), { cls: "main", ic: "upload" });
  const choose = d.accounts.length > 1 && h("div", { cls: "seg", role: "group", "aria-label": "Account" }, d.accounts.map(a => h("button", { type: "button", "aria-pressed": String(a === d.account), onclick: () => app.go(`bank/${encodeURIComponent(a)}`) }, a)));
  const top = [head("Bank", "Compare the bank's statement with the books, row by row", [pick, add]), choose && h("div", { cls: "bar" }, choose)];
  if (!d.files.length) return [...top, h("div", { cls: "card" }, empty(d.accounts.length ? `No statement for ${d.account} yet` : "No bank account yet", d.accounts.length ? "Download it from net banking as Excel or CSV, or use the PDF. The file stays on this computer" : "Add one under Settings"))];

  const entry = e => `${e.number}, ${e.name || "no name"}, ${day(e.date)}`;
  const make = async (r, kind) => { const g = await get("bank_guess", { row: r.id }), into = r.amount > 0, k = kind || g.kind; form(k, kind === "journal" ? { ...g, debit: into ? d.account : g.debit, credit: into ? g.credit : d.account } : g); };
  const others = r => (r.amount > 0 ? [["arrow-down-left", "Money received", "receipt"], ["arrow-left-right", "Transfer or other income", "journal"]] : [["arrow-up-right", "Money paid", "payment"], ["wallet", "Expense", "expense"], ["arrow-left-right", "Transfer or bank charge", "journal"]])
    .map(([ic, t, kind]) => [ic, t, () => make(r, kind).catch(e => toast(e.message))]);
  const leave = r => dialog("Leave this row out", h("div", { cls: "fields" }, h("p", { cls: "second" }, "For a row that needs no entry, such as a cheque that came back. It still counts when the two balances are compared."), input({ name: "reason", label: "Reason" })), async v => { if (!v.reason) throw Error("Please give a reason"); await go("bank_aside", { rows: [r.id], reason: v.reason })(); }, "Leave out");
  const more = r => h("button", { type: "button", cls: "icon", "aria-haspopup": "menu", "aria-label": `More for ${r.text}`, onclick: e => menu(e.currentTarget, [...others(r), null, ["link", "Choose entries", () => byHand(r)], ["x", "Leave out", () => leave(r)]]) }, icon("ellipsis"));
  const byHand = async r => {
    const near = (await get("bank_entries", { account: d.account, date: r.date })).rows;
    const sum = h("p", { cls: "second", role: "status" }), list = h("ul", { cls: "goods pick" }, near.length ? near.map(e => h("li", {}, h("label", {}, h("input", { type: "checkbox", value: e.id, "data-n": e.amount }), h("span", {}, e.number, h("span", { cls: "sub" }, [e.name, day(e.date)].filter(Boolean).join(", "))), h("span", { cls: "num" }, money(e.amount))))) : h("li", {}, "No open entries around that day"));
    const ticked = () => [...list.querySelectorAll("input:checked")], count = () => sum.replaceChildren(`Chosen ${money(ticked().reduce((a, x) => a + +x.dataset.n, 0))} of ${money(r.amount)}`);
    list.addEventListener("change", count);
    count();
    dialog("Choose the entries for this row", h("div", { cls: "fields" }, h("p", {}, r.text, h("span", { cls: "sub" }, day(r.date))), list, sum), async () => { await go("bank_match", { pairs: [[r.id, ticked().map(x => +x.value)]] })(); }, "Match");
  };
  const act2 = r => {
    const e = r.fits[0], one = (label, fn, cls = "") => btn(label, x => act(x.currentTarget, fn), { cls });
    return h("div", { cls: "row-act" }, e ? [r.fits.length > 1 && !r.sure ? one("Choose", () => byHand(r)) : one("Match", go("bank_match", { pairs: [[r.id, [e.id]]] }))] : one("Make entry", () => make(r)), more(r));
  };
  const fit = r => !r.fits.length ? h("span", { cls: "muted" }, "Not in the books") : r.sure ? entry(r.fits[0]) : h("span", {}, r.fits.length > 1 ? `${r.fits.length} entries fit` : `Maybe ${entry(r.fits[0])}`);
  const cols = [["Date", "num"], ["In the statement", ""], ["Amount", "num r"], ["In the books", ""], ["", "r"]];
  const same = d.bank != null && d.count === 0 && !d.waiting.length && d.books === d.bank;
  const old = d.old > 0 && d.to < d.first;
  const rest = (n, some, what) => some < n && h("p", { cls: "muted small", style: "padding:12px var(--pad)" }, `The newest ${some} of ${n} are shown. `, linkBtn(`Show all ${n} ${what}`, `#/bank/${encodeURIComponent(d.account)}/all`));
  const before = () => dialog("Leave out older rows", h("div", { cls: "fields" }, h("p", { cls: "second" }, "For a statement that begins before these books did. The rows are left out together, and you can bring any of them back."), input({ name: "date", label: "Leave out everything before", value: app.state.fy_start })), async v => { await go("bank_aside", { account: d.account, before: v.date })(); }, "Leave out");
  return [...top,
    h("div", { cls: "card stats three" }, [["In the books", money(d.books), `on ${day(d.to)}`], ["At the bank", d.bank == null ? "Not given" : money(d.bank), d.bank != null ? `on ${day(d.to)}` : old ? "the rows are too old" : "the file has no balance"], ["Still to match", String(d.count), same ? "Both agree" : d.waiting.length ? `and ${d.waiting_count} entr${d.waiting_count === 1 ? "y" : "ies"} not at the bank` : ""]].map(([a, b, c]) => h("div", {}, h("span", {}, a), h("strong", {}, b), h("small", {}, c)))),
    d.start || d.gaps.length ? h("div", { cls: "notes", style: "margin-top:16px" }, d.start ? note(`The bank and the books already differ by ${money(Math.abs(d.start))} before ${day(d.from)}, the first row here. Look for a wrong opening balance or an older cheque that had not passed yet.`) : null, d.gaps.length ? note(`Rows are missing before ${d.gaps.map(day).join(", ")}. Add the statement that covers those days.`, true) : null) : null,
    h("section", { cls: "card" }, h("div", { cls: "card-head" }, h("h2", { cls: "title" }, "To match"), h("div", { cls: "buttons" }, d.count > 5 && !d.first && btn("Leave out older rows", before), d.sure.length > 0 && btn(`Match the ${d.sure.length} sure one${d.sure.length === 1 ? "" : "s"}`, e => act(e.currentTarget, go("bank_match", { pairs: d.sure })), { cls: "main" }))),
      d.rows.length ? table(cols, d.rows.map(r => ({ cells: [day(r.date), details(r), money(r.amount), fit(r), act2(r)] }))) : old ? empty("Nothing to compare yet", `All rows are from before your opening balance on ${day(d.first)}. Add a statement for the days after it`) : empty("Every row is matched", `The statement runs to ${day(d.to)}`),
      rest(d.count, d.rows.length, "rows"), d.old > 0 && !old && h("p", { cls: "muted small", style: "padding:12px var(--pad)" }, `${rowsOf(d.old)} from before your opening balance on ${day(d.first)} are left out.`)),
    d.waiting.length ? h("section", { cls: "card" }, h("h2", {}, "In the books, not at the bank"), h("p", { cls: "muted small" }, "Cheques not passed yet, or entries with a wrong amount, date or account"), table([["Date", "num"], ["Number", "num"], ["Name", ""], ["Amount", "num r"]], d.waiting.map(e => ({ go: `entries/${e.id}`, cells: [day(e.date), h("a", { href: `#/entries/${e.id}` }, e.number), e.name, money(e.amount)] })), { cls: "folio" }), rest(d.waiting_count, d.waiting.length, "entries")) : null,
    d.matched.length ? h("section", { cls: "card" }, h("h2", {}, "Matched"), table([["Date", "num"], ["In the statement", ""], ["Amount", "num r"], ["Entry", "num"], ["", "r"]], d.matched.map(r => ({ cells: [day(r.date), details(r), money(r.amount), h("a", { href: `#/entries/${r.entry}` }, r.numbers), btn("Undo", e => act(e.currentTarget, go("bank_unmatch", { row: r.id })))] }))), rest(d.matched_count, d.matched.length, "matched rows")) : null,
    d.aside.length ? h("section", { cls: "card" }, h("h2", {}, "Left out"), table([["Date", "num"], ["In the statement", ""], ["Amount", "num r"], ["Reason", ""], ["", "r"]], d.aside.map(r => ({ cells: [day(r.date), details(r), money(r.amount), r.reason, btn("Bring back", e => act(e.currentTarget, go("bank_aside", { rows: [r.id], reason: "" })))] }))), rest(d.aside_count, d.aside.length, "rows left out")) : null,
    h("section", { cls: "card" }, h("h2", {}, "Statements added"), table([["File", ""], ["Days", "num"], ["Rows", "num r"], ["Matched", "num r"], ["", "r"]], d.files.map(f => ({ cells: [h("span", {}, f.name, f.number && h("span", { cls: "sub" }, `Account ending ${f.number.slice(-4)}`)), span(f), f.rows, f.matched, !f.matched && btn("Remove", () => dialog("Remove this statement", h("p", {}, `${rowsOf(f.rows)} from ${f.name} will be taken out. Your entries stay as they are.`), go("bank_remove", { account: d.account, name: f.name, added: f.added }), "Remove"))] }))))];
}

/* What was read from the file, before anything is kept. */
function check(app, r, account) {
  if (r.locked) return dialog("This file is locked", h("div", { cls: "fields" }, h("p", { cls: "second" }, r.text), input({ name: "password", label: "Password", type: "password" })), async v => { const next = await post("statement", { file: r.file, password: v.password }); if (next.locked) throw Error(next.text); setTimeout(() => check(app, next, account)); }, "Open");
  if (r.table) return columns(app, r, account);
  const at = r.account || account, err = [r.problems.map(t => note(t, true))];
  dialog("Check the statement", h("div", { cls: "fields" }, h("p", { cls: "second" }, `${r.name}: ${rowsOf(r.rows)}, ${span({ start: r.from, end: r.to })}`),
    input({ name: "account", label: r.number ? `Account in these books for the bank's account ending ${r.number.slice(-4)}` : "Account in these books", value: at, options: [...(at ? [] : [["", "Choose"]]), ...Object.keys(r.new).map(a => [a, `${a}, ${r.new[a]} new`])] }),
    h("ul", { cls: "goods" }, r.sample.map((x, i) => [i === 3 && r.rows > 6 && h("li", { cls: "muted" }, `and ${r.rows - 6} more`), h("li", {}, h("span", {}, x.text), h("span", { cls: "num" }, money(x.amount)), h("small", {}, day(x.date)))])),
    h("p", { cls: "second small" }, `In ${money(r.in)}, out ${money(r.out)}${r.closing == null ? "" : `, last balance ${money(r.closing)}`}`),
    h("div", { cls: "notes" }, Object.entries(r.other).map(([a, n]) => note(`${a} already has rows from an account ending ${n.slice(-4)}. This file is from the account ending ${r.number.slice(-4)}.`, true)), err, r.checked ? null : note("The bank's running balance could not prove every row. Compare a few rows with the file."))),
    async v => { if (!v.account) throw Error("Choose the account"); const done = await post("bank_add", { file: r.file, account: v.account }); app.go(`bank/${encodeURIComponent(v.account)}`); await app.refresh(); toast(done.text); }, "Add");
}

/* The headings were not clear, so the user points out the columns once. */
function columns(app, r, account) {
  const wide = Math.max(...r.table.map(x => x.length)), kinds = [["", "Skip"], ["date", "Date"], ["text", "Details"], ["ref", "Reference"], ["out", "Money out"], ["in", "Money in"], ["amount", "Amount"], ["side", "Dr or Cr"], ["balance", "Balance"]];
  dialog("Which column is which?", h("div", { cls: "fields" }, h("p", { cls: "second" }, `${r.text} Choose at least the date, the details, and either money out and money in or one amount.`),
    input({ name: "start", label: "First row with a payment", value: "0", options: r.table.map((x, i) => [String(i), `${i + 1}: ${x.filter(Boolean).slice(0, 3).join(" · ").slice(0, 60)}`]) }),
    h("div", { cls: "scroll", style: "max-height:320px;overflow:auto" }, h("table", { cls: "small" }, h("thead", {}, h("tr", {}, Array.from({ length: wide }, (_, i) => h("th", {}, h("select", { name: `c${i}`, "aria-label": `Column ${i + 1}`, style: "width:112px" }, kinds.map(([v, t]) => h("option", { value: v }, t))))))), h("tbody", {}, r.table.map(x => h("tr", {}, Array.from({ length: wide }, (_, i) => h("td", {}, x[i] || "")))))))),
    async v => {
      const cols = { start: +v.start };
      for (let i = 0; i < wide; i++) if (v[`c${i}`]) { if (v[`c${i}`] in cols) throw Error(`Two columns are marked “${kinds.find(k => k[0] === v[`c${i}`])[1]}”`); cols[v[`c${i}`]] = i; }
      if (!("date" in cols && "text" in cols && ("amount" in cols || "in" in cols && "out" in cols))) throw Error("Choose the date, the details and the money columns");
      const next = await post("statement", { file: r.file, columns: cols });
      setTimeout(() => check(app, next, account));
    }, "Read again");
}
