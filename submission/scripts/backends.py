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


def poppler_page(path, number, lang, ocr):
    raw = command(["pdftotext", "-f", str(number), "-l", str(number), "-cropbox", "-bbox-layout", "-enc", "UTF-8", str(path), "-"])
    root = ET.fromstring(raw)
    p = root.find(".//{*}page")
    w, h = float(p.attrib["width"]), float(p.attrib["height"])
    xmlbox = lambda e: [float(e.attrib[k]) for k in ("xMin", "yMin", "xMax", "yMax")]
    lines = []
    for i, b in enumerate(p.findall(".//{*}block")):
        for line in b.findall("{*}line"):
            words = [{"text": s.text or "", "bbox": xmlbox(s)} for s in line.findall("{*}word")]
            for s in words:
                s.update(size=round(s["bbox"][3]-s["bbox"][1], 2), origin=[s["bbox"][0], s["bbox"][3]], flags=0, font="poppler",
                         chars=[{"c": s["text"], "bbox": s["bbox"], "origin": [s["bbox"][0], s["bbox"][3]]}])
            lines.append({"bbox": xmlbox(line), "group": str(i), "spans": words, "method": "poppler", "dir": (1, 0)})
    issues = ["Poppler word boxes only; no font baselines or rule geometry: scripts, formulas and ruled tables need the PyMuPDF backend or visual review"]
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
        return w, h, [], [{"kind": "needs_ocr", "bbox": [0, 0, w, h], "text": ""}], issues, "", None, []
    return w, h, join_native_fragments(lines), [], issues, "", None, []
