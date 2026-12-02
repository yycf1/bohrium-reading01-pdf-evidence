"""One command for a whole case: index the PDF, read the task, prefill a result.json draft with evidence.

The agent stays in charge of judgement: this script never invents an answer, it puts the objects the
task text refers to (sections, tables, cells, captions, formula numbers, page sentences) next to their
page, bbox and block id, so that filling the output contract is verification work instead of discovery.
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

import read_pdf
from textnorm import expand

TABLE_REF = re.compile(r"\b[\"'“]?(Table|Figure|Fig\.?|图|表)\s*(S?\d+[:\w]*)[\"'”]?", re.I)
PAGE_REF = re.compile(r"(?:PDF\s*)?pages?\s*(\d+)(?:\s*[-–]\s*(\d+))?", re.I)
NUMBERED_REF = re.compile(r"\b(\d+(?:\.\d+)+)\s+([A-Z][\w \-]{2,40})")
EQUATION_REF = re.compile(r"[Ee]quations?\s*\(?\s*(\d+)\s*\)?")
QUOTE_CANDIDATE = re.compile(r"[\"“]([^\"”]{25,300})[\"”]")


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def task_text(path):
    return Path(path).read_text(encoding="utf-8-sig") if path and Path(path).is_file() else ""


def named_pdf(directory, task):
    """The PDF the task text names; with several PDFs the alphabetically first is a bad guess."""
    pdfs = sorted(directory.glob("*.pdf"))
    if not pdfs:
        return None
    stem = None
    for word in re.findall(r"[\w.\-]+\.pdf", task or "", re.I):
        match = next((p for p in pdfs if p.name.lower() == word.lower()), None)
        if match:
            return match
    for word in re.findall(r"[`\"]([\w.\- ]+)[`\"]", task or ""):
        match = next((p for p in pdfs if p.stem.lower() == word.strip().lower()), None)
        if match:
            return match
    return pdfs[0] if len(pdfs) == 1 else pdfs[0]


def reference_blocks(text):
    """Objects the task text itself names: tables/figures, numbered sections, equations, quoted strings."""
    refs = {"tables": [], "figures": [], "sections": [], "equations": [], "pages": set(), "quotes": []}
    for m in TABLE_REF.finditer(text):
        kind = "tables" if m.group(1).lower() in ("table", "表") else "figures"
        label = f"{m.group(1).title().rstrip('.')} {m.group(2)}".replace("Fig", "Figure")
        if m.group(1).lower().startswith("fig"):
            label = f"Figure {m.group(2)}"
        bucket = refs[kind]
        if label not in bucket:
            bucket.append(label)
    for m in NUMBERED_REF.finditer(text):
        refs["sections"].append(f"{m.group(1)} {m.group(2).strip()}")
    for m in EQUATION_REF.finditer(text):
        if m.group(1) not in refs["equations"]:
            refs["equations"].append(m.group(1))
    for m in PAGE_REF.finditer(text):
        refs["pages"].update(range(int(m.group(1)), int(m.group(2) or m.group(1))+1))
    for m in QUOTE_CANDIDATE.finditer(text):
        refs["quotes"].append(m.group(1))
    return refs


def norm_label(text):
    return re.sub(r"[\s_]+", "", (text or "")).casefold()


def table_evidence(folder, refs):
    """Cells and header paths for tables named in the task; other tables as one-line summaries."""
    out = []
    index = load(folder/"index.json")
    for rec in index["pages"]:
        from evidence import page_of, table_cells
        page = page_of(folder, rec["page"])
        for b in page["blocks"]:
            if b["kind"] not in ("table", "table_candidate"):
                continue
            label = b.get("label") or f"{rec['page']}:{b['n']}"
            named = next((t for t in refs["tables"] if norm_label(t) == norm_label(label) or
                          t.split()[-1] == label.split()[-1]), None)
            if not refs["tables"]:
                named = label  # no table named in the task: expand every table, the document is small
            info = table_cells(folder, rec["page"], b)
            header_rows = b.get("header_rows", 1)
            columns = [" / ".join(p) for p in info.get("header_paths") or []]
            cap = caption_for(folder, index, label)
            entry = {"label": label, "kind": b["kind"], "page": rec["page"], "id": b["id"], "bbox": b["bbox"],
                     "rows": b["rows"], "cols": b["cols"], "header_rows": header_rows, "columns": columns,
                     "named_in_task": bool(named), "caption": cap}
            if not named:
                entry["note"] = "not named in task.md; query with evidence.py cell if needed"
                out.append(entry)
                continue
            rows = {}
            for c in info.get("cells", []):
                rows.setdefault(c["row"], {})[c["col"]] = c
            entry["cells"] = {}
            for r in sorted(rows):
                for c in sorted(rows[r]):
                    cell = rows[r][c]
                    entry["cells"][f"r{r}c{c}"] = {
                        "text": cell["text"], "row_header": cell.get("row_header"),
                        "header_path": cell.get("header_path"), "bbox": cell["bbox"],
                        "id": f"{b['id']}#{r},{c}"}
            out.append(entry)
    return out


def caption_for(folder, index, label):
    from evidence import page_of
    caps = (index.get("outline") or {}).get("captions") or {}
    for c in caps.get("tables", [])+caps.get("figures", []):
        if norm_label(c.get("label", "")) == norm_label(label):
            page = page_of(folder, c["page"])
            for b in page["blocks"]:
                if b["id"] == c.get("block"):
                    return {"page": c["page"], "id": b["id"], "bbox": b["bbox"], "text": b.get("text") or
                            "\n".join(l["text"] for l in b.get("lines", []))}
    return None


def figure_evidence(folder, refs):
    from evidence import page_of
    index = load(folder/"index.json")
    caps = (index.get("outline") or {}).get("captions") or {}
    out = []
    for c in caps.get("figures", []):
        if refs["figures"] and not any(norm_label(f) == norm_label(c.get("label", "")) for f in refs["figures"]):
            continue
        page = page_of(folder, c["page"])
        block = next((b for b in page["blocks"] if b["id"] == c.get("block")), None)
        if not block:
            continue
        entry = {"label": c["label"], "page": c["page"], "id": block["id"], "bbox": block["bbox"],
                 "text": block.get("text") or "\n".join(l["text"] for l in block.get("lines", []))}
        for key in ("region", "region_bbox", "region_kind"):
            if c.get(key):
                entry[key] = c[key]
        out.append(entry)
    return out


def section_evidence(folder, refs):
    from evidence import page_of
    index = load(folder/"index.json")
    sections = (index.get("outline") or {}).get("sections") or []
    out = []
    for s in sections:
        if refs["sections"] and not any(norm_label(r).startswith(norm_label(s.get("number") or "")) for r in refs["sections"]):
            continue
        page = page_of(folder, s["pages"][0])
        block = next((b for b in page["blocks"] if b["id"] == s["block"]), None)
        if not block:
            continue
        entry = {"number": s.get("number"), "title": s.get("title"), "level": s["level"], "pages": s["pages"],
                 "id": block["id"]}
        wanted = refs["pages"] and s["pages"][0] in refs["pages"]
        wanted = wanted or bool(refs["sections"])
        if wanted:
            entry.update(page=s["pages"][0], bbox=block["bbox"], next_words=s.get("next"))
            nxt = next((blk for blk in page["blocks"][block["n"]:] if blk["kind"] == "text"), None)
            if nxt:
                words = (nxt.get("text") or "\n".join(l["text"] for l in nxt.get("lines", []))).split()[:6]
                entry["next_block"] = {"id": nxt["id"], "bbox": nxt["bbox"], "first_6_words": " ".join(words)}
        out.append(entry)
    return out


def page_sentences(folder, page_number):
    """Body sentences of one page in reading order (the ordered_text style of task)."""
    from evidence import page_of
    page = page_of(folder, page_number)
    if not page:
        return []
    text_blocks = [blk for blk in page["blocks"] if blk["kind"] == "text"]
    sentences = []
    import evidence as ev
    for blk in text_blocks:
        t = blk.get("text") or "\n".join(l["text"] for l in blk.get("lines", []))
        flow = next((s.get("text_flow") for s in ev.detail(folder, page_number, "spans").get("blocks", [])
                     if s.get("n") == blk["n"]), None)
        usable = flow or expand(t)
        for sentence in re.split(r"(?<=[.!?。])\s+", usable):
            if sentence.strip():
                sentences.append({"text": sentence.strip(), "id": blk["id"], "bbox": blk["bbox"], "page": page_number})
    return sentences


def equation_evidence(folder, refs, task=""):
    """Formulas: those the task numbers ("Equation (2)"), plus formula blocks whose content shares a task
    keyword when the task asks about formulas by content. Body sentences with an '=' are not formulas."""
    from evidence import page_of
    index = load(folder/"index.json")
    out = []
    keywords = {w.lower() for w in re.findall(r"[A-Za-z]{4,}", task or "")} - {
        "paper", "task", "table", "figure", "page", "pages", "result", "results", "field", "fields",
        "value", "values", "exactly", "printed", "following", "questions", "answer", "evidence"}
    for rec in index["pages"]:
        page = page_of(folder, rec["page"])
        for b in page["blocks"]:
            text = b.get("linear") or b.get("text_linear") or b.get("text") or "\n".join(l.get("text", "") for l in b.get("lines", []))
            numbered = b.get("number") in refs["equations"]
            is_formula = b.get("kind") == "formula"
            content = (bool(keywords) and is_formula and any(k in (text or "").lower() for k in keywords))
            if not (numbered or content):
                continue
            entry = {"page": rec["page"], "id": b["id"], "bbox": b["bbox"], "kind": b["kind"],
                     "linear": b.get("linear") or b.get("text_linear") or text}
            if b.get("number"):
                entry["number"] = b["number"]
            entry["match"] = "numbered_in_task" if numbered else "formula_with_task_keyword"
            out.append(entry)
    return out


def front_matter_evidence(folder):
    """Title, authors, affiliations, abstract and the references entry from the outline, with blocks."""
    from evidence import page_of
    index = load(folder/"index.json")
    o = index.get("outline") or {}
    front = o.get("title") or {}
    out = {"confidence": front.get("confidence", "heuristic")}
    page = page_of(folder, 1)
    for key in ("title",):
        item = front.get(key) or {}
        if item.get("text"):
            block = next((b for b in page["blocks"] if b["id"] == item.get("blocks")), None) if isinstance(item.get("blocks"), str) else None
            out[key] = {"text": item.get("text"), "blocks": item.get("blocks"),
                        **({"page": 1, "bbox": block["bbox"]} if block else {})}
    out["authors"] = [{"text": a.get("text"), "blocks": a.get("blocks")} for a in front.get("authors", [])][:12]
    out["affiliations"] = [{"text": a.get("text"), "blocks": a.get("blocks")} for a in front.get("affiliations", [])][:12]
    abstract = o.get("abstract") or {}
    if abstract.get("block"):
        p = abstract.get("page", 1)
        ap = page_of(folder, p)
        b = next((b for b in ap["blocks"] if b["id"] == abstract.get("block")), None)
        if b:
            out["abstract"] = {"page": p, "id": b["id"], "bbox": b["bbox"],
                               "text": b.get("text") or "\n".join(l["text"] for l in b.get("lines", []))}
    refs_entry = o.get("references") or {}
    if refs_entry.get("block"):
        out["references_entry"] = refs_entry
    undet = front.get("undetermined") or []
    if undet:
        out["undetermined"] = undet
    return out


def draft(case, task, folder, refs, pdf_name, seconds):
    required = []
    contract = case.get("output_contract") or {}
    if isinstance(contract.get("required"), list):
        required = [f for f in contract["required"] if isinstance(f, str)]
    sources = []
    tables = table_evidence(folder, refs)
    for entry in tables:
        if entry["caption"]:
            cap = entry["caption"]
            sources.append({"field": f"{norm_label(entry['label'])}.caption", "file": pdf_name, "page": cap["page"],
                            "bbox": cap["bbox"], "quote": " ".join((cap["text"] or "").split())[:120], "block_id": cap["id"]})
    figures = figure_evidence(folder, refs)
    for entry in figures:
        sources.append({"field": f"{norm_label(entry['label'])}.caption", "file": pdf_name, "page": entry["page"],
                        "bbox": entry["bbox"], "quote": " ".join((entry["text"] or "").split())[:120], "block_id": entry["id"]})
    result = {
        "case_id": case.get("case_id"),
        "sources": sources,
        "status": "draft",
        "uncertainty": [],
        "changes": [f"[{time.strftime('%Y-%m-%dT%H:%M:%S')}] evidence draft built by case_run.py; agent must verify "
                    "each value against the blocks and finalize result.json per output_contract"],
    }
    draft_payload = {
        "contract": required,
        "task_refs": {k: (v if not isinstance(v, set) else sorted(v)) for k, v in refs.items() if v},
        "front_matter": front_matter_evidence(folder),
        "tables": tables,
        "figures": figures,
        "sections": section_evidence(folder, refs),
        "equations": equation_evidence(folder, refs, task),
        "index": {"status": index_status(folder), "pages": index_pages(folder)},
    }
    if refs["pages"]:
        first = min(refs["pages"])
        sentences = page_sentences(folder, first)
        if sentences:
            draft_payload["page_sentences"] = sentences
    return result, draft_payload


def index_status(folder):
    try:
        return load(folder/"index.json").get("status")
    except Exception:
        return "missing"


def index_pages(folder):
    try:
        return len(load(folder/"index.json")["pages"])
    except Exception:
        return 0


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("case", type=Path, help="path to case.json")
    p.add_argument("--pdf", type=Path, help="focus this one PDF; default: the PDF the task names, and with several PDFs all of them are indexed")
    p.add_argument("--task", type=Path, help="task.md next to case.json by default")
    p.add_argument("--out", type=Path, default=Path("/app/output"), help="result.json directory")
    p.add_argument("--work", type=Path, default=Path("/app/work"), help="index directory")
    p.add_argument("--seconds", type=float, default=600, help="soft seconds for all indexing together")
    args = p.parse_args()
    case = load(args.case)
    task = task_text(args.task or args.case.parent/"task.md")
    task_for_pick = task_text(args.task or args.case.parent/"task.md")
    primary = named_pdf(args.case.parent, task_for_pick)
    pdfs = [args.pdf] if args.pdf else ([primary] if primary else [])
    remaining = sorted(set(args.case.parent.glob("*.pdf")) - set(pdfs))
    if not args.pdf and remaining:
        pdfs = pdfs + remaining  # several PDFs: the named one first, then the rest, each indexed apart
    if not pdfs:
        raise SystemExit("no PDF next to case.json; pass --pdf")
    refs = reference_blocks(task)
    sys.path.insert(0, str(Path(__file__).parent))
    t0 = time.monotonic()
    # the agent owns the case's 900 s; indexing gets what is left of --seconds, primary PDF favoured
    budget = max(60.0, min(args.seconds, 600.0))
    folders = {}
    codes = []
    for i, pdf in enumerate(pdfs):
        folder = args.work / ("doc-%s" % re.sub(r"[^\w\-]", "_", pdf.stem) if len(pdfs) > 1 else "case")
        class A:
            pass
        a = A()
        share = budget * (0.5 if len(pdfs) > 1 else 1.0) if i == 0 else budget * 0.5 / (len(pdfs)-1)
        a.pdf, a.out, a.pages, a.backend, a.ocr_lang, a.no_ocr, a.no_columns, a.no_tables, a.seconds = (
            pdf, folder, None, "auto", None, False, False, False, max(30.0, share))
        codes.append(read_pdf.extract(a))
        folders[pdf.name] = (pdf, folder)
    rc = max(codes) if codes else 0
    pdf, folder = folders[pdfs[0].name]
    result, draft_payload = draft(case, task, folder, refs, pdfs[0].name, args.seconds)
    if len(pdfs) > 1:
        # every PDF gets its own evidence section: objects the task names may sit in any of them
        multi = []
        for name, (p, f) in folders.items():
            entry = {"file": name, "index": {"status": index_status(f), "pages": index_pages(f)}}
            _, per_pdf = draft({"case_id": case.get("case_id"), "output_contract": {}}, task, f, refs, name, args.seconds)
            entry.update({k: v for k, v in per_pdf.items() if k in ("front_matter", "tables", "figures", "sections", "equations")})
            multi.append(entry)
        draft_payload["documents"] = multi
        draft_payload["task_refs"] = {k: (v if not isinstance(v, set) else sorted(v)) for k, v in refs.items() if v}
        draft_payload["tables"] = []  # per-PDF tables live under documents[]; the top level would duplicate
        draft_payload["figures"] = []
        draft_payload["sections"] = []
        draft_payload["equations"] = []
    args.out.mkdir(parents=True, exist_ok=True)
    out_file = args.out/"result.json"
    if out_file.exists():
        stamp = time.strftime("%Y%m%d-%H%M%S")
        saved = args.out/f"result.draft-{stamp}.json"
        saved.write_text(out_file.read_text(encoding="utf-8-sig"), encoding="utf-8")
        result["changes"].append(f"existing result.json saved as {saved.name} before this draft")
    draft_file = args.out/"evidence-draft.json"
    draft_file.write_text(json.dumps(draft_payload, ensure_ascii=False, indent=1), encoding="utf-8")
    result["_draft_file"] = draft_file.name
    out_file.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    summary = {"case_id": result.get("case_id"), "pdfs": [str(x) for x in pdfs],
               "index_status": index_status(folder), "pages": index_pages(folder),
               "tables": len(draft_payload["tables"]), "figures": len(draft_payload["figures"]),
               "front_matter": "yes" if draft_payload.get("front_matter", {}).get("title") else "partial",
               "sections": len(draft_payload.get("sections", [])), "equations": len(draft_payload.get("equations", [])),
               "sources_prefilled": len(result["sources"]), "required_fields": draft_payload["contract"],
               "index_seconds": round(time.monotonic()-t0, 1), "result": str(out_file),
               "draft": str(draft_file),
               "next": f"read {draft_file.name}, fill the contract fields (verify each value), keep sources, set status; "
                       f"details on demand: evidence.py block/cell/crop; then evidence.py check"}
    print(json.dumps(summary, ensure_ascii=False))
    return rc


if __name__ == "__main__":
    sys.exit(main() or 0)
