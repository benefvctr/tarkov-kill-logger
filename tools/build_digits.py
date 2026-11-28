"""Rebuild killlog/digits.json from the fixtures' known times.

Run from the repo root: .venv/Scripts/python tools/build_digits.py
"""
import json
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from killlog import digits, killlist  # noqa: E402
from killlog.ocr import WindowsOcr  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "killlist"


def main() -> None:
    ocr = WindowsOcr()
    expected = json.loads((FIX / "expected.json").read_text())
    samples = []
    for name, exp in expected.items():
        img = Image.open(FIX / name)
        lay, centers, _ = killlist.row_geometry(ocr.words(img))
        if len(centers) != len(exp["rows"]):
            print(f"skip {name}: {len(centers)} rows found, {len(exp['rows'])} expected")
            continue
        samples += [(killlist.time_cell(img, lay, cy), row["elapsed"]) for cy, row in zip(centers, exp["rows"])]
    counts = digits.build_templates(samples)
    print("samples per digit:", dict(sorted(counts.items())))
    missing = sorted(set(range(10)) - set(counts))
    if missing:
        raise SystemExit(f"no samples for digits {missing}")


if __name__ == "__main__":
    main()
