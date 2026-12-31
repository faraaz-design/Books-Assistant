# Books assistant

GST books for one small business, or several, on your own PC. Type what happened in English or Hinglish, check the preview, confirm. The books stay in the `data` folder on this computer.

It starts with a made-up company called "AI TEST". Practise there first.

The app never files a return and never pays anything. Every report is a draft for your CA.

**This is an early version.** It passes its own tests, but it has not been tried on many PCs, or with real bank statements and real copies of Tally, Busy, Zoho Books and Marg. Use it beside your present books until you and your CA trust it. The first setup was for a shop in Jammu and Kashmir under regular GST.

## Set up on Windows (once)

1. Install Python 3.11 or newer from python.org. Tick "Add python.exe to PATH".
2. Install Ollama from ollama.com. It runs the AI model that reads your messages, on this PC only.
3. Download `books-assistant.zip` from Releases on the GitHub page and unzip it outside OneDrive, for example to `C:\books-assistant`.
4. Double-click `start.bat`. The first time it offers to download the AI model, about 1 GB. Say yes.
5. To read photos of bills, Windows needs its English text reader. Most PCs have it. If the app says it is missing: Settings, Time & language, Language & region, Add a language, "English (United States)", and keep "Optical character recognition" ticked. PDF bills made by a computer don't need it.

The page opens at http://127.0.0.1:8010 and only this PC can reach it. Keep the black window open while you work. There are no Python packages to install.

Without Ollama the forms still work: choose "Fill in a form instead".

## Before you use real data

1. Open the company name at the top left and choose "Add a company". Give your name, address and GSTIN. Each company gets its own books, so test entries never mix with real ones.
2. Say what invoice numbers start with and the first number, so your invoices continue from the last one and no number repeats this year.
3. Enter opening balances under Items: stock, who owes whom, cash and bank. You can paste rows from Excel.
4. Ask your CA to go through Settings, "GST limits and dates for your CA to review". Each shows its source and the day it was checked. A few of them come from sites that are not official, and those say so.
5. If you are a registered company, ask your CA whether this app meets the audit trail rule for accounting software.
6. Point the backup folder in Settings at a USB drive or second disk.

## Daily use

| Type | What happens |
|---|---|
| Sold 12 kg walnut to Noor Stores, Lal Chowk Srinagar @ 700 plus GST | Tax invoice, with the address and unit taken from your message |
| Dar Traders se 50 kg badam kharida 560 per kg plus GST, bill no 45 | Purchase and stock |
| Received 10000 from Galaxy Traders / Galaxy Traders ne 10000 diye | Money received, settles the oldest invoice first |
| Paid 5000 to Dar Traders by HDFC | Money paid |
| Spent 300 on tea, cash | Expense |
| Deposited 20000 cash in bank | Move between your own accounts |
| Who owes me money / Stock of walnut / Profit this month / GSTR-1 due date | Answer from the books |

**Read every preview before you confirm.** The AI model is small. Of 150 test messages it had never seen, it read about two in three fully right at once. For the others the app asked something, or a name, item or address had to be put right in the preview. It only reads your words: it never does the sums and never picks a tax rate. Every number it returns must be in your message, and anything missing or unclear is asked. Check the kind of entry, name, quantity, price and GST. If the kind is wrong, press **Change** beside “Read as”.

- **New item:** you must give the HSN and GST rate. "Find the HSN and GST rate" searches the official rate list and shows the wording. It never chooses for you. New rates stay "CA to confirm" until you record your CA's yes on the item.
- **A rate changes:** open the item and choose "Change HSN or GST rate" with the date it starts. Old invoices keep the old rate.
- **Units:** write kg, g, quintal, pcs, nos, dozen, bag, box, metre, litre and so on. If you sell in grams what you keep in kg, the app converts it and shows both.
- **Date:** today, unless you say another: "yesterday", "5 december" or "Monday ko" (the last Monday).
- **Discount:** "less 5%" or "5% discount" after the price.
- **Return or mistake:** open the entry and choose "Return or undo". Give a reason. For a part return change the quantity in the preview. Invoices get a credit note, purchases a debit note. Nothing is ever edited or deleted.
- **Invoice as PDF:** open the entry, choose "Open to print", then print or save it as PDF. "Copy" sets the mark on top: original for the buyer, duplicate for the transporter, triplicate for you, or all three.
- **Learned names and prices:** after an entry the app may offer to remember a short name, usual price or category. It does so only if you say yes. See, switch off or remove them under Rules. You can also add your own reminders there, for example what your CA wants checked on large sales.

## Scanned bills

Choose "Scan a bill" under the message box and give it a photo (JPG or PNG) or a PDF of a purchase bill.

1. The app reads the bill on this PC. Nothing is sent anywhere and the AI model is not used.
2. The picture and the form stand side by side. Click a field and the picture moves to the place it was read from. **Compare every field.** Reading can take a 3 for an 8, skip a line or join two. Real bills, thermal prints and phone photos read worse than clean PDFs, and handwriting mostly doesn't work.
3. Choose "Check entry". The usual questions and preview follow. The app stops you if the total on the bill and the calculated total differ by more than one rupee, and warns if the printed tax is different.
4. Confirm. The picture stays with the entry: open the entry and choose "Bill picture".

Freight or packing on the bill becomes a line of its own: give it the HSN and rate from the bill. "Save as an expense" is for bills that are not stock. GST on those is not claimed.

For a good photo: lay the bill flat, light from the side, whole page in the frame, no shadow.

## Bank

1. Download the statement from your bank's website, best as Excel or CSV. A PDF with real text works too, also with a password. A photo of a statement does not.
2. Open Bank, choose "Add a statement" and check the sample the app shows: the dates, and which amounts came in and went out. If it doesn't know the columns, it asks you to point them out, for each file.
3. "Match the … sure ones" links rows where the amount agrees, the name or reference agrees too, and nothing else fits. For the others choose Match, Choose, or Make entry. Making an entry goes through the normal preview.
4. "In the books, not at the bank" shows cheques that have not passed yet, and mistakes.

Matching never changes an entry, and you can undo it. A row that is already there is not added twice, so statements may overlap. The app never connects to your bank.

## Staff and pay

1. Add each worker under Staff: monthly or daily pay, and the day they joined. PF and ESI are off until you switch them on for a worker.
2. Each month choose "Enter a month's pay". Fill in the days worked, overtime or bonus, and tax to keep back if your CA gives you a figure. Check the preview and confirm.
3. Pay a worker as usual: "paid 5000 to Bashir Ali". An advance is entered the same way and comes off what you owe. If the worker is also a customer or vendor with an open account, the app asks what the money is for. An advance entered before the worker was under Staff is not taken off by itself: the app shows it, and you undo it and enter it again.
4. "Wage slips" beside the month prints them for everyone.

PF and ESI are worked out from the limits in Settings. Ask your CA before the first month:

- PF is a must from 20 workers and ESI from 10. If your shop already has a PF number under the old J&K PF law, it may still be covered with 10 to 19 workers.
- ESI does not cover every district of J&K in the same way. Ask the ESI office about yours.
- The app does not check minimum wages, gratuity or yearly bonus, and does not work out income tax on salaries. It files nothing: the PF, ESI and tax you kept back show as owed until you enter the payment.

## Month-end

1. Open Month-end and choose the month. Go through "Things to check".
2. "Look for new notices" reads the list of notifications on the official CBIC site and marks those about due dates. It sends nothing about your business. Always check the due dates on the GST portal too.
3. Choose "Download CA pack": one Excel file with the summary, registers, HSN summary, GST, stock, ledgers and a list of doubtful points. Every sheet says "Draft for CA review". Input tax is marked "subject to GSTR-2B check by CA". You can rename, order and switch off sheets, except the main ones.
4. When your CA has filed the returns, choose "Close month". No entry can then be dated in or before it. Opening it again needs a reason, which is kept in the log.

## Backups, and getting one back

The app saves one copy a day while it runs, and one more when you press "Back up now" in Settings.

To go back to a copy:

1. Close the black window.
2. In the folder `data`, rename the current file, for example `01ABCDE1234F1Z5.db` to `01ABCDE1234F1Z5-old.db`. If files with the same name ending in `-wal` or `-shm` are there, move them away too.
3. Copy the backup you want into `data` and give it the original name.
4. If you use scanned bills, copy the folder ending in `-bills` from the backup folder to `data` as well. It holds the pictures.
5. Start the app and look at the latest entries.

Copy `data/settings.json` now and then as well. It holds your companies and settings.

The files are not encrypted. Anyone who can use this Windows login can read them.

## Copying entries to Tally, Busy, Zoho Books and Marg

These books stay the main record. A copy is only ever added: the app has no way to change or delete anything in the other program.

**None of this has been tried on a real copy of Tally, Busy, Zoho Books or Marg yet.** It was built from their documents and samples. Do the first round in a test company called "AI TEST" in that program, and compare every amount before you use your real one.

How it works, under Transfers:

1. Choose the program and open Connection. Type the company name exactly as it is written there.
2. Every program starts on **dry run**: "See what would be sent" shows the text and sends nothing.
3. "Test" checks that the program is running and the right company is open. If another company is open, nothing is sent.
4. "Check names" lists customers, items and accounts the other program does not have. They are added only when you say so. If a name exists there under another spelling, link the two in Connection.
5. Switch on Live yourself, tick entries and send. Each entry goes once, even if you press twice. If the connection breaks at a bad moment, the app does not guess: it asks you to look there and say whether the entry arrived.

"Save as file" makes a file for the program's own import screen, if you prefer that. After importing it choose "Mark as imported", or the same entries go into the next file too. An undo is sent only after the entry it undoes is there.

For the first round send one entry of each kind: sale, purchase, receipt, payment, expense, a full return and a part return. Compare the total, GST, quantity, name and number of each. If you use Staff, add a month's pay and a payment to a worker: they arrive as journals, and as money paid. Marg's file has room for two sides only, so type a month's pay there yourself.

| Program | What to do there once |
|---|---|
| **Tally** (TallyPrime) | Open Tally with the company. F1, Settings, Connectivity, Client/Server configuration: TallyPrime acts as "Both", port 9000. In some versions it is under Advanced Configuration. Switch on stock (F11). Set the numbering of Sales, Credit Note and Debit Note to Manual, or Automatic (Manual Override). Otherwise Tally gives its own invoice numbers. |
| **Busy** | Open Busy with the company. Administration, Configuration, Features/Options, General: "Allow BUSY to run as a Web Server" = Y, port 981. Make a Busy user for this. Save its password with `python transfers\set_busy_password.py`, never on the page. Not every Busy edition has this. Purchases, returns and moves between cash and bank only go in as a file. |
| **Zoho Books** | Run `python transfers\zoho_login.py`. It explains each step and asks for the codes there, never on the page. It asks Zoho only for the right to read and add, not to change or delete. It needs internet, and your entries go to Zoho's servers in India. Three things have to be typed in Zoho itself: GST rates that are missing under Settings, Taxes; opening balances; and money given back after a return. |
| **Marg** | Marg has no open way to post entries, so the app makes an Excel file for Marg's ERP Bridger import screen (Masters, MARG Setups, Advanced Features). You match the columns there once. |

Passwords and keys are kept in your Windows user folder (`%APPDATA%\books-assistant`), not in this folder, the log or the backups.


## Look-ups on the web

The app reads only public pages of cbic.gov.in, cbic-gst.gov.in, taxinformation.cbic.gov.in, gst.gov.in and gstcouncil.gov.in, and only when you press the button. A separate program does it that cannot see your books. It cannot log in, fill in forms or download anything. Switch it off in Settings.

The list of GST rates is stored with the app and shows the day it was made. It does not update by itself.

## Installing a newer version

Close the app. Unzip the new version over this folder and replace the files. `data` and `backups` are not touched. Settings you changed on the page are safe in `data`. If you changed `config.json` by hand, make those changes again in the new file. Don't put the old file back: it lacks what the new version needs.

## Not handled

Working out TDS, TCS, cess, reverse charge, exports, e-invoices, making e-way bills, filing PF or ESI, photos of bank statements, and GST credit on expenses (enter those bills as a purchase, or leave them to your CA). Stock is valued at average cost.

## Reporting a problem

Open an issue on GitHub and say what you typed, what you expected and what the app showed. Issues are public: never post a real bill, bank statement, GSTIN, customer name or your `data` folder. Repeat the problem in the company "AI TEST" with made-up names instead.

## For whoever looks after the app

- `python -m unittest discover tests` runs all tests. They use made-up data.
- `python modelcheck\run.py independent5` scores how well the AI model reads 40 messages and shows the seconds per reply on this PC. `python modelcheck\run.py mine` does the same with the messages you corrected. Run both after changing the model.
- `python tools\make_rates.py` makes `rates.json` again from the official notifications.

| File | What it does |
|---|---|
| `app.py`, `web/` | The page and its local server |
| `nlu.py` | Reads a message with the AI model and checks the result |
| `flow.py` | Questions, preview, checks, confirming, returns |
| `books.py` | The database: double-entry books that can only be added to |
| `gst.py`, `config.json` | Tax sums, units, places; limits and dates for your CA |
| `invoice.py`, `reports.py`, `xlsx.py`, `pack.py` | Invoices, reports, Excel, CA pack |
| `pay.py` | Sums for salaries, PF and ESI |
| `bank.py`, `statement.py` | Matching, and reading a bank's file |
| `scan.py`, `read.ps1`, `bill.py` | Words from a PDF or photo, and what they mean on a bill |
| `pdfium/` | Google's PDF reader, with its licences |
| `rates.py`, `rates.json` | Search in the official GST rate list |
| `web.py`, `webread.py` | Reads official pages in a separate program |
| `transfers/` | Copies to Tally, Busy, Zoho Books and Marg |

## Licence

The app is under the MIT licence, see `LICENSE`: free to use, change and share, with no warranty. Other people's work in it keeps its own licence: PDFium (`pdfium/LICENSES.txt`), the Inter font (`web/inter-licence.txt`) and the Lucide icons (`web/lucide-licence.txt`).

Tally, Busy, Zoho and Marg belong to their owners. This project has no connection with them.
