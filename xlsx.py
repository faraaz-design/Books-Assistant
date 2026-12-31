"""Writes an Excel file with nothing but zipfile. Money is written digit for digit from whole paise, never through a float."""
import datetime as dt
import re
import zipfile
from decimal import Decimal
from xml.sax.saxutils import escape

import gst

GAP = "_)_)"  # a little space that keeps a number off the text in the next column
LAKH, CRORE = r"##\,##\,##0.00" + GAP, r"##\,##\,##\,##0.00" + GAP
# A number format can hold two conditions only, so amounts below zero get the pattern that fits their size.
FORMATS = {"money": f"[>=10000000]{CRORE};[>=100000]{LAKH};##,##0.00{GAP}", "minus": "#,##0.00" + GAP, "minus lakh": LAKH, "minus crore": CRORE,
           "date": r"dd\-mm\-yyyy", "qty": "General" + GAP, "pct": "@" + GAP, "header right": "@" + GAP}
LOOKS = {"title": 2, "banner": 3, "section": 1, "header": 1, "note": 4}  # font for each
STYLES = [(k, bold) for k in ("text", "quoted", *FORMATS) for bold in (False, True)] + [(k, False) for k in LOOKS]
BAD = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


def _xml(s):
    return escape(BAD.sub("", str(s)), {'"': "&quot;"})


def _styles():
    fmt = "".join(f'<numFmt numFmtId="{164 + i}" formatCode="{_xml(f)}"/>' for i, f in enumerate(FORMATS.values()))
    fonts = "".join(f'<font>{more}<sz val="{size}"/><color rgb="FF{color}"/><name val="Calibri"/><family val="2"/></font>'
                    for more, size, color in (("", 11, "000000"), ("<b/>", 11, "000000"), ("<b/>", 15, "000000"), ("<b/>", 11, "9C2F00"), ("", 10, "555555")))
    xfs = ""
    for kind, bold in STYLES:
        name = kind.split()[0] if kind == "header right" else kind
        num = 164 + list(FORMATS).index(kind) if kind in FORMATS else 0
        side = "right" if kind in ("pct", "header right") else "left" if kind in ("text", "quoted", "header", "note", "date") else "general"
        wrap = ' wrapText="1"' if name in ("text", "quoted", "header", "note") else ""
        fill, border = (2 if name == "header" else 3 if kind == "banner" else 0), (1 if name == "header" else 2 if bold else 0)
        xfs += (f'<xf numFmtId="{num}" fontId="{LOOKS.get(name, int(bold))}" fillId="{fill}" borderId="{border}" xfId="0" '
                'applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"' + (' quotePrefix="1"' if kind == "quoted" else "")
                + f'><alignment vertical="top" horizontal="{side}"{wrap}/></xf>')
    line = '<border><left/><right/>{}<diagonal/></border>'
    fills = "".join(f'<fill><patternFill patternType="solid"><fgColor rgb="FF{c}"/><bgColor indexed="64"/></patternFill></fill>' for c in ("E8EBEF", "FFF1DC"))
    return (HEAD + f'<styleSheet {NS}><numFmts count="{len(FORMATS)}">{fmt}</numFmts><fonts count="5">{fonts}</fonts>'
            f'<fills count="4"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>{fills}</fills>'
            '<borders count="3">' + line.format("<top/><bottom/>") + line.format('<top/><bottom style="thin"><color rgb="FF7A828C"/></bottom>')
            + line.format('<top style="thin"><color rgb="FF7A828C"/></top><bottom/>') + '</borders>'
            f'<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="{len(STYLES)}">{xfs}</cellXfs>'
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')


def _col(i):
    return (_col(i // 26 - 1) if i >= 26 else "") + chr(65 + i % 26)


def _cell(row, i, kind, v, bold=False):
    if v is None or v == "":
        return f'<c r="{_col(i)}{row}" s="{STYLES.index(("text", True))}"/>' if bold else ""
    if kind == "date" and re.fullmatch(r"\d{4}-\d\d-\d\d", str(v)):
        n = (dt.date.fromisoformat(v) - dt.date(1899, 12, 30)).days
    elif kind == "money" and isinstance(v, int):
        n = format(gst.rupees(v), "f")
        kind = "money" if v >= 0 else "minus crore" if v <= -10**9 else "minus lakh" if v <= -10**7 else "minus"
    elif kind == "qty" and isinstance(v, (int, Decimal)):
        n = format(v, "f")
    else:
        kind = "quoted" if kind in ("text", "money", "qty", "date") and str(v)[:1] in "=+-@" else kind if kind in LOOKS or kind in ("pct", "header right") else "text"
        # Excel takes 32,767 characters in a cell and counts an emoji as two
        return f'<c r="{_col(i)}{row}" s="{STYLES.index((kind, bold))}" t="inlineStr"><is><t xml:space="preserve">{_xml(str(v)[:16000])}</t></is></c>'
    return f'<c r="{_col(i)}{row}" s="{STYLES.index((kind, bold))}"><v>{n}</v></c>'


def _long(kind, v):
    """How many characters a cell needs on screen."""
    v = gst.show(v) if kind == "money" and isinstance(v, int) else "" if v is None else str(v)
    return max(len(x) + sum(c.isupper() for c in x) // 4 for x in v.split("\n"))  # capitals are wide


def _sheet(s):
    """(sheet XML, the header row to repeat when printing, or 0)"""
    parts = s["sections"]
    count = max([len(p["columns"]) for p in parts] + [1])
    width = [9] * count
    for p in parts:
        for i, (label, kind) in enumerate(p["columns"]):
            need = max([len(w) for w in label.split()] + [min(len(label), 16), len(label) // 3] + [_long(kind, r[i]) for r in p["rows"] + ([p["total"]] if p["total"] else [])])
            width[i] = max(width[i], min(need, 42) + 3)
    if count < 4:
        width[0] = max(width[0], 38)  # room for the title and notes on a narrow sheet
    out, merged, n, header = [], [], 0, 0

    def row(cells, height=0):
        nonlocal n
        n += 1
        out.append(f'<row r="{n}"' + (f' ht="{height}" customHeight="1"' if height else "") + f'>{"".join(cells)}</row>')

    def wide(kind, text):
        """One line of text across the whole sheet, tall enough to read when it wraps."""
        lines = sum(-(-len(t) // (sum(width) * 6 // 5)) or 1 for t in str(text).split("\n"))
        row([_cell(n + 1, 0, kind, text)], 21 if kind == "title" else 15 * lines)
        if count > 1:
            merged.append(f"A{n}:{_col(count - 1)}{n}")
    wide("title", s["title"])
    for kind, text in (("note", s["subtitle"]), ("banner", s["banner"])):
        if text:
            wide(kind, text)
    for p in parts:
        n += 1
        if p["title"]:
            wide("section", p["title"])
        header = n + 1
        row([_cell(header, i, "header right" if kind in ("money", "qty", "pct") else "header", label) for i, (label, kind) in enumerate(p["columns"])])
        for r in p["rows"]:
            row([_cell(n + 1, i, p["columns"][i][1], v) for i, v in enumerate(r)])
        if not p["rows"]:
            wide("note", "Nothing in this period")
        if p["total"]:
            row([_cell(n + 1, i, p["columns"][i][1], v, True) for i, v in enumerate(p["total"])])
    n += 1
    for text in s["notes"]:
        wide("note", text)
    header = header if len(parts) == 1 else 0
    pane = f'<pane ySplit="{header}" topLeftCell="A{header + 1}" activePane="bottomLeft" state="frozen"/>' if header else ""
    one_page = n < 50 and sum(width) < 110  # a short sheet is shrunk a little rather than spilling a few rows
    cols = "".join(f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>' for i, w in enumerate(width, 1))
    return (HEAD + f'<worksheet {NS}><sheetPr><pageSetUpPr fitToPage="1"/></sheetPr><sheetViews><sheetView workbookViewId="0" showGridLines="0">{pane}</sheetView></sheetViews>'
            f'<sheetFormatPr defaultRowHeight="15"/><cols>{cols}</cols><sheetData>{"".join(out)}</sheetData>'
            + (f'<mergeCells count="{len(merged)}">{"".join(f"<mergeCell ref={chr(34)}{m}{chr(34)}/>" for m in merged)}</mergeCells>' if merged else "")
            + '<pageMargins left="0.4" right="0.4" top="0.5" bottom="0.6" header="0.3" footer="0.3"/>'
            '<pageSetup paperSize="9" orientation="landscape" fitToWidth="1" fitToHeight="' + str(int(one_page)) + '"/>'
            '<headerFooter><oddFooter>&amp;L&amp;A&amp;RPage &amp;P of &amp;N</oddFooter></headerFooter></worksheet>', header)


def safe_names(names):
    """Sheet names Excel accepts: no []:*?/\\, at most 31 characters, no two alike."""
    def cut(s, size): return s.encode("utf-16-le")[:size * 2].decode("utf-16-le", "ignore")  # Excel counts an emoji as two
    out = []
    for name in names:
        base = cut(re.sub(r"[\[\]:*?/\\]", " ", BAD.sub("", re.sub(r"\s+", " ", name))).strip(" '"), 31).strip(" '") or "Sheet"
        base, new, i = base + " sheet" if base.lower() == "history" else base, "", 1  # Excel keeps the name History for itself
        while not new or new.lower() in [x.lower() for x in out]:
            tail = f" {i}" if i > 1 else ""
            new, i = cut(base, 31 - len(tail)) + tail, i + 1
        out.append(new)
    return out


def write(path, sheets):
    """sheets: [{"name", "title", "subtitle", "banner", "sections", "notes"}], with sections as made by reports.run."""
    names, made = safe_names([s["name"] for s in sheets]), [_sheet(s) for s in sheets]
    order = range(1, len(sheets) + 1)
    repeat = "".join('<definedName name="_xlnm.Print_Titles" localSheetId="{}">{}!${}:${}</definedName>'.format(i, _xml("'" + name.replace("'", "''") + "'"), h, h)
                     for i, (name, (_, h)) in enumerate(zip(names, made)) if h)
    main, rel = "application/vnd.openxmlformats-officedocument.spreadsheetml", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", HEAD + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
                   f'<Override PartName="/xl/workbook.xml" ContentType="{main}.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="{main}.styles+xml"/>'
                   + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="{main}.worksheet+xml"/>' for i in order) + "</Types>")
        z.writestr("_rels/.rels", HEAD + rel + f'<Relationship Id="rId1" Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("xl/workbook.xml", HEAD + f'<workbook {NS} xmlns:r="{REL}"><bookViews><workbookView/></bookViews><sheets>'
                   + "".join(f'<sheet name="{_xml(name)}" sheetId="{i}" r:id="rId{i}"/>' for i, name in zip(order, names)) + "</sheets>"
                   + (f"<definedNames>{repeat}</definedNames>" if repeat else "") + "</workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", HEAD + rel + "".join(f'<Relationship Id="rId{i}" Type="{REL}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in order)
                   + f'<Relationship Id="rId{len(sheets) + 1}" Type="{REL}/styles" Target="styles.xml"/></Relationships>')
        z.writestr("xl/styles.xml", _styles())
        for i, (body, _) in zip(order, made):
            z.writestr(f"xl/worksheets/sheet{i}.xml", body)
