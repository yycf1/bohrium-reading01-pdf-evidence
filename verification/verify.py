"""Reproduce the local checks of the skill on generated material (no downloaded files needed).

  python -B verification/verify.py <output directory> [--tesseract LANG]

Covers: reading order (two columns, rotated three columns, plain), table cells against crops, horizontal-rule
tables and their header paths, cross-page table merge, formula linearisation, ligatures and hyphen joins,
quote checking (exact / hyphen-joined / ligature / rejected), the five named exceptions (encrypted with an
owner password only, encrypted with a user password, scanned page without text layer, image table,
page numbers out of order), a Chinese page, vertical and rotated text, determinism over three runs, the
submission constraints (file count, size, UTF-8) and the default output size of every command.
Tesseract-dependent checks run only when tesseract is installed."""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pymupdf as pdf

ROOT = Path(__file__).resolve().parents[1]/"submission"
EXPECTED = [
    "Amber filter was positioned first.", "Baseline drift was recorded next.", "Control readings preceded alignment.",
    "Detector gain remained fixed.", "Exposure followed the alignment.", "Frames were averaged in pairs.",
    "Glass plates were replaced.", "Humidity was monitored hourly.", "Illumination stayed constant.",
    "Joint estimates used both plates.", "Kernel width was held fixed.", "Lamp power was recorded last."]


def run(script, *args, code=0):
    proc = subprocess.run([sys.executable, "-X", "utf8", "-B", str(ROOT/script), *map(str, args)],
                          capture_output=True, encoding="utf-8", cwd=ROOT.parent)
    if proc.returncode != code:
        raise AssertionError((proc.args, proc.returncode, proc.stdout[-600:], proc.stderr[-900:]))
    return proc.stdout


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def page(folder, n=1):
    return load(folder/f"page-{n:04d}.json")


def detail(folder, n, kind):
    path = folder/f"page-{n:04d}.{kind}.json"
    return load(path) if path.is_file() else {"blocks": [], "tables": {}}


def text_of(block):
    return block.get("text") if "text" in block else "\n".join(line["text"] for line in block.get("lines", []))


def order(blocks, expected):
    text = " ".join(text_of(b).replace("\n", " ") for b in blocks)
    positions = [text.find(t) for t in expected]
    pairs = [(a, b) for i, a in enumerate(positions) for b in positions[i+1:]]
    return [sum(0 <= a < b for a, b in pairs if a >= 0 and b >= 0), len(pairs)]


def write_text(page_, x, y, text, size=10, rotate=0, font="helv"):
    page_.insert_text((x, y), text, fontsize=size, fontname=font, rotate=rotate)


# ---------------------------------------------------------------- generated material
def example(out):
    run("examples/make_example.py", out/"input")
    return out/"input"/"optics.pdf"


def heldout(path):
    with pdf.open() as d:
        p = d.new_page(width=720, height=440)
        labels = [["Sodium filter.", "Neon window.", "Copper foil."], ["Frost point.", "Dew point.", "Ice point."],
                  ["Warm stage.", "Steady stage.", "Cool stage."]]
        for i in range(3):
            for j in range(3):
                p.insert_text((50+220*j, 80+32*i), labels[j][i], fontsize=12)
        p.set_rotation(90)
        p = d.new_page(width=720, height=440)
        names = ["Preparation was complete.", "Measurements continued.", "Analysis followed."]
        for i, t in enumerate(names):
            p.insert_text((70, 84+42*i), t, fontsize=11)
        d.save(path)
    return [sum(labels, []), names]


def rule_table(page_, x0, y0, col_gap, rows, header_rows=1, width=None, size=9, font="helv"):
    """A booktabs-style table: horizontal rules only."""
    width = width or col_gap*(len(rows[0])-1)+40
    page_.draw_line((x0, y0), (x0+width, y0), width=1)
    y = y0
    for i, row in enumerate(rows):
        y += 14
        for j, value in enumerate(row):
            if value:
                write_text(page_, x0+6+j*col_gap, y, value, size, font=font)
        if i == header_rows-1:
            page_.draw_line((x0, y+4), (x0+width, y+4), width=.5)
    page_.draw_line((x0, y+8), (x0+width, y+8), width=1)
    return y+8


def cross_page(path):
    """One table that runs over two pages; the header row is repeated on the second page."""
    with pdf.open() as d:
        header = ["System", "Dev EM", "Dev F1", "Test EM", "Test F1"]
        rows = [["Row %d" % i, "%d.%d" % (80+i, i), "%d.%d" % (88+i, i), "%d.%d" % (84+i, i), "%d.%d" % (91+i, i)] for i in range(1, 9)]
        p1 = d.new_page(width=595, height=842)
        write_text(p1, 72, 580, "Table 1: Results of the systems (continued on the next page).", 9)
        rule_table(p1, 72, 600, 60, [header]+rows[:5])
        write_text(p1, 290, 820, "1", 9)
        p2 = d.new_page(width=595, height=842)
        rule_table(p2, 72, 70, 60, [header]+rows[5:])
        write_text(p2, 72, 300, "The results in Table 1 show a consistent gain.", 10)
        write_text(p2, 290, 820, "2", 9)
        d.save(path)


def scanned(path, source):
    """A page with no text layer: the first page of the example rendered into an image."""
    with pdf.open(source) as s:
        pix = s[0].get_pixmap(matrix=pdf.Matrix(2, 2))
    with pdf.open() as d:
        p = d.new_page(width=300, height=300)
        p.insert_image(p.rect, stream=pix.tobytes("png"))
        d.save(path)


def image_table(path):
    """A table printed as a picture."""
    with pdf.open() as t:
        p = t.new_page(width=300, height=160)
        rule_table(p, 20, 30, 70, [["System", "Dev", "Test"], ["Alpha", "82.1", "91.4"], ["Beta", "84.1", "90.9"]])
        pix = p.get_pixmap(matrix=pdf.Matrix(2, 2))
    with pdf.open() as d:
        p = d.new_page(width=300, height=160)
        p.insert_image(p.rect, stream=pix.tobytes("png"))
        d.save(path)


def encrypted(path, user_pw, owner_pw):
    with pdf.open() as d:
        p = d.new_page()
        write_text(p, 72, 72, "Encrypted document with a text layer.", 11)
        d.save(path, encryption=pdf.PDF_ENCRYPT_AES_256, user_pw=user_pw, owner_pw=owner_pw)


def page_numbers(path):
    with pdf.open() as d:
        for number in (1, 2, 5):
            p = d.new_page(width=300, height=400)
            write_text(p, 40, 50, "Page whose printed number is %d." % number, 11)
            write_text(p, 140, 380, str(number), 9)
        d.save(path)


def chinese_page(path):
    with pdf.open() as d:
        p = d.new_page(width=595, height=842)
        write_text(p, 72, 80, "变量间的网络分析模型及其应用", 16, font="china-s")
        for i in range(3):
            write_text(p, 72, 110+i*18, "网络分析最早可追溯到哥尼斯堡桥梁建设问题, 随着图论的出现得到了发展。", 10, font="china-s")
        write_text(p, 72, 180, "表 1 两种模型的对比", 10, font="china-s")
        rule_table(p, 72, 190, 80, [["模型", "节点数", "边数"], ["无加权", "10", "20"], ["加权", "12", "30"]], font="china-s")
        write_text(p, 72, 290, "图 1 网络的可视化", 10, font="china-s")
        write_text(p, 72, 330, "参考文献", 11, font="china-s")
        write_text(p, 72, 350, "蔡玉清, 董书阳, 袁帅, 胡传鹏. (2020). 变量间的网络分析模型及其应用. 心理科学进展, 28(1), 178–190.", 9, font="china-s")
        d.save(path)


def vertical_page(path):
    with pdf.open() as d:
        p = d.new_page(width=300, height=300)
        for i in range(6):
            write_text(p, 60+i*30, 250, "纵向排列的文字", 11, rotate=90, font="china-s")
        d.save(path)


def rotated_table(path):
    with pdf.open() as d:
        p = d.new_page(width=595, height=842)
        # a table set sideways (landscape on a portrait page): text rotated 90 degrees
        for i, row in enumerate([["MASK", "SAME", "RND"], ["80%", "10%", "10%"], ["0%", "0%", "100%"]]):
            for j, value in enumerate(row):
                write_text(p, 500-j*40, 150+i*16, value, 9, rotate=90)
        for y in (140, 170, 210):
            p.draw_line((380, y), (520, y), width=.6)
        write_text(p, 72, 720, "Table 8: Ablation over masking strategies (set sideways).", 9)
        d.save(path)


def check_span_geometry():
    """Independent synthetic geometry for centred row labels and inline script ownership."""
    from linear import inline_with_owners
    from tables import header_bands, row_groups

    def word(text, x, y):
        return {"t": text, "y": y, "size": 9, "bbox": [x, y-8, x+12, y+2]}

    def line(y, entries):
        return {"y": y, "words": [word(text, x, y) for x, text in entries]}

    cuts = [(40, 60, 50), (90, 110, 100), (140, 160, 150)]
    headers = [line(20, [(116, "Run"), (166, "Scale")]),
               line(25, [(14, "Batch"), (65, "Time")]),
               line(30, [(116, "Count"), (166, "Factor")])]
    bands, spans = header_bands(headers, cuts, 4)
    assert len(bands) == 1 and not spans
    assert [[" ".join(w["t"] for w in cell) for cell in band] for band in bands] == [
        ["Batch", "Time", "Run Count", "Scale Factor"]]
    rows = [line(45, [(65, "3.2")]), line(50, [(14, "(G)")]), line(55, [(65, "6.4")]),
            line(72, [(14, "(H)"), (65, "1.3")])]
    grouped = row_groups(rows, [63], cuts)
    assert [r.get("row_group") for r in grouped] == ["(G)", "(G)", None]
    assert grouped[0]["group_span"] == 2 and grouped[0]["group_word"]["t"] == "(G)"

    def span(text, x, y, size, parent=None, script=None):
        return {"text": text, "origin": [x, y], "bbox": [x, y-size, x+size*.5, y+2],
                "size": size, "ref": parent, "script": script}

    base = span("n", 24, 48, 6)
    owner = span("∑", 20, 45, 10, script="superscript")
    total = inline_with_owners({"inline_baseline": (52, 10), "spans": [
        owner, base, span("j", 27, 49.3, 4, base, "subscript"),
        span("a=1", 26, 55, 6), span("x", 34, 52, 10)]})
    assert total.replace(" ", "") == "∑_{a=1}^{n_{j}}x", total
    basis = span("p", 70, 48, 6)
    second = span("q", 78, 48, 6)
    space = inline_with_owners({"inline_baseline": (52, 10), "spans": [
        span("ℝ", 63, 52, 10), basis, span("×", 74, 48, 6), second,
        span("r", 81, 49.2, 4, second, "subscript"), span(",", 84, 52, 10)]})
    assert space.replace(" ", "") == "ℝ^{p×q_{r}},", space


# ---------------------------------------------------------------- checks
def verify(out, tesseract):
    metrics = {}
    out.mkdir(parents=True, exist_ok=True)
    src = example(out)
    data, ablation = out/"evidence", out/"ablation"
    get = lambda p, d, *args, code=0: run("scripts/read_pdf.py", p, "--out", d, *args, code=code)
    start = time.monotonic()
    readings = []
    for _ in range(3):
        get(src, data, "--no-ocr")
        readings.append(order(page(data)["blocks"], EXPECTED))
    elapsed = time.monotonic()-start
    metrics["native_order_3_runs"] = readings
    assert readings == [[66, 66]]*3, readings
    get(src, ablation, "--no-columns", "--no-ocr")
    metrics["row_order_ablation"] = order(page(ablation)["blocks"], EXPECTED)
    assert metrics["row_order_ablation"][0] < 66
    table_block = next(b for b in page(data, 2)["blocks"] if b["kind"] == "table")
    cells = detail(data, 2, "tables")["tables"][str(table_block["n"])]["cells"]
    expected = [["Run", "Delay (ms)", "Power (mW)"], ["Dry", "12", "7"], ["Wet", "7", "12"]]
    correct = 0
    with pdf.open(src) as doc:
        for cell in cells:
            correct += (cell["text"] == expected[cell["row"]-1][cell["col"]-1]
                        == doc[1].get_textbox(pdf.Rect(cell["bbox"])).strip())
        verified = sum(any(text_of(b) == t and doc[0].get_textbox(pdf.Rect(b["bbox"])+(-1, -1, 1, 1)).strip() == t
                           for b in page(data)["blocks"]) for t in EXPECTED)
    metrics["grid_cells_with_crop"] = [correct, 9]
    metrics["body_quotes_with_crop"] = [verified, 12]
    assert correct == 9 and verified == 12, (correct, verified)
    assert table_block["header_rows"] == 1 and all(c["header_path"] == [expected[0][c["col"]-1]] for c in cells if c["row"] > 1)
    metrics["table_header_paths"] = True
    anchor = next(b for b in page(data)["blocks"] if text_of(b) == EXPECTED[0])
    case = {"case_id": "alt-local", "output_contract": {"type": "object", "required": ["case_id", "answer", "sources"]}}
    evidence = {"page": 1, "bbox": anchor["bbox"], "block_id": anchor["id"], "quote": EXPECTED[0]}
    answer = {"case_id": "alt-local", "answer": EXPECTED[0], "sources": [evidence]}
    alt_case, alt_answer = out/"alternate-case.json", out/"alternate-result.json"
    alt_case.write_text(json.dumps(case), encoding="utf-8")
    alt_answer.write_text(json.dumps(answer), encoding="utf-8")
    run("scripts/evidence.py", "check", alt_case, alt_answer, "--index", data)
    evidence["quote"] = "An unrelated sentence."
    (out/"bad-quote.json").write_text(json.dumps(answer), encoding="utf-8")
    run("scripts/evidence.py", "check", alt_case, out/"bad-quote.json", "--index", data, code=1)
    metrics["alternate_contract_and_negative_quote_check"] = True
    # formula linearisation: the superscript of the generated page
    equation = next(b for b in page(data, 2)["blocks"] if b["kind"] == "equation_number")
    assert equation["text"].strip() == "(1)", equation
    spans = [s for b in detail(data, 2, "spans")["blocks"] for l in b["lines"] for s in l["spans"]]
    assert any(s["text"] == "-3" and s.get("script") == "superscript" for s in spans), spans[-6:]
    metrics["superscript_and_equation_number"] = True
    sys.path.insert(0, str(ROOT/"scripts"))
    from textnorm import quote_match

    check_span_geometry()
    metrics["independent_spanning_table_and_formula_geometry"] = True
    quotes = {
        "exact": quote_match(EXPECTED[0], EXPECTED[0]),
        "dehyphenated": quote_match("embedded", "The model was embed-\nded."),
        "ligature": quote_match("definition", "deﬁnition"),
        "space": quote_match("run 1", "run  1"),
        "minus_sign_kept": quote_match("-3.1", "3.1"),
        "compound_kept": quote_match("stateoftheart", "state-of-the-art"),
    }
    assert quotes["exact"] == quotes["space"] == "exact"
    assert quotes["dehyphenated"] == "dehyphenated" and quotes["ligature"] == "ligature"
    assert not quotes["compound_kept"] and not quotes["minus_sign_kept"]
    metrics["quote_checker"] = quotes
    wet = json.loads(run("scripts/evidence.py", "cell", data, "--table", "1", "--row", "Wet", "--col", "Delay").splitlines()[0])
    assert wet["text"] == "7" and wet["row_header"] == "Wet", wet
    answer["sources"] = [{k: wet[k] for k in ("block_id", "page", "bbox")} | {"quote": wet["text"]}]
    alt_answer.write_text(json.dumps(answer), encoding="utf-8")
    run("scripts/evidence.py", "check", alt_case, alt_answer, "--index", data)
    answer["sources"][0]["quote"] = "12"
    alt_answer.write_text(json.dumps(answer), encoding="utf-8")
    run("scripts/evidence.py", "check", alt_case, alt_answer, "--index", data, code=1)
    metrics["isolated_cell_quote_check"] = True
    both = [json.loads(row) for row in run("scripts/evidence.py", "cell", data, "--table", "1",
                                         "--row", "Dry", "--row", "Wet", "--col", "Delay").splitlines()]
    assert [(row["row_header"], row["text"]) for row in both if "cell" in row] == [("Dry", "12"), ("Wet", "7")], both
    metrics["multiple_rows_one_call"] = True
    # hyphen joins: a page where a compound and a syllable break both occur at line ends
    with pdf.open() as d:
        p = d.new_page(width=330, height=300)
        write_text(p, 40, 60, "We use state-of-the-art pre-training. The model was embed-", 10)
        write_text(p, 40, 74, "ded and fine-tuned on the corpus.", 10)
        d.save(out/"hyphen.pdf")
    get(out/"hyphen.pdf", out/"hyphen", "--no-ocr")
    joins = [j for b in detail(out/"hyphen", 1, "spans")["blocks"] for j in b.get("hyphen_joins", [])]
    metrics["hyphen_joins"] = joins
    assert {j["after"] for j in joins} == {"embedded"}, joins
    # horizontal-rule table with a multi-level header and cross-page merge
    cross_page(out/"cross.pdf")
    get(out/"cross.pdf", out/"cross", "--no-ocr")
    tables_ = [b for b in page(out/"cross", 1)["blocks"] if b["kind"] == "table"]
    first = detail(out/"cross", 1, "tables")["tables"][str(tables_[0]["n"])]
    second_block = next(b for b in page(out/"cross", 2)["blocks"] if b["kind"] == "table")
    second = detail(out/"cross", 2, "tables")["tables"][str(second_block["n"])]
    metrics["cross_page_table"] = {"label": tables_[0]["label"], "rows_after_merge": tables_[0]["rows"], "segments": len(first.get("segments", [])),
                                   "continuation_header_inherited": second.get("header_inherited"), "row_offset_first_cell": second["cells"][len(second["cells"])-5]["row"]}
    assert tables_[0]["label"] == "Table 1" and tables_[0]["rows"] == 9 and len(first.get("segments", [])) == 1, metrics["cross_page_table"]
    assert second.get("continued_from") and second["cells"][-1]["row"] == 9, second["cells"][-1]
    assert all(c["header_path"] == ["Dev EM"] for c in first["cells"] if c["col"] == 2 and c["row"] > 1), "header path"
    proc = subprocess.run([sys.executable, "-X", "utf8", "-B", str(ROOT/"scripts/evidence.py"), "cell", str(out/"cross"), "--table", "1", "--row", "Row 7", "--col", "Test F1"],
                          capture_output=True, encoding="utf-8")
    hit = [json.loads(l) for l in proc.stdout.splitlines() if l.startswith("{")][0]
    assert hit["text"] == "98.7" and hit["page"] == 2, hit
    metrics["cell_command_across_pages"] = hit["text"]
    # outline: sections, front matter, captions
    with pdf.open() as d:
        p = d.new_page(width=595, height=842)
        write_text(p, 120, 90, "A Study of Generated Documents", 18)
        write_text(p, 150, 115, "Alice Example, Bob Sample", 11)
        write_text(p, 120, 130, "1 Institute of Examples, Example University", 9)
        write_text(p, 72, 160, "Abstract", 11)
        write_text(p, 72, 180, "This abstract summarises the generated study in one sentence.", 10)
        write_text(p, 72, 220, "1 Introduction", 12)
        write_text(p, 72, 240, "The introduction states the purpose of the study clearly.", 10)
        write_text(p, 72, 280, "1.1 Motivation", 11)
        write_text(p, 72, 300, "The motivation is to test the outline.", 10)
        write_text(p, 72, 340, "2 Methods", 12)
        write_text(p, 72, 360, "The methods are described here in detail.", 10)
        write_text(p, 72, 400, "Figure 1: A generated figure.", 9)
        p.draw_rect((80, 410, 200, 460), color=(0, 0, 0))
        write_text(p, 72, 500, "References", 11)
        write_text(p, 72, 520, "Example, A. (2020). A generated reference. Journal of Examples, 1(1), 1–2.", 9)
        d.save(out/"outline.pdf")
    get(out/"outline.pdf", out/"outline", "--no-ocr")
    o = load(out/"outline"/"index.json")["outline"]
    metrics["outline"] = {"title": o["title"]["title"]["text"], "authors": [a["text"] for a in o["title"]["authors"]],
                          "affiliations": len(o["title"]["affiliations"]), "abstract": bool(o["abstract"]),
                          "sections": [(s["number"], s["title"], s["level"]) for s in o["sections"]],
                          "figures": [(f["label"], "region" in f) for f in o["captions"]["figures"]], "references": o["references"]["entries"]}
    assert o["title"]["title"]["text"] == "A Study of Generated Documents", o["title"]
    assert [a["text"] for a in o["title"]["authors"]] == ["Alice Example, Bob Sample"], o["title"]["authors"]
    assert o["title"]["affiliations"] and o["abstract"] and o["references"]["entries"] == 1, metrics["outline"]
    assert [(s["number"], s["level"]) for s in o["sections"] if s["number"]] == [("1", 1), ("1.1", 2), ("2", 1)], o["sections"]
    assert metrics["outline"]["figures"] == [("Figure 1", True)], o["captions"]
    # exceptions
    encrypted(out/"owner-only.pdf", "", "local-owner")
    get(out/"owner-only.pdf", out/"owner-only", "--no-ocr")
    assert "Encrypted document" in text_of(page(out/"owner-only")["blocks"][0]), page(out/"owner-only")["blocks"]
    metrics["owner_password_only_opens"] = True
    encrypted(out/"user-lock.pdf", "secret", "local-owner")
    get(out/"user-lock.pdf", out/"user-lock", "--no-ocr", code=2)
    assert "user password" in load(out/"user-lock"/"index.json")["errors"][0]["reason"]
    metrics["user_password_reported"] = True
    scanned(out/"scanned.pdf", src)
    get(out/"scanned.pdf", out/"scan-off", "--no-ocr")
    scan = page(out/"scan-off")
    assert any(b["kind"] == "needs_ocr" for b in scan["blocks"]) and any("OCR unavailable" in i for i in scan["issues"]), scan["issues"]
    metrics["scanned_page_without_ocr"] = "needs_ocr reported"
    image_table(out/"image-table.pdf")
    get(out/"image-table.pdf", out/"image-off", "--no-ocr")
    assert any(b["kind"] == "needs_ocr" for b in page(out/"image-off")["blocks"])
    metrics["image_table_without_ocr"] = "reported"
    page_numbers(out/"numbers.pdf")
    get(out/"numbers.pdf", out/"numbers", "--no-ocr")
    numbers_ = load(out/"numbers"/"index.json")
    assert [r["printed"] for r in numbers_["page_numbers"]] == ["1", "2", "5"] and any("go from 2" in p for p in numbers_["problems"]), numbers_["problems"]
    metrics["page_numbers_out_of_order"] = "reported, not renumbered"
    chinese_page(out/"chinese.pdf")
    get(out/"chinese.pdf", out/"chinese", "--no-ocr")
    kinds = [b["kind"] for b in page(out/"chinese")["blocks"]]
    assert "caption" in kinds and "table" in kinds and "heading" in kinds, kinds
    assert {b.get("label") for b in page(out/"chinese")["blocks"] if b["kind"] == "caption"} == {"Table 1", "Figure 1"}
    metrics["chinese_page"] = {"caption_labels": [b.get("label") for b in page(out/"chinese")["blocks"] if b["kind"] == "caption"],
                               "table_cells": sum(len(t["cells"]) for t in detail(out/"chinese", 1, "tables")["tables"].values())}
    vertical_page(out/"vertical.pdf")
    get(out/"vertical.pdf", out/"vertical", "--no-ocr")
    assert any("rotated text lines" in i for i in page(out/"vertical")["issues"]) and any(b["kind"] == "rotated_text" for b in page(out/"vertical")["blocks"])
    metrics["vertical_text_reported"] = True
    rotated_table(out/"rotated.pdf")
    get(out/"rotated.pdf", out/"rotated", "--no-ocr")
    metrics["rotated_table"] = {"issues": page(out/"rotated")["issues"][:1], "tables": load(out/"rotated"/"index.json")["pages"][0]["tables"]}
    assert not load(out/"rotated"/"index.json")["pages"][0]["tables"] and any("rotated text lines" in i for i in page(out/"rotated")["issues"])
    get(out/"absent.pdf", out/"absent", "--no-ocr", code=2)
    assert load(out/"absent"/"index.json")["status"] == "failed"
    metrics["missing_file_reported"] = True
    get(out/"input"/"mixed.pdf", out/"mixed", "--no-ocr")
    assert load(out/"mixed"/"index.json")["status"] == "partial"
    assert any("Instrument log" == text_of(b) for b in page(out/"mixed")["blocks"])
    metrics["mixed_page_keeps_native_and_flags_raster"] = True
    # determinism on the generated material: three runs, page hashes identical
    hashes = []
    for run_ in (1, 2, 3):
        get(out/"outline.pdf", out/f"repeat{run_}", "--no-ocr")
        hashes.append(hashlib.sha256((out/f"repeat{run_}"/"page-0001.json").read_bytes()).hexdigest())
    metrics["determinism_3_runs_identical"] = len(set(hashes)) == 1
    assert metrics["determinism_3_runs_identical"]
    # command output sizes on the example and on the generated outline
    sizes = {}
    for name, args in (("outline", ("outline", data)), ("outline_pages", ("outline", data, "--pages", "1")), ("find", ("find", data, ".")),
                       ("find_kind", ("find", data, ".", "--kind", "caption")), ("tables", ("tables", data)), ("pages", ("pages", data)),
                       ("outline_doc", ("outline", out/"outline")), ("block", ("block", data, "1:1"))):
        proc = subprocess.run([sys.executable, "-X", "utf8", "-B", str(ROOT/"scripts/evidence.py"), *map(str, args)], capture_output=True, encoding="utf-8")
        sizes[name] = len(proc.stdout.encode("utf-8"))
    metrics["command_output_bytes"] = sizes
    assert max(sizes.values()) <= 8000, sizes
    if tesseract:
        get(out/"input"/"mixed.pdf", out/"scan-on", "--ocr-lang", tesseract)
        scan_page = page(out/"scan-on")
        assert any("28 ms" in text_of(b) and "ocr" in b.get("methods", []) for b in scan_page["blocks"]), scan_page["issues"]
        get(out/"scanned.pdf", out/"scan-on-full", "--ocr-lang", tesseract)
        full = page(out/"scan-on-full")
        assert any("Amber filter" in text_of(b) for b in full["blocks"]), full["issues"]
        get(out/"image-table.pdf", out/"image-on", "--ocr-lang", tesseract)
        image_on = page(out/"image-on")
        assert any(b["kind"] == "table_candidate" for b in image_on["blocks"]), image_on["issues"]
        metrics["ocr"] = {"mixed_page": True, "scanned_page": True, "image_table_candidate": True}
    if shutil.which("pdftotext") and shutil.which("pdfinfo"):
        get(src, out/"poppler", "--backend", "poppler", "--no-ocr")
        metrics["poppler_order"] = order(page(out/"poppler")["blocks"], EXPECTED)
        assert metrics["poppler_order"] == [66, 66], metrics["poppler_order"]
    return metrics


def constraints():
    files = [p for p in ROOT.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    bad = [str(p) for p in files if not is_utf8(p)]
    sizes = {str(p.relative_to(ROOT)): p.stat().st_size for p in files}
    return {"files": len(files), "total_bytes": sum(sizes.values()), "largest": max(sizes, key=sizes.get), "largest_bytes": max(sizes.values()),
            "not_utf8": bad, "within_limits": len(files) <= 50 and max(sizes.values()) <= 500*1024 and sum(sizes.values()) <= 2*1024*1024 and not bad}


def is_utf8(path):
    try:
        path.read_bytes().decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("output", type=Path)
    ap.add_argument("--tesseract", help="installed Tesseract language, e.g. eng; runs the OCR checks")
    args = ap.parse_args()
    start = time.monotonic()
    out = args.output.resolve()
    metrics = verify(out, args.tesseract)
    metrics.update(pymupdf=pdf.VersionBind, elapsed_s=round(time.monotonic()-start, 2), constraints=constraints())
    (out/"metrics.json").write_text(json.dumps(metrics, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
    print(json.dumps(metrics, indent=1, ensure_ascii=False))
