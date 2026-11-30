"""Create a page-indexed evidence directory from an actual PDF."""
import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

from backends import fitz_page, poppler_count, poppler_page
from layout import assemble


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def pages(spec, count):
    if not spec:
        return list(range(1,count+1))
    numbers = set()
    for token in spec.split(","):
        if not re.fullmatch(r"\d+(?:-\d+)?", token):
            raise ValueError(f"invalid page range {token!r}")
        parts = [int(s) for s in token.split("-")]
        if not (1 <= parts[0] <= parts[-1] <= count):
            raise ValueError(f"page range outside document: {token}")
        numbers.update(range(parts[0], parts[-1]+1))
    return sorted(numbers)


def margin_key(block, height):
    b = block["bbox"]
    if block.get("kind") != "text" or not (b[3] < .085*height or b[1] > .92*height):
        return None
    return ("header" if b[3] < .085*height else "footer", re.sub(r"\d+", "#", block["text"]).strip())


def repeat_margins(folder, records):
    candidates = {}
    for record in records:
        path = folder/record["file"]
        data = json.loads(path.read_text(encoding="utf-8"))
        for b in data["blocks"]:
            key = margin_key(b, data["height"])
            if key:
                candidates.setdefault(key,set()).add(data["page"])
    repeats = {key for key, page_set in candidates.items() if len(page_set) >= 2}
    if repeats:
        for record in records:
            path = folder/record["file"]
            data = json.loads(path.read_text(encoding="utf-8"))
            for b in data["blocks"]:
                key = margin_key(b,data["height"])
                if key in repeats:
                    b["kind"] = "running_"+key[0]
            write_json(path,data)


def extract(args):
    import importlib.util
    folder = args.out
    folder.mkdir(parents=True, exist_ok=True)
    index = {"source_file":args.pdf.name,"status":"partial","pages":[],"errors":[]}
    doc = None
    started = time.monotonic()
    try:
        with args.pdf.open("rb") as f:
            digest = hashlib.sha256()
            for chunk in iter(lambda:f.read(1024*1024), b""):
                digest.update(chunk)
        index["sha256"] = digest.hexdigest()
        engine = args.backend
        if engine == "auto":
            engine = "pymupdf" if importlib.util.find_spec("pymupdf") else "poppler"
        index["backend"] = engine
        if engine == "pymupdf":
            import pymupdf
            doc = pymupdf.open(args.pdf)
            if doc.needs_pass:
                raise ValueError("encrypted PDF requires an authorized password")
            count = len(doc)
        else:
            count = poppler_count(args.pdf)
        requested = pages(args.pages,count)
        index.update(page_count=count,requested_pages=requested)
        write_json(folder/"index.json", index)
        for number in requested:
            if time.monotonic()-started >= args.seconds:
                index["errors"].append({"page":number,"reason":"time budget reached before page"})
                break
            try:
                info = (fitz_page(doc[number-1], not args.no_tables, args.ocr_lang)
                        if doc is not None else poppler_page(args.pdf,number,args.ocr_lang))
                width,height,lines,structures,issues,label,rotation = info
                blocks = assemble(lines,structures,width,height,args.no_columns)
                for n,b in enumerate(blocks,1):
                    b["id"] = f"{index['sha256'][:10]}-p{number}-b{n}"
                filename = f"page-{number:04d}.json"
                page = {"page":number,"page_label":label,"width":width,"height":height,"rotation":rotation,
                        "coordinates":"top-left PDF points; unrotated crop frame" if doc is not None else
                        "top-left points in Poppler bbox-layout page frame; verify rotated pages against render",
                        "blocks":blocks,"issues":issues}
                write_json(folder/filename, page)
                index["pages"].append({"page":number,"file":filename,"blocks":len(blocks),"issues":issues})
            except Exception as err:
                index["errors"].append({"page":number,"reason":str(err)})
            write_json(folder/"index.json",index)
        repeat_margins(folder,index["pages"])
        problems = index["errors"] or any(p["issues"] for p in index["pages"])
        index["status"] = ("partial" if problems else "success") if index["pages"] else "failed"
    except Exception as err:
        index["errors"].append({"reason":str(err)})
        index["status"] = "failed"
    finally:
        if doc is not None:
            doc.close()
        index["elapsed_s"] = round(time.monotonic()-started,3)
        write_json(folder/"index.json",index)
    print(json.dumps({k:index[k] for k in ("status","elapsed_s","errors")}, ensure_ascii=True))
    return 2 if index["status"] == "failed" else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--pages", help="1-based page list, e.g. 1,3-5")
    parser.add_argument("--backend", choices=["auto","pymupdf","poppler"],default="auto")
    parser.add_argument("--ocr-lang", help="Tesseract installed languages, e.g. eng or chi_sim+eng")
    parser.add_argument("--no-columns", action="store_true", help="row order for a method comparison")
    parser.add_argument("--no-tables", action="store_true", help="skip ruled grid detection")
    parser.add_argument("--seconds", type=float, default=650, help="soft limit checked before each page")
    sys.exit(extract(parser.parse_args()))
