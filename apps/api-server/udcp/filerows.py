"""Rows from an uploaded file: CSV/TSV, XLSX (first sheet), JSON, JSONL, or a ZIP holding one of them. A file fetched
over HTTP has no name to go by: `from_body` tells what it is by its content and reads it the same way.

The file is untrusted. A ZIP (and an XLSX, which is one) is read in memory only, never extracted to disk, and is
refused before any inflating when it has too many entries, an unsafe name (absolute, `..`, drive letter), an
encrypted entry or a declared size over the cap; while inflating, reads stop at the cap whatever the headers claim.
Standard library only. Errors are catalog codes (VAL.UNSUPPORTED_FILE, VAL.FILE_TOO_LARGE, DATA.NO_RECORDS).
"""
import csv
import io
import itertools
import json
import re
import zipfile
from xml.etree import ElementTree as ET

from . import profile
from .errors import UdcpError

KINDS = (".csv", ".tsv", ".xlsx", ".json", ".jsonl", ".ndjson", ".zip")
MAX_ENTRIES = 200
MAX_CELLS = 400_000  # rows x columns held in memory for one file (Render free: 512 MB with the API in the same process)
_UNSAFE = re.compile(r"(^|[\\/])\.\.([\\/]|$)|^[\\/]|^[A-Za-z]:")
_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_M = f"{{{_NS['m']}}}"
_INDEX_BYTES = 1024 * 1024  # workbook.xml and its rels are parsed as a tree; real ones hold a few KB
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def kind(name: str) -> str:
    k = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if k not in KINDS:
        raise UdcpError("VAL.UNSUPPORTED_FILE", f"extension {k[:10] or '(none)'}")
    return k


def _zip(data: bytes, cap: int) -> zipfile.ZipFile:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        infos = z.infolist()
    except (zipfile.BadZipFile, ValueError, OSError):
        raise UdcpError("VAL.UNSUPPORTED_FILE", "not a readable zip") from None
    if len(infos) > MAX_ENTRIES:
        raise UdcpError("VAL.FILE_TOO_LARGE", f"{len(infos)} entries, at most {MAX_ENTRIES}")
    if sum(i.file_size for i in infos) > cap:
        raise UdcpError("VAL.FILE_TOO_LARGE", "uncompressed size over the cap")
    for i in infos:
        if _UNSAFE.search(i.filename) or "\x00" in i.filename:
            raise UdcpError("VAL.INVALID_INPUT", "unsafe path in zip")
        if i.flag_bits & 0x1:
            raise UdcpError("VAL.UNSUPPORTED_FILE", "encrypted zip entry")
    return z


def _read(z: zipfile.ZipFile, name: str, budget: list[int]) -> bytes:
    """One entry, inflated in chunks against the shared budget (headers may understate the size)."""
    out = bytearray()
    try:
        with z.open(name) as f:
            while chunk := f.read(65536):
                budget[0] -= len(chunk)
                if budget[0] < 0:
                    raise UdcpError("VAL.FILE_TOO_LARGE", "uncompressed size over the cap")
                out += chunk
    except (zipfile.BadZipFile, KeyError, OSError, EOFError, NotImplementedError):  # bad CRC, unknown method
        raise UdcpError("VAL.UNSUPPORTED_FILE", "zip entry unreadable") from None
    return bytes(out)


def entries(data: bytes, cap: int) -> list[str]:
    """Table files inside a ZIP, in name order (folders, nested zips and other files are skipped)."""
    z = _zip(data, cap)
    return sorted(i.filename for i in z.infolist() if not i.is_dir() and not i.filename.lower().endswith(".zip")
                  and "." + i.filename.rsplit(".", 1)[-1].lower() in KINDS and not i.filename.startswith("__MACOSX/"))


def _text(b: bytes) -> str:
    for enc in ("utf-8-sig", "cp949"):  # Korean public data is often CP949 (EUC-KR)
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    raise UdcpError("VAL.UNSUPPORTED_FILE", "text is neither UTF-8 nor CP949")


def _header(cols: list) -> list[str]:
    out: list[str] = []
    for i, c in enumerate(cols):
        name = str(c if c is not None else "").strip()[:100] or f"col_{i + 1}"
        while name in out:
            name += "_2"
        out.append(name)
    return out


def _table(rows_in, limit: int) -> tuple[list[dict], bool]:
    it = iter(rows_in)
    head = next(it, None)
    if head is None:
        return [], False
    cols, rows = _header(list(head)[:profile.MAX_FIELDS]), []
    limit = min(limit, MAX_CELLS // max(len(cols), 1))  # 200 columns x 100k one-character rows was 1.2 GB: cap cells
    for r in it:
        if len(rows) >= limit:
            return rows, True
        if any(v not in (None, "") for v in r):
            rows.append({c: (r[i] if i < len(r) else None) for i, c in enumerate(cols)})
    return rows, False


def _csv(b: bytes, sep: str | None) -> tuple[list[dict], bool]:
    t = _text(b)
    if sep is None:
        try:
            sep = csv.Sniffer().sniff(t[:4096], delimiters=",;\t|").delimiter
        except csv.Error:
            sep = ","
    csv.field_size_limit(1024 * 1024)
    try:
        return _table(csv.reader(io.StringIO(t, newline=""), delimiter=sep), profile.MAX_ROWS)
    except csv.Error:
        raise UdcpError("VAL.UNSUPPORTED_FILE", "malformed CSV") from None


def _col(ref: str) -> int:
    n = 0
    for ch in re.match(r"[A-Z]*", ref).group():
        n = n * 26 + ord(ch) - 64
    return n - 1


class _Full(Exception):
    """The sheet holds more than one file may."""


class _Sheet:
    """Cells of one sheet, taken while the parser reads. No element tree: 10 KB of zipped empty tags became 220 MB of it."""
    def __init__(self, shared: list[str]):
        self.shared, self.grid, self.cells = shared, [], 0
        self.vals: list | None = None  # the row being read
        self.cell: tuple[int, str | None] | None = None  # column, type
        self.text: list[str] | None = None  # of the <v> or <t> being read
        self.v, self.t = None, []

    def start(self, tag, attrs):
        tag = tag.removeprefix(_M)
        if tag == "row":
            if len(self.grid) > profile.MAX_ROWS or self.cells > MAX_CELLS:
                raise _Full
            self.vals = []
        elif tag == "c" and self.vals is not None:
            ref = attrs.get("r")
            self.cell, self.v, self.t = (_col(ref) if ref else len(self.vals), attrs.get("t")), None, []
        elif tag in ("v", "t") and self.cell:
            self.text = []

    def data(self, d):
        if self.text is not None:
            self.text.append(d)

    def end(self, tag):
        tag = tag.removeprefix(_M)
        if tag in ("v", "t") and self.text is not None:
            if tag == "v":
                self.v = "".join(self.text)
            else:
                self.t.append("".join(self.text))
            self.text = None
        elif tag == "c" and self.cell:
            (i, kind_), self.cell = self.cell, None
            if 0 <= i < profile.MAX_FIELDS:
                self.vals += [None] * (i - len(self.vals) + 1)
                self.vals[i] = self._value(kind_)
        elif tag == "row" and self.vals is not None:
            self.grid.append(self.vals)
            self.cells += len(self.vals)
            self.vals = None

    def _value(self, t):
        if t == "inlineStr":
            return "".join(self.t)
        if self.v is None:
            return None
        if t == "s":
            k = int(self.v or 0)
            return self.shared[k] if 0 <= k < len(self.shared) else None
        return self.v == "1" if t == "b" else self.v

    def close(self):
        pass


class _Strings:
    """The workbook's shared strings, taken while the parser reads."""
    def __init__(self):
        self.out, self.parts, self.on = [], [], False

    def start(self, tag, attrs):
        if tag == _M + "si":
            self.parts = []
        self.on = tag == _M + "t"

    def data(self, d):
        if self.on:
            self.parts.append(d)

    def end(self, tag):
        self.on = False
        if tag == _M + "si":
            self.out.append("".join(self.parts))
            self.parts = []

    def close(self):
        pass


def _xlsx(b: bytes, cap: int) -> tuple[list[dict], bool]:
    """First sheet, cell values as stored. shortcut: dates come as Excel serial numbers (styles are not read); read
    numFmt from styles.xml if users need real dates."""
    z = _zip(b, cap)
    budget = [cap]
    try:
        wb = ET.fromstring(_read(z, "xl/workbook.xml", [_INDEX_BYTES]))
        sheet = wb.find("m:sheets/m:sheet", _NS)
        rels = ET.fromstring(_read(z, "xl/_rels/workbook.xml.rels", [_INDEX_BYTES]))
        target = next((r.get("Target") for r in rels if sheet is not None and r.get("Id") == sheet.get(_R)), None)
        if not target:
            raise UdcpError("DATA.NO_RECORDS", "workbook has no sheet")
        path = target.lstrip("/") if target.startswith("/") else "xl/" + target
        names = set(z.namelist())
        strings = _Strings()
        if "xl/sharedStrings.xml" in names:
            ET.XMLParser(target=strings).feed(_read(z, "xl/sharedStrings.xml", budget))
        if path not in names or _UNSAFE.search(path):
            raise UdcpError("DATA.NO_RECORDS", "sheet part missing")
        got, cut = _Sheet(strings.out), False
        parser = ET.XMLParser(target=got)
        try:
            parser.feed(_read(z, path, budget))
            parser.close()
        except _Full:
            cut = True  # a row we did not read: _table cannot see it
    except (ET.ParseError, ValueError):  # ValueError: a shared string number that is none
        raise UdcpError("VAL.UNSUPPORTED_FILE", "malformed xlsx") from None
    rows, more = _table(got.grid, profile.MAX_ROWS)
    return rows, more or cut


def _jsonl(b: bytes) -> tuple[list[dict], bool]:
    rows, cells = [], 0
    for n, line in enumerate(_text(b).splitlines(), 1):
        if not line.strip():
            continue
        if len(rows) >= profile.MAX_ROWS or cells >= MAX_CELLS:
            return rows, True
        try:
            v = json.loads(line)
        except (ValueError, RecursionError):
            raise UdcpError("VAL.UNSUPPORTED_FILE", f"line {n} is not JSON") from None
        rows.append(profile.flatten(v) if isinstance(v, dict) else {"value": v})
        cells += len(rows[-1])
    return rows, False


def _delimiter(t: str) -> str | None:
    """What separates the columns, or None when the text is no table: two or more columns, and nearly every line as wide
    as the first, over three lines or more: two lines of an error message can hold a comma each."""
    best = (1, None)
    for sep in ",\t|;":
        try:
            lines = [r for r in itertools.islice(csv.reader(io.StringIO(t, newline=""), delimiter=sep), 50) if any(r)]
        except csv.Error:
            continue
        same = sum(len(r) == len(lines[0]) for r in lines[1:]) if lines else 0
        if same >= 2 and same >= 0.9 * (len(lines) - 1):
            best = max(best, (len(lines[0]), sep), key=lambda x: x[0])
    return best[1]


def from_body(data: bytes, cap: int) -> list[dict] | None:
    """Rows of a response body that is a table file, None when it is not one. Whether it was cut: full(rows)."""
    if data[:4] == b"PK\x03\x04":
        return rows("x.xlsx" if "xl/workbook.xml" in _zip(data, cap).namelist() else "x.zip", data, cap)[0]
    if data.lstrip()[:1] in (b"{", b"["):  # broken JSON
        return None
    try:
        t = _text(data)
    except UdcpError:
        return None
    if "\x00" in t or re.search(r"<(!doctype|html|body)\b", t[:4096], re.I) or not (sep := _delimiter(t)):
        return None
    return profile.coerce(_csv(data, sep)[0]) or None


def holds(data: bytes, keys, got: list[dict], cap: int) -> bool:
    """One of these secrets is in a packed file or its rows, where replacing bytes in the response cannot reach it."""
    z, budget = _zip(data, cap), [cap]
    text = [k.decode() for k in keys]
    return any(k in b for i in z.infolist() if not i.is_dir() for b in [_read(z, i.filename, budget)] for k in keys) or \
        any(k in str(x) for row in got for pair in row.items() for x in pair for k in text)


def full(got: list[dict]) -> bool:
    """These rows fill what one file may hold, so more may have been there."""
    return len(got) >= min(profile.MAX_ROWS, MAX_CELLS // max(len(got[0]), 1)) if got else False


def rows(name: str, data: bytes, cap: int, entry: str = "", records_path: str = "") -> tuple[list[dict], object, str, bool]:
    """(rows, json doc or None, the file the rows came from, truncated). A ZIP reads `entry`, else its first table file."""
    k = kind(name)
    if k == ".zip":
        found = entries(data, cap)
        if not found:
            raise UdcpError("VAL.UNSUPPORTED_FILE", "zip holds no CSV, XLSX, JSON or JSONL")
        pick = entry if entry in found else found[0]
        if entry and entry not in found:
            raise UdcpError("VAL.NOT_FOUND", "entry not in zip")
        inner = _read(_zip(data, cap), pick, [cap])
        got, doc, _, cut = rows(pick.rsplit("/", 1)[-1], inner, cap, "", records_path)
        return got, doc, pick, cut
    doc = None
    if k in (".csv", ".tsv"):
        got, cut = _csv(data, "\t" if k == ".tsv" else None)
    elif k == ".xlsx":
        got, cut = _xlsx(data, cap)
    elif k == ".json" and data[:2] == b"PK":  # a zip named .json inside a zip would be opened again and again
        raise UdcpError("VAL.UNSUPPORTED_FILE", "not JSON")
    elif k == ".json":
        got, doc = profile.rows_from(data.decode("utf-8-sig", "replace").encode(), records_path or None)
        cut = len(got) >= profile.MAX_ROWS
    else:
        got, cut = _jsonl(data)
    if not got:
        raise UdcpError("DATA.NO_RECORDS", "the file has no rows")
    return profile.coerce(got) if k in (".csv", ".tsv", ".xlsx") else got, doc, name, cut
