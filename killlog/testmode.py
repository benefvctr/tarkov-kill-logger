"""--test: run the kill-list reader over a recording and print what it finds."""
from __future__ import annotations

from typing import Callable

from .killlist import KillListMerger, is_pmc, read_frame
from .records import hms
from .video import is_url, iter_frames


def _print_list(merger: KillListMerger, out: Callable[[str], None]) -> None:
    rows = merger.rows()
    out(f"  {len(rows)} rows, {sum(is_pmc(r) for r in rows)} PMC:")
    for r in rows:
        num = "?" if r.num is None else str(r.num)
        lvl = "" if r.level is None else str(r.level)
        mark = "*" if is_pmc(r) else " "
        out(f"  {mark}{num:>3}  {hms(r.elapsed)}  {r.name:<24} {lvl:>3}  {r.faction:<9} {r.status}")
    if merger.maybe_cut_off():
        out("  Kill list may be cut off: it was never scrolled to the bottom.")


def run_test(source: str, start_s: float = 0, duration_s: float | None = None, fps: float = 1.0,
             out: Callable[[str], None] = print, ocr=None) -> int:
    """Print every kill list found in the video. Returns 0 if at least one was found."""
    if ocr is None:
        from .ocr import WindowsOcr
        ocr = WindowsOcr()
    if is_url(source) and duration_s is None:
        duration_s = 600
        out("Reading 10 minutes of the VOD (use --start and --duration to pick another window).")
    merger = KillListMerger()
    seen, misses, found = False, 0, 0
    for t, img in iter_frames(source, fps, start_s, duration_s):
        frame = read_frame(img, ocr)
        if frame is not None:
            if not seen:
                out(f"Kill list on screen at {hms(t)}")
                seen = True
            misses = 0
            merger.add(frame)
        elif seen:
            misses += 1
            if misses >= 3:
                _print_list(merger, out)
                found += 1
                merger.reset()
                seen = False
    if seen:
        _print_list(merger, out)
        found += 1
    if not found:
        out("No kill list found in that video. Point --start at a moment where the kill list is on screen.")
        return 1
    out("* = PMC (these are the rows the logger records)")
    return 0
