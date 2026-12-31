// Workers, the pay of a month, and what is owed for PF, ESI and TDS.
import { $, act, btn, day, dialog, dl, empty, get, h, input, linkBtn, menu, money, month, note, own, post, toast } from "/ui.js";
import { form, show } from "/desk.js";
import { head, table } from "/pages.js";

const said = p => (p / 100).toFixed(2);
const named = ym => month(`${ym}-01`);
const ord = n => n + (["th", "st", "nd", "rd"][n % 100 > 10 && n % 100 < 14 ? 0 : n % 10] || "th");
const BOTH = [["month", "Month"], ["day", "Day"]];

export async function staff(app, [id, sub]) {
  if (id === "pay") return payroll(app, sub);
  if (id) return worker(app, id);
  const d = await get("staff"), now = d.rows.filter(r => !r.left_on || r.left_on >= app.state.today), owed = d.rows.reduce((a, r) => a + Math.max(0, r.owed), 0);
  const cols = [["Name", ""], ["Pay", "num r"], ["Pay owed", "num r"], ["Advance", "num r hide-s"]];
  return [head("Staff", d.rows.length ? `${now.length} worker${now.length === 1 ? "" : "s"}, ${money(owed)} of pay owed` : "Pay, advances, PF and ESI", [d.rows.length > 0 && btn("Add a worker", () => edit(app), { ic: "plus" }), d.rows.length > 0 && linkBtn("Enter a month's pay", `#/staff/pay/${d.month}`, { cls: "main" })]),
    h("div", { cls: "card" }, d.rows.length ? table(cols, d.rows.map(r => ({ go: `staff/${r.party_id}`, cells: [h("a", { href: `#/staff/${r.party_id}` }, r.name, h("span", { cls: "sub" }, r.left_on ? `Left ${day(r.left_on)}` : r.job)), `${money(r.pay)} a ${r.per}`, r.owed > 0 ? money(r.owed) : "", r.owed < 0 ? money(-r.owed) : ""] })))
      : empty("No workers yet", "Add each worker once. After that, a month's pay takes one form", btn("Add a worker", () => edit(app), { cls: "main" }))),
    d.dues.length > 0 && h("div", { cls: "card" }, h("h2", {}, "Owed to the government"), table([["For", ""], ["Owed", "num r"], ["Pay by", "hide-s"], ["", "r"]], d.dues.map(([a, n, by]) => ({ cells: [a.replace(" payable", ""), money(n), `${ord(by)} of the month after the pay month${a.startsWith("TDS") ? ", and 30 April for March" : ""}`, n > 0 && btn("Record payment", () => form("journal", { debit: a, amount: said(n) }))] }))),
      h("p", { cls: "muted small", style: "padding:0 var(--pad) 16px" }, "Pay them yourself on the EPFO, ESIC and income tax sites, then record it here")),
    d.months.length > 0 && h("div", { cls: "card" }, h("h2", {}, "Months entered"), table([["Month", ""], ["Entry", "num"], ["Workers", "num r hide-s"], ["To pay", "num r"], ["", "r"]], d.months.map(m => ({ go: `entries/${m.id}`, cells: [named(m.month), h("a", { href: `#/entries/${m.id}` }, m.number), m.people, money(m.net), linkBtn("Wage slips", own(`/slips/${m.id}`), { target: "_blank", ic: "printer" })] })), { cls: "folio" }))];
}

function edit(app, w) {
  const v = w || { per: "month", joined: app.state.today, pf: 0, esi: 0 };
  const tick = (name, text, about) => h("label", { cls: "check wide" }, h("input", { type: "checkbox", name, checked: !!v[name] }), h("span", {}, text, h("span", { cls: "sub" }, about)));
  const save = async (staff, same) => {
    const r = await post("staff", { id: w?.party_id, staff, same });
    if (r.same) return setTimeout(() => dialog("Same person?", h("div", { cls: "fields" }, h("p", {}, `“${r.same}” is already saved as a customer or vendor. If this is the same person, their pay will be kept on the same name.`)), () => save(staff, true), "Yes, the same person"));
    await app.refresh();
    toast("Saved");
  };
  dialog(w ? "Edit details" : "Add a worker", h("div", { cls: "fields two" }, input({ name: "name", label: "Name", value: v.name }), input({ name: "job", label: "Work", value: v.job, required: false }),
    input({ name: "pay", label: "Pay, before anything is kept back", value: v.pay ? said(v.pay) : "" }), input({ name: "per", label: "For each", value: v.per, options: BOTH }),
    input({ name: "joined", label: "Joined on", type: "date", value: v.joined }), w && input({ name: "left_on", label: "Last day, if they left", type: "date", value: v.left_on, required: false }),
    tick("pf", "PF", "Keep back the worker's share and add the share of the business"), tick("esi", "ESI", "Keep back the worker's share and add the share of the business"),
    input({ name: "relative", label: "Father, mother or spouse", value: v.relative, required: false }), input({ name: "bank", label: "Bank account", value: v.bank, required: false }), input({ name: "uan", label: "UAN", value: v.uan, required: false }), input({ name: "esi_no", label: "ESI number", value: v.esi_no, required: false })),
    x => save(x));
}

async function worker(app, id) {
  const d = await get("worker", { id }), w = d.worker, owes = d.owed < 0;
  return [head(w.name, [w.job, w.left_on ? `left ${day(w.left_on)}` : `since ${day(w.joined)}`].filter(Boolean).join(", "), [btn("Edit details", () => edit(app, w), { ic: "pencil" }), btn(d.owed > 0 ? "Record payment" : "Give an advance", () => form("payment", { party: w.name, amount: d.owed > 0 ? said(d.owed) : "", purpose: "pay" }), { cls: "main" })], ["staff", "Staff"]),
    h("div", { cls: "card pad" }, h("p", { cls: "second small" }, owes ? "Advance taken" : d.owed ? "Pay owed" : "Nothing due"), h("p", { style: "font-size:24px;line-height:32px;font-weight:500;margin-bottom:16px" }, money(Math.abs(d.owed))),
      dl([["Pay", `${money(w.pay)} a ${w.per}`], ["Kept back", [w.pf && "PF", w.esi && "ESI"].filter(Boolean).join(" and ") || "Neither"], ...[["UAN", w.uan], ["ESI number", w.esi_no], ["Bank account", w.bank], ["Father, mother or spouse", w.relative]].filter(x => x[1])])),
    d.vendor > 0 && h("div", { cls: "notes", style: "margin-top:16px" }, note(`${money(d.vendor)} paid to ${w.name} earlier is on their account as a vendor, so it isn't taken off the pay. If it was an advance on pay, undo that payment under Entries and enter it again.`, true)),
    d.customer > 0 && h("div", { cls: "notes", style: "margin-top:16px" }, note(`${w.name} owes you ${money(d.customer)} on their account as a customer. It isn't taken off the pay.`, true)),
    d.slips.length > 0 && h("div", { cls: "card" }, h("h2", {}, "Wage slips"), table([["Month", ""], ["Net pay", "num r"], ["", "r"]], d.slips.map(([v, m, net]) => ({ cells: [named(m), money(net), linkBtn("Open to print", own(`/slips/${v}/${w.party_id}`), { target: "_blank", ic: "printer" })] })))),
    h("div", { cls: "card" }, h("h2", {}, "Account"), d.ledger.length ? table([["Date", "num"], ["Number", "num"], ["Type", ""], ["Paid +, earned −", "num r"], ["Balance", "num r"]], d.ledger.map(r => ({ go: `entries/${r.id}`, cells: [day(r.date), h("a", { href: `#/entries/${r.id}` }, r.number), r.title, money(r.amount), money(r.balance)] })), { cls: "folio" }) : empty("No entries yet", "Pay and advances show here"))];
}

async function payroll(app, ym) {
  const d = await get("payroll", { month: ym || app.state.today.slice(0, 7) }), left = d.rows.filter(r => !r.done), err = h("p", { cls: "err", role: "alert" }), ok = h("button", { cls: "btn main" }, "Check the pay");
  const box = (r, name, label, value) => h("input", { name, "data-id": r.id, "aria-label": `${label} for ${r.name}`, value, inputmode: "decimal", autocomplete: "off", style: "width:96px;text-align:right" });
  const row = r => ({ cells: [h("span", {}, r.name, h("span", { cls: "sub" }, `${money(r.pay)} a ${r.per}`)), ...(r.done ? [h("span", { cls: "muted" }, `In ${r.done}`), "", ""] : [box(r, "days", "Days paid", r.days), box(r, "extra", "Extra pay", ""), box(r, "tds", "TDS", "")])] });
  const f = h("form", { onsubmit: e => {
    e.preventDefault();
    act(ok, async () => {
      const { card } = await post("salary", { month: d.month, rows: left.map(r => ({ id: r.id, ...Object.fromEntries([...f.querySelectorAll(`[data-id="${r.id}"]`)].map(i => [i.name, i.value.trim()])) })) });
      f.dataset.draft = card.draft;
      show(card);
      toast("Check it in the panel, then confirm");
    }, err);
  } }, h("div", { cls: "card" }, d.rows.length ? table([["Name", ""], ["Days paid", "r"], ["Extra pay", "r"], ["TDS kept back", "r"]], d.rows.map(row)) : empty("Nobody worked in that month", "Workers show from the month they joined")),
    left.length > 0 && h("p", { cls: "muted small", style: "margin:12px 0" }, `A full month is ${d.full} days. ${d.full === d.length ? "Count paid holidays and weekly rest days in the days for monthly pay" : "For monthly pay, take off the days missed without pay"}. Extra pay is overtime, a bonus or anything else on top.`),
    left.length > 0 && h("div", { style: "display:flex;gap:12px;align-items:center" }, ok, err));
  return [head(`Pay for ${named(d.month)}`, "What each worker earned. Advances already taken are set off by themselves", null, ["staff", "Staff"]),
    h("div", { cls: "bar" }, input({ name: "month", label: "Month", type: "month", value: d.month, cls: "month" })), f].map(x => { x.querySelector?.("[name=month]")?.addEventListener("change", e => e.target.value && app.go(`staff/pay/${e.target.value}`)); return x; });
}
