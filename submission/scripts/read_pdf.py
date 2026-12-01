"""Create a page-indexed evidence directory from an actual PDF."""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

import outline
from backends import fitz_page, poppler_count, poppler_page
from layout import assemble, center, contains
from tables import merge_continuations
from textnorm import flow


def write_json(path, value, compact=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    if compact:
        tmp.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    else:
        tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def pages(spec, count):
    if not spec:
        return list(range(1, count+1))
    numbers = set()
    for token in spec.split(","):
        if not re.fullmatch(r"\d+(?:-\d+)?", token):
            raise ValueError(f"invalid page range {token!r}")
        parts = [int(s) for s in token.split("-")]
        if not (1 <= parts[0] <= parts[-1] <= count):
            raise ValueError(f"page range outside document: {token}")
        numbers.update(range(parts[0], parts[-1]+1))
    return sorted(numbers)


def open_document(args, backend):
    """(pymupdf Document or None, page count). A file with only an owner password opens with the empty password."""
    if backend == "poppler":
        return None, poppler_count(args.pdf)
    import pymupdf
    doc = pymupdf.open(args.pdf)
    if doc.needs_pass and not doc.authenticate(""):
        permissions = doc.permissions
        doc.close()
        raise ValueError(f"encrypted PDF requires a user password (permission flags: {permissions}); "
                         "open an authorized readable copy and run again")
    return doc, len(doc)


def text_of(block):
    """Text of a light block: stored directly, or one entry per line."""
    return block.get("text") if "text" in block else "\n".join(line["text"] for line in block.get("lines", []))


def margin_key(block, height):
    b = block["bbox"]
    if block.get("kind") not in ("text", "heading", "heading_candidate") or not (b[3] < .085*height or b[1] > .92*height):
        return None
    return ("header" if b[3] < .085*height else "footer", re.sub(r"\d+", "#", text_of(block)).strip())


def repeat_margins(records):
    """Blocks recurring at the top or bottom margin of two or more pages become running headers/footers."""
    candidates = {}
    for data in records:
        for b in data["blocks"]:
            key = margin_key(b, data["height"])
            if key:
                candidates.setdefault(key, set()).add(data["page"])
    repeats = {key for key, seen in candidates.items() if len(seen) >= 2}
    for data in records:
        hit = False
        for b in data["blocks"]:
            key = margin_key(b, data["height"])
            if key in repeats:
                b["kind"], hit = "running_"+key[0], True
        if hit:
            write_page(data)


def split_page(number, sha, blocks, label, width, height, rotation, issues):
    """Light page data (ids, kinds, boxes, text), span detail and table cells are kept in three separate files."""
    data = {"page": number, "label": label, "width": width, "height": height, "rotation": rotation,
            "coordinates": "top-left PDF points; unrotated crop frame", "blocks": [], "issues": issues,
            "spans": {"page": number, "blocks": []}, "tables": {"page": number, "tables": {}}}
    for n, b in enumerate(blocks, 1):
        b["n"], b["id"] = n, f"{sha}-p{number}-b{n}"
        kind = b["kind"]
        light = {"n": n, "id": b["id"], "kind": kind, "bbox": b["bbox"]}
        if kind in ("table", "table_candidate"):
            light.update(label=b.get("label", ""), rows=b["rows"], cols=b["cols"], header_rows=b["header_rows"])
            if kind == "table_candidate":
                light["confidence"] = b.get("confidence", "content")
            data["tables"]["tables"][str(n)] = dict({k: v for k, v in b.items() if k not in ("text", "cells")}, id=b["id"], cells=b["cells"])
        elif "lines" in b:
            # single-line blocks carry their text directly; multi-line blocks only keep the lines (no duplicated text)
            if len(b["lines"]) == 1:
                light["text"] = b["text"]
                if b["lines"][0].get("text_linear"):
                    light["text_linear"] = b["lines"][0]["text_linear"]
            else:
                light["lines"] = [dict({"bbox": line["bbox"], "text": line["text"]}, **({"text_linear": line["text_linear"]} if line.get("text_linear") else {}))
                                 for line in b["lines"]]
            for key in ("label", "size", "linear", "linear_quality", "number"):
                if key in b:
                    light[key] = b[key]
            methods = sorted({line["method"] for line in b["lines"] if line.get("method")})
            if methods and methods != ["native"]:
                light["methods"] = methods
            detail = {"n": n, "lines": []}
            for line, shown in zip(b["lines"], light.get("lines", [light])):
                if line.get("text_linear") and "text_linear" not in shown:
                    shown["text_linear"] = line["text_linear"]
                detail["lines"].append({"spans": [{k: v for k, v in s.items() if k in ("text", "bbox", "size", "origin", "flags", "font", "script", "conf")} for s in line["spans"]]})
            if kind in ("text", "figure_text", "footnote", "caption", "panel_label"):
                detail["text_flow"], detail["hyphen_joins"] = flow(b["text"])
            data["spans"]["blocks"].append(detail)
        elif kind == "native_text_unverified":
            data["spans"]["blocks"].append({"n": n, "lines": [], "text_flow": b["text"]})
        else:
            light.update({k: b[k] for k in ("angles", "text") if b.get(k)})
        data["blocks"].append(light)
    return data


def page_files(data):
    """(path, payload) for the light page file and its non-empty companions."""
    stem = f"page-{data['page']:04d}"
    return [(data["folder"]/f"{stem}.json", {k: v for k, v in data.items() if k not in ("folder", "spans", "tables")}),
            (data["folder"]/f"{stem}.spans.json", data["spans"] if data["spans"]["blocks"] else None),
            (data["folder"]/f"{stem}.tables.json", data["tables"] if data["tables"]["tables"] else None)]


def write_page(data):
    for path, payload in page_files(data):
        if payload is not None:
            write_json(path, payload, compact=True)


def document_body(raw):
    """Character-weighted body size over every extracted page; pages with little text of their own fall back to it."""
    counter = Counter()
    for info in raw.values():
        height, lines, structures = info[1], info[2], info[3]
        regions = [s["bbox"] for s in structures if s["kind"] in ("table", "table_candidate", "figure_region", "image_region")]
        for n in lines:
            if not any(contains(r, ((n["bbox"][0]+n["bbox"][2])/2, center(n["bbox"]))) for r in regions) and .08*height < n["bbox"][1] and n["bbox"][3] < .92*height:
                counter[round(n["size"], 1)] += len(n["text"].strip())
    return max(counter, key=lambda k: (counter[k], k)) if sum(counter.values()) >= 600 else None


def page_map(records):
    """PDF page, page label, printed number and running header per page. Odd numbering is reported, never changed."""
    rows, problems = [], []
    for data in records:
        numbers = [b for b in data["blocks"] if b["kind"] == "page_number"]
        printed = numbers[0]["text"].strip() if numbers else None
        header = next((text_of(b).strip() for b in data["blocks"] if b["kind"] == "running_header"), "")
        rows.append({"page": data["page"], "label": data.get("label") or "", "printed": printed, "header": header,
                     "number_at": ("top" if numbers[0]["bbox"][3] < .09*data["height"] else "bottom") if numbers else None})
    known = [r for r in rows if r["printed"] and r["printed"].isdigit()]
    for a, b in zip(known, known[1:]):
        if b["page"] == a["page"]+1 and int(b["printed"]) != int(a["printed"])+1:
            problems.append(f"printed page numbers go from {a['printed']} (PDF page {a['page']}) to {b['printed']} (PDF page {b['page']})")
    styles = sorted({r["number_at"] for r in rows if r["number_at"]})
    if len(styles) > 1:
        problems.append(f"page numbers change position between pages: {styles}")
    return rows, problems


def summary(data):
    kinds = Counter(b["kind"] for b in data["blocks"])
    return {"page": data["page"], "file": f"page-{data['page']:04d}.json", "label": data.get("label") or "", "blocks": len(data["blocks"]),
            "kinds": dict(sorted(kinds.items())),
            "tables": [{"n": b["n"], "label": b["label"], "rows": b["rows"], "cols": b["cols"]} for b in data["blocks"] if b["kind"] == "table"],
            "candidates": [b["n"] for b in data["blocks"] if b["kind"] == "table_candidate"],
            "issues": data["issues"]}


def extract(args):
    folder = args.out
    folder.mkdir(parents=True, exist_ok=True)
    index = {"source_file": args.pdf.name, "status": "partial", "pages": [], "errors": []}
    doc, started, records = None, time.monotonic(), []
    try:
        with args.pdf.open("rb") as f:
            digest = hashlib.sha256()
            for chunk in iter(lambda: f.read(1024*1024), b""):
                digest.update(chunk)
        index["sha256"] = digest.hexdigest()
        engine = args.backend
        if engine == "auto":
            engine = "pymupdf" if importlib.util.find_spec("pymupdf") else "poppler"
        index["backend"] = engine
        doc, count = open_document(args, engine)
        requested = pages(args.pages, count)
        index.update(page_count=count, requested_pages=requested)
        write_json(folder/"index.json", index)
        raw = {}
        for number in requested:
            if time.monotonic()-started >= args.seconds:
                index["errors"].append({"page": number, "reason": "time budget reached before extraction"})
                continue
            try:
                raw[number] = (fitz_page(doc[number-1], not args.no_tables, args.ocr_lang, not args.no_ocr) if doc is not None
                               else poppler_page(args.pdf, number, args.ocr_lang, not args.no_ocr))
            except Exception as err:
                index["errors"].append({"page": number, "reason": str(err)})
        fallback = document_body(raw)
        for number, info in raw.items():
            try:
                width, height, lines, structures, issues, label, rotation, bars = info
                blocks, _ = assemble(lines, structures, width, height, args.no_columns, fallback=fallback, bars=bars)
                data = split_page(number, index["sha256"][:10], blocks, label, width, height, rotation, issues)
                if engine == "poppler":
                    data["coordinates"] = "top-left PDF points in Poppler's crop frame; verify rotation against a render"
                data["folder"] = folder
                write_page(data)
                records.append(data)
                index["pages"].append(summary(data))
                write_json(folder/"index.json", index)
            except Exception as err:
                index["errors"].append({"page": number, "reason": f"assembly failed: {err}"})
        repeat_margins(records)
        records = [data for data in records if data["page"] in requested]
        numbers, problems = page_map(records)
        merge_continuations(records, write_page)
        refine_flows(records)
        index["pages"] = [summary(data) for data in records]
        index["page_numbers"] = numbers
        index["outline"], demoted = outline.build(records, numbers)
        for data in records:
            if data["page"] in demoted:
                write_page(data)
        index["pages"] = [summary(data) for data in records]
        problems += [f"page {data['page']}: {issue}" for data in records for issue in data["issues"]]
        index["problems"] = sorted(set(problems))
        index["status"] = ("partial" if index["errors"] or index["problems"] else "success") if records else "failed"
    except Exception as err:
        index["errors"].append({"reason": str(err)})
        index["status"] = "failed"
    finally:
        if doc is not None:
            doc.close()
        index["elapsed_s"] = round(time.monotonic()-started, 3)
        write_json(folder/"index.json", index)
    print(json.dumps({k: index[k] for k in ("status", "elapsed_s", "errors")}, ensure_ascii=True))
    return 2 if index["status"] == "failed" else 0


def refine_flows(records):
    """Decide line-end hyphens against the whole document: a compound the paper prints with its hyphen
    elsewhere (pre-training, feature-based) keeps it; a syllable break (embed-ding) is joined."""
    corpus = "\n".join(text_of(b) for data in records for b in data["blocks"] if "lines" in b or "text" in b)
    changed = set()
    for data in records:
        for b in data["blocks"]:
            detail = next((s for s in data["spans"]["blocks"] if s["n"] == b["n"]), None)
            if not detail or not detail.get("hyphen_joins"):
                continue
            joined, joins = flow(text_of(b), corpus)
            if [(j["before"], j["after"]) for j in joins] != [(j["before"], j["after"]) for j in detail["hyphen_joins"]]:
                detail["text_flow"], detail["hyphen_joins"] = joined, joins
                changed.add(data["page"])
    for data in records:
        if data["page"] in changed:
            write_page(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--pages", help="1-based page list, e.g. 1,3-5")
    parser.add_argument("--backend", choices=["auto", "pymupdf", "poppler"], default="auto")
    parser.add_argument("--ocr-lang", help="Tesseract installed languages, e.g. eng or chi_sim+eng; picked automatically when omitted")
    parser.add_argument("--no-ocr", action="store_true", help="never OCR; pages without a text layer are reported as needs_ocr")
    parser.add_argument("--no-columns", action="store_true", help="row order for a method comparison")
    parser.add_argument("--no-tables", action="store_true", help="skip table detection")
    parser.add_argument("--seconds", type=float, default=650, help="soft limit checked before each page")
    sys.exit(extract(parser.parse_args()))
