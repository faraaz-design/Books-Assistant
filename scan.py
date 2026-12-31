"""Turns a photo, scan or PDF into words with their places on the page. Runs as a program of its own, so a damaged file can't harm the books.

python scan.py <file> <folder for page pictures, or -> [most pages]      a PDF's password comes on standard input
Prints {"pages": [{"width", "height", "words": [[text, x, y, width, height], ...], "picture", "how"}]} or {"error", "password": true}"""
import csv
import ctypes as c
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
WIDE = 2000  # pixels across for a page picture: enough for small print, and quick to read
NO_READER = ("The text reader of Windows isn't there. Open Settings, Time and language, Language and region, add English (United States or India) with “Optical character recognition”, "
             "and try again. Or install Tesseract, which also works.")


class Problem(Exception):
    """A plain sentence for the user."""


# ---- PDF, through PDFium, the reader inside the Chrome browser
def pdfium():
    p = c.CDLL(os.path.join(HERE, "pdfium", "pdfium.dll" if os.name == "nt" else "libpdfium.so"))
    for name, result, *args in (("FPDF_InitLibrary", None), ("FPDF_LoadMemDocument64", c.c_void_p, c.c_char_p, c.c_size_t, c.c_char_p), ("FPDF_GetLastError", c.c_ulong), ("FPDF_GetPageCount", c.c_int, c.c_void_p),
                                ("FPDF_LoadPage", c.c_void_p, c.c_void_p, c.c_int), ("FPDF_ClosePage", None, c.c_void_p), ("FPDF_GetPageWidthF", c.c_float, c.c_void_p), ("FPDF_GetPageHeightF", c.c_float, c.c_void_p),
                                ("FPDFText_LoadPage", c.c_void_p, c.c_void_p), ("FPDFText_ClosePage", None, c.c_void_p), ("FPDFText_CountChars", c.c_int, c.c_void_p), ("FPDFText_GetUnicode", c.c_uint, c.c_void_p, c.c_int),
                                ("FPDFText_GetCharBox", c.c_int, c.c_void_p, c.c_int, *[c.POINTER(c.c_double)] * 4), ("FPDFText_GetLooseCharBox", c.c_int, c.c_void_p, c.c_int, c.POINTER(c.c_float)), ("FPDF_PageToDevice", c.c_int, c.c_void_p, *[c.c_int] * 5, c.c_double, c.c_double, c.POINTER(c.c_int), c.POINTER(c.c_int)),
                                ("FPDFBitmap_CreateEx", c.c_void_p, c.c_int, c.c_int, c.c_int, c.c_void_p, c.c_int), ("FPDFBitmap_FillRect", c.c_int, c.c_void_p, *[c.c_int] * 4, c.c_ulong), ("FPDFBitmap_GetBuffer", c.c_void_p, c.c_void_p),
                                ("FPDFBitmap_GetStride", c.c_int, c.c_void_p), ("FPDFBitmap_Destroy", None, c.c_void_p), ("FPDF_RenderPageBitmap", None, c.c_void_p, c.c_void_p, *[c.c_int] * 6)):
        f = getattr(p, name)
        f.restype, f.argtypes = result, args
    p.FPDF_InitLibrary()
    return p


def pdf_words(p, page, w, h):
    """The text saved in the PDF. Letters that follow each other without a gap make a word."""
    text, out, word, end = p.FPDFText_LoadPage(page), [], None, 0
    box, whole, x, y = [c.c_double() for _ in range(4)], (c.c_float * 4)(), c.c_int(), c.c_int()

    def at(px, py):
        p.FPDF_PageToDevice(page, 0, 0, w, h, 0, px, py, x, y)
        return x.value, y.value
    for i in range(max(p.FPDFText_CountChars(text), 0)):
        ch = chr(p.FPDFText_GetUnicode(text, i) or 32).replace("\x02", "-")  # PDFium's mark for a hyphen at the end of a line
        if ch.isspace() or not ch.isprintable() or not p.FPDFText_GetCharBox(text, i, *box):
            word = None
            continue
        (x1, y1), (x2, y2) = at(box[0].value, box[3].value), at(box[1].value, box[2].value)
        (x1, x2), (y1, y2) = sorted((x1, x2)), sorted((y1, y2))
        left, right = x1, x2
        if p.FPDFText_GetLooseCharBox(text, i, whole):  # with the space that belongs to the letter: the ink of 11 has a wide gap in the middle
            left, right = sorted((at(whole[0], whole[1])[0], at(whole[2], whole[3])[0]))
        if word and -(y2 - y1) < left - end < 0.2 * max(y2 - y1, word[4] - word[2], 8) and min(y2, word[4]) > max(y1, word[2]) - 2:
            word[0] += ch
            word[1:] = [min(word[1], x1), min(word[2], y1), max(word[3], x2), max(word[4], y2)]
        else:
            word = [ch, x1, y1, x2, y2]
            out.append(word)
        end = right
    p.FPDFText_ClosePage(text)
    return [[t, a, b, max(x_ - a, 1), max(y_ - b, 1)] for t, a, b, x_, y_ in out]


def pdf_picture(p, page, w, h, path):
    """A grey PNG of the page."""
    bmp = p.FPDFBitmap_CreateEx(w, h, 1, None, 0)
    p.FPDFBitmap_FillRect(bmp, 0, 0, w, h, 0xFFFFFFFF)
    p.FPDF_RenderPageBitmap(bmp, page, 0, 0, w, h, 0, 0x01 | 0x08)  # with notes and stamps, in grey
    stride = p.FPDFBitmap_GetStride(bmp)
    raw = c.string_at(p.FPDFBitmap_GetBuffer(bmp), stride * h)
    p.FPDFBitmap_Destroy(bmp)
    rows = b"".join(b"\0" + raw[i * stride:i * stride + w] for i in range(h))

    def part(kind, data): return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)) + part(b"IDAT", zlib.compress(rows, 3)) + part(b"IEND", b""))


def read_pdf(path, folder, most, password):
    p = pdfium()
    with open(path, "rb") as f:
        data = f.read()
    doc = p.FPDF_LoadMemDocument64(data, len(data), password.encode() or None)
    if not doc:
        locked = p.FPDF_GetLastError() == 4
        raise Problem("That password doesn't open the file." if locked and password else "This PDF is locked. Type its password." if locked else "This PDF is damaged and can't be read.", locked)
    count, out = p.FPDF_GetPageCount(doc), []
    if count > most:
        raise Problem(f"This PDF has {count} pages. The most that can be read at once is {most}.")
    with tempfile.TemporaryDirectory() as spare:
        for n in range(count):
            page = p.FPDF_LoadPage(doc, n)
            if not page:
                raise Problem(f"Page {n + 1} of this PDF is damaged and can't be read.")
            wide, high = p.FPDF_GetPageWidthF(page), p.FPDF_GetPageHeightF(page)
            w = WIDE if wide * 3 > high else max(int(WIDE * wide * 3 / high), 200)  # a long till roll stays a sensible size
            h = max(int(w * high / wide), 1)
            words, how, picture = pdf_words(p, page, w, h), "text", ""
            if folder != "-" or len(words) < 8:
                picture = f"{n + 1}.png"
                pdf_picture(p, page, w, h, os.path.join(spare if folder == "-" else folder, picture))
            if len(words) < 8:  # a scan inside a PDF
                words, how = read_picture(os.path.join(spare if folder == "-" else folder, picture))["words"], "ocr"
            p.FPDF_ClosePage(page)
            out.append({"width": w, "height": h, "words": words, "how": how, "picture": "" if folder == "-" else picture})
    return out


# ---- photos and scans
def tesseract():
    """Its program, when the user has installed it."""
    return shutil.which("tesseract") or next((p for p in (os.path.join(os.environ.get(k, ""), "Tesseract-OCR", "tesseract.exe") for k in ("ProgramFiles", "LOCALAPPDATA")) if os.path.isfile(p)), "")


def read_picture(path):
    if os.name == "nt":
        ran = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", os.path.join(HERE, "read.ps1"), os.path.abspath(path)], capture_output=True, timeout=120, creationflags=0x08000000)
        try:
            got = json.loads(ran.stdout.decode("utf-8-sig"))
        except ValueError:
            got = {"error": "Windows couldn't read the picture.", "missing": True}
        if "error" not in got:
            return {**got, "how": "ocr"}
        if not got.get("missing"):
            raise Problem(got["error"])
    program = tesseract()
    if not program:
        raise Problem(NO_READER)
    ran = subprocess.run([program, path, "-", "--psm", "11", "tsv"], capture_output=True, timeout=120, env={**os.environ, "OMP_THREAD_LIMIT": "1"})  # its threads only get in each other's way
    rows = list(csv.reader(io.StringIO(ran.stdout.decode("utf-8", "replace")), delimiter="\t", quoting=csv.QUOTE_NONE))[1:]
    if not rows:
        raise Problem("That picture can't be read. Try a JPG or PNG.")
    return {"width": int(rows[0][8]), "height": int(rows[0][9]), "how": "ocr", "words": [[r[11], *map(int, r[6:10])] for r in rows if len(r) > 11 and r[0] == "5" and r[11].strip() and float(r[10]) > 20]}


def read(path, folder="-", most=10, password=""):
    with open(path, "rb") as f:
        head = f.read(1024)
    if b"%PDF-" in head:
        pages = read_pdf(path, folder, most, password)
    elif head[:3] == b"\xff\xd8\xff" or head[:8] == b"\x89PNG\r\n\x1a\n" or head[:2] == b"BM" or head[:4] in (b"II*\0", b"MM\0*"):
        pages = [{**read_picture(path), "picture": ""}]
    else:
        raise Problem("Please choose a photo (JPG or PNG) or a PDF.")
    if not any(p["words"] for p in pages):
        raise Problem("No words could be read. Take the photo again in good light, flat and close, or type the bill in.")
    return pages


def run(path, folder="-", most=10, password="", wait=240):
    """The same, in a process of its own. Used by the app."""
    try:
        ran = subprocess.run([sys.executable, os.path.join(HERE, "scan.py"), path, folder, str(most)], input=password.encode(), capture_output=True, timeout=wait, creationflags=0x08000000 if os.name == "nt" else 0)
        out = json.loads(ran.stdout)
    except subprocess.TimeoutExpired:
        out = {"error": "Reading took too long. Try fewer pages or a smaller picture."}
    except ValueError:
        out = {"error": "This file can't be read. It may be damaged."}
    return out


if __name__ == "__main__":
    try:
        result = {"pages": read(sys.argv[1], sys.argv[2], int((sys.argv + ["10"])[3]) if len(sys.argv) > 3 else 10, sys.stdin.buffer.read(200).decode("utf-8", "replace").strip())}
    except Problem as e:
        result = {"error": e.args[0], "password": len(e.args) > 1 and bool(e.args[1])}
    except subprocess.TimeoutExpired:
        result = {"error": "Reading took too long. Try a smaller picture."}
    except OSError as e:
        result = {"error": f"The file can't be read here: {e.strerror or e}"}
    sys.stdout.buffer.write(json.dumps(result).encode())
