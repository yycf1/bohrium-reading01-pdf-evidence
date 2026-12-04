"""Native text with char geometry, vector rules, raster evidence and OCR, plus a Poppler fallback."""
import csv
import io
import math
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

import linear
import tables
from layout import caption_label, contains, rect_union


def box(rect):
    return [round(v, 3) for v in rect]


def command(argv, timeout=45):
    p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    if p.returncode:
        raise ValueError(p.stderr.decode("utf-8", "replace").strip()[-350:] or f"exit {p.returncode}")
    return p.stdout


def native_lines(page):
    """Lines with spans and character boxes from the PDF text layer (unrotated page frame). A PDF span that
    mixes baselines (a raised letter behind a space) is split into one-baseline spans."""
    import pymupdf as pdf
    flags = pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES
    out = []
    for block in page.get_text("rawdict", flags=flags)["blocks"]:
        for line in block.get("lines", []):
            spans, runs = [], []
            for s in line["spans"]:
                run = None
                for c in s["chars"]:
                    char = {"c": c["c"], "bbox": box(c["bbox"]), "origin": box(c["origin"])}
                    if c["c"].isspace():
                        if run is not None and run["chars"] and any(x["c"].strip() for x in run["chars"]):
                            run["chars"].append(char)
                        continue
                    if run is None or abs(char["origin"][1]-run["baseline"]) > .3 or abs(s["size"]-run["size"]) > .05:
                        run = {"font": s["font"], "size": round(s["size"], 2), "flags": s["flags"], "baseline": char["origin"][1], "chars": []}
                        runs.append(run)
                    run["chars"].append(char)
            for run in runs:
                chars = [c for c in run["chars"] if c["c"].strip()]
                spans.append({"text": "".join(c["c"] for c in run["chars"]), "bbox": rect_union([c["bbox"] for c in chars]), "size": run["size"],
                              "origin": chars[0]["origin"], "flags": run["flags"], "font": run["font"], "chars": run["chars"]})
            if spans:
                out.append({"bbox": rect_union([s["bbox"] for s in spans]), "group": str(block["number"]), "spans": spans, "method": "native",
                            "dir": tuple(round(v, 3) for v in line["dir"])})
    return out


def join_native_fragments(lines, bars=()):
    """Justified PDF text and table cells can be several runs with the same baseline and block."""
    joined = []
    groups = defaultdict(list)
    for line in linear.attach_accents(lines):
        groups[line["group"]].append(line)
    for fragments in groups.values():
        rows = []
        for line in fragments:
            dominant = max(line["spans"], key=lambda s: (s["size"], len(s["text"])))
            if not rows or abs(dominant["origin"][1]-rows[-1][0]) > 1:
                rows.append((dominant["origin"][1], []))
            rows[-1][1].append(line)
        for _, row in rows:
            previous = None
            for line in sorted(row, key=lambda n: n["bbox"][0]):
                gap = line["bbox"][0]-previous["bbox"][2] if previous else None
                if previous and -.5 <= gap <= min(13, 1.2*max(s["size"] for s in previous["spans"])):
                    previous["spans"].extend(line["spans"])
                    previous["bbox"] = rect_union([previous["bbox"], line["bbox"]])
                else:
                    joined.append(line)
                    previous = line
    for line in joined:
        linear.prepare(line, bars)
        line.update(size=max(s["size"] for s in line["spans"]), baseline=max(line["spans"], key=lambda s: (len(s["text"].strip()), s["size"]))["origin"][1])
    return joined


def ocr_png(path, area, pixels, lang):
    data = command(["tesseract", str(path), "stdout", "-l", lang, "--psm", "3", "tsv"])
    groups = defaultdict(list)
    for row in csv.DictReader(io.StringIO(data.decode("utf-8", "replace")), delimiter="\t", quoting=csv.QUOTE_NONE):
        if row["level"] == "5" and (row.get("text") or "").strip():
            groups[(row["block_num"], row["par_num"], row["line_num"])].append(row)
    scale_x = (area[2]-area[0])/pixels[0]
    scale_y = (area[3]-area[1])/pixels[1]
    lines = []
    for (block, para, _), words in groups.items():
        spans = []
        for w in words:
            x, y = int(w["left"]), int(w["top"])
            b = box((area[0]+x*scale_x, area[1]+y*scale_y, area[0]+(x+int(w["width"]))*scale_x, area[1]+(y+int(w["height"]))*scale_y))
            spans.append({"text": w["text"], "bbox": b, "size": round(b[3]-b[1], 2), "origin": [b[0], b[3]], "flags": 0, "font": "ocr",
                          "chars": [{"c": w["text"], "bbox": b, "origin": [b[0], b[3]]}], "conf": float(w["conf"])})
        b = rect_union([s["bbox"] for s in spans])
        lines.append({"group": f"ocr{area}-{block}-{para}", "bbox": b, "spans": spans, "method": "ocr", "dir": (1, 0)})
    return lines


def ocr_language(lang):
    """(language string for tesseract, reason when OCR is impossible). Picks an installed pack when none was given."""
    if not shutil.which("tesseract"):
        return None, "tesseract is not installed"
    try:
        installed = [s.strip() for s in command(["tesseract", "--list-langs"]).decode("utf-8", "replace").splitlines()[1:] if s.strip()]
    except (ValueError, subprocess.TimeoutExpired) as err:
        return None, f"tesseract --list-langs failed: {err}"
    if lang:
        missing = [l for l in lang.split("+") if l not in installed]
        return (None, f"OCR language pack(s) {missing} not installed; available: {installed}") if missing else (lang, None)
    if installed:
        return ("eng" if "eng" in installed else installed[0]), None
    return None, "no tesseract language pack is installed"


def garbled(lines):
    """Share of words that look like broken font mapping: no vowel, or replacement glyphs."""
    words = [w for n in lines for w in n["words"]]
    if len(words) < 20:
        return 0.
    vowel = re.compile(r"[aeiouyAEIOUY\u00e0-\u024f\u4e00-\u9fff]", re.I)
    bad = sum(1 for w in words if "\ufffd" in w["t"] or (len(w["t"]) >= 4 and not vowel.search(w["t"]) and not w["t"].isupper()))
    return bad/len(words)


def needs_ocr(issue, page):
    return f"{issue}; render it with: evidence.py crop <pdf> {page} --out page-{page}.png --scale 2"


def fitz_page(page, do_tables, lang, ocr):
    """One page in the unrotated PyMuPDF frame: lines, structures, issues, page label and the short rules (fraction bars)."""
    import pymupdf as pdf
    label, original_rotation = page.get_label(), page.rotation
    page.set_rotation(0)
    number = page.number+1
    try:
        width, height = page.rect.width, page.rect.height
        structures, issues = [], []
        drawings = page.get_drawings()
        strokes = tables.strokes(drawings)
        lines = join_native_fragments(native_lines(page), [s for s in strokes if 4 <= s[2]-s[0] <= 240])
        images = [pdf.Rect(i["bbox"]) & page.rect for i in page.get_image_info()]
        rotated = [n for n in lines if n["dir"][0] < .9]
        if len(rotated) >= .3*max(1, len(lines)) or len(rotated) >= 10:
            angles = sorted({round(math.degrees(math.atan2(n["dir"][1], n["dir"][0]))) for n in rotated})
            r = rect_union([n["bbox"] for n in rotated])
            structures.append({"kind": "rotated_text", "bbox": box(r), "text": " | ".join(n["text"] for n in rotated)[:400], "angles": angles})
            issues.append(f"{len(rotated)} rotated text lines ({angles} degrees) in {box(r)}: kept as one block, not parsed into rows or cells; view with: evidence.py crop <pdf> {number} --bbox {' '.join(str(round(v)) for v in r)} --rotate {int(round(-angles[0])) % 360} --out rotated-{number}.png")
        captions = [{"text": n["text"], "bbox": n["bbox"]} for n in lines if caption_label(n["text"])]
        if do_tables:
            # the rule-and-word reconstruction first; PyMuPDF's grid finder only where that found nothing
            structures += tables.ruled(strokes, lines, captions, [], tables.vertical_strokes(drawings))
            builtin, error = tables.builtin(page, captions, [s["bbox"] for s in structures])
            structures += builtin
            if error:
                issues.append(error)
        table_boxes = [s["bbox"] for s in structures if s["kind"] in ("table", "table_candidate")]
        for r in images:
            if not r.is_empty and r.get_area() >= 4 and not (r.width < 30 and r.height < 30):  # icons inside a figure
                structures.append({"kind": "image_region", "bbox": box(r), "text": ""})
        if hasattr(page, "cluster_drawings"):
            for r in page.cluster_drawings():
                r = pdf.Rect(r)
                if (r.width < .25*width and r.height < 20) or r.width*r.height < 400:
                    continue  # stray strokes; a figure built from several small boxes still counts
                if any(min(r.x1, pdf.Rect(t).x1)-max(r.x0, pdf.Rect(t).x0) > 0 and min(r.y1, pdf.Rect(t).y1)-max(r.y0, pdf.Rect(t).y0) > 0
                       and (pdf.Rect(t) & r).get_area() >= .3*r.get_area() for t in table_boxes):
                    continue
                structures.append({"kind": "figure_region", "bbox": box(r), "text": ""})
        share = garbled(lines)
        if share >= .3:
            issues.append(f"native text looks garbled on this page ({share:.0%} of words without vowels or with replacement glyphs); OCR replaces it when available and the native text is kept in the span file")
        empty = not lines
        whole = empty or share >= .3
        regions = ([page.rect] if whole else []) + ([] if whole else [r for r in images if r.get_area() >= .08*width*height and not any(
            contains(r, ((n["bbox"][0]+n["bbox"][2])/2, (n["bbox"][1]+n["bbox"][3])/2)) for n in lines)])
        lines, structures, issues = raster_text(page, regions, lines, structures, issues, lang, whole, ocr, not empty)
        if any("\ufffd" in n["text"] for n in lines):
            issues.append("replacement glyphs in native layer; verify affected spans against rendered page")
        bars = [s for s in strokes if 4 <= s[2]-s[0] <= 240 and not any(
            t[0]-2 <= s[0] and s[2] <= t[2]+2 and t[1]-2 <= s[1] <= t[3]+2 for t in table_boxes)]
        return width, height, lines, structures, issues, label, original_rotation, bars
    finally:
        page.set_rotation(original_rotation)


def raster_text(page, regions, lines, structures, issues, lang, whole, ocr, suspect):
    """OCR scanned pages and pictures without native text. Whatever cannot be read is reported as needs_ocr with a crop command."""
    if not regions:
        return lines, structures, issues
    language, why_not = ocr_language(lang) if ocr else (None, "OCR was disabled with --no-ocr")
    import pymupdf as pdf
    page_area = page.rect.get_area()
    for r in regions:
        if not language:
            if r.get_area() >= .5*page_area:
                issues.append(needs_ocr(f"no usable text layer in {box(r)}; OCR unavailable: {why_not}", page.number+1))
                structures.append({"kind": "needs_ocr", "bbox": box(r), "text": ""})
            elif whole:
                issues.append(needs_ocr(f"picture without text layer in {box(r)}; OCR unavailable: {why_not}", page.number+1))
            else:
                issues.append(f"raster picture without text layer in {box(r)}; OCR unavailable: {why_not}; its content is not extracted")
            continue
        try:
            scale = min(3, 2800/max(r.width, r.height))
            pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), clip=r, alpha=False)
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp)/"region.png"
                pix.save(path)
                read = join_native_fragments(ocr_png(path, box(r), (pix.width, pix.height), language))
            if whole and suspect and read:
                structures.append({"kind": "native_text_unverified", "bbox": box(r),
                                   "text": "\n".join(n["text"] for n in lines)})
                lines = read
            else:
                lines.extend(read)
            if not read or any(s.get("conf", 100) < 60 for n in read for s in n["spans"]):
                issues.append(f"OCR empty or low confidence inside {box(r)} ({language}); inspect the image")
            if whole:
                issues.append(f"page text comes from OCR ({language}); the native text layer was {'absent' if not suspect else 'garbled and is kept in the span file for comparison'}")
            found = image_tables(read, box(r))
            structures += found
            if not whole and not found:
                issues.append(f"raster picture without text layer in {box(r)} ({len(read)} lines read by OCR, no table structure)")
        except (OSError, ValueError, subprocess.TimeoutExpired) as err:
            issues.append(f"OCR failed at {box(r)}: {err}")
            structures.append({"kind": "needs_ocr", "bbox": box(r), "text": ""})
    return lines, structures, issues


def image_tables(read, region):
    """Words read from a picture that fall into rows and columns: always a candidate, never a confirmed table."""
    words = [w for n in read for w in n["words"]]
    structure = tables.grid(words, region)
    if not structure or not tables.plausible(structure, ""):
        return []
    structure.update(kind="table_candidate", bbox=rect_union([c["bbox"] for c in structure["cells"]]), source="ocr")
    for c in structure["cells"]:
        c["confidence"] = round(min(w.get("conf", 0) for w in c["words"]), 1) if "conf" in c["words"][0] else None
    structure = tables.finish(structure, "", "ocr")
    structure["kind"] = "table_candidate"
    return [structure]


def poppler_count(path):
    raw = command(["pdfinfo", str(path)]).decode("utf-8", "replace")
    match = re.search(r"(?m)^Pages:\s*(\d+)", raw)
    if not match:
        raise ValueError("pdfinfo did not supply a page count")
    if re.search(r"(?mi)^Encrypted:\s*yes.*copy:no", raw):
        raise ValueError("PDF restricts text extraction")
    return int(match[1])


BOLD_FAMILY = re.compile(r"bold|black|medi|semib|heavy|demi", re.I)


def calibrate(runs_px, words_pt, guess):
    """(scale, dx, dy) mapping pdftohtml pixels onto pdftotext's cropbox points, fitted from
    same-text word pairs (pdftohtml has no cropbox option, so mediabox pages need an offset)."""
    from statistics import median

    by_text = defaultdict(list)
    for wd in words_pt:
        by_text[wd["text"]].append(wd)
    used, xs, ys, ws = set(), [], [], []
    for r in runs_px:
        gx, gy = r["x"]*guess, r["y1"]*guess
        best, dist = None, 1e18
        for i, wd in enumerate(by_text.get(r["text"], [])):
            if (r["text"], i) in used:
                continue
            d = abs(wd["x0"]-gx)+abs(wd["y0"]-gy)
            if d < dist:
                dist, best = d, (i, wd)
        if best and dist < 40:
            i, wd = best
            used.add((r["text"], i))
            xs.append(wd["x0"]-gx)
            ys.append(wd["y0"]-gy)
            if r["w"] > 20 and wd["x1"]-wd["x0"] > 10:
                ws.append((wd["x1"]-wd["x0"])/r["w"])
    if len(xs) < 8 or not ws:
        return guess, 0.0, 0.0
    scale = median(ws)
    return scale, median(xs), median(ys)


def pdftotext_skeleton(path, number):
    """Lines and words with true cropbox geometry from `pdftotext -bbox-layout` — Poppler's own
    layout engine, the positional truth of this tier. Returns (w, h, lines); no words -> empty list."""
    try:
        raw = command(["pdftotext", "-f", str(number), "-l", str(number), "-cropbox", "-enc", "UTF-8",
                       "-bbox-layout", str(path), "-"])
        page = ET.fromstring(raw).find(".//{*}page")
        w, h = float(page.attrib["width"]), float(page.attrib["height"])
        xmlbox = lambda e: [float(e.attrib[k]) for k in ("xMin", "yMin", "xMax", "yMax")]
    except (ValueError, AttributeError, KeyError):
        return None, None, []
    lines = []
    for i, block in enumerate(page.findall(".//{*}block")):
        for line in block.findall("{*}line"):
            words = [{"text": s.text or "", "bbox": xmlbox(s)}
                     for s in line.findall("{*}word") if (s.text or "").strip()]
            if words:
                lines.append({"group": str(i), "words": words})
    return w, h, lines


def pdftohtml_runs(path, number):
    """(page width in px, font-carrying word runs) from `pdftohtml -xml`, in its own pixel frame.
    Only the font metrics are used; pdftohtml justifies its output, so its x positions cannot be
    trusted against the cropbox. None when pdftohtml is missing or says nothing."""
    if not shutil.which("pdftohtml"):
        return None
    try:
        raw = command(["pdftohtml", "-xml", "-stdout", "-i", "-q", "-f", str(number), "-l", str(number), str(path)])
        root = ET.fromstring(raw)
    except (ValueError, ET.ParseError):
        return None
    page = next((e for e in root.iter("page") if e.attrib.get("number") == str(number)), None)
    if page is None:
        return None
    px_w = float(page.attrib.get("width", 0) or 0)
    specs = {f.attrib["id"]: (float(f.attrib.get("size", 0)), f.attrib.get("family", ""))
             for f in root.iter("fontspec")}
    runs = []
    for t in page.iter("text"):
        size, family = specs.get(t.attrib.get("font", ""), (0, ""))
        text = " ".join(((t.text or "") + "".join((x.text or "") + (x.tail or "") for x in t)).split())
        if not text or not size:
            continue
        runs.append({"x": float(t.attrib.get("left", 0)), "y1": float(t.attrib.get("top", 0)),
                     "w": float(t.attrib.get("width", 0)), "h": float(t.attrib.get("height", 0)),
                     "size": size, "font": f"poppler:{family}".rstrip(":"),
                     "flags": 16 if BOLD_FAMILY.search(family) else 0, "text": text, "words": text.split()})
    return (px_w, runs) if runs else None


def fonted_lines(skeleton, runs_px, px_w, w_pt, h_pt):
    """Skeleton words become spans at their true boxes, clustered into rows by baseline (their own
    line elements split at font changes: '4.3' alone, 'SQuAD v2.0' apart) and split into column
    segments on the true x gap. A pdftohtml run's real font size/family/bold attaches to a segment
    by word overlap — pdftohtml justifies its output, so only its font metrics are trusted. Words
    without a run keep a word-height pseudo size."""
    from collections import Counter
    from textnorm import expand

    runs = []
    if runs_px and w_pt:
        flat = [{"text": wd["text"], "x0": wd["bbox"][0], "y0": wd["bbox"][1], "x1": wd["bbox"][2]}
                for ln in skeleton for wd in ln["words"]]
        scale, dx, dy = calibrate(runs_px, flat, w_pt/px_w if px_w else 1/1.5)
        runs = [{"cy": (r["y1"]+r["h"]*.5)*scale+dy, "size": r["size"]*scale, "font": r["font"],
                 "flags": r["flags"], "count": Counter(expand(w).casefold() for w in r["words"])}
                for r in runs_px]
    items = sorted(((ln["group"], wd) for ln in skeleton for wd in ln["words"]),
                   key=lambda p: p[1]["bbox"][3])
    heights = sorted(wd["bbox"][3]-wd["bbox"][1] for _, wd in items)
    med_h = heights[len(heights)//2] if heights else 10
    rows, current = [], [items[0]]
    for it in items[1:]:  # words that share a baseline belong to one row, whatever pdftotext called a line
        if it[1]["bbox"][3]-current[-1][1]["bbox"][3] <= max(2., .35*med_h):
            current.append(it)
        else:
            rows.append(current)
            current = [it]
    rows.append(current)
    lines = []
    for row in sorted(rows, key=lambda r: sum(wd["bbox"][1]+wd["bbox"][3] for _, wd in r)/len(r)):
        row = sorted(row, key=lambda p: p[1]["bbox"][0])
        cy = sum(wd["bbox"][1]+wd["bbox"][3] for _, wd in row)/2/len(row)
        band = [r for r in runs if abs(r["cy"]-cy) <= max(3., .6*med_h)]
        segments, cur = [], [row[0]]
        for a, b in zip(row, row[1:]):
            if b[1]["bbox"][0]-a[1]["bbox"][2] > max(10, 1.5*med_h):
                segments.append(cur)  # true geometry: two columns sharing a baseline stay apart
                cur = []
            cur.append(b)
        segments.append(cur)
        for k, seg in enumerate(segments):
            wanted = Counter(expand(wd["text"]).casefold() for _, wd in seg)
            scored = sorted(((sum((wanted & r["count"]).values()), r) for r in band), key=lambda p: -p[0])
            spans = []
            for group, wd in seg:
                b = [round(v, 2) for v in wd["bbox"]]
                target = expand(wd["text"]).casefold()
                r = next((q for ov, q in scored if q["count"][target] and ov >= .3*len(seg)), None)
                spans.append({"text": wd["text"], "bbox": b,
                              "size": round(r["size"], 2) if r else round(b[3]-b[1], 2),
                              "origin": [b[0], b[3]], "flags": r["flags"] if r else 0,
                              "font": r["font"] if r else "poppler",
                              "chars": [{"c": wd["text"], "bbox": b, "origin": [b[0], b[3]]}]})
            if spans:
                lines.append({"bbox": box(rect_union([s["bbox"] for s in spans])), "group": f"{seg[0][0]}.{k}",
                              "spans": spans, "method": "poppler", "dir": (1, 0)})
    return lines


def whitespace_tables(lines, region):
    """Word boxes that fall into rows and columns without any rules: a candidate, never confirmed."""
    words = [w for n in lines for w in n.get("words", [])]
    if len(words) < 12:
        return []
    structure = tables.grid(words, region)
    if not structure or not tables.plausible(structure, ""):
        return []
    structure.update(kind="table_candidate", bbox=rect_union([c["bbox"] for c in structure["cells"]]), source="whitespace")
    structure = tables.finish(structure, "", "whitespace")
    structure["kind"] = "table_candidate"
    return [structure]


def poppler_page(path, number, lang, ocr):
    w, h, skeleton = pdftotext_skeleton(path, number)
    if skeleton:
        ph = pdftohtml_runs(path, number)
        if ph:
            lines = fonted_lines(skeleton, ph[1], ph[0], w, h)
            issues = ["Poppler tier: true word geometry from pdftotext, real font sizes/families from pdftohtml; "
                      "no vector rule geometry — ruled tables are whitespace candidates only; formulas are best-effort linearisations"]
        else:  # no pdftohtml: word boxes with pseudo sizes (bbox heights)
            lines = fonted_lines(skeleton, None, 0, w, h)
            issues = ["Poppler word boxes; no vector rule geometry: ruled tables need the PyMuPDF backend or visual review",
                      "no pdftohtml font sizes: heading and script detection run on word-height pseudo sizes"]
    else:
        lines, issues = [], ["pdftotext returned no word boxes for this page"]
    language, reason = ocr_language(lang) if ocr and not lines else (None, "OCR disabled")
    if not lines and language and shutil.which("pdftoppm"):
        with tempfile.TemporaryDirectory() as tmp:
            stem = Path(tmp)/"page"
            command(["pdftoppm", "-f", str(number), "-l", str(number), "-singlefile", "-cropbox", "-scale-to", "2100", "-png", str(path), str(stem)])
            png = stem.with_suffix(".png")
            head = png.read_bytes()[:24]
            pixels = (int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big"))
            lines = ocr_png(png, [0, 0, w, h], pixels, language)
    if not lines:
        issues.append(f"no readable text; inspect rendered region ({reason or 'no OCR result'})")
        return w or 0, h or 0, [], [{"kind": "needs_ocr", "bbox": [0, 0, w or 612, h or 792], "text": ""}], issues, "", None, []
    joined = join_native_fragments(lines)
    structures = whitespace_tables(joined, [0, 0, w, h])
    return w, h, joined, structures, issues, "", None, []
