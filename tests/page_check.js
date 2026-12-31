// Run by test_page.py: node page_check.js <port> <id of a sale that was returned> [part of a name]. Prints one line for each check that fails.
const { chromium } = require("playwright");
const [port, sale, only = ""] = process.argv.slice(2);
let p;
const busy = new Set();  // requests on their way
const settle = async () => { for (let i = 0, quiet = 0; i < 80 && quiet < 3; i++) { await p.waitForTimeout(60); quiet = busy.size ? 0 : quiet + 1; } };  // until nothing is being asked for a while
const at = async s => { await p.evaluate(x => { location.hash = "#/" + x; }, s); await settle(); };
const focus = () => p.evaluate(() => { const a = document.activeElement; return a.getAttribute("aria-label") || a.name || a.id || (a.tagName === "BUTTON" ? a.textContent : a.tagName); });
const press = async (sel, key = "Enter") => { await p.focus(sel); await p.keyboard.press(key); await settle(); };
const click = async sel => { await p.click(sel); await settle(); };
const form = async (name, boxes) => {
  await p.click("#form-menu");
  await p.click(`.menu button:has-text("${name}")`);
  for (const [k, v] of Object.entries(boxes)) await (/category|account|mode/.test(k) ? p.selectOption(`#thread form [name=${k}]`, v) : p.fill(`#thread form [name=${k}]`, v));
  await click("#thread form .btn.main");
};
const EXPENSE = { amount: "120", category: { index: 1 }, account: "Cash" };
const paste = (sel, text) => p.locator(sel).first().evaluate((e, t) => { const d = new DataTransfer(); d.setData("text", t); e.dispatchEvent(new ClipboardEvent("paste", { clipboardData: d, bubbles: true, cancelable: true })); }, text);
const boxes = (part, name) => p.locator(`[data-part=${part}] [name=${name}]`).evaluateAll(all => all.map(x => x.value).filter(Boolean));

// name: [what it does and returns, what must come back]
const CHECKS = {
  "skip link stays on the screen": [async () => { await at("entries"); await press(".skip"); return [await p.textContent("main h1"), await focus()]; }, ["Entries", "main"]],
  "focus after a sidebar link": [async () => { await press(".side a[href='#/items']"); return focus(); }, "main"],
  "focus after a dialog that redraws": [async () => { await at("items/1"); await press(".head .btn"); await press("dialog .btn.main"); return [await p.locator("dialog").count(), await focus()]; }, [0, "Change HSN or GST rate"]],
  "focus after the month changes": [async () => { await at("month"); await press("input[type=month]", "ArrowDown"); return focus(); }, "Month"],
  "focus after a sheet moves up": [async () => { await at("month"); await click("summary:has-text('Choose sheets')"); const b = "li:nth-child(4) [aria-label^=Move]", name = await p.getAttribute(b, "aria-label"); await press(b); return await focus() === name; }, true],
  "focus after edit": [async () => { await form("Expense", EXPENSE); await press("#thread .btn:has-text('Edit')"); return focus(); }, "date"],
  "focus on a blocked preview": [async () => { await form("Expense", { ...EXPENSE, date: "2099-01-01" }); return focus(); }, "Edit"],
  "amounts fit their boxes at 1280": [async () => {
    await p.setViewportSize({ width: 1280, height: 720 });
    await p.route("**/api/home*", async r => { const j = await (await r.fetch()).json(); j.receivables.total = 499999900; await r.fulfill({ json: j }); });
    await at("items");
    await at("");
    return p.locator(".stats strong").evaluateAll(all => all.filter(x => x.scrollWidth > x.clientWidth).map(x => x.textContent));
  }, []],
  "tab closes a menu": [async () => { await press(".company"); await p.keyboard.press("Tab"); return p.locator(".menu").count(); }, 0],
  "narrow window: panel takes the typing, escape in its menu keeps it": [async () => {
    await p.setViewportSize({ width: 1100, height: 700 });
    await press("main .only-small");
    const first = await focus();
    await press("#form-menu");
    await p.keyboard.press("Escape");
    return [first, await p.locator("#desk.on").count()];
  }, ["What happened", 1]],
  "linked entry has a link": [async () => { await at(`entries/${sale}`); return p.locator("main .card:has(h2:text('Linked')) tbody a").count(); }, 1],
  "typed settings outlive another save": [async () => { await at("settings"); await p.fill("[name=phone]", "01942450000"); await click("form:has([name=model]) .btn"); return p.inputValue("[name=phone]"); }, "01942450000"],
  "back up now uses the folder in the box": [async () => { await at("settings"); await p.fill("[name=backup_folder]", "other copies"); await click(".btn:has-text('Back up now')"); return [(await p.textContent("#toast")).includes("other copies"), await p.inputValue("[name=backup_folder]")]; }, [true, "other copies"]],
  "a changed limit shows its date": [async () => { await at("settings"); await click("[aria-label^='Change Longest']"); await p.fill("dialog [name=source]", "CA"); await click("dialog .btn.main"); return (await p.textContent("tr:has-text('Longest') td:nth-child(3)")) !== ""; }, true],
  "typed opening rows outlive a cancel": [async () => {
    await at("opening");
    await p.locator("[data-part=parties] [name=name]").first().fill("Test Traders");
    await p.locator("[data-part=parties] [name=i_owe]").first().fill("500");
    await click("main form .btn.main");
    await click("#thread .slip:has-text('Test Traders') .btn:has-text('Cancel')");
    return boxes("parties", "name");
  }, ["Test Traders"]],
  "opening checked again leaves one card": [async () => {
    await at("opening");
    await p.locator("[data-part=parties] [name=name]").first().fill("Once Traders");
    for (const n of ["500", "600"]) { await p.locator("[data-part=parties] [name=i_owe]").first().fill(n); await click("main form .btn.main"); }
    return p.locator("#thread .slip:has-text('Once Traders') .btn:has-text('Confirm')").count();
  }, 1],
  "rows pasted from Excel": [async () => {
    await at("opening");
    await paste("[data-part=parties] [name=name]", 'Bhat Traders\t\t"8,250"\t\t"12 ""Old"" Road\nPampore"\r\nMir Stores\t₹ 500\r\n');
    await paste("[data-part=items] [name=name]", "Saffron\t100\tGms\t210\r\n");
    return [await boxes("parties", "name"), await boxes("parties", "address"), await boxes("parties", "i_owe"), await boxes("items", "unit")];
  }, [["Bhat Traders", "Mir Stores"], ['12 "Old" Road, Pampore'], ["8,250"], ["Gms"]]],
  "filters outlive a new entry": [async () => { await at("entries"); await p.fill("[name=q]", "kirana"); await p.waitForTimeout(300); await settle(); await form("Expense", EXPENSE); await click("#thread .slip:last-child .btn:has-text('Confirm')"); return [await p.inputValue("[name=q]"), await p.locator("main tbody tr").count()]; }, ["kirana", 2]],
  "enter pressed twice posts nothing unread": [async () => {
    const before = await p.evaluate(async () => (await (await fetch("/api/entries?type=expense")).json()).rows.length);
    await form("Expense", EXPENSE);
    await p.focus("#thread .slip:last-child .btn:has-text('Edit')");
    await form("Expense", { ...EXPENSE, amount: "130" });
    await p.waitForTimeout(700);
    await p.locator("#thread .slip:last-child .btn:has-text('Confirm')").click();
    await settle();
    await p.waitForTimeout(700);
    const old = p.locator("#thread .slip:has-text('120.00') .btn:has-text('Confirm')").last();
    await old.focus();
    await p.keyboard.press("Enter");
    await p.waitForTimeout(250);
    await p.keyboard.press("Enter");
    await settle();
    const after = await p.evaluate(async () => (await (await fetch("/api/entries?type=expense")).json()).rows.length);
    return [after - before, (await p.textContent("#thread")).includes("changed since you looked")];
  }, [1, true]],
  "Enter held down saves nothing": [async () => {
    await form("Expense", { ...EXPENSE, amount: "777" });
    await p.waitForTimeout(700);
    const ok = "#thread .slip:last-child .btn:has-text('Confirm')";
    await p.focus(ok);
    await p.evaluate(() => { document.activeElement.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", repeat: true, bubbles: true, cancelable: true })) && document.activeElement.click(); });  // what the browser does itself: a press unless the page says no
    await settle();
    return p.locator(ok).count();
  }, 1],
  "a kind read wrong is put right in one press": [async () => {
    const card = (kind, title) => ({ card: { draft: kind === "receipt" ? 901 : 902, message: "Rashid 5000", status: "open", kind, preview: { title, total: "5,000.00", rows: [["Name", "Rashid"]], lines: [], warnings: [], blocked: [], entries: [], edits: [], hash: "x" } } });
    const asked = [];
    await p.route("**/api/chat", r => { const b = r.request().postDataJSON(); asked.push(b.kind); return r.fulfill({ json: b.kind ? card("payment", "Money paid") : card("receipt", "Money received") }); });
    await p.route("**/api/cancel", r => { asked.push("cancel"); return r.fulfill({ json: { card: {} } }); });
    await p.fill("#say", "Rashid 5000");
    await click("#send");
    await click("#thread .slip:last-child .link:text-is('Change')");
    await click("#thread .slip:last-child .btn:has-text('Money paid')");
    return [asked, await p.locator("#thread .slip:has-text('Money received')").count(), await p.locator("#thread .slip:last-child .total").textContent()];
  }, [["", "cancel", "payment"], 0, "Money paid₹5,000.00"]],
  "a red line never crosses an entry number": [async () => {
    const gaps = [];
    for (const width of [1366, 1536, 390]) {
      await p.setViewportSize({ width, height: 768 });
      await at("entries");
      gaps.push(await p.locator(".folio tbody td:nth-child(2)").first().evaluate(td => parseFloat(getComputedStyle(td).paddingLeft) >= 14));
    }
    return gaps;
  }, [true, true, true]],
  "an amount is found with its rupee sign": [async () => { await at("entries"); await p.fill("[name=q]", "₹2,940.00"); await p.waitForTimeout(300); await settle(); return p.locator("main tbody tr").count(); }, 2],
  "period button follows typed dates": [async () => { await at("reports/sales_register"); await p.fill("[name=from]", "2026-10-05"); await settle(); return p.locator(".seg [aria-pressed=true]").count(); }, 0],
  "a late answer does not replace a newer one": [async () => {
    await at("reports/day_book");
    await p.route("**/api/report*from=2020*", async r => { await new Promise(go => setTimeout(go, 300)); await r.continue(); });
    await p.fill("[name=from]", "2020-01-01");
    await p.fill("[name=from]", "2026-10-05");
    await p.waitForTimeout(400);
    await settle();
    return (await p.textContent("main .second")).startsWith("5 Oct 2026");
  }, true],
  "use this keeps an HSN it can't read": [async () => {
    await p.route("**/api/rates*", r => r.fulfill({ json: { made: "2026-12-26", note: "", rows: [{ text: "Nuts", rate: "12", hsn: "0801, 0802", serial: "1", notification: "9/2025", link: "" }] } }));
    await at("items/1");
    await click(".head .btn");
    await click("dialog summary");
    await click("dialog button:has-text('Use this')");
    return [await p.inputValue("dialog [name=hsn]"), await p.inputValue("dialog [name=rate]")];
  }, ["0802", "12"]],
  "half saved details are shown": [async () => { await at("parties/1"); await click(".btn:has-text('Edit details')"); await p.fill("dialog [name=name]", "Test Kirana Store"); await p.fill("dialog [name=days]", "999"); await click("dialog .btn.main"); await click("dialog .btn:has-text('Cancel')"); return p.textContent("main h1"); }, "Test Kirana Store"],
  "a refused file is explained on the page": [async () => { await at("transfers/tally"); await p.locator("main tbody input").first().check(); await click(".btn:has-text('Save as file')"); return (await p.locator("main .err").textContent()).includes("Opening balances"); }, true],
  "a file for Busy can be marked as imported": [async () => {
    await at("transfers/busy");
    const rows = await p.locator("main tbody tr").count();
    await p.locator("main tbody input").first().check();
    await click(".btn:has-text('Mark as imported')");
    await click("dialog .btn.main");
    return rows - await p.locator("main tbody tr").count();
  }, 1],
  "a missed backup is on the home page": [async () => {
    await p.route("**/api/home*", async r => { const j = await (await r.fetch()).json(); await r.fulfill({ json: { ...j, no_backup: "No backup was made today" } }); });
    await at("items");
    await at("");
    return (await p.textContent("main")).includes("No backup was made today");
  }, true],
  "more than 50 ticked, and names to add by hand": [async () => {
    await p.route("**/api/transfers*", async r => { const j = await (await r.fetch()).json(); j.rows = Array.from({ length: 60 }, (_, i) => ({ ...j.rows[0], id: i + 1 })); await r.fulfill({ json: j }); });
    await p.route("**/api/transfer", r => r.fulfill({ json: { rows: [{ name: "IGST5", kind: "tax", note: "Add this one yourself" }] } }));
    await at("transfers/zoho");
    await p.check("main thead input");
    await click(".btn:has-text('Check names')");
    const text = await p.textContent("main .wrap");
    return [text.includes("first 50 of the 60"), text.includes("Add this one yourself")];
  }, [true, true]],
  "a note on a recorded entry is shown": [async () => {
    await p.route("**/api/transfers*", async r => { const j = await (await r.fetch()).json(); j.programs.forEach(x => { x.options.live = true; }); await r.fulfill({ json: j }); });
    await p.route("**/api/transfer", r => r.fulfill({ json: { rows: [{ id: 1, status: "sent", detail: "The total differs by 0.01" }, { id: 2, status: "sent", detail: "" }] } }));
    await at("items");
    await at("transfers/zoho");
    await p.check("main thead input");
    await click(".btn:text-is('Send')");
    await click("dialog .btn.main");
    const text = await p.locator("dialog").last().textContent();
    await click("dialog .btn.main:has-text('Done')");
    return [text.includes("differs by 0.01"), await p.locator("dialog").count()];
  }, [true, 0]],
  "from a worker to a wage slip": [async () => {
    await at("staff");
    await p.locator(".btn:has-text('Add a worker')").first().click();
    for (const [k, v] of [["name", "Bashir Ali"], ["pay", "15000"], ["joined", "2026-04-01"]]) await p.fill(`dialog [name=${k}]`, v);
    await click("dialog .btn.main");
    await at("staff/pay/2026-11");
    await p.fill("[aria-label='Extra pay for Bashir Ali']", "500");
    await click("main .btn.main");
    await p.waitForTimeout(700);
    await click("#thread .slip:last-child .btn:has-text('Confirm')");
    const left = await p.locator("main [name=extra]").evaluateAll(xs => xs.map(x => x.value).join(""));
    await at("staff/pay/2026-12");
    await click("main .btn.main");
    await p.waitForTimeout(700);
    await at("staff/pay/2026-10");
    await p.fill("[aria-label='Extra pay for Bashir Ali']", "777");
    await click("#thread .slip:last-child .btn:has-text('Confirm')");
    const kept = await p.inputValue("[aria-label='Extra pay for Bashir Ali']");  // another month's form is left alone
    await at("staff");
    const [slip] = await Promise.all([p.waitForEvent("popup"), p.locator("a:has-text('Wage slips')").last().click()]);
    await slip.waitForLoadState();
    const text = await slip.textContent("body");
    await slip.close();
    return [text.includes("Bashir Ali"), text.includes("15,500.00"), left, kept];
  }, [true, true, "", "777"]],
  "a statement is matched, and undone": [async () => {
    await at("bank");
    await p.setInputFiles("input[type=file]", { name: "nov.csv", mimeType: "text/csv", buffer: Buffer.from("Statement of account\nAccount No,0123040100004321\n\nTxn Date,Value Date,Description,Ref No,Debit,Credit,Balance\n05/11/2026,05/11/2026,CASH DEPOSIT SELF,,,5000.00,5000.00\n06/11/2026,06/11/2026,SMS CHRG,,17.70,,4982.30\n") });
    await p.waitForSelector("dialog");
    if (await p.locator("dialog select [value='']").count()) await p.selectOption("dialog [name=account]", { index: 1 });
    await click("dialog .btn.main");
    const rows = p.locator("section:has(h2:text-is('To match')) tbody tr"), first = await rows.count(), hidden = [];
    const size = p.viewportSize();
    for (const width of [1366, 1280, 1024, 683]) {
      await p.setViewportSize({ width, height: 740 });
      if (await p.locator("main .row-act").evaluateAll(xs => xs.some(x => x.getBoundingClientRect().right > x.closest(".scroll").getBoundingClientRect().right + 1))) hidden.push(width);
    }
    await p.setViewportSize(size);
    await click("tr:has-text('SMS CHRG') .btn:has-text('Make entry')");
    const date = await p.inputValue("#thread form [name=date]");
    await click("#thread form .btn.main");
    await p.waitForTimeout(700);
    await click("#thread .slip:last-child .btn:has-text('Confirm')");
    const then = await rows.count();
    await click("main .btn:has-text('Undo')");
    await click("tr:has-text('SMS CHRG') [aria-haspopup=menu]");
    await click(".menu button:has-text('Choose entries')");
    const wide = await p.locator("dialog .pick").evaluate(x => x.scrollWidth <= x.clientWidth);
    await p.locator("dialog .pick input").first().check();
    await click("dialog .btn.main");
    return [first, hidden.join(), date, then, wide, await rows.count()];
  }, [2, "", "2026-11-06", 1, true, 1]],
  "a bill's picture stays beside the form": [async () => {
    await click("#scan-bill");
    const shot = await p.screenshot({ type: "png" });
    await p.route("**/api/upload/bill*", async r => { const j = await (await r.fetch()).json(); Object.assign(j.bill, { problems: [], charges: [], discount: "", igst: "", vendor_gstin: "01PQRSX5678K1ZC", vendor_address: "", vendor: "Hill Hardware", bill_no: "H-1", date: "2026-12-05", total: "236.00", cgst: "18.00", sgst: "18.00", inclusive: false, items: [{ name: "Wire", hsn: "8544", qty: "2", unit: "coil", rate: "18", amount: "200.00" }], where: { bill_no: [0, 900, 300, 60, 20] } }); j.pages = [[1536, 729]]; await r.fulfill({ json: j }); });
    await p.setInputFiles("input[type=file]", { name: "bill.png", mimeType: "image/png", buffer: shot });
    await p.waitForSelector(".sheet img", { timeout: 40000 });  // reading a picture takes a while on a slow PC
    await p.focus("main [name=bill_no]");
    const seen = [await p.locator(".spot:visible").count(), await p.locator(".sheet img").evaluate(async i => { await i.decode(); return i.naturalWidth; })];
    await p.fill("main [name=bill_no]", "H-77");
    await at("staff");
    await at("scan");
    seen.push(await p.inputValue("main [name=bill_no]"));  // what was typed is still there
    const before = await p.locator("#thread .slip").count();
    await click("main .btn.main");
    const refused = await (await p.waitForFunction(n => document.querySelector("main form .err")?.textContent || document.querySelectorAll("#thread .slip").length > n, before, { timeout: 20000 })).jsonValue();
    if (refused !== true) return refused;
    for (let i = 0; i < 9 && await p.locator("#thread .slip:last-child form .btn.main").count(); i++) await click("#thread .slip:last-child form .btn.main");
    const total = await p.textContent("#thread .slip:last-child .total");
    await click("#thread .slip:last-child .btn:has-text('Cancel')");
    return [...seen, total];
  }, [1, 1536, "H-77", "Purchase bill₹236.00"]],
  "new pages fit a phone": [async () => {
    const wide = [];
    await p.setViewportSize({ width: 360, height: 740 });
    for (const s of ["scan", "bank", "staff", "staff/pay/2026-12"]) { await at(s); if (await p.evaluate(() => document.documentElement.scrollWidth > innerWidth)) wide.push(s); }
    return wide;
  }, []],
  "a tab of another company is stopped": [async () => {  // last: it leaves another company open
    await p.evaluate(() => fetch("/api/company", { method: "POST", headers: { "X-Books": "1" }, body: JSON.stringify({ company: { name: "Second", gstin: "07AAAAA0000A1Z4", address: "Delhi" } }) }));
    await at("entries");
    const seen = (await p.textContent("main")).includes("Another company is open");
    await click("main .btn");
    await p.waitForSelector("main h1");
    return [seen, await p.textContent(".company b")];
  }, [true, "Second"]],
};
const EXPECTED = /status of 400/;  // the refusals these checks ask for

(async () => {
  const browser = await chromium.launch();
  for (const [name, [run, want]] of Object.entries(CHECKS).filter(c => c[0].includes(only))) {
    p = await browser.newPage({ viewport: { width: 1536, height: 729 } });
    p.setDefaultTimeout(4000);
    busy.clear();
    p.on("domcontentloaded", () => busy.clear());  // a reload drops what was on its way
    p.on("request", r => busy.add(r));
    for (const e of ["requestfinished", "requestfailed"]) p.on(e, r => busy.delete(r));
    const errors = [];
    p.on("pageerror", e => errors.push(e.message));
    p.on("console", m => m.type() === "error" && !EXPECTED.test(m.text()) && errors.push(m.text()));
    try {
      await p.goto(`http://127.0.0.1:${port}/`);
      await p.waitForSelector("main h1");
      const got = await run();
      if (JSON.stringify(got) !== JSON.stringify(want)) console.log(`${name}: ${JSON.stringify(got)}`);
      if (errors.length) console.log(`${name}: ${errors[0]}`);
    } catch (e) { console.log([`${name}: ${e.message.split("\n")[0]}`, ...errors.slice(0, 2), ...[...busy].map(r => "no answer yet: " + r.url())].join(" | ")); }
    await p.close();
  }
  await browser.close();
})();
