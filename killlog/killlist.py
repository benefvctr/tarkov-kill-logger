"""Read Tarkov's post-raid "YOUR KILL LIST" screen from a frame.

Layout facts (client 1.3, measured on 1920x1080 frames):
- Header row: # LOCATION TIME PLAYER LVL FACTION STATUS, about 10 rows visible,
  60 px apart; longer lists scroll (thumb at x~1633, track bottom y~838).
- TIME is time since raid start, hh:mm:ss, italic grey. Full-frame OCR mostly
  misses it, so each time cell is re-read from an upscaled crop.
- A kill without a dogtag shows "???" for name, level and status and the
  faction just "PMC". OCR never reads "???", so an empty cell means "???".
"""
from __future__ import annotations

import difflib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace

from PIL import Image, ImageOps

from .digits import DigitReader
from .ocr import OcrWord

UNKNOWN = "???"

# Header x positions and y on a 1920x1080 frame.
_HEADER_X = {"LOCATION": 375, "TIME": 589, "PLAYER": 724, "LVL": 1062, "FACTION": 1123, "STATUS": 1292}
_HEADER_Y = 214
_NUM_X = 300            # left edge of the "#" column
_ROW_PITCH = 60
_SCROLL_X = 1633
_TRACK_TOP = 250
_TRACK_BOTTOM = 838
_VIEW_TOP, _VIEW_BOTTOM = 244, 845   # the list box rows scroll inside
_EDGE = 14              # a row centre this close to the box edge is cut in half mid-scroll

_FACTIONS = ["USEC", "BEAR", "SCAV", "PMC", "INFECTED", "BOSS", "RAIDER", "ROGUE", "GUARD",
             "CULTIST", "BLOODHOUND", "ZRYACHIY", "PARTISAN"]
PMC_FACTIONS = {"USEC", "BEAR", "PMC"}


@dataclass(frozen=True)
class KillRow:
    num: int | None
    location: str
    elapsed: int          # seconds since raid start
    name: str
    level: int | None
    faction: str
    status: str


@dataclass(frozen=True)
class KillListFrame:
    rows: list[KillRow]
    scrollbar: bool
    at_bottom: bool       # scrollbar thumb touches the bottom of its track
    raw_text: str


def is_pmc(row: KillRow) -> bool:
    return row.faction in PMC_FACTIONS


_NAME_FIXES = str.maketrans({"ø": "0", "Ø": "0", "—": "-", "–": "-", "−": "-"})


def clean_name(text: str) -> str:
    """Tarkov's font slashes its zeros, which OCR reads as a Danish o; its dash reads as a long dash.
    Nicknames are only Latin letters, digits, - and _, so both map back safely."""
    return text.translate(_NAME_FIXES)


_ZERO = "ØøOoQD"
_COLON = "•·.,;'`-–—"


def parse_elapsed(text: str) -> int | None:
    """'ØØ:Ø923' -> 563. Accepts hh:mm:ss with any separators or none."""
    t = text.strip()
    for c in _ZERO:
        t = t.replace(c, "0")
    for c in _COLON:
        t = t.replace(c, ":")
    t = t.replace("l", "1").replace("I", "1").replace("S", "5").replace("B", "8").replace("Z", "2")
    digits = re.sub(r"[^0-9]", "", t)
    if len(digits) != 6:
        return None
    h, m, s = int(digits[:2]), int(digits[2:4]), int(digits[4:])
    if m > 59 or s > 59 or h > 9:
        return None
    return h * 3600 + m * 60 + s


def normalize_faction(text: str) -> str:
    t = re.sub(r"[^A-Z0-9]", "", text.upper()).replace("5", "S").replace("8", "B").replace("0", "O")
    if not t:
        return ""
    hit = difflib.get_close_matches(t, _FACTIONS, n=1, cutoff=0.6)
    return hit[0] if hit else text.strip()


@dataclass
class _Layout:
    a: float                     # scale vs 1920x1080
    b: float                     # x offset
    header_y: float

    def x(self, default_x: float) -> float:
        return self.a * default_x + self.b

    def y(self, default_y: float) -> float:
        return self.header_y + self.a * (default_y - _HEADER_Y)


def _find_layout(words: list[OcrWord]) -> _Layout | None:
    by_band: dict[int, list[OcrWord]] = defaultdict(list)
    for w in words:
        if w.text.upper() in _HEADER_X:
            by_band[round(w.cy / 10)].append(w)
    best: list[OcrWord] = []
    for band in by_band:
        group = by_band[band] + by_band.get(band - 1, []) + by_band.get(band + 1, [])
        uniq = {w.text.upper(): w for w in group}
        if len(uniq) > len(best):
            best = list(uniq.values())
    if len(best) < 4:
        return None
    xs = [(_HEADER_X[w.text.upper()], w.x) for w in best]
    n = len(xs)
    mx = sum(d for d, _ in xs) / n
    my = sum(o for _, o in xs) / n
    var = sum((d - mx) ** 2 for d, _ in xs)
    a = sum((d - mx) * (o - my) for d, o in xs) / var
    b = my - a * mx
    # 720p..4K is a scale of 0.67..2; anything else (or a poor fit) is some other screen.
    if not 0.4 <= a <= 2.5 or max(abs(a * d + b - o) for d, o in xs) > 30 * a:
        return None
    header_y = sum(w.cy for w in best) / n - a * 5.5   # header words are ~11 px tall at 1080p
    return _Layout(a, b, header_y)


def _cell_text(ws: list[OcrWord]) -> str:
    return " ".join(w.text for w in sorted(ws, key=lambda w: w.x)).strip()


def time_cell(img: Image.Image, lay: _Layout, cy: float) -> Image.Image:
    """Crop of one row's TIME cell."""
    x0, x1 = lay.x(_HEADER_X["TIME"] - 8), lay.x(_HEADER_X["PLAYER"] - 12)
    half = lay.a * 18
    return img.crop((int(x0), int(cy - half), int(x1), int(cy + half)))


_DIGITS: DigitReader | None = None


def _digit_reader() -> DigitReader:
    global _DIGITS
    if _DIGITS is None:
        _DIGITS = DigitReader()
    return _DIGITS


def _read_player_cell(img: Image.Image, ocr, lay: _Layout, cy: float) -> str:
    x0, x1 = lay.x(_HEADER_X["PLAYER"] - 6), lay.x(_HEADER_X["LVL"] - 70)
    half = lay.a * 16
    crop = img.crop((int(x0), int(cy - half), int(x1), int(cy + half))).convert("L")
    big = ImageOps.autocontrast(crop).resize((crop.width * 2, crop.height * 2), Image.LANCZOS)
    big = ImageOps.expand(big, border=20, fill=big.getpixel((0, 0)))
    return ocr.text(big.convert("RGB")).strip()


def _scrollbar(img: Image.Image, lay: _Layout) -> tuple[bool, bool]:
    gray = img.convert("L")
    x = int(round(lay.x(_SCROLL_X)))
    if not 0 <= x < img.width:
        return False, False
    top, bottom = int(lay.y(_TRACK_TOP - 30)), int(lay.y(_TRACK_BOTTOM + 2))
    ys = [y for y in range(max(top, 0), min(bottom, img.height)) if gray.getpixel((x, y)) > 150]
    if len(ys) < 40 * lay.a:
        return False, False
    return True, max(ys) >= lay.y(_TRACK_BOTTOM) - 4


def row_geometry(words: list[OcrWord]):
    """(layout, row centre ys, per-row cells) or None when there is no kill-list header."""
    lay = _find_layout(words)
    if lay is None:
        return None
    col = {k: lay.x(v) for k, v in _HEADER_X.items()}
    pad = 12 * lay.a
    table_top = lay.y(_HEADER_Y + 30)
    table_bottom = lay.y(_TRACK_BOTTOM + 10)

    def column(w: OcrWord) -> str | None:
        if w.y < table_top or w.cy > table_bottom:
            return None
        if lay.x(_NUM_X) - pad <= w.x < col["LOCATION"] - pad:
            return "NUM"
        if w.x < col["LOCATION"] - pad:
            return None
        if w.x < col["TIME"] - pad:
            return "LOCATION"
        if w.x < col["PLAYER"] - pad:
            return "TIME"
        if w.x < col["LVL"] - lay.a * 70:
            return "PLAYER"
        if w.x < col["LVL"] - pad:
            return None                      # dogtag / marker icons
        if w.x < col["FACTION"] - pad:
            return "LVL"
        if w.x < col["STATUS"] - pad:
            return "FACTION"
        return "STATUS"

    placed = [(column(w), w) for w in words]
    anchors = sorted({round(w.cy) for c, w in placed if c == "FACTION"})
    centers: list[float] = []
    for cy in anchors:                       # merge anchors closer than half a row
        if centers and cy - centers[-1] < lay.a * _ROW_PITCH / 2:
            continue
        centers.append(cy)

    cells: list[dict[str, list[OcrWord]]] = [defaultdict(list) for _ in centers]
    for c, w in placed:
        if c is None or not centers:
            continue
        i = min(range(len(centers)), key=lambda k: abs(centers[k] - w.cy))
        if abs(centers[i] - w.cy) <= lay.a * 16:
            cells[i][c].append(w)

    return lay, centers, cells


def read_frame(img: Image.Image, ocr) -> KillListFrame | None:
    """Parse one frame; None when it is not the kill list."""
    words = ocr.words(img)
    geom = row_geometry(words)
    if geom is None:
        return None
    lay, centers, cells = geom
    rows: list[KillRow] = []
    nums: list[int | None] = []
    lo, hi = lay.y(_VIEW_TOP) + _EDGE * lay.a, lay.y(_VIEW_BOTTOM) - _EDGE * lay.a
    for cy, cell in zip(centers, cells):
        if not lo <= cy <= hi:
            continue                         # half hidden by the box edge: a later frame has it whole
        elapsed = _digit_reader().seconds(time_cell(img, lay, cy))
        if elapsed is None and cell["TIME"]:
            elapsed = parse_elapsed(_cell_text(cell["TIME"]))
        if elapsed is None:
            continue
        faction = normalize_faction(_cell_text(cell["FACTION"]))
        name = clean_name(_cell_text(cell["PLAYER"]))
        if faction == "PMC":
            name = UNKNOWN
        elif not name and faction in {"USEC", "BEAR"}:
            name = clean_name(_read_player_cell(img, ocr, lay, cy)) or UNKNOWN
        elif not name:
            name = UNKNOWN
        lvl_digits = re.sub(r"[^0-9]", "", _cell_text(cell["LVL"]))
        level = int(lvl_digits) if lvl_digits and faction in {"USEC", "BEAR"} else None
        num_digits = re.sub(r"[^0-9]", "", _cell_text(cell["NUM"]))
        nums.append(int(num_digits) if num_digits else None)
        status = _cell_text(cell["STATUS"]) or UNKNOWN
        rows.append(KillRow(None, _cell_text(cell["LOCATION"]), elapsed, name, level, faction, status))

    nums = _infer_nums(nums)
    # One kill list is one raid, so every row shares the map; overlays can hide part of it.
    locs = Counter(r.location for r in rows if r.location and r.location[:1].isupper())
    common = max(locs, key=lambda k: (locs[k], len(k))) if locs else ""
    rows = [replace(r, num=n, location=common) for r, n in zip(rows, nums)]
    scrollbar, at_bottom = _scrollbar(img, lay)
    raw = "\n".join(w.text for w in words)
    return KillListFrame(rows, scrollbar, at_bottom, raw)


def _infer_nums(nums: list[int | None]) -> list[int | None]:
    """Fill numbers hidden by an overlay from their neighbours (rows are consecutive)."""
    out = list(nums)
    for i, n in enumerate(out):
        if n is None and i > 0 and out[i - 1] is not None:
            out[i] = out[i - 1] + 1
    for i in range(len(out) - 2, -1, -1):
        if out[i] is None and out[i + 1] is not None:
            out[i] = out[i + 1] - 1
    return out


def _same_kill(a: KillRow, b: KillRow) -> bool:
    if a.elapsed != b.elapsed:
        return False
    if UNKNOWN in (a.name, b.name):
        return a.name == b.name or (a.num is not None and a.num == b.num)
    return difflib.SequenceMatcher(None, a.name.lower(), b.name.lower()).ratio() >= 0.6


@dataclass
class _Slot:
    reads: list[KillRow] = field(default_factory=list)

    def best(self) -> KillRow:
        names = Counter(r.name for r in self.reads if r.name != UNKNOWN)
        name = max(names, key=lambda n: (names[n], len(n))) if names else UNKNOWN
        first = self.reads[0]
        num = next((r.num for r in self.reads if r.num is not None), None)
        level = Counter(r.level for r in self.reads if r.level is not None).most_common(1)
        factions = Counter(r.faction for r in self.reads if r.faction)
        status = Counter(r.status for r in self.reads if r.status != UNKNOWN).most_common(1)
        loc = Counter(r.location for r in self.reads if r.location).most_common(1)
        return replace(first, num=num, name=name,
                       level=level[0][0] if level else None,
                       faction=factions.most_common(1)[0][0] if factions else first.faction,
                       status=status[0][0] if status else UNKNOWN,
                       location=loc[0][0] if loc else first.location)


class KillListMerger:
    """Combine reads of one kill list across frames (the list scrolls)."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._slots: list[_Slot] = []
        self._scrollbar = False
        self._at_bottom = False
        self.frames = 0

    def add(self, frame: KillListFrame) -> None:
        self.frames += 1
        self._scrollbar |= frame.scrollbar
        self._at_bottom |= frame.at_bottom
        for row in frame.rows:
            for slot in self._slots:
                if any(_same_kill(row, r) for r in slot.reads):
                    slot.reads.append(row)
                    break
            else:
                self._slots.append(_Slot([row]))

    def rows(self) -> list[KillRow]:
        out = [s.best() for s in self._slots]
        return sorted(out, key=lambda r: (r.elapsed, r.num or 0))

    def maybe_cut_off(self) -> bool:
        return self._scrollbar and not self._at_bottom
