// Small helpers. Everything from the server is put on the page as text, never as HTML.
export const $ = (q, el = document) => el.querySelector(q);

export function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k in el && k !== "list" && typeof v !== "string") el[k] = v;
    else el.setAttribute(k === "cls" ? "class" : k, v === true ? "" : v);
  }
  add(el, kids);
  return el;
}

export function add(el, kids) {
  for (const k of [kids].flat(9)) if (k != null && k !== false) el.append(k.nodeType ? k : rupee(String(k)));
  return el;
}

export function icon(name) {
  const ns = "http://www.w3.org/2000/svg", s = document.createElementNS(ns, "svg"), u = document.createElementNS(ns, "use");
  u.setAttribute("href", `#${name}`);
  s.setAttribute("aria-hidden", "true");
  s.append(u);
  return s;
}

export const rupee = s => s.replace(/\bRs -(?=\d)/g, "−₹").replace(/\bRs (?=\d)/g, "₹").replace(/^-(?=\d)/, "−");

function grouped(n) {
  const s = String(n);
  return s.length > 3 ? s.slice(0, -3).replace(/\B(?=(\d\d)+$)/g, ",") + "," + s.slice(-3) : s;
}
// Paise to rupees. The books send whole numbers of paise, so nothing is rounded here except in round().
export const money = p => (p < 0 ? "−₹" : "₹") + grouped(Math.floor(Math.abs(p) / 100)) + "." + String(Math.abs(p) % 100).padStart(2, "0");
export const round = p => (p < 0 ? "−₹" : "₹") + grouped(Math.round(Math.abs(p) / 100));

const MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");
const LONG = "January February March April May June July August September October November December".split(" ");
export const day = iso => iso ? `${+iso.slice(8, 10)} ${MONTHS[iso.slice(5, 7) - 1]} ${iso.slice(0, 4)}` : "";
export const month = iso => `${LONG[iso.slice(5, 7) - 1]} ${iso.slice(0, 4)}`;
export const shortMonth = iso => MONTHS[iso.slice(5, 7) - 1];
export function lastDay(ym) { return `${ym}-${String(new Date(Date.UTC(+ym.slice(0, 4), +ym.slice(5, 7), 0)).getUTCDate()).padStart(2, "0")}`; }
export function monthsBack(ym, n) { const d = new Date(Date.UTC(+ym.slice(0, 4), +ym.slice(5, 7) - 1 - n, 1)); return d.toISOString().slice(0, 7); }

async function reply(r) {
  let body;
  try { body = await r.json(); } catch { throw Error("The app gave an answer this page can't read. Close its window and start it again."); }
  if (!r.ok) throw Error(body.error || "That didn't work");
  return body;
}
let company = "";  // the one this tab shows. When another tab has opened a different one, the app refuses instead of mixing them
export const showing = state => { company = state.companies.find(c => c.open)?.key || ""; return state; };
export const own = href => `${href}${href.includes("?") ? "&" : "?"}company=${encodeURIComponent(company)}`;  // a link can't send a header
const gone = () => { throw Error("The app isn't running. Start it again with start.bat, then try once more."); };
export const get = (path, q = {}) => fetch(`/api/${path}?${new URLSearchParams(Object.entries(q).filter(([, v]) => v !== "" && v != null))}`, { headers: { "X-Company": company } }).catch(gone).then(reply);
export const post = (path, body) => fetch(`/api/${path}`, { method: "POST", headers: { "Content-Type": "application/json", "X-Books": "1", "X-Company": company }, body: JSON.stringify(body) }).catch(gone).then(reply);

/* Sends a file to be read. Nothing is kept until the user agrees to what was read. */
export const upload = (what, file) => fetch(`/api/upload/${what}?${new URLSearchParams({ name: file.name })}`, { method: "POST", headers: { "Content-Type": "application/octet-stream", "X-Books": "1", "X-Company": company }, body: file }).catch(gone).then(reply);

/* Asks for a file here, so that a refusal is shown on the page and not as a failed download. */
export async function download(href) {
  const r = await fetch(own(href)).catch(gone);
  if (!r.ok) throw Error(await r.text());
  const a = h("a", { href: URL.createObjectURL(await r.blob()), download: r.headers.get("Content-Disposition").match(/filename="(.+)"/)[1] });
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 60000);
}

let timer;
export function toast(text) {
  const t = $("#toast");
  t.textContent = rupee(text);
  t.classList.add("on");
  clearTimeout(timer);
  timer = setTimeout(() => t.classList.remove("on"), 4200);
}

export const btn = (label, onclick, { cls = "", ic, ...more } = {}) => h("button", { type: "button", cls: `btn ${cls}`, onclick, ...more }, ic && icon(ic), label);
export const linkBtn = (label, href, { cls = "", ic, ...more } = {}) => h("a", { cls: `btn ${cls}`, href, ...more }, ic && icon(ic), label);

/* Keeps the keyboard's place: back to a control that was switched off, or to the same one after its part of the page was drawn again. */
export function refocus(el) {
  if (document.activeElement !== document.body || el === document.body) return;
  const name = x => x.getAttribute("aria-label") || x.name || x.textContent, like = root => [...root.querySelectorAll(el.tagName)].filter(x => name(x) === name(el));
  ((el.isConnected ? el : like(document)[Math.max(0, like(el.getRootNode()).indexOf(el))]) || $("#main")).focus({ preventScroll: true });
}

/* Runs an action behind a button: no double clicks, and any problem is shown next to it. */
export async function act(el, fn, errors) {
  if (el?.disabled) return;
  const had = el && document.activeElement === el;
  if (el) el.disabled = true;
  if (errors) errors.textContent = "";
  try { return await fn(); }
  catch (e) { if (errors) errors.textContent = rupee(e.message); else toast(e.message); }
  finally { if (el) el.disabled = false; if (had) refocus(el); }
}

let made = 0;
/* f: {name, label, value, required, options, suggest, type, hint} */
export function input(f, names) {
  const id = `f${++made}`;
  let el;
  if (f.options) {
    el = h("select", { name: f.name, id }, f.options.map(([v, t]) => h("option", { value: v, selected: v === f.value }, t)));
  } else {
    el = h("input", { name: f.name, id, type: f.type || (f.name.endsWith("date") || f.name === "from" || f.name === "to" ? "date" : "text"), value: String(f.value ?? ""), autocomplete: "off", placeholder: f.hint,
      inputmode: /^(qty|price|amount|rate|hsn|discount|bill_total|back|days)/.test(f.name) ? "decimal" : null });
    if (f.suggest) {
      el.setAttribute("list", id + "l");
      return h("label", { cls: "f " + (f.cls || "") }, h("span", {}, f.label), el, h("datalist", { id: id + "l" }, (names?.[f.suggest] || []).map(n => h("option", { value: n }))));
    }
  }
  return h("label", { cls: "f " + (f.cls || "") }, h("span", {}, f.label, f.required === false && h("span", { cls: "muted" }, " · optional")), el);
}
export const values = form => Object.fromEntries([...form.elements].filter(e => e.name).map(e => [e.name, e.type === "checkbox" ? e.checked : e.value.trim()]));

/* go = null: only something to read, with one button. */
export function dialog(title, body, go, label = "Save", cls = "main") {
  const err = h("p", { cls: "err", role: "alert" });
  const ok = h("button", { cls: `btn ${cls}` }, label);
  const d = h("dialog", { "aria-label": title }, h("form", { method: "dialog", onsubmit: e => {
    e.preventDefault();
    act(ok, async () => { await go?.(values(e.target)); d.close(); }, err);
  } }, h("h2", {}, title), body, err, h("div", { cls: "buttons" }, go && btn("Cancel", () => d.close()), ok)));
  const back = document.activeElement;
  d.addEventListener("close", () => { d.remove(); refocus(back); });
  document.body.append(d);
  d.showModal();
  if (!go) d.scrollTop = 0;
  return d;
}

export function menu(at, items) {
  $(".menu")?.remove();
  const back = document.activeElement;
  const close = () => { m.remove(); removeEventListener("pointerdown", away, true); };
  const away = e => m.contains(e.target) || close();
  const m = h("div", { cls: "menu", role: "menu", onkeydown: e => {
    const all = [...m.querySelectorAll("button")], i = all.indexOf(document.activeElement);
    if (e.key === "Escape" || e.key === "Tab") { e.stopPropagation(); close(); back?.focus(); }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); all[(i + (e.key === "ArrowDown" ? 1 : all.length - 1)) % all.length].focus(); }
  } }, items.map(i => i ? h("button", { type: "button", role: "menuitem", onclick: () => { close(); back?.focus(); i[2](); } }, icon(i[0]), i[1]) : h("hr")));
  document.body.append(m);
  const r = at.getBoundingClientRect(), w = m.offsetWidth, t = m.offsetHeight;
  m.style.left = Math.max(8, Math.min(r.left, innerWidth - w - 8)) + "px";
  m.style.top = (r.bottom + t + 8 < innerHeight ? r.bottom + 6 : Math.max(8, r.top - t - 6)) + "px";
  addEventListener("pointerdown", away, true);
  $("button", m).focus();
}

export const more = (label, ...kids) => h("details", {}, h("summary", {}, icon("chevron-right"), label), ...kids);
export const dl = rows => h("dl", { cls: "dl" }, rows.map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)]));
export const note = (text, stop) => h("p", { cls: "note" + (stop ? " stop" : "") }, icon("triangle-alert"), h("span", {}, text));
export const empty = (title, text, ...kids) => h("div", { cls: "empty" }, h("b", {}, title), text, kids.length ? h("div", {}, kids) : null);
