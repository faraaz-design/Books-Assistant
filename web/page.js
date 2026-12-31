// Starts the page, draws the sidebar and opens the right screen for each address.
import { $, act, add, btn, dialog, empty, get, h, icon, input, menu, note, post, refocus, showing, toast } from "/ui.js";
import * as desk from "/desk.js";
import * as pages from "/pages.js";
import * as office from "/office.js";
import { bank } from "/bank.js";
import { scan } from "/scan.js";
import { staff } from "/staff.js";

const NAV = [
  [["house", "Home", ""], ["notebook-text", "Entries", "entries"], ["users", "Customers and vendors", "parties"], ["package", "Items", "items"], ["landmark", "Bank", "bank"], ["id-card", "Staff", "staff"]],
  [["chart-column", "Reports", "reports"], ["calendar-check", "Month-end", "month"], ["arrow-left-right", "Transfers", "transfers"]],
  [["list-checks", "Rules", "rules"], ["settings", "Settings", "settings"], ["history", "Log", "log"]],
];
const SCREENS = { "": pages.home, entries: pages.entries, parties: pages.parties, items: pages.items, bank, scan, staff, opening: office.opening, reports: office.reports, month: office.month, transfers: office.transfers, rules: office.rules, settings: office.settings, log: office.log };
const app = { state: null, go, refresh, desk, setState };
let shown = 0;

function route() {
  const [path, query] = location.hash.replace(/^#\/?/, "").split("?");
  return { parts: path.split("/").map(decodeURIComponent), q: new URLSearchParams(query || "") };
}
function go(path) { if (location.hash === `#/${path}`) draw(); else location.hash = `#/${path}`; }

async function draw(quiet) {
  const { parts, q } = route(), mine = ++shown, main = $("#main"), at = document.activeElement;
  const screen = SCREENS[parts[0]] || pages.home;
  sidebar(parts[0]);
  try {
    const el = await screen(app, parts.slice(1), q);
    if (mine !== shown) return;  // a newer screen was opened while this one was loading
    const wrap = h("div", { cls: "wrap" + (quiet ? "" : " enter") }, el);
    const top = quiet ? main.scrollTop : 0, now = main.contains(document.activeElement) ? document.activeElement : at;
    const kept = quiet ? [...main.querySelectorAll("form")].map(f => [...f.elements].some(x => x.type !== "checkbox" && (x.defaultValue ?? x.value) !== x.value) && f) : [];
    main.replaceChildren(wrap);
    wrap.querySelectorAll("form").forEach((f, i) => kept[i] && f.replaceWith(kept[i]));  // what was typed and not yet saved stays
    main.scrollTop = top;
    if (quiet || now.tagName !== "A") refocus(now); else if (document.activeElement === document.body) main.focus({ preventScroll: true });
    document.title = `${$("h1", main)?.textContent || "Books"} · ${app.state.company.name}`;
  } catch (e) {
    if (mine === shown) main.replaceChildren(h("div", { cls: "wrap" }, h("div", { cls: "head" }, h("h1", {}, "This page didn't open")), h("div", { cls: "card" }, empty(e.message, "Your books are safe.", btn("Try again", () => location.reload())))));
  }
}

function sidebar(now) {
  const s = app.state;
  $(".side").replaceChildren(
    h("button", { type: "button", cls: "company", "aria-haspopup": "menu", "aria-label": `${s.company.name}. Change company`, onclick: e => companies(e.currentTarget) }, h("img", { src: "/mark.svg", alt: "" }), h("span", {}, h("b", {}, s.company.name), h("small", {}, s.company.gstin)), icon("chevron-down")),
    ...NAV.map((group, i) => h("ul", { cls: i === 2 ? "end" : "" }, group.map(([ic, label, path]) => h("li", {}, h("a", { href: `#/${path}`, "aria-current": (now === path || (path === "items" && now === "opening")) && "page" }, icon(ic), h("span", {}, label)))))));
}

function companies(at) {
  menu(at, [...app.state.companies.map(c => [c.open ? "check" : "building-2", c.name, () => c.open || use(c.key)]), null, ["plus", "Add a company", addCompany]]);
}
async function use(key) {
  try { await post("company", { use: key }); showing(await setState()); desk.reset(app.state); go(""); toast(`${app.state.company.name} is open`); } catch (e) { toast(e.message); }
}
function addCompany() {
  dialog("Add a company", h("div", { cls: "fields" }, h("p", { cls: "second" }, "Each company keeps its own books in its own file."),
    [{ name: "name", label: "Company name" }, { name: "gstin", label: "GSTIN" }, { name: "address", label: "Address, as it should print on invoices" }, { name: "invoice_prefix", label: "Invoice numbers start with", value: "INV/" },
      { name: "first_invoice_number", label: "First invoice number", value: "1" }].map(f => input(f))),
    async v => { await post("company", { company: v }); showing(await setState()); desk.reset(app.state); go("opening"); toast(`${app.state.company.name} is open`); }, "Add company");
}

async function setState() { app.state = await get("state"); desk.update(app.state); return app.state; }
async function refresh() { await setState(); await draw(true); }

async function begin() {
  const sprite = new DOMParser().parseFromString(await (await fetch("/icons.svg")).text(), "image/svg+xml").documentElement;
  sprite.style.display = "none";
  document.body.append(sprite);
  app.state = showing(await get("state"));
  $(".skip").addEventListener("click", e => { e.preventDefault(); $("#main").focus(); });  // "#main" would be read as the address of a screen
  addEventListener("hashchange", () => { desk.close(); draw(); });
  addEventListener("keydown", e => {
    if (e.key === "Escape" && !$("dialog[open]") && !$(".menu")) desk.close();
    if (e.key === "/" && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) && !$("dialog[open]")) { e.preventDefault(); desk.open(); $("#say").focus(); }
  });
  desk.start(app.state, refresh);
  await draw();
}
begin().catch(e => $("#main").replaceChildren(h("div", { cls: "wrap" }, h("div", { cls: "head" }, h("h1", {}, "Books")), h("div", { cls: "card pad" }, note(e.message, true)))));
