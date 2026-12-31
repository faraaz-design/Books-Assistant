// A vendor's bill from a photo or a PDF. What was read sits beside the picture, and is checked before an entry is made.
import { $, act, btn, dialog, h, input, linkBtn, money, note, own, post, upload, values } from "/ui.js";
import { form, show } from "/desk.js";
import { head } from "/pages.js";

let now = null;  // the bill being checked
const SPOTS = { party: "vendor", gstin: "vendor_gstin", address: "vendor_address", bill_no: "bill_no", date: "date", discount: "discount", bill_total: "total" };

/* A photo is stored upright and no larger than the reader needs, so a picture from any phone will do. */
async function ready(file, turn) {
  if (file.type === "application/pdf" || /\.pdf$/i.test(file.name)) return file;
  let pic;
  try { pic = await createImageBitmap(file); } catch { throw Error("This picture can't be opened. Save it as a JPG or PNG, or choose a PDF"); }
  const s = Math.min(1, 2600 / Math.max(pic.width, pic.height)), w = Math.round(pic.width * s), t = Math.round(pic.height * s);
  const c = h("canvas"), x = c.getContext("2d");
  [c.width, c.height] = turn ? [t, w] : [w, t];
  x.fillStyle = "#fff";
  x.fillRect(0, 0, c.width, c.height);
  if (turn) { x.translate(t, 0); x.rotate(Math.PI / 2); }
  x.drawImage(pic, 0, 0, w, t);
  const blob = await new Promise(done => c.toBlob(done, "image/jpeg", 0.9));
  return new File([blob], file.name.replace(/\.\w+$/, "") + ".jpg", { type: "image/jpeg" });
}

export async function scan(app) {
  const company = app.state.companies.find(c => c.open).key;
  if (now && now.company !== company) now = null;
  if (now?.draft && !app.state.open.some(c => c.draft === now.draft)) now = null;  // its entry is posted or cancelled
  const pick = h("input", { type: "file", hidden: true, accept: ".jpg,.jpeg,.png,.webp,.pdf", "aria-label": "Photo or PDF of a bill", onchange: e => { const f = e.target.files[0]; e.target.value = ""; if (f) take(f); } });
  const page = h("div", {}), draw = () => page.replaceChildren(...(now ? check(app, choose, take) : start(choose)));
  const choose = (label, more) => btn(label, () => pick.click(), more);
  async function take(file, turn) {
    const wait = h("p", { cls: "wait", role: "status" }, h("i"), "Reading the bill"), slow = setTimeout(() => { wait.lastChild.textContent = "Still reading. A photo can take a minute on a slow computer."; }, 8000);
    page.replaceChildren(head("Scan a bill", file.name), h("div", { cls: "card pad" }, wait));
    try {
      const sent = await ready(file, turn), r = await upload("bill", sent);
      const open = got => { now = { ...got, sent, company }; draw(); if (document.activeElement === document.body) $("#main").focus(); };
      if (r.locked) { draw(); dialog("This file is locked", h("div", { cls: "fields" }, h("p", { cls: "second" }, r.text), input({ name: "password", label: "Password", type: "password" })), async v => { const next = await post("bill_again", { file: r.file, password: v.password }); if (next.locked) throw Error(next.text); open(next); }, "Open"); }
      else open(r);
    } catch (e) { page.replaceChildren(...start(choose, e.message)); }
    finally { clearTimeout(slow); }
  }
  draw();
  return [page, pick];
}

const start = (choose, problem) => [head("Scan a bill", "A vendor's bill, read on this computer. You check every figure before anything is saved"),
  h("div", { cls: "card pad notes" }, problem && note(problem, true), h("div", { cls: "empty" }, h("b", {}, "Choose a photo or PDF"), "Take the photo from straight above, in good light, with the whole bill in view", h("div", {}, choose("Choose a file", { cls: "main", ic: "camera" }))))];

function check(app, choose, take) {
  const b = now.bill, tax = ["cgst", "sgst", "igst"].filter(k => +b[k]), taxed = tax.length || b.items.some(i => +i.rate);
  const f = (name, label, value, more = {}) => input({ name, label, value, ...more }, app.state);
  const rows = h("div", { cls: "fields" });
  const row = (i = {}, n = -1) => {
    const el = h("div", { cls: "goods-row", "data-spot": n < 0 ? "" : `item:${n}` }, input({ name: "name", label: "Item", value: i.name, suggest: "items", cls: "wide" }, app.state), input({ name: "qty", label: "Quantity", value: i.qty }), input({ name: "unit", label: "Unit", value: i.unit || "", options: [["", "As saved"], ...app.state.units.map(u => [u, u])] }),
      input({ name: "amount", label: "Amount", value: i.amount }), input({ name: "hsn", label: "HSN", value: i.hsn }), input({ name: "rate", label: "GST %", value: i.rate }), h("div", { style: "align-self:end" }, btn("Remove", () => { now.typed = true; el.remove(); rows.querySelector("input")?.focus(); }, { "aria-label": `Remove ${i.name || "this item"}` })));
    return el;
  };
  rows.append(...b.items.map(row), ...b.charges.map(c => row({ name: c.name, qty: "1", unit: "nos", amount: c.amount })), ...(b.items.length || b.charges.length ? [] : [row()]));
  const err = h("p", { cls: "err", role: "alert" }), ok = h("button", { cls: "btn main" }, "Check entry");
  const el = now.form ||= h("form", { cls: "fields two", oninput: () => { now.typed = true; }, onfocusin: e => point(e.target), onsubmit: e => {
    e.preventDefault();
    act(ok, async () => {
      const v = Object.fromEntries(Object.entries(values(el)).filter(([k]) => k in SPOTS || k === "gst_mode"));
      const items = [...rows.children].map(r => Object.fromEntries([...r.querySelectorAll("input,select")].map(i => [i.name, i.value.trim()])));
      if (now.draft) show((await post("cancel", { draft: now.draft })).card, true);
      const card = (await post("bill", { file: now.file, fields: { ...v, items, tax: Object.fromEntries(tax.map(k => [k, b[k]])) } })).card;
      now.draft = card.draft;
      app.state.open.push(card);
      show(card);
    }, err);
  } },
    f("party", "Vendor", b.vendor, { suggest: "parties", cls: "wide" }), f("gstin", "GSTIN", b.vendor_gstin, { required: false }), f("address", "Address", b.vendor_address, { required: false }),
    f("bill_no", "Bill number", b.bill_no), f("date", "Bill date", b.date),
    h("div", { cls: "wide" }, rows), h("div", { cls: "wide" }, h("button", { type: "button", cls: "link small", onclick: () => { now.typed = true; rows.append(row()); rows.lastChild.querySelector("input").focus(); } }, "Add another item")),
    f("gst_mode", "GST", b.inclusive == null ? (taxed || b.vendor_gstin ? "" : "none") : b.inclusive ? "included" : "extra", { cls: "wide", options: [["", "Choose"], ["extra", "Added on top of the amounts"], ["included", "Already in the amounts"], ["none", "No GST on this bill"]] }),
    f("discount", "Discount in rupees", b.discount), f("bill_total", "Bill total", b.total),
    tax.length > 0 && h("p", { cls: "second small wide" }, `The bill prints ${tax.map(k => `${k.toUpperCase()} ${money(Math.round(b[k] * 100))}`).join(", ")}. This is compared with the tax on the items.`),
    h("div", { cls: "wide" }, err), h("div", { cls: "buttons wide" }, ok, btn("Save as an expense", () => form("expense", { file: now.file, amount: el.elements.bill_total.value, date: el.elements.date.value, note: [el.elements.party.value, el.elements.bill_no.value && `bill ${el.elements.bill_no.value}`].filter(Boolean).join(", ") }))));
  const notes = [now.seen && note(`This same file is already on ${now.seen.number}.`, true), now.known && h("p", { cls: "second small" }, "The GSTIN is one you have saved, so that name is used."), ...b.problems.map(t => note(t))].filter(Boolean);
  return [head("Check the bill", `${now.name}. Press on a box to see where it was read`, [now.photo && btn("Turn the photo", () => now.typed ? dialog("Turn the photo", h("p", { cls: "second" }, "The bill is read again, and what you typed for it is replaced."), () => { take(now.sent, true); }, "Turn it") : take(now.sent, true)), choose("Another bill")]),
    h("div", { cls: "scan" }, picture(), h("div", { cls: "card pad" }, notes.length ? h("div", { cls: "notes", style: "margin-bottom:16px" }, notes) : null, el))];
}

function picture() {
  const near = btn("Closer", () => zoom(!$(".sheet").classList.contains("near")));
  return h("div", { cls: "card bill-view" }, h("div", { cls: "frame", tabIndex: 0, role: "group", "aria-label": "The bill" }, h("div", { cls: "sheet" }, now.pages.map((p, i) => h("figure", {}, h("img", { src: own(`/scan/${now.file}/${i}`), alt: `Page ${i + 1} of the bill` }), h("i", { cls: "spot", hidden: true }))))),
    h("div", { cls: "buttons" }, near, linkBtn("Open it large", own(`/scan/${now.file}/0`), { target: "_blank" })));
}
function zoom(on) { $(".sheet").classList.toggle("near", on); $(".bill-view .btn").textContent = on ? "Whole page" : "Closer"; }

/* Brings the place a value was read from into view. */
function point(el) {
  const at = now?.bill.where[SPOTS[el.name] || el.closest("[data-spot]")?.dataset.spot], figures = document.querySelectorAll(".sheet figure");
  document.querySelectorAll(".spot").forEach(s => { s.hidden = true; });
  if (!at || !figures[at[0]]) return;
  const [page, x, y, w, t] = at, fig = figures[page], spot = $(".spot", fig), [pw, pt] = now.pages[page], frame = $(".bill-view .frame");
  zoom(w < pw * 0.7);
  Object.assign(spot.style, { left: `${x / pw * 100}%`, top: `${y / pt * 100}%`, width: `${w / pw * 100}%`, height: `${t / pt * 100}%` });
  spot.hidden = false;
  frame.scrollTo({ left: fig.offsetLeft + (x + w / 2) / pw * fig.offsetWidth - frame.clientWidth / 2, top: fig.offsetTop + (y + t / 2) / pt * fig.offsetHeight - frame.clientHeight / 2, behavior: matchMedia("(prefers-reduced-motion:reduce)").matches ? "auto" : "smooth" });
}
