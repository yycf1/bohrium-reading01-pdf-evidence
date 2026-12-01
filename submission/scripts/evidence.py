"""Search evidence, list what a page holds, fetch a block or a table cell, render an original crop, or check the case result."""
import argparse
import json
import math
import re
import sys
from functools import lru_cache
from pathlib import Path

from textnorm import expand, quote_match

BUDGET = 8000     # default byte budget of one command
PAGE_BUDGET = 3000  # default byte budget of one page listing
SNIPPET = 160     # characters of text shown per hit


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


@lru_cache(maxsize=8)
def document(folder):
    return load(folder/"index.json")


def page_of(folder, number):
    if all(r["page"] != number for r in document(folder)["pages"]):
        return None
    path = folder/f"page-{number:04d}.json"
    return load(path) if path.is_file() else None


CACHE = {}


def block_text(block, folder=None, page=None):
    """Text of a block: its lines joined, or for a table the grid kept in the tables file."""
    if block["kind"] in ("table", "table_candidate") and folder is not None:
        key = (str(folder), page, block["n"])
        if key not in CACHE:
            rows = {}
            for c in detail(folder, page, "tables").get("tables", {}).get(str(block["n"]), {}).get("cells", []):
                rows.setdefault(c["row"], {})[c["col"]] = c["text"]
            CACHE[key] = "\n".join(" | ".join(r.get(j, "") for j in range(1, block["cols"]+1)) for _, r in sorted(rows.items()))
        return CACHE[key]
    return block.get("text") if "text" in block else "\n".join(line["text"] for line in block.get("lines", []))


def detail(folder, number, kind):
    path = folder/f"page-{number:04d}.{kind}.json"
    return load(path) if path.is_file() else {}


class Printer:
    """Prints lines until the byte budget is spent, then says how much was held back."""

    def __init__(self, budget):
        self.budget, self.used, self.hidden, self.hint = budget, 0, 0, ""

    def line(self, text, ceiling=None):
        size = len(text.encode("utf-8"))+1
        limit = self.budget-240
        if ceiling is not None:
            limit = min(limit, ceiling)
        if self.used+size > limit:
            self.hidden += 1
            return False
        print(text)
        self.used += size
        return True

    def close(self, **summary):
        if self.hidden:
            summary.update(truncated=True, hint=self.hint)
        if summary:
            print(json.dumps(summary, ensure_ascii=False))


def print_block(data, full):
    text = json.dumps(data, ensure_ascii=False, indent=1)
    if not full and len(text.encode("utf-8")) >= BUDGET:
        data = {k: data[k] for k in ("page", "id", "kind", "label", "bbox", "rows", "cols") if k in data}
        data["truncated"] = True
        data["hint"] = "use --full or query the table with cell"
        text = json.dumps(data, ensure_ascii=False, indent=1)
    print(text)


def clip(text, n=SNIPPET):
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n-1]+"…"


def parse_id(text, page=None):
    """Full id, 'p7-b12', '7:12', '7-12', or a bare block number together with --page."""
    m = re.fullmatch(r"[0-9a-f]{10}-p(\d+)-b(\d+)", text)
    if m:
        return int(m[1]), int(m[2])
    m = re.fullmatch(r"p?(\d+)(?::|-b|-|\.)b?(\d+)", text)
    if m:
        return int(m[1]), int(m[2])
    if text.isdigit() and page:
        return page, int(text)
    raise SystemExit(f"cannot read block id {text!r}; use the id from outline/find, e.g. 7:12 or {text} with --page")


def numbers(spec):
    if not spec:
        return None
    out = set()
    for token in spec.split(","):
        parts = [int(s) for s in token.split("-")]
        out.update(range(parts[0], parts[-1]+1))
    return out


def block_by_id(folder, identifier, page=None):
    number, n = parse_id(identifier, page)
    data = page_of(folder, number)
    if not data:
        raise SystemExit(f"page {number} is not in this index")
    for b in data["blocks"]:
        if b["n"] == n and (not re.match(r"^[0-9a-f]{10}-p", identifier) or identifier == b["id"]):
            return data, b
    raise SystemExit(f"block {identifier!r} is not in this index")


def table_cells(folder, page, block):
    return detail(folder, page, "tables").get("tables", {}).get(str(block["n"]), {})


def outline(args):
    """Without --pages: the document outline (front matter, section tree, captions, references) in a few KB.
    With --pages: every block of those pages, one line each (page:n kind bbox first words)."""
    out = Printer(BUDGET if not args.full else 40000)
    index = document(args.index)
    wanted = numbers(args.pages)
    kinds = set(args.kind.split(",")) if args.kind else None
    if wanted is None:
        o = index.get("outline") or {}
        front = o.get("title") or {}
        head = {"pages": index.get("page_count"), "indexed": len(index["pages"]), "status": index["status"], "backend": index.get("backend"),
                "title": (front.get("title") or {}).get("text"), "title_block": (front.get("title") or {}).get("blocks"),
                "authors": [a["text"] for a in front.get("authors", [])][:8], "affiliations": len(front.get("affiliations", [])),
                "abstract_block": (o.get("abstract") or {}).get("block"), "front_matter": front.get("confidence"),
                "errors": [clip(e["reason"], 130) for e in index["errors"][:3]], "problems": len(index.get("problems", []))}
        out.line(json.dumps(head, ensure_ascii=False))
        if args.kind and "section" not in kinds:
            pass
        else:
            for s in o.get("sections", []):
                number, block_number = parse_id(s["block"])
                ref = f"{number}:{block_number}"
                if not out.line("  "*(s["level"]-1)+f"p{ref} {s['number']} {s['title'][:70]} [{s['pages'][0]}-{s['pages'][1]}] → {clip(s['next'], 40)}"):
                    break
            out.hint = "sections beyond the budget: outline --pages N lists one page; find --kind heading lists them all"
        caps = o.get("captions") or {}
        out.line(json.dumps({"figures": [f"{c['label']}=p{c['page']}" for c in caps.get("figures", [])],
                             "tables": [f"{c['label']}=p{c['page']}" for c in caps.get("tables", [])], "unpaired_captions": caps.get("unpaired", []),
                             "references": o.get("references"), "rejected_headings": len(o.get("rejected_headings", []))}, ensure_ascii=False))
        out.close()
        return 0
    for number in sorted(wanted):
        page = page_of(args.index, number)
        if not page:
            out.line(json.dumps({"page": number, "error": "not in this index"}, ensure_ascii=False))
            continue
        ceiling = out.used+(BUDGET if args.full else PAGE_BUDGET)-110
        for b in page["blocks"]:
            if kinds and b["kind"] not in kinds:
                continue
            text = block_text(b, args.index, number)
            if b["kind"] in ("table", "table_candidate"):
                text = f"{b.get('label') or 'candidate'} {b['rows']}x{b['cols']}: "+text.replace("\n", " ⏎ ")
            elif b["kind"] in ("image_region", "figure_region", "needs_ocr", "rotated_text"):
                text = b.get("text") or ""
            label = f" {b['label']}" if b.get("label") else ""
            if not out.line(f"{number}:{b['n']} {b['kind']}{label} {b['bbox']} {clip(text, 60 if not args.full else 200)}", ceiling):
                out.line(json.dumps({"page": number, "truncated": True, "hint": "narrow with --kind or use --full"}))
                break
    out.close()
    return 0


def find(args):
    pattern = re.compile(args.pattern, 0 if args.case else re.I)
    wanted, kinds = numbers(args.pages), set(args.kind.split(",")) if args.kind else None
    out, total, hits = Printer(BUDGET if not args.full else 40000), 0, 0
    for rec in document(args.index)["pages"]:
        if wanted and rec["page"] not in wanted:
            continue
        page = page_of(args.index, rec["page"])
        for b in page["blocks"]:
            if kinds and b["kind"] not in kinds:
                continue
            text = block_text(b, args.index, rec["page"])
            cells = []
            if b["kind"] in ("table", "table_candidate"):
                cells = [[c["row"], c["col"], c["text"]] for c in table_cells(args.index, rec["page"], b).get("cells", []) if pattern.search(c["text"] or "")]
            match = pattern.search(text) or (pattern.search(" ".join(c[2] for c in cells)) if cells else None)
            if not match:
                continue
            total += 1
            if args.limit and hits >= args.limit:
                out.hidden += 1
                continue
            row = {"page": rec["page"], "id": b["id"], "n": b["n"], "kind": b["kind"], "bbox": b["bbox"]}
            if b.get("label"):
                row["label"] = b["label"]
            start = max(0, match.start()-40)
            row["text"] = text if args.full else clip(text[start:start+SNIPPET])
            if cells:
                row["cells"] = [[r, c, clip(t, 40)] for r, c, t in cells[:6]]
                if len(cells) > 6:
                    row["cells_truncated"] = len(cells)-6
            hits += out.line(json.dumps(row, ensure_ascii=False))
    out.hint = "narrow with --kind/--pages, see fewer with --limit, or --full for whole blocks"
    out.close(hits=total, shown=hits)
    return 0 if total else 1


def block(args):
    data, b = block_by_id(args.index, args.id, args.page)
    out = {"page": data["page"], "id": b["id"], "kind": b["kind"], "bbox": b["bbox"], "text": block_text(b, args.index, data["page"])}
    for key in ("label", "size", "linear", "text_linear", "linear_quality", "number", "rows", "cols", "header_rows", "confidence", "methods", "angles"):
        if key in b:
            out[key] = b[key]
    if b["kind"] in ("table", "table_candidate"):
        return show_table(args, data, b)
    if "lines" in b or "text" in b or b["kind"] == "native_text_unverified":
        spans = next((s for s in detail(args.index, data["page"], "spans").get("blocks", []) if s["n"] == b["n"]), {})
        if len(b.get("lines", [])) > 1:
            out["lines"] = b["lines"]
        if spans.get("text_flow") is not None:
            out["text_flow"] = spans["text_flow"]
            out["hyphen_joins"] = len(spans.get("hyphen_joins", []))
        if spans.get("linear"):
            out["linear"] = spans["linear"]
        for key in ("segments", "continued_from", "header_inherited", "merge_evidence"):
            if key in table_cells(args.index, data["page"], b):
                out[key] = table_cells(args.index, data["page"], b)[key]
        if args.spans or not out["text"]:
            out["spans"] = [[{k: v for k, v in s.items() if k != "chars"} for s in line["spans"]] for line in spans.get("lines", [])]
    text = json.dumps(out, ensure_ascii=False, indent=1)
    if len(text.encode("utf-8")) > BUDGET and not args.full:
        out.pop("spans", None)
        out.pop("lines", None)
        out["note"] = "lines/spans omitted to stay under 8 KB; rerun with --full"
        text = json.dumps(out, ensure_ascii=False, indent=1)
    print_block(out, args.full)
    return 0


def show_table(args, data, b):
    info = table_cells(args.index, data["page"], b)
    out = {"page": data["page"], "id": b["id"], "kind": b["kind"], "label": b.get("label", ""), "bbox": b["bbox"], "rows": b["rows"], "cols": b["cols"],
           "header_rows": b["header_rows"], "row_header_cols": info.get("row_header_cols", []), "source": info.get("source"),
           "confidence": info.get("confidence"), "header_paths": info.get("header_paths")}
    for key in ("segments", "continued_from", "header_inherited", "merge_evidence", "caption_bbox", "numeric_share"):
        if key in info:
            out[key] = info[key]
    grid = {}
    for c in info.get("cells", []):
        grid.setdefault(c["row"], {})[c["col"]] = c.get("linear") or c["text"] + (f" <{c['col_span']} cols>" if c["col_span"] > 1 else "")
    out["grid"] = [" | ".join(grid[r].get(c, "") for c in range(1, b["cols"]+1)) for r in sorted(grid)]
    text = json.dumps(out, ensure_ascii=False, indent=1)
    if len(text.encode("utf-8")) >= BUDGET and not args.full and len(out["grid"]) > 12:
        out["grid"] = out["grid"][:12]+[f"… {len(out['grid'])-12} more rows; rerun with --full or use cell"]
    print_block(out, args.full)
    return 0


def tables(args):
    wanted, out = numbers(args.pages), Printer(BUDGET if not args.full else 40000)
    count = 0
    for rec in document(args.index)["pages"]:
        if wanted and rec["page"] not in wanted:
            continue
        page = page_of(args.index, rec["page"])
        for b in page["blocks"]:
            if b["kind"] not in ("table", "table_candidate"):
                continue
            info = table_cells(args.index, rec["page"], b)
            count += 1
            row = {"ref": f"{rec['page']}:{b['n']}", "id": b["id"], "kind": b["kind"], "label": b.get("label", ""), "rows": b["rows"], "cols": b["cols"],
                   "header_rows": b["header_rows"], "bbox": b["bbox"], "source": info.get("source"),
                   "row_headers": [c["text"] for c in info.get("cells", []) if c["col"] in info.get("row_header_cols", []) and c["row"] > b["header_rows"]][:12]}
            if info.get("header_paths") is not None:
                row["columns"] = [" / ".join(p) for p in info["header_paths"]]
            for key in ("segments", "continued_from", "header_inherited"):
                if key in info:
                    row[key] = info[key]
            if not out.line(json.dumps(row, ensure_ascii=False)):
                break
    out.hint = "one page at a time with --pages"
    out.close(tables=count)
    return 0 if count else 1


def norm(text):
    readable = re.sub(r"[_^]\{([^{}]+)\}", r"\1", expand(text or ""))
    return re.sub(r"[\s_]+", "", readable).casefold()


def cell(args):
    out, matches = Printer(BUDGET), []
    wanted = numbers(args.pages)
    targets = []
    for rec in document(args.index)["pages"]:
        if wanted and rec["page"] not in wanted:
            continue
        page = page_of(args.index, rec["page"])
        for b in page["blocks"]:
            if b["kind"] not in ("table", "table_candidate"):
                continue
            label = b.get("label", "")
            if args.table and not (norm(label) == norm(args.table) or f"{rec['page']}:{b['n']}" == args.table
                                   or args.table.isdigit() and label.split()[-1:] == [args.table]):
                continue
            targets.append((page, b))
    if not targets:
        print(json.dumps({"error": "no table matches", "table": args.table}, ensure_ascii=False))
        return 2
    for page, b in targets:
        info = table_cells(args.index, page["page"], b)
        cells = info.get("cells", [])
        selected = set()
        for query in args.row or []:
            needle = norm(query)
            exact = [id(c) for c in cells if norm(c.get("row_header")) == needle]
            selected.update(exact or (id(c) for c in cells if needle in norm(c.get("row_header"))))
        rows = [c for c in cells if not args.row or id(c) in selected]
        if args.row and not rows:
            continue
        picked = []
        for c in rows:
            if args.at:
                ok = [c["row"], c["col"]] == args.at
            elif args.col:
                # one --col word: a header element that starts with it, or the whole path joined ("Test F1");
                # several --col words: the last path elements, one per word ("Test" "F1")
                path = [norm(p) for p in c.get("header_path", [])]
                wanted = [norm(p) for p in args.col]
                joined = norm(" ".join(c.get("header_path", [])))
                ok = bool(path) and (path[-len(wanted):] == wanted if len(wanted) > 1 else
                                     any(p.startswith(wanted[0]) or wanted[0] in p for p in path) or wanted[0] == joined or joined.startswith(wanted[0]))
            else:
                ok = True
            if ok and c["text"] or ok and args.allow_empty:
                picked.append(c)
        matches += [(page, b, c) for c in picked]
        if not picked and (args.col or args.at):
            out.line(json.dumps({"page": page["page"], "table": b.get("label") or f"{page['page']}:{b['n']}", "error": "no cell matches",
                                 "row_headers": sorted({c.get("row_header", "") for c in cells if c.get("row_header")})[:25],
                                 "columns": [" / ".join(p) for p in info.get("header_paths", [])][:25]}, ensure_ascii=False))
    shown = 0
    for page, b, c in matches[:args.limit]:
        row = {"page": page["page"], "table": b.get("label") or f"{page['page']}:{b['n']}", "id": b["id"], "cell": [c["row"], c["col"]],
               "block_id": f"{b['id']}#{c['row']},{c['col']}",
               "row_header": c.get("row_header"), "header_path": c.get("header_path"), "text": c["text"], "value": c.get("value"), "bbox": c["bbox"]}
        for key in ("linear", "unit", "col_span", "row_span", "row_role", "repeated_header", "confidence", "source"):
            if c.get(key) is not None:
                row[key] = c[key]
        shown += out.line(json.dumps(row, ensure_ascii=False))
    if shown < len(matches):
        out.hidden += 1
        out.hint = "narrow by --table, --row, --col or --pages"
    out.close(matches=len(matches), shown=shown)
    return 0 if matches else 1


def pages(args):
    index = document(args.index)
    out = Printer(BUDGET)
    for row in index.get("page_numbers", []):
        out.line(json.dumps({k: v for k, v in row.items() if v not in ("", None)}, ensure_ascii=False))
    problems = [p for p in index.get("problems", []) if "page number" in p]
    for problem in problems:
        out.line(json.dumps({"problem": problem}, ensure_ascii=False))
    out.close()
    return 0


def crop(args):
    import pymupdf as pdf
    if args.block and not args.index:
        raise SystemExit("--block requires --index")
    if args.index and (args.block or args.order) and document(args.index)["backend"] != "pymupdf":
        raise SystemExit("indexed crops use the PyMuPDF frame; render Poppler output with pdftoppm")
    with pdf.open(args.pdf) as doc:
        if not 1 <= args.page <= len(doc):
            raise SystemExit("page outside PDF")
        p = doc[args.page-1]
        p.set_rotation(0)
        rect = pdf.Rect(args.bbox) & p.rect if args.bbox else p.rect
        if args.block:
            data, b = block_by_id(args.index, args.block, args.page)
            if data["page"] != args.page:
                raise SystemExit("--block refers to a different page")
            rect = pdf.Rect(b["bbox"]) & p.rect
        if rect.is_empty:
            raise ValueError("bbox falls outside page")
        if args.index and args.order:
            page = page_of(args.index, args.page)
            if page is None:
                raise SystemExit("page is not in the index")
            for order, b in enumerate(page["blocks"], 1):
                r = pdf.Rect(b["bbox"])
                p.draw_rect(r, color=(.08, .44, .62), width=.7)
                p.insert_text((max(0, r.x0-13), max(8, r.y0+7)), str(order), fontsize=7, color=(.65, .1, .04))
        args.out.parent.mkdir(parents=True, exist_ok=True)
        if args.rotate:
            with pdf.open() as target:
                flat = pdf.Rect(0, 0, rect.height if args.rotate % 180 else rect.width, rect.width if args.rotate % 180 else rect.height)
                shown = target.new_page(width=flat.width, height=flat.height)
                shown.show_pdf_page(flat, doc, args.page-1, rotate=args.rotate, clip=rect)
                shown.get_pixmap(matrix=pdf.Matrix(args.scale, args.scale), alpha=False).save(args.out)
        else:
            p.get_pixmap(matrix=pdf.Matrix(args.scale, args.scale), clip=rect, alpha=False).save(args.out)
    print(json.dumps({"out": str(args.out), "page": args.page, "bbox": [round(v, 1) for v in rect], "rotate": args.rotate, "scale": args.scale}, ensure_ascii=False))
    return 0


def declared_fields(contract):
    if isinstance(contract, list):
        return [x if isinstance(x, str) else x.get("name", x.get("field")) for x in contract if isinstance(x, (str, dict))]
    if not isinstance(contract, dict):
        return []
    if isinstance(contract.get("required"), list):
        return contract["required"]
    for k in ("required_fields", "fields"):
        if k in contract:
            return declared_fields(contract[k])
    if "properties" in contract or "type" in contract:
        return []
    return list(contract)


def check(args):
    case, result = load(args.case), load(args.result)
    errors, notes, equivalences = [], [], {"exact": 0, "ligature": 0, "dehyphenated": 0}
    if result.get("case_id") != case.get("case_id") or "case_id" not in result:
        errors.append("case_id missing or differs from the input")
    c = case.get("output_contract", {})
    for name in declared_fields(c):
        if isinstance(name, str) and name not in result:
            errors.append(f"missing required field: {name}")
    if isinstance(c, dict) and ("properties" in c or c.get("type") == "object"):
        try:
            import jsonschema
            for err in jsonschema.Draft202012Validator(c).iter_errors(result):
                errors.append(f"{list(err.path)}: {err.message}")
        except ImportError:
            notes.append("jsonschema unavailable; only top-level required fields were checked")
    if args.index:
        anchors, texts = {}, {}
        for folder in args.index:
            for rec in document(folder)["pages"]:
                page = page_of(folder, rec["page"])
                page_tables = detail(folder, rec["page"], "tables").get("tables", {})
                for b in page["blocks"]:
                    anchors[b["id"]] = (page, b)
                    texts[b["id"]] = block_text(b, folder, rec["page"])
                    for cell in page_tables.get(str(b["n"]), {}).get("cells", []):
                        cell_id = f"{b['id']}#{cell['row']},{cell['col']}"
                        anchors[cell_id] = (page, cell)
                        texts[cell_id] = cell["text"]

        def inspect(obj):
            if isinstance(obj, list):
                for v in obj:
                    inspect(v)
            if not isinstance(obj, dict):
                return
            anchor = obj.get("block_id")
            if isinstance(anchor, str) and anchor in anchors:
                page, b = anchors[anchor]
                if "page" in obj and obj["page"] != page["page"]:
                    errors.append(f"wrong page: {anchor}")
                bbox = obj.get("bbox")
                if bbox is not None:
                    width, height = page["width"], page["height"]
                    if not (isinstance(bbox, list) and len(bbox) == 4 and all(isinstance(x, (int, float)) and math.isfinite(x) for x in bbox)
                            and -.1 <= bbox[0] < bbox[2] <= width+.1 and -.1 <= bbox[1] < bbox[3] <= height+.1
                            and max(bbox[0], b["bbox"][0]) < min(bbox[2], b["bbox"][2]) and max(bbox[1], b["bbox"][1]) < min(bbox[3], b["bbox"][3])):
                        errors.append(f"invalid/disjoint bbox: {anchor}")
                quote = obj.get("quote")
                if quote and isinstance(quote, str):
                    how = quote_match(quote, texts.get(anchor, ""))
                    if how:
                        equivalences[how] += 1
                    else:
                        errors.append(f"quote not found in indexed text: {anchor}")
            elif isinstance(anchor, str):
                errors.append(f"unknown block_id: {anchor}")
            for v in obj.values():
                inspect(v)
        inspect(result)
    report = {"errors": errors, "notes": notes, "quote_equivalence": equivalences}
    encoded = json.dumps(report, ensure_ascii=False)
    if not args.full and len(encoded.encode("utf-8")) >= BUDGET:
        report.update(errors=[clip(x, 100) for x in errors[:12]], notes=[clip(x, 100) for x in notes[:4]],
                      error_count=len(errors), truncated=True)
        encoded = json.dumps(report, ensure_ascii=False)
    print(encoded)
    return bool(errors)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser("outline", help="one line per block, or one line per page for the whole document")
    p.add_argument("index", type=Path)
    p.add_argument("--pages")
    p.add_argument("--kind", help="comma list of kinds, e.g. heading,caption,table")
    p.add_argument("--full", action="store_true", help="wider budgets")
    p.set_defaults(run=outline)
    p = sub.add_parser("find", help="blocks whose text matches a regex; --kind narrows (intersection)")
    p.add_argument("index", type=Path)
    p.add_argument("pattern")
    p.add_argument("--kind")
    p.add_argument("--pages")
    p.add_argument("--full", action="store_true")
    p.add_argument("--case", action="store_true")
    p.add_argument("--limit", type=int, default=30)
    p.set_defaults(run=find)
    p = sub.add_parser("block", help="one block with its full text, repaired flow and optional spans")
    p.add_argument("index", type=Path)
    p.add_argument("id")
    p.add_argument("--page", type=int)
    p.add_argument("--spans", action="store_true")
    p.add_argument("--full", action="store_true")
    p.set_defaults(run=block)
    p = sub.add_parser("tables", help="every confirmed table and candidate")
    p.add_argument("index", type=Path)
    p.add_argument("--pages")
    p.add_argument("--full", action="store_true")
    p.set_defaults(run=tables)
    p = sub.add_parser("cell", help="cells by row label and header path")
    p.add_argument("index", type=Path)
    p.add_argument("--table", help="Table label such as 2 or 'Table 2', or a page:n reference")
    p.add_argument("--row", action="append", help="row label; repeat to retrieve several rows in one call")
    p.add_argument("--col", nargs="+")
    p.add_argument("--at", nargs=2, type=int, help="row and column numbers")
    p.add_argument("--pages")
    p.add_argument("--allow-empty", action="store_true")
    p.add_argument("--limit", type=int, default=12)
    p.set_defaults(run=cell)
    p = sub.add_parser("pages", help="PDF page, label, printed number and running header per page")
    p.add_argument("index", type=Path)
    p.set_defaults(run=pages)
    p = sub.add_parser("crop")
    p.add_argument("pdf", type=Path)
    p.add_argument("page", type=int)
    p.add_argument("--bbox", nargs=4, type=float)
    p.add_argument("--block", help="crop a block of the index instead of --bbox")
    p.add_argument("--index", type=Path, help="index for --block or for the reading order overlay")
    p.add_argument("--order", action="store_true", help="overlay the reading order numbers")
    p.add_argument("--rotate", type=int, default=0, choices=[0, 90, 180, 270])
    p.add_argument("--scale", type=float, default=1.5)
    p.add_argument("--out", required=True, type=Path)
    p.set_defaults(run=crop)
    p = sub.add_parser("check")
    p.add_argument("case", type=Path)
    p.add_argument("result", type=Path)
    p.add_argument("--index", action="append", type=Path)
    p.add_argument("--full", action="store_true")
    p.set_defaults(run=check)
    args = parser.parse_args()
    sys.exit(args.run(args) or 0)
