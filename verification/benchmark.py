"""Score a skill version on the benchmark papers against the hand-transcribed gold.

  python -I benchmark.py --skill <scripts dir> --papers <papers dir> --gold <gold dir> --out <metrics.json> [--legacy] [--keep <runs dir>]

Every metric carries its numerator and denominator. `--legacy` reads the v1.0.0 index format.
Papers and gold are not part of the submission; see README.md for where they come from.
"""
import argparse
import hashlib
import itertools
import json
import re
import subprocess
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import order_eval  # noqa: E402

PAPERS = {"bert": "bert/N19-1423.pdf", "attention": "attention/1706.03762.pdf", "natcomm": "natcomm/s41467-022-32483-x.pdf"}
LIGATURES = "\ufb00\ufb01\ufb02\ufb03\ufb04\ufb05\ufb06"
SCRIPT = re.compile(r"[\s_^{}]+")


def norm(text):
    """Cell text comparison: case-insensitive, spacing, sub/superscript marks and ligatures ignored."""
    out = []
    for ch in (text or "").lower():
        out.append({"\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl", "\ufb00": "ff", "\ufb05": "st", "\ufb06": "st"}.get(ch, ch))
    return SCRIPT.sub("", "".join(out))


def lcs(a, b):
    """Length of the longest common subsequence."""
    row = [0]*(len(b)+1)
    for x in a:
        new = [0]
        for j, y in enumerate(b):
            new.append(row[j]+1 if x == y else max(row[j+1], new[j]))
        row = new
    return row[-1]


def label_key(label):
    """'Fig. 1', 'Figure 1', 'fig 1' -> 'fig1'; '表 2' -> '表2'."""
    return re.sub(r"^(figure|fig\.?|table|tab\.?)\s*", lambda m: {"figure": "fig", "fig.": "fig", "fig": "fig", "table": "table", "tab.": "table"}[m.group(1).lower()], (label or "").strip().lower().replace(" ", ""))


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def text_of(block):
    return block.get("text") if "text" in block else "\n".join(line["text"] for line in block.get("lines", []))


class Index:
    """One built index in either format: pages, tables, text blocks."""

    def __init__(self, folder, legacy):
        self.folder, self.legacy = Path(folder), legacy
        self.index = load(self.folder/"index.json")
        self.pages = {}
        for rec in self.index["pages"]:
            page = load(self.folder/rec["file"])
            tables = {}
            for b in page["blocks"]:
                if b["kind"] in ("table", "table_candidate"):
                    if legacy:
                        tables[b["n"] if "n" in b else len(tables)+1] = {"cells": b.get("cells", []), "header_rows": 0, "label": ""}
                    else:
                        path = self.folder/rec["file"].replace(".json", ".tables.json")
                        tables[b["n"]] = next((v for k, v in (load(path).get("tables", {}) if path.is_file() else {}).items() if int(k) == b["n"]), {})
            page["_tables"] = tables
            self.pages[rec["page"]] = page

    def tables(self, page):
        """(block, info) for every confirmed table and candidate on a page."""
        out = []
        for b in self.pages[page]["blocks"]:
            if b["kind"] in ("table", "table_candidate"):
                info = dict(self.pages[page]["_tables"].get(b.get("n", b.get("id")), {}))
                info.setdefault("cells", b.get("cells", []))
                info.setdefault("header_rows", b.get("header_rows", 0))
                info.setdefault("label", (b.get("label") or ""))
                info.setdefault("header_paths", None)
                out.append((b, info))
        return out

    def all_text(self):
        return "\n".join(text_of(b) for page in self.pages.values() for b in page["blocks"] if "lines" in b or "text" in b)


def run_skill(scripts, pdf, out, legacy, extra=()):
    start = time.monotonic()
    args = [sys.executable, "-X", "utf8", "-B", str(scripts/"read_pdf.py"), str(pdf), "--out", str(out)]
    args += [] if legacy else ["--no-ocr"]
    proc = subprocess.run(args+list(extra), capture_output=True, text=True, encoding="utf-8")
    return time.monotonic()-start, proc


# ---------------------------------------------------------------- tables
def score_tables(index, gold, paper, gold_file=None):
    """Per gold table: found, shape, data-cell recall (LCS per column), header-path accuracy; plus false tables."""
    result = {"tables": [], "gold_tables": 0, "found": 0, "cells_correct": 0, "cells_gold": 0, "cells_extra": 0,
              "cells_at_gold_position": 0, "header_paths_correct": 0, "header_paths_total": 0,
              "false_tables": 0, "candidates": 0, "shape_ok": 0}
    gold_pages = {t["page"] for t in gold}
    for g in gold:
        result["gold_tables"] += 1
        rows = g["grid"]
        ncols = len(rows[0])
        header = g["n_header_rows"]
        found = None
        for b, info in index.tables(g["page"]):
            if b["kind"] == "table" and (b.get("label") == g["label"] or norm((b.get("label") or "")) == norm(g["label"])):
                found = (b, info)
                break
        entry = {"label": g["label"], "page": g["page"], "found": bool(found), "gold_shape": [len(rows), ncols]}
        result["cells_gold"] += sum(bool(norm(v)) for row in rows[header:] for v in row)
        result["header_paths_total"] += ncols
        if not found:
            result["tables"].append(entry)
            continue
        b, info = found
        detected = {}
        for c in info["cells"]:
            detected.setdefault(c["row"], {})[c.get("col", c.get("column"))] = c.get("linear") or c.get("text", "")
        dcols = len(detected.get(max(detected), detected[1])) if detected else 0
        entry["shape"] = [len(detected), b.get("cols", dcols)]
        result["found"] += 1
        result["shape_ok"] += entry["shape"] == entry["gold_shape"]
        dheader = info.get("header_rows", 0)
        strict = sum(norm(value) == norm(detected.get(row, {}).get(col))
                     for row, values in enumerate(rows[header:], dheader+1)
                     for col, value in enumerate(values, 1) if norm(value))
        entry["cells_at_gold_position"] = strict
        result["cells_at_gold_position"] += strict
        for col in range(1, ncols+1):
            gold_col = [norm(r[col-1]) for r in rows[header:] if norm(r[col-1])]
            det_col = [norm(v[col]) for r, v in sorted(detected.items()) if r > dheader and v.get(col) and norm(v[col])]
            match = lcs(gold_col, det_col)
            result["cells_correct"] += match
            result["cells_extra"] += len(det_col)-match
            paths = info.get("header_paths") or []
            path = paths[col-1] if col <= len(paths) else []
            got, want = norm(" ".join(path)), norm(" ".join(g["column_headers"][col-1]))
            ok = got == want or got.startswith(want) and bool(re.fullmatch(r"[\d.,kM%\-–—/]*", got[len(want):]))
            result["header_paths_correct"] += ok
            entry.setdefault("header_paths", []).append({"gold": g["column_headers"][col-1], "detected": path, "ok": ok})
        result["tables"].append(entry)
    for page in sorted(gold_pages):
        for b, info in index.tables(page):
            if b["kind"] == "table_candidate":
                result["candidates"] += 1
                continue
            skipped = [norm(x if isinstance(x, str) else x.get("label", "")) for x in gold_file.get("skipped_tables", [])]
            if not any(t["page"] == page and norm(t["label"]) == norm((b.get("label") or "")) for t in gold) and norm((b.get("label") or "")) not in skipped:
                result["false_tables"] += 1
    return result


def baselines_tables(pdf, gold, paper):
    """PyMuPDF's own find_tables() under the same gold, with and without the audit's false-box filter."""
    import pymupdf
    out = {}
    doc = pymupdf.open(pdf)
    for strategy in ("lines_strict", "lines", "text"):
        found = cells_correct = cells_gold = false_tables = 0
        detected_by_page = {}
        for pno, page in enumerate(doc, 1):
            for t in page.find_tables(strategy=strategy).tables:
                values = [[c or "" for c in row] for row in t.extract()]
                if not keep_box(values):
                    continue
                detected_by_page.setdefault(pno, []).append(values)
                if not any(g["page"] == pno for g in gold):
                    false_tables += 1
        for g in gold:
            rows = g["grid"]
            header = g["n_header_rows"]
            best = 0
            for values in detected_by_page.get(g["page"], []):
                total = 0
                for col in range(1, len(rows[0])+1):
                    gold_col = [norm(r[col-1]) for r in rows[header:] if norm(r[col-1])]
                    det_col = [norm(v[col-1]) for v in values if len(v) >= col and v[col-1] and norm(v[col-1])]
                    total += lcs(gold_col, det_col)
                best = max(best, total)
                if best:
                    found += 1
            cells_correct += best
            cells_gold += sum(1 for r in rows[header:] for c in r if norm(c))
        out[strategy] = {"found": found, "gold_tables": len(gold), "cells_correct": cells_correct, "cells_gold": cells_gold, "false_tables": false_tables}
    return out


def keep_box(values):
    cells = [c for row in values for c in row]
    filled = [c for c in cells if c and c.strip()]
    return len(values) >= 2 and len(values[0]) >= 2 and len(filled) >= 4


# ---------------------------------------------------------------- roles
def score_roles(index, structure, paper):
    """Equation numbers, running headers, captions, numbered headings, ligatures."""
    out = {}
    eq = [(p, b["n"] if "n" in b else b["id"], text_of(b).strip()) for p, page in index.pages.items() for b in page["blocks"] if b["kind"] == "equation_number"]
    out["equation_number_blocks"] = len(eq)
    out["equation_number_valid"] = sum(bool(re.fullmatch(r"[\(\[]\s*[A-Z]?\d+[a-z]?\s*[\)\]]", t)) for _, _, t in eq)
    wanted = {"attention": [(4, "(1)"), (5, "(2)"), (7, "(3)")]}.get(paper, [])
    out["numbered_equations_gold"] = len(wanted)
    out["numbered_equations_found"] = sum(any(p == wp and t == wt for p, _, t in eq) for wp, wt in wanted)
    out["equation_number_false_friends"] = {"bert": sum(t in ("(Acc)", "(F1)") for _, _, t in eq)}.get(paper, 0)
    pages_with_header = sum(1 for page in index.pages.values() if any(b["kind"] == "running_header" for b in page["blocks"]))
    out["pages"] = len(index.pages)
    out["pages_with_running_header"] = pages_with_header
    out["figure_captions_gold"] = len(structure.get("figure_captions", []))
    out["figure_captions_found"] = sum(
        1 for c in structure.get("figure_captions", [])
        if any(p == c["page"] and b["kind"] == "caption" and label_key(b.get("label") or "") == label_key(c["label"]) for p, page in index.pages.items() for b in page["blocks"]))
    out["table_captions_gold"] = len(structure.get("table_captions", []))
    out["table_captions_found"] = sum(
        1 for c in structure.get("table_captions", [])
        if any(p == c["page"] and b["kind"] == "caption" and label_key(b.get("label") or "") == label_key(c["label"]) for p, page in index.pages.items() for b in page["blocks"]))
    heads = [h for h in structure.get("headings", []) if h.get("number")]
    blocks = [(p, b) for p, page in index.pages.items() for b in page["blocks"] if b["kind"] in ("heading", "heading_candidate")]
    out["numbered_headings_gold"] = len(heads)
    sections = index.index.get("outline", {}).get("sections")
    if sections is not None:
        candidates = [(s["page"], s["number"], s["title"]) for s in sections if s["number"]]
    else:
        candidates = []
        for p, b in blocks:
            found = re.match(r"^(\d{1,2}(?:\.\d+)*|[A-Z](?:\.\d+)*)\.?\s+(.+)", text_of(b).strip())
            if found:
                candidates.append((p, found[1], found[2]))
    out["numbered_headings_found"] = sum(any(p == h["page"] and norm(h["number"]) == norm(num)
                                          and norm(h["title"])[:12] in norm(title)
                                          for p, num, title in candidates) for h in heads)
    text = index.all_text()
    out["ligature_codepoints"] = sum(text.count(c) for c in LIGATURES)
    out["heading_candidate_blocks"] = sum(1 for _, b in blocks if b["kind"] == "heading_candidate")
    return out


# ---------------------------------------------------------------- formulas
def score_formulas(index, formulas, paper):
    """Each gold formula: is its linear text present, mark for mark, in the linear text of the line or display
    block that contains it (spacing ignored)? A formula the journal broke over two lines is matched as a suffix
    of the first line's linear text and a prefix of the next."""
    out = {"formulas": [], "gold": 0, "linear_text_correct": 0, "script_marks_correct": 0, "chars_in_order": 0, "chars_total": 0}
    strip = lambda s: re.sub(r"\s+", "", s.replace("·", ""))

    def lines_of(page):
        for b in page["blocks"]:
            if b["kind"] in ("table", "table_candidate", "image_region", "figure_region", "needs_ocr", "rotated_text", "figure_text"):
                continue
            if b["kind"] == "formula" and b.get("linear"):
                yield b, {"bbox": b["bbox"], "text": text_of(b), "text_linear": b["linear"]}
            elif "lines" in b:
                for line in b["lines"]:
                    yield b, line
            elif "text" in b:
                yield b, {"bbox": b["bbox"], "text": b["text"], "text_linear": b.get("text_linear")}
    for f in [x for x in formulas if x["paper"] == paper]:
        out["gold"] += 1
        bbox = f["bbox"]
        cx, cy = (bbox[0]+bbox[2])/2, (bbox[1]+bbox[3])/2
        page = index.pages.get(f["page"])
        candidates = [(b, line) for b, line in lines_of(page) if line["bbox"][0]-3 <= cx <= line["bbox"][2]+3 and line["bbox"][1]-2 <= cy <= line["bbox"][3]+2] if page else []
        got = ""
        if candidates:
            b, line = min(candidates, key=lambda c: c[1]["bbox"][2]-c[1]["bbox"][0])[0], min(candidates, key=lambda c: c[1]["bbox"][2]-c[1]["bbox"][0])[1]
            got = line.get("text_linear") or line["text"]
            want = strip(f["linear"])
            present = want in strip(got)
            if not present and f.get("multi_line"):
                below = [(bb, ll) for bb, ll in lines_of(page) if 0 <= ll["bbox"][1]-line["bbox"][3] < 4 and ll["bbox"][0] < line["bbox"][2]]
                for bb, ll in below:
                    nxt = strip(ll.get("text_linear") or ll["text"])
                    for i in range(1, len(want)):
                        if strip(got).endswith(want[:i]) and nxt.startswith(want[i:]):
                            present, got = True, got+" "+(ll.get("text_linear") or ll["text"])
                            break
                    if present:
                        break
        else:
            want, present = strip(f["linear"]), False
        if not present and page and f.get("bbox_parts"):
            # The annotation marks each physical fragment. The union's midpoint can
            # fall on either line of a wrapped inline formula.
            fragments = []
            for x0, y0, x1, y1 in f["bbox_parts"]:
                mx, my = (x0+x1)/2, (y0+y1)/2
                matches = [(b, line) for b, line in lines_of(page)
                           if line["bbox"][0]-2 <= mx <= line["bbox"][2]+2
                           and line["bbox"][1]-1 <= my <= line["bbox"][3]+1]
                if not matches:
                    break
                b, line = min(matches, key=lambda c: abs((c[1]["bbox"][1]+c[1]["bbox"][3])/2-my))
                fragments.append((b["id"], line.get("text_linear") or line["text"]))
            if len(fragments) == len(f["bbox_parts"]) == 2 and fragments[0][0] == fragments[1][0]:
                combined = " ".join(text for _, text in fragments)
                if want in strip(combined):
                    got, present = combined, True
        out["linear_text_correct"] += present
        marks_want = sorted(re.findall(r"[\^_]\{[^}]*\}", f["linear"]))
        marks_got = sorted(re.findall(r"[\^_]\{[^}]*\}", got))
        out["script_marks_correct"] += present and marks_want == marks_got
        out["chars_in_order"] += lcs(want, strip(got))
        out["chars_total"] += len(want)
        out["formulas"].append({"page": f["page"], "label": f.get("label", ""), "gold": f["linear"], "got": got, "present": present})
    return out


# ---------------------------------------------------------------- reading order
def order_score(pdf, index, legacy):
    """Body-line pair concordance against the geometry-derived reference, for the skill and the free orders."""
    old = order_eval.skill_order
    pages = index.pages

    def skill_order(_, number):
        keys = []
        for bi, b in enumerate(pages[number]["blocks"]):
            if b["kind"] in ("table", "image_region", "figure_region", "table_candidate") and "lines" not in b:
                keys.append((bi, -1, 0, b["bbox"]))  # one structure: its lines keep the table's own order
            for li, line in enumerate(b.get("lines", [])):
                keys.append((bi, li+1, 0, line["bbox"]))
            if "lines" not in b and "text" in b:
                keys.append((bi, 1, 0, b["bbox"]))
        return keys
    order_eval.skill_order = skill_order
    lookup, order_eval.lookup = order_eval.lookup, (lambda keys, point: (lambda h: h and (h[0], h[1], 0 if h[1] < 0 else h[2]))(lookup(keys, point)))
    sys.argv = ["order_eval.py", str(pdf), str(index.folder), str(index.folder)]
    import io
    import contextlib
    buffer = io.StringIO()
    try:
        with contextlib.redirect_stdout(buffer):
            order_eval.main()
    except SystemExit:
        pass
    finally:
        order_eval.skill_order = old
    out = {}
    for line in buffer.getvalue().splitlines():
        m = re.match(r"\s+(\w[\w-]*)\s+(\d+)/(\d+)\s+=\s+([\d.]+)%", line)
        if m:
            out[m[1]] = {"concordant": int(m[2]), "pairs": int(m[3]), "percent": float(m[4])}
    return out


# ---------------------------------------------------------------- driver
def sizes(index):
    files = [index.folder/f"page-{p:04d}.json" for p in index.pages]
    sizes_ = [f.stat().st_size for f in files if f.is_file()]
    every = [f.stat().st_size for f in index.folder.glob("page-*.json")]
    return {"page_file_kb_max": max(sizes_) // 1024 if sizes_ else 0, "page_file_kb_mean": sum(sizes_) // max(1, len(sizes_)) // 1024,
            "page_file_bytes_max": max(sizes_, default=0),
            "all_index_files_kb": sum(every) // 1024, "page_files": len(sizes_)}


def query_output(scripts, index):
    """Check one bounded query across every page and verify the kind filter."""
    first = next(iter(index.pages.values()))
    last = max(index.pages)
    query = index.folder
    requests = {
        "outline": ("outline", query),
        "outline_all_pages": ("outline", query, "--pages", f"1-{last}"),
        "find": ("find", query, "."),
        "find_caption": ("find", query, ".", "--kind", "caption"),
        "tables": ("tables", query),
        "pages": ("pages", query),
        "block_spans": ("block", query, first["blocks"][0]["id"], "--spans"),
    }
    measurements = {}
    for name, args in requests.items():
        result = subprocess.run([sys.executable, "-X", "utf8", "-B", str(scripts/"evidence.py"), *map(str, args)],
                                capture_output=True)
        if result.returncode not in (0, 1) or len(result.stdout) > 8000:
            raise AssertionError((name, result.returncode, len(result.stdout), result.stderr[-400:]))
        if name == "find_caption":
            found = [json.loads(line) for line in result.stdout.splitlines()]
            assert all(row["kind"] == "caption" for row in found if "id" in row), found
        measurements[name] = len(result.stdout)
    return measurements


def deterministic(scripts, pdf, out, legacy):
    """Two more runs; the light page files must be byte-identical."""
    hashes = []
    for run in (2, 3):
        folder = Path(str(out)+f".repeat{run}")
        run_skill(scripts, pdf, folder, legacy)
        hashes.append([hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(folder.glob("page-*.json")) if ".spans." not in f.name and ".tables." not in f.name])
    first = [hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(Path(out).glob("page-*.json")) if ".spans." not in f.name and ".tables." not in f.name]
    return {"runs": 3, "identical": int(hashes[0] == hashes[1] == first), "pages": len(first)}


def index_pages(folder):
    return load(Path(folder)/"index.json")["pages"]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--skill", type=Path, required=True)
    ap.add_argument("--papers", type=Path, required=True)
    ap.add_argument("--gold", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--runs", type=Path)
    ap.add_argument("--legacy", action="store_true")
    ap.add_argument("--only", help="comma list of papers")
    args = ap.parse_args()
    gold = {}
    for name in ("tables_bert", "tables_attention", "formulas", "structure"):
        path = args.gold/f"{name}.json"
        gold[name] = load(path) if path.is_file() else None
    metrics = {"skill": str(args.skill), "papers": {}}
    wanted = args.only.split(",") if args.only else list(PAPERS)
    for paper in wanted:
        pdf = args.papers/PAPERS[paper]
        runs = (args.runs or args.out.parent/"runs")
        out = runs/f"{paper}-{'legacy' if args.legacy else 'current'}"
        elapsed, proc = run_skill(args.skill, pdf, out, args.legacy)
        if not (out/"index.json").is_file():
            metrics["papers"][paper] = {"error": proc.stderr[-400:]}
            continue
        index = Index(out, args.legacy)
        entry = {"elapsed_s": round(elapsed, 2), "status": index.index["status"], **sizes(index)}
        kinds = {}
        for page in index.pages.values():
            for b in page["blocks"]:
                kinds[b["kind"]] = kinds.get(b["kind"], 0)+1
        entry["kinds"] = kinds
        structure = (gold["structure"] or {}).get(paper)
        entry["roles"] = score_roles(index, structure or {}, paper)
        table_gold = {"bert": "tables_bert", "attention": "tables_attention"}.get(paper)
        if table_gold and gold[table_gold]:
            entry["tables"] = score_tables(index, gold[table_gold]["tables"], paper, gold[table_gold])
            entry["tables"]["find_tables_baselines"] = baselines_tables(pdf, gold[table_gold]["tables"], paper)
        elif paper == "natcomm":
            confirmed = [b for page in index.pages.values() for b in page["blocks"] if b["kind"] == "table"]
            entry["tables"] = {"false_tables": len(confirmed), "gold_tables": 0, "candidates": sum(b["kind"] == "table_candidate" for page in index.pages.values() for b in page["blocks"])}
        if gold["formulas"] and not args.legacy:
            entry["formulas"] = score_formulas(index, gold["formulas"]["formulas"], paper)
        entry["reading_order"] = order_score(pdf, index, args.legacy)
        if not args.legacy:
            entry["query_output_bytes"] = query_output(args.skill, index)
        metrics["papers"][paper] = entry
    metrics["determinism"] = deterministic(args.skill, args.papers/PAPERS["bert"], runs/f"bert-{'legacy' if args.legacy else 'current'}", args.legacy) if "bert" in wanted else None
    args.out.write_text(json.dumps(metrics, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({p: {k: v for k, v in e.items() if k in ("status", "elapsed_s", "page_file_kb_max", "page_file_kb_mean")} for p, e in metrics["papers"].items()}, ensure_ascii=False))
    print("determinism", metrics["determinism"])


if __name__ == "__main__":
    main()
