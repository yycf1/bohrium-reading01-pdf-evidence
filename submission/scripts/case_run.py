"""One command for a whole case: index the PDF, export the document, prefill the output contract.

The agent stays in charge of judgement: this script never invents an answer. It puts every object
the contract asks about (sections, tables, cells, captions, formulas, references, body text) next to
its page, bbox and block id, so filling the contract is verification work instead of discovery.
Fields no channel can fill land in worklist.md with candidate blocks; `--commit` merges the agent's
answers and runs strict verification — a value without an anchor is an error, never a silent skip.
"""
import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

import contract
import document as document_mod
import read_pdf
import runtime
from read_pdf import write_json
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


def evidence_payload(case, task, folder, refs):
    """Deep-dive companion (evidence-draft.json): task-named objects with full detail."""
    payload = {
        "front_matter": front_matter_evidence(folder),
        "tables": table_evidence(folder, refs),
        "figures": figure_evidence(folder, refs),
        "sections": section_evidence(folder, refs),
        "equations": equation_evidence(folder, refs, task),
    }
    if refs["pages"]:
        first = min(refs["pages"])
        sentences = page_sentences(folder, first)
        if sentences:
            payload["page_sentences"] = sentences
    return payload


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


def artifacts_section(out_dir):
    """Files of substance in the output directory (the envelope and the report itself are excluded)."""
    rows = []
    for p in sorted(out_dir.iterdir()):
        if p.is_file() and p.name not in ("result.json", "REPORT.md"):
            digest = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
            rows.append({"path": p.name, "bytes": p.stat().st_size, "sha256_16": digest})
    return rows


def assemble(case, task, refs, folders, pdfs, answers, runtime_info, degradations, changes):
    """Build (result, doc, fields, verify_report) from the index on disk: shared by first run and commit."""
    import evidence
    folder = folders[pdfs[0].name][1]
    pdf_name = pdfs[0].name
    doc = document_mod.build(folder)
    fields = contract.contract_fields(case)
    auto_values, source_list, pending = {}, [], []
    for f in fields:
        channel, label = contract.channel_for(f)
        filled = contract.fill(channel, label, doc, folder, refs, pdf_name, task) if channel else None
        if filled:
            value, sources = filled
            auto_values[f["name"]] = value
            for s in sources:
                if s:
                    s = dict(s, field=f["name"])
                    source_list.append(s)
        else:
            pending.append(f)
    source_list += caption_sources(doc, pdf_name)
    answers, answer_sources = normalise_answers(answers, case, folder, pdf_name, fields)
    source_list += answer_sources
    complete_anchors(source_list, folder)
    result = contract.envelope(case, doc, fields, answers, runtime_info, degradations, auto_values,
                               source_list, changes)
    if len(pdfs) > 1:
        result["limitations"].append({"note": f"{len(pdfs)} PDFs indexed; contract answers come from the "
                                              f"task-named {pdf_name}; per-PDF evidence in evidence-draft.json documents[]"})
    vr = contract.verify(result, case, [f[1] for f in folders.values()])
    unanswered = [f["name"] for f in fields if f["name"] not in answers and f["name"] not in auto_values]
    if vr["errors"]:
        result["status"] = "partial"
        result["status_reason"] = f"verification reported {vr['error_count']} error(s); see verification.errors"
    elif not unanswered and fields:
        result["status"] = "success"
        result["status_reason"] = (f"all {len(fields)} contract field(s) filled and machine-verified "
                                   f"({len(auto_values)} auto, {len(fields)-len(auto_values)} agent)")
    else:
        result["status"] = "partial"
        result["status_reason"] = (f"{len(unanswered)} field(s) pending (worklist.md); "
                                   f"{len(auto_values)} auto-filled and anchored")
    result["verification"] = {k: vr[k] for k in ("error_count", "quote_equivalence", "anchored_fields", "contract_fields")}
    result["verification"]["errors"] = vr["errors"][:12]
    return result, doc, fields, pending, vr


def finalize(out_dir, result, report_builder):
    """Artifacts first (every payload file exists by now), then the report, then the envelope last —
    result.json then describes files that are already on disk."""
    result["artifacts"] = artifacts_section(out_dir)
    (out_dir/"REPORT.md").write_text(report_builder(result), encoding="utf-8")
    write_json(out_dir/"result.json", result)


def complete_anchors(source_list, folder):
    """The contract wants page+bbox on every source entry; fill them from the index when the
    channel did not carry them (headings, formulas, references, agent answers with bare ids)."""
    import evidence
    table = {}
    for rec in evidence.document(folder)["pages"]:
        page = evidence.page_of(folder, rec["page"])
        if page:
            for b in page["blocks"]:
                table[b["id"]] = (rec["page"], b["bbox"])
    for s in source_list:
        bid = (s.get("block_id") or "").split("#")[0]
        if bid in table:
            if s.get("page") is None:
                s["page"] = table[bid][0]
            if s.get("bbox") is None:
                s["bbox"] = table[bid][1]


def caption_sources(doc, pdf_name):
    """Task-named captions stay anchored even when no contract field maps to figures."""
    rows = []
    for s in doc["sections"]:
        for it in s["items"]:
            if it["type"] == "caption" and it.get("label"):
                rows.append({"field": f"{norm_label(it['label'])}.caption", "file": pdf_name, "page": it["page"],
                             "bbox": it["bbox"], "block_id": it["block_ids"][0],
                             "quote": " ".join(it["text"].split())[:120]})
    return rows


def normalise_answers(answers, case, folder, pdf_name, fields):
    """Agent answers: values by field name; their anchors must be resolvable, so a bare block_id gets
    its page/bbox filled from the index. Everything else stays as given — the verifier judges it."""
    import evidence
    if not answers:
        return {}, []
    known = {f["name"] for f in fields}
    clean = {k: v for k, v in answers.items() if k in known}
    extras = {k: v for k, v in answers.items() if k in ("uncertainty", "pending_human") and isinstance(v, list)}
    sources = []
    anchors = {}
    for rec in evidence.document(folder)["pages"]:
        page = evidence.page_of(folder, rec["page"])
        if page:
            for b in page["blocks"]:
                anchors[b["id"]] = (rec["page"], b["bbox"])
    for s in answers.get("sources", []):
        if isinstance(s, dict) and s.get("block_id"):
            page, bbox = anchors.get(s["block_id"], (s.get("page"), s.get("bbox")))
            entry = dict(s, file=s.get("file") or pdf_name, page=page, bbox=bbox or s.get("bbox"))
            sources.append(entry)
    for name, value in clean.items():
        if not any(s.get("field") == name for s in sources):
            ids = re.findall(r"[0-9a-f]{10}-p\d+-b\d+(?:#\d+,\d+)?", json.dumps(value))[:10]
            for bid in ids:
                page, bbox = anchors.get(bid.split("#")[0], (None, None))
                sources.append({"field": name, "file": pdf_name, "page": page, "bbox": bbox, "block_id": bid,
                                "quote": None})
    merged = dict(clean)
    for k, v in extras.items():
        merged[k] = v
    return merged, sources


def build_report(result, doc, fields, pending, runtime_info, out_dir, work_dir, case_path):
    """REPORT.md, bounded to ~3 KB: what ran, what was found, what still needs a human eye."""
    prov = result.get("_provenance", {})
    counts = {"auto": sum(1 for v in prov.values() if v == "auto"),
              "agent": sum(1 for v in prov.values() if v == "agent"),
              "pending": sum(1 for v in prov.values() if v == "pending")}
    cov = doc["coverage"]["chars"]
    lines = [
        f"# Case {result.get('case_id')} — run report",
        f"- status: **{result['status']}** — {result.get('status_reason', '')}",
        f"- runtime: tier `{runtime_info.get('tier')}`, python {runtime_info.get('python', {}).get('version')}, "
        f"pymupdf {runtime_info.get('pymupdf_version')}, self_heal {runtime_info.get('self_heal', {}).get('action')}",
        f"- parse: {doc['meta'].get('pages')} pages, {len(doc['sections'])} sections, "
        f"{sum(1 for s in doc['sections'] for it in s['items'] if it['type'] == 'table')} tables, "
        f"{sum(1 for s in doc['sections'] for it in s['items'] if it['type'] == 'formula')} formulas, "
        f"{len(doc['references'])} reference entries, {len(doc['footnotes'])} footnotes",
        f"- contract: {counts['auto']} auto-filled, {counts['agent']} agent-answered, {counts['pending']} pending",
        f"- verification: {result.get('verification', {}).get('error_count', '?')} error(s), "
        f"{result.get('verification', {}).get('anchored_fields', '?')}/{result.get('verification', {}).get('contract_fields', '?')} fields anchored",
        f"- coverage self-check: {cov.get('unassigned', 0)}/{cov.get('total', 0)} unassigned characters; "
        f"{len(doc.get('anomalies', []))} extraction anomalies",
        f"- degradations: {len(result.get('degradations', []))}",
    ]
    if pending:
        lines.append(f"- pending fields: {', '.join(f['name'] for f in pending)[:200]} → worklist.md")
    lines += ["", "artifacts: " + ", ".join(a["path"] for a in result.get("artifacts", [])),
              f"re-verify: python -B evidence.py check {case_path} {out_dir/'result.json'} --index {work_dir}",
              "", "(auto values are machine-anchored: every block_id/quote was checked against the page index)"]
    text = "\n".join(lines)
    if len(text.encode("utf-8")) > 3000:
        text = text[:2950] + "\n…(truncated)"
    return text


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("case", type=Path, help="path to case.json")
    p.add_argument("--commit", type=Path, nargs="?", const=True, default=None,
                   metavar="ANSWERS_JSON", help="merge answers and finalize; no file = finalize as-is")
    p.add_argument("--pdf", type=Path, help="focus this one PDF (default: task-named, then all found)")
    p.add_argument("--task", type=Path, help="task.md next to case.json by default")
    p.add_argument("--out", type=Path, default=Path("/app/output"), help="result.json directory")
    p.add_argument("--work", type=Path, default=Path("/app/work"), help="index directory")
    p.add_argument("--seconds", type=float, default=600, help="soft seconds for all indexing together")
    p.add_argument("--backend", choices=["auto", "pymupdf", "poppler"], default="auto",
                   help="force a backend (testing the degraded tier; default auto)")
    args = p.parse_args()
    case = load(args.case)
    task = task_text(args.task or args.case.parent/"task.md")
    refs = reference_blocks(task)
    sys.path.insert(0, str(Path(__file__).parent))

    heal = runtime.ensure_pymupdf(args.work)
    runtime_info = runtime.probe(args.work)
    runtime_info["self_heal"] = heal
    args.out.mkdir(parents=True, exist_ok=True)
    args.work.mkdir(parents=True, exist_ok=True)

    marker = args.work/"primary-index.txt"
    if args.commit is not None and (marker.is_file() or args.work.joinpath("case/index.json").is_file()):
        return commit(args, case, task, refs, runtime_info)

    disc = runtime.discover_inputs(args.case, task)
    pdfs = [args.pdf] if args.pdf else [Path(x) for x in disc["pdfs"]]
    if not pdfs:
        result = {"case_id": case.get("case_id"), "status": "cannot_determine",
                  "status_reason": "no PDF found near the case (searched " + ", ".join(disc["roots"]) + ")",
                  "sources": [], "uncertainty": [], "changes": [], "pending_human": [],
                  "errors": [{"reason": x} for x in disc["warnings"]] or [{"reason": "no PDF file present"}],
                  "degradations": [], "runtime": runtime_info, "artifacts": []}
        write_json(args.out/"result.json", result)
        print(json.dumps({"status": result["status"], "reason": result["status_reason"],
                          "warnings": disc["warnings"]}, ensure_ascii=False))
        return 2
    if args.pdf:
        pdfs += [Path(x) for x in disc["pdfs"] if Path(x) != args.pdf]
    t0 = time.monotonic()
    budget = max(60.0, min(args.seconds, 600.0))
    folders, codes = {}, []
    for i, pdf in enumerate(pdfs):
        folder = args.work / ("doc-%s" % re.sub(r"[^\w\-]", "_", pdf.stem) if len(pdfs) > 1 else "case")
        class A:
            pass
        a = A()
        share = budget * (0.5 if len(pdfs) > 1 else 1.0) if i == 0 else budget * 0.5 / (len(pdfs)-1)
        a.pdf, a.out, a.pages, a.backend, a.ocr_lang, a.no_ocr, a.no_columns, a.no_tables, a.seconds = (
            pdf, folder, None, args.backend, None, False, False, False, max(30.0, share))
        codes.append(read_pdf.extract(a))
        folders[pdf.name] = (pdf, folder)
    rc = max(codes) if codes else 0
    marker.write_text(str(folders[pdfs[0].name][1].name), encoding="utf-8")  # --commit rebuilds from here
    changes = [f"[{time.strftime('%Y-%m-%dT%H:%M:%S')}] indexed {len(pdfs)} PDF(s) in {time.monotonic()-t0:.1f}s "
               f"(tier {runtime_info['tier']}); contract prefilled by case_run.py; agent verifies and --commits"]
    degradations = degradations_from(runtime_info, folders)
    result, doc, fields, pending, vr = assemble(case, task, refs, folders, pdfs, {}, runtime_info,
                                                degradations, changes)
    # whole-document exports (the structured deliverable itself, not just evidence for it)
    for name, (pdf, folder) in folders.items():
        if folder == folders[pdfs[0].name][1]:
            write_document(args.out, folder, "document")
        elif (folder/"index.json").is_file():
            write_document(args.out, folder, "document-%s" % re.sub(r"[^\w\-]", "_", pdf.stem))
    draft_payload = evidence_payload(case, task, folders[pdfs[0].name][1], refs)
    if len(pdfs) > 1:
        multi = []
        for name, (pdf, folder) in folders.items():
            entry = {"file": name, "index": {"status": index_status(folder), "pages": index_pages(folder)}}
            if (folder/"index.json").is_file():
                entry.update(evidence_payload(case, task, folder, refs))
            multi.append(entry)
        draft_payload["documents"] = multi
    write_json(args.out/"evidence-draft.json", draft_payload)
    if pending:
        (args.out/"worklist.md").write_text(
            contract.build_worklist(pending, doc, task, folders[pdfs[0].name][1]), encoding="utf-8")
    finalize(args.out, result,
             lambda r: build_report(r, doc, fields, pending, runtime_info, args.out, args.work, args.case))
    prov = result.get("_provenance", {})
    print(json.dumps({"case_id": result.get("case_id"), "status": result["status"],
                      "tier": runtime_info["tier"], "pdfs": [x.name for x in pdfs],
                      "index_seconds": round(time.monotonic()-t0, 1),
                      "auto_fields": sum(1 for v in prov.values() if v == "auto"),
                      "pending_fields": [f["name"] for f in pending],
                      "verify_errors": vr["error_count"],
                      "result": str(args.out/"result.json"),
                      "next": ("read worklist.md, write answers.json (values + sources), rerun with --commit answers.json"
                               if pending else "review result.json; rerun with --commit to finalize")}, ensure_ascii=False))
    return rc


def write_document(out_dir, folder, stem):
    doc = document_mod.build(folder)
    (out_dir/f"{stem}.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir/f"{stem}.md").write_text(document_mod.render(doc), encoding="utf-8")


def degradations_from(runtime_info, folders):
    """Honest notes whenever the run is not on the full tier: interpreter heal, poppler fallback,
    failed extraction (e.g. encrypted PDFs) and OCR gaps."""
    rows = []
    heal = runtime_info.get("self_heal") or {}
    if heal.get("action") in ("exec", "delegate", "installed"):
        rows.append({"note": f"interpreter self-heal: {heal['action']}", "detail": heal})
    for name, (pdf, folder) in folders.items():
        try:
            index = load(folder/"index.json")
        except Exception:
            continue
        if index.get("status") == "failed":
            reasons = "; ".join(e.get("reason", "")[:120] for e in index.get("errors", [])[:2])
            rows.append({"file": name, "note": f"extraction failed: {reasons or index.get('status')}"})
            continue
        if index.get("backend") == "poppler":
            rows.append({"file": name, "note": "poppler backend: word boxes without font baselines or rule "
                                               "geometry; tables/formulas degraded"})
        for problem in index.get("problems", []):
            if "OCR unavailable" in problem or "no usable text layer" in problem:
                rows.append({"file": name, "note": problem[:200]})
                break
    if not runtime_info.get("pymupdf_version"):
        rows.append({"note": f"capability tier {runtime_info.get('tier')}: no PyMuPDF in this environment"})
    return rows


def commit(args, case, task, refs, runtime_info):
    """Finalize: fold the agent's answers in, verify strictly, write the deliverables. Exit 1 on errors.
    Rebuilds from the index on disk — the PDF itself is no longer needed at this point."""
    answers = load(args.commit) if isinstance(args.commit, Path) and args.commit.is_file() else {}
    marker = args.work/"primary-index.txt"
    name = marker.read_text(encoding="utf-8").strip() if marker.is_file() else "case"
    folder = args.work/name
    if not folder.joinpath("index.json").is_file():
        folder = args.work/"case"
    index = load(folder/"index.json")
    pdf_name = index.get("source_file") or "document.pdf"
    folders = {pdf_name: (Path(pdf_name), folder)}
    previous = load(args.out/"result.json") if (args.out/"result.json").is_file() else {}
    changes = list(previous.get("changes", []))
    changes.append(f"[{time.strftime('%Y-%m-%dT%H:%M:%S')}] --commit with {len(answers)} answer key(s); "
                   "strict verification ran over every anchor")
    degradations = degradations_from(runtime_info, folders)
    result, doc, fields, pending, vr = assemble(case, task, refs, folders, [folders[pdf_name][0]],
                                                answers, runtime_info, degradations, changes)
    write_document(args.out, folder, "document")  # keep the exports in sync with the final answer
    write_json(args.out/"verification.json", vr)
    finalize(args.out, result,
             lambda r: build_report(r, doc, fields, pending, runtime_info, args.out, args.work, args.case))
    print(json.dumps({"case_id": result.get("case_id"), "status": result["status"],
                      "verify_errors": vr["error_count"], "quote_equivalence": vr["quote_equivalence"],
                      "anchored_fields": vr["anchored_fields"], "result": str(args.out/"result.json"),
                      "REPORT": str(args.out/"REPORT.md")}, ensure_ascii=False))
    return 1 if vr["errors"] else 0


if __name__ == "__main__":
    sys.exit(main() or 0)
