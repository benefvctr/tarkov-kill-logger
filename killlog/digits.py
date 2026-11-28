"""Read the kill list's italic hh:mm:ss clock by template matching.

Windows OCR cannot read this font (slashed zeros, italics), but the clock always
uses the same glyphs. A time cell is de-italicised with a shear, split into its
bright blobs (colons are short blobs and are dropped; two touching digits are
split at their thinnest column), and each digit is matched against averaged templates built from
frames with known times (tools/build_digits.py writes digits.json).
"""
from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageOps

GLYPH_W, GLYPH_H = 12, 20
TEMPLATES = Path(__file__).with_name("digits.json")
_SHEAR = 0.22      # undoes the italic slant
_THRESH = 130
_NORM_H = 72        # time cells are scaled to this height first


def _components(im: Image.Image, thr: int) -> list[list[int]]:
    """Bounding boxes [x0, y0, x1, y1] of 4-connected bright blobs."""
    w = im.width
    on = bytearray(1 if v > thr else 0 for v in im.tobytes())
    seen = bytearray(len(on))
    boxes = []
    for i in range(len(on)):
        if not on[i] or seen[i]:
            continue
        stack, seen[i] = [i], 1
        x0 = x1 = i % w
        y0 = y1 = i // w
        while stack:
            j = stack.pop()
            y, x = divmod(j, w)
            x0, x1, y0, y1 = min(x0, x), max(x1, x), min(y0, y), max(y1, y)
            for k, ok in ((j - 1, x > 0), (j + 1, x < w - 1), (j - w, y > 0), (j + w, j + w < len(on))):
                if ok and on[k] and not seen[k]:
                    seen[k] = 1
                    stack.append(k)
        boxes.append([x0, y0, x1 + 1, y1 + 1])
    return boxes


def _split_wide(im: Image.Image, box: list[int], thr: int) -> list[list[int]]:
    """Split a blob that is two touching digits at its thinnest column."""
    x0, y0, x1, y1 = box
    px = im.load()
    lo, hi = x0 + (x1 - x0) // 3, x1 - (x1 - x0) // 3
    cut = min(range(lo, hi), key=lambda x: sum(1 for y in range(y0, y1) if px[x, y] > thr))
    return [[x0, y0, cut, y1], [cut, y0, x1, y1]]


def _groups(cell: Image.Image) -> list[Image.Image] | None:
    """Split a time cell (any size, light text on dark) into 6 digit images."""
    g = ImageOps.autocontrast(cell.convert("L"))
    g = g.resize((max(1, round(g.width * _NORM_H / g.height)), _NORM_H), Image.LANCZOS)
    im = g.transform(g.size, Image.AFFINE, (1, _SHEAR, -_SHEAR * _NORM_H / 2, 0, 1, 0),
                     resample=Image.BICUBIC)
    boxes = _components(im, _THRESH)
    if not boxes:
        return None
    tall = max(b[3] - b[1] for b in boxes)
    boxes = sorted(b for b in boxes if b[3] - b[1] >= 0.5 * tall)   # colons are short
    merged: list[list[int]] = []
    for b in boxes:                       # pieces of one glyph overlap in x
        if merged:
            m = merged[-1]
            ov = min(m[2], b[2]) - max(m[0], b[0])
            if ov > 0.5 * min(m[2] - m[0], b[2] - b[0]):
                merged[-1] = [min(m[0], b[0]), min(m[1], b[1]), max(m[2], b[2]), max(m[3], b[3])]
                continue
        merged.append(b)
    if len(merged) < 6:
        widths = sorted(b[2] - b[0] for b in merged)
        typical = widths[len(widths) // 2]
        out_boxes = []
        for b in merged:
            out_boxes += _split_wide(im, b, _THRESH) if b[2] - b[0] > 1.45 * typical else [b]
        merged = out_boxes
    if len(merged) != 6:
        return None
    binary = im.point(lambda v: 255 if v > _THRESH else 0)
    return [binary.crop(tuple(b)).resize((GLYPH_W, GLYPH_H), Image.BILINEAR) for b in merged]


def _vec(img: Image.Image) -> list[float]:
    return [v / 255 for v in img.tobytes()]


class DigitReader:
    def __init__(self, path: Path = TEMPLATES) -> None:
        data = json.loads(Path(path).read_text())
        self.templates: dict[int, list[float]] = {int(k): v for k, v in data.items()}

    def digits(self, cell: Image.Image) -> list[int] | None:
        glyphs = _groups(cell)
        if glyphs is None:
            return None
        out = []
        for gimg in glyphs:
            v = _vec(gimg)
            best = min(self.templates, key=lambda d: sum((a - b) ** 2 for a, b in zip(v, self.templates[d])))
            out.append(best)
        return out

    def seconds(self, cell: Image.Image) -> int | None:
        d = self.digits(cell)
        if d is None:
            return None
        h, m, s = d[0] * 10 + d[1], d[2] * 10 + d[3], d[4] * 10 + d[5]
        if m > 59 or s > 59:
            return None
        return h * 3600 + m * 60 + s


def build_templates(samples: list[tuple[Image.Image, str]], path: Path = TEMPLATES) -> dict[int, int]:
    """samples: (time cell image, 'hh:mm:ss'). Writes averaged templates; returns counts."""
    sums: dict[int, list[float]] = {}
    counts: dict[int, int] = {}
    for cell, text in samples:
        glyphs = _groups(cell)
        digits = [int(c) for c in text if c.isdigit()]
        if glyphs is None or len(digits) != 6:
            continue
        for d, gimg in zip(digits, glyphs):
            v = _vec(gimg)
            acc = sums.setdefault(d, [0.0] * len(v))
            for i, x in enumerate(v):
                acc[i] += x
            counts[d] = counts.get(d, 0) + 1
    data = {str(d): [round(x / counts[d], 4) for x in sums[d]] for d in sorted(sums)}
    Path(path).write_text(json.dumps(data))
    return counts
