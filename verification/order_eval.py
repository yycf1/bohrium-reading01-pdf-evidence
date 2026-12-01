"""Measure reading order of body text lines on two-column pages against a geometry-derived reference.

Reference ("gold") reading order for a page, derived from geometry only and independent of the skill:
  * a "band" is a y-interval occupied by something that spans both columns: a raster image or vector
    cluster crossing the page centre (a wide figure), a group of >= 2 wide horizontal rules (a booktabs
    table), or a wide text line (title, wide caption, footer);
  * text between two bands reads left column top-down, then right column; a band's own content sits
    after the text above it and before the text below it;
  * bare page numbers are dropped (their position is a convention), and text inside a wide figure is
    not body text, so both are left out of the comparison.
Universe: native text lines whose dominant font size is >= --min-size (body text and headings; this
drops small table cells, captions and footnotes whose interior order is not a column question).

Usage: python -I order_eval.py <pdf> <skill_index_dir> <row_index_dir> [--min-size 9.5]
"""
import argparse
import itertools
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pymupdf as pdf

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
XHTML = "{http://www.w3.org/1999/xhtml}"


def center(b):
    return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)


def crosses(b, cx, margin=8):
    return b[0] < cx - margin and b[2] > cx + margin


def raw_lines(page):
    flags = pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES
    out = []
    n = 0
    for block in page.get_text("dict", flags=flags)["blocks"]:
        for line in block.get("lines", []):
            spans = [s for s in line["spans"] if s["text"].strip()]
            if not spans:
                continue
            out.append({"text": "".join(s["text"] for s in spans), "bbox": list(line["bbox"]),
                        "size": max(s["size"] for s in spans), "natural": n})
            n += 1
    return out


def is_page_number(line, height):
    x0, y0, x1, y1 = line["bbox"]
    return bool(re.fullmatch(r"\d{1,5}", line["text"].strip())) and (y1 < .08 * height or y0 > .92 * height)


def bands_of(page, lines):
    """Returns merged bands as (y0, y1, has_figure_source)."""
    cx = page.rect.width / 2
    bands = []
    for line in lines:  # wide text lines: title, author block, wide captions, footers
        if crosses(line["bbox"], cx):
            bands.append((line["bbox"][1], line["bbox"][3], False))
    for info in page.get_image_info():
        r = pdf.Rect(info["bbox"]) & page.rect
        if crosses(r, cx) and r.height > 15 and r.get_area() > .01 * page.rect.get_area():
            bands.append((r.y0, r.y1, True))
    for r in page.cluster_drawings():
        if crosses(r, cx) and r.height > 15:
            bands.append((r.y0, r.y1, True))
    rules = []
    for drawing in page.get_drawings():
        for item in drawing["items"]:
            if item[0] == "l" and abs(item[1].y - item[2].y) < 1 and crosses([item[1].x, item[1].y, item[2].x, item[2].y], cx):
                rules.append(item[1].y)
            elif item[0] == "re" and item[1].height < 1.5 and crosses(item[1], cx):
                rules.append(item[1].y0)
    rules.sort()
    group = []
    for y in rules:
        if group and y - group[-1] > 40:
            bands.append((group[0], group[-1], False)) if len(group) >= 2 else None
            group = []
        group.append(y)
    if len(group) >= 2:
        bands.append((group[0], group[-1], False))
    bands.sort()
    out = []
    for y0, y1, figure in bands:
        if out and y0 <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], y1), out[-1][2] or figure)
        else:
            out.append((y0, y1, figure))
    return out


def gold_key(line, bands, cx):
    x, y = center(line["bbox"])
    for i, (y0, y1, _) in enumerate(bands):
        if y0 - 1 <= y <= y1 + 1:
            return (2 * i + 1, 0, 0, y, x)
    above = sum(1 for _, y1, _ in bands if y1 < y)
    return (2 * above, 1, 0 if x < cx else 1, y, x)


def skill_order(index_dir, number):
    page = json.loads((index_dir / f"page-{number:04d}.json").read_text(encoding="utf-8"))
    keys = []
    for bi, b in enumerate(page["blocks"]):
        if b["kind"] in ("table", "image_region", "figure_region") and "lines" not in b:
            keys.append((bi, 0, 0, b["bbox"]))
        for li, line in enumerate(b.get("lines", [])):
            keys.append((bi, li, 0, line["bbox"]))
    return keys


def lookup(keys, point):
    x, y = point
    for bi, li, _, bbox in keys:
        if bbox[0] - 1 <= x <= bbox[2] + 1 and bbox[1] - 1 <= y <= bbox[3] + 1:
            return (bi, li, x)
    return None


def poppler_order(path, number):
    raw = subprocess.run(["pdftotext", "-f", str(number), "-l", str(number), "-bbox-layout", "-enc", "UTF-8", str(path), "-"],
                         capture_output=True, timeout=60).stdout
    root = ET.fromstring(raw)
    keys = []
    for bi, block in enumerate(root.iter(XHTML + "block")):
        for li, line in enumerate(block.iter(XHTML + "line")):
            keys.append((bi, li, 0, [float(line.attrib[k]) for k in ("xMin", "yMin", "xMax", "yMax")]))
    return keys


def sorted_order(page):
    flags = pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES
    keys = []
    for bi, block in enumerate(page.get_text("dict", flags=flags, sort=True)["blocks"]):
        for li, line in enumerate(block.get("lines", [])):
            keys.append((bi, li, 0, line["bbox"]))
    return keys


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", type=Path)
    ap.add_argument("skill", type=Path)
    ap.add_argument("row", type=Path)
    ap.add_argument("--min-size", type=float, default=9.5)
    ap.add_argument("--pages", default="")
    ap.add_argument("--debug", nargs="*", type=int, default=[])
    ap.add_argument("--debug-method", default="skill")
    ap.add_argument("--debug-pairs", type=int, default=8)
    args = ap.parse_args()
    wanted = [int(p) for p in args.pages.split(",")] if args.pages else None
    doc = pdf.open(args.pdf)
    numbers = wanted or range(1, len(doc) + 1)
    names = ("skill", "row", "natural", "sort", "poppler", "ysort")
    print("page  lines  bands | column-aware   row(ablation)  PyMuPDF-natural  PyMuPDF-sort   Poppler   row-sort")
    sums = {k: [0, 0] for k in names}
    for number in numbers:
        page = doc[number - 1]
        everything = raw_lines(page)
        bands = bands_of(page, [l for l in everything if not is_page_number(l, page.rect.height)])
        cx = page.rect.width / 2
        lines = []
        for l in everything:
            x, y = center(l["bbox"])
            if l["size"] < args.min_size or is_page_number(l, page.rect.height):
                continue
            if any(y0 - 1 <= y <= y1 + 1 and figure for y0, y1, figure in bands):
                continue  # label inside a wide figure
            l["gold"] = gold_key(l, bands, cx)
            lines.append(l)
        if len(lines) < 12:
            print(f"{number:>4}  {len(lines):5d}  (too few body lines; skipped)")
            continue
        keys = {"skill": skill_order(args.skill, number), "row": skill_order(args.row, number),
                "sort": sorted_order(page), "poppler": poppler_order(args.pdf, number)}
        orders = {"natural": lambda l, i: (l["natural"],), "ysort": lambda l, i: (round(l["bbox"][1], 1), l["bbox"][0])}
        for name, k in keys.items():
            orders[name] = (lambda kk: (lambda l, i: lookup(kk, center(l["bbox"])) or (10**6, i, 0)))(k)
        cells, seqs = {}, {}
        for name in names:
            seq = sorted(((orders[name](l, i), l) for i, l in enumerate(lines)), key=lambda t: t[0])
            seqs[name] = seq
            g = sum(a[1]["gold"] <= b[1]["gold"] for a, b in itertools.combinations(seq, 2))
            cells[name] = (g, len(lines) * (len(lines) - 1) // 2)
            sums[name][0] += g
            sums[name][1] += cells[name][1]
        pct = lambda n: 100.0 * cells[n][0] / max(1, cells[n][1])
        print(f"{number:>4}  {len(lines):5d}  {len(bands):5d} | " + "  ".join(f"{pct(n):14.1f}%" for n in names))
        if number in args.debug:
            print(f"--- bands on page {number}: {[(round(a), round(b), 'fig' if f else 'txt/rule') for a, b, f in bands]}")
            for name in args.debug_method.split(","):
                bad = [(a[1], b[1]) for a, b in itertools.combinations(seqs[name], 2) if not a[1]["gold"] <= b[1]["gold"]]
                print(f"--- {name}: {len(bad)} discordant pairs on page {number}; showing up to {args.debug_pairs}")
                for a, b in bad[: args.debug_pairs]:
                    print(f"     method puts before: {a['text'][:62]!r}")
                    print(f"        but reference says it comes after: {b['text'][:62]!r}")
    print()
    print("all pages, concordant body-line pairs vs geometry reference:")
    for name in names:
        g, t = sums[name]
        print(f"  {name:<16} {g:>7}/{t:<7} = {100.0 * g / max(1, t):5.1f}%   (Kendall tau ~ {2.0 * g / max(1, t) - 1:+.3f})")


if __name__ == "__main__":
    main()
