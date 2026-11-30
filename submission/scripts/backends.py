"""Native text, ruled cells, raster evidence, and a Poppler fallback."""
import csv
import io
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

from layout import contains, rect_union


def box(rect):
    return [round(v, 3) for v in rect]


def command(argv, timeout=45):
    p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    if p.returncode:
        raise ValueError(p.stderr.decode("utf-8", "replace").strip()[-350:] or f"exit {p.returncode}")
    return p.stdout


def join_native_fragments(lines):
    """Justified PDF text can be several runs with the same baseline and block."""
    joined = []
    groups = defaultdict(list)
    for line in lines:
        groups[line["group"]].append(line)
    for fragments in groups.values():
        rows = []
        for line in fragments:
            dominant = max(line["spans"], key=lambda s: (s["size"], len(s["text"])))
            baseline = dominant["origin"][1]
            for span in line["spans"]:
                if span["flags"] & 1:
                    span["script"] = "superscript"
                elif span["size"] < .88*dominant["size"] and span["origin"][1]-baseline > .12*dominant["size"]:
                    span["script"] = "subscript_candidate"
            if not rows or abs(baseline-rows[-1][0]) > 1:
                rows.append((baseline, []))
            rows[-1][1].append(line)
        for _, row in rows:
            previous = None
            for line in sorted(row,key=lambda n:n["bbox"][0]):
                gap = line["bbox"][0]-previous["bbox"][2] if previous else None
                if previous and -.5 <= gap <= min(13,1.2*line["size"]):
                    space = " " if gap > .18*line["size"] and not previous["text"].endswith(" ") else ""
                    previous["text"] += space+line["text"]
                    previous["bbox"] = rect_union([previous["bbox"],line["bbox"]])
                    previous["spans"].extend(line["spans"])
                else:
                    joined.append(line)
                    previous = line
    return joined


def ocr_png(path, area, pixels, lang):
    data = command(["tesseract", str(path), "stdout", "-l", lang, "--psm", "3", "tsv"])
    groups = defaultdict(list)
    for row in csv.DictReader(io.StringIO(data.decode("utf-8", "replace")), delimiter="\t", quoting=csv.QUOTE_NONE):
        if row["level"] == "5" and (row.get("text") or "").strip():
            groups[(row["block_num"],row["par_num"],row["line_num"])].append(row)
    scale_x = (area[2]-area[0])/pixels[0]
    scale_y = (area[3]-area[1])/pixels[1]
    lines = []
    for (block, para, _), words in groups.items():
        spans = []
        for w in words:
            x,y = int(w["left"]),int(w["top"])
            b = box((area[0]+x*scale_x, area[1]+y*scale_y, area[0]+(x+int(w["width"]))*scale_x,
                     area[1]+(y+int(w["height"]))*scale_y))
            spans.append({"text":w["text"],"bbox":b,"ocr_conf":float(w["conf"])})
        b = rect_union([s["bbox"] for s in spans])
        lines.append({"group":f"ocr{area}-{block}-{para}","bbox":b,"size":b[3]-b[1],
                      "text":" ".join(w["text"] for w in words),"spans":spans,"method":"ocr"})
    return lines


def fitz_page(page, do_tables, lang):
    import pymupdf as pdf
    label = page.get_label()
    original_rotation = page.rotation
    page.set_rotation(0)  # extraction, OCR pixels and boxes all use the same unrotated frame
    try:
        width, height = page.rect.width, page.rect.height
        flags = pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES
        lines, structures, issues = [], [], []
        for block in page.get_text("dict", flags=flags)["blocks"]:
            for line in block.get("lines", []):
                spans = [{"text":s["text"],"bbox":box(s["bbox"]),"size":round(s["size"],2),
                          "origin":box(s["origin"]),"flags":s["flags"],"font":s["font"]}
                         for s in line["spans"] if s["text"]]
                text = "".join(s["text"] for s in spans)
                if text.strip():
                    lines.append({"text":text,"bbox":box(line["bbox"]),"group":str(block["number"]),
                                  "size":max(s["size"] for s in spans),"spans":spans,"method":"native"})
        lines = join_native_fragments(lines)
        if any("\ufffd" in n["text"] for n in lines):
            issues.append("replacement glyphs in native layer; verify affected spans against rendered page")
        if do_tables:
            try:
                for t in page.find_tables(strategy="lines_strict").tables:
                    values = t.extract()
                    cells = []
                    for i, row in enumerate(t.rows):
                        for j, rect in enumerate(row.cells):
                            if rect is not None:
                                cells.append({"row":i+1,"column":j+1,"bbox":box(rect),"text":values[i][j] or ""})
                    structures.append({"kind":"table","bbox":box(t.bbox),"rows":values,"cells":cells,
                                       "text":"\n".join(" | ".join(v or "" for v in row) for row in values)})
            except (AttributeError, RuntimeError, ValueError) as err:
                issues.append(f"ruled-grid extraction unavailable: {err}")
        images = [pdf.Rect(i["bbox"]) & page.rect for i in page.get_image_info()]
        for r in images:
            if r.is_empty:
                continue
            structures.append({"kind":"image_region","bbox":box(r),"text":""})
        if hasattr(page, "cluster_drawings"):
            for r in page.cluster_drawings():
                if r.width < .25*width or r.height < 20 or any(pdf.Rect(s["bbox"]).intersects(r)
                    for s in structures if s["kind"] == "table"):
                    continue
                structures.append({"kind":"figure_region","bbox":box(r),"text":""})
        regions = [page.rect] if not lines else [
            r for r in images if r.get_area() >= .08*width*height and not any(
                contains(r, ((n["bbox"][0]+n["bbox"][2])/2, (n["bbox"][1]+n["bbox"][3])/2)) for n in lines)]
        for r in regions:
            if not lang or not shutil.which("tesseract"):
                issues.append(f"raster region {box(r)} needs visual review; OCR disabled or unavailable")
                continue
            try:
                scale = min(3, 2800/max(r.width, r.height))
                pix = page.get_pixmap(matrix=pdf.Matrix(scale,scale), clip=r, alpha=False)
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp)/"region.png"
                    pix.save(path)
                    read = ocr_png(path, box(r), (pix.width,pix.height), lang)
                lines.extend(read)
                if not read or any(s["ocr_conf"] < 60 for n in read for s in n["spans"]):
                    issues.append(f"OCR empty or low confidence inside {box(r)}; inspect image")
            except (OSError, ValueError, subprocess.TimeoutExpired) as err:
                issues.append(f"OCR failed at {box(r)}: {err}")
        return width,height,lines,structures,issues,label,original_rotation
    finally:
        page.set_rotation(original_rotation)


def poppler_count(path):
    raw = command(["pdfinfo", str(path)]).decode("utf-8","replace")
    match = re.search(r"(?m)^Pages:\s*(\d+)", raw)
    if not match:
        raise ValueError("pdfinfo did not supply a page count")
    if re.search(r"(?mi)^Encrypted:\s*yes.*copy:no",raw):
        raise ValueError("PDF restricts text extraction")
    return int(match[1])


def poppler_page(path, number, lang):
    raw = command(["pdftotext","-f",str(number),"-l",str(number),"-cropbox","-bbox-layout","-enc","UTF-8",str(path),"-"])
    root = ET.fromstring(raw)
    p = root.find(".//{*}page")
    w, h = float(p.attrib["width"]), float(p.attrib["height"])
    xmlbox = lambda e: [float(e.attrib[k]) for k in ("xMin","yMin","xMax","yMax")]
    lines = []
    for i, b in enumerate(p.findall(".//{*}block")):
        for line in b.findall("{*}line"):
            words = [{"bbox":xmlbox(s),"text":s.text or ""} for s in line.findall("{*}word")]
            r = xmlbox(line)
            lines.append({"bbox":r, "group":str(i),"size":r[3]-r[1],"text":" ".join(s["text"] for s in words),
                          "spans":words,"method":"poppler"})
    issues = ["Poppler word boxes only; inspect images, table cells and script levels visually when requested"]
    if not lines and lang and shutil.which("tesseract") and shutil.which("pdftoppm"):
        with tempfile.TemporaryDirectory() as tmp:
            stem = Path(tmp)/"page"
            command(["pdftoppm","-f",str(number),"-l",str(number),"-singlefile","-cropbox","-scale-to","2100",
                     "-png",str(path),str(stem)])
            png = stem.with_suffix(".png")
            head = png.read_bytes()[:24]
            pixels = (int.from_bytes(head[16:20],"big"),int.from_bytes(head[20:24],"big"))
            lines = ocr_png(png, [0,0,w,h], pixels, lang)
    if not lines:
        issues.append("no readable text; inspect rendered region or supply OCR language")
    return w,h,lines,[],issues,"",None
