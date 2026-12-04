"""The output contract, recognised and answered.

Reads whatever contract shape the case ships (JSON-Schema style, a required list, a fields list,
nested properties — the platform's alias chain output_contract / output / expected_output / fields /
required_fields), fills every field it can from the parsed document with machine-checkable anchors,
and leaves the rest as a bounded worklist instead of guessing. verify() is the strict gate: a value
without a block anchor is an error, never a silent skip.
"""
import json
import re
from pathlib import Path

from textnorm import quote_match

ENVELOPE = {"case_id", "status", "status_reason", "sources", "uncertainty", "changes", "pending_human",
            "limitations", "errors", "degradations", "runtime", "artifacts", "verification", "_provenance",
            "_draft_file"}

# field-name keywords -> document channel. Matched as substrings of the normalised field name.
HINTS = [
    ("affiliations", ("affiliation", "单位", "机构")),
    ("authors", ("author", "作者")),
    ("title", ("title", "标题", "题名")),
    ("abstract", ("abstract", "摘要")),
    ("headings", ("heading", "section", "章节", "结构", "outline", "目录", "标题")),
    ("tables", ("table", "表格")),
    ("formulas", ("formula", "equation", "公式", "方程")),
    ("figures", ("figure", "caption", "题注", "图表")),
    ("references", ("reference", "bibliography", "参考文献", "引用")),
    ("margins", ("header", "footer", "页眉", "页脚", "页码", "margin")),
    ("footnotes", ("footnote", "脚注")),
    ("body", ("body", "paragraph", "正文", "全文", "reading_order", "读序", "段落", "text")),
    ("keywords", ("keyword", "关键词")),
]


def flatten_name(name):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", (name or "").lower()).strip()


def contract_fields(case):
    """Every declared field as {name, path, type, description, required}. Accepts the shapes seen on
    the platform: JSON-Schema objects (recursively), required lists, and fields lists of dicts."""
    out = []

    def walk(node, path, required):
        if isinstance(node, list):
            for x in node:
                if isinstance(x, str):
                    out.append({"name": x, "path": path+[x], "type": None, "description": "", "required": required})
                elif isinstance(x, dict) and isinstance(x.get("name"), str):
                    out.append({"name": x["name"], "path": path+[x["name"]], "type": x.get("type"),
                                "description": x.get("description", ""), "required": required})
            return
        if not isinstance(node, dict):
            return
        if isinstance(node.get("properties"), dict):
            req = set(node.get("required") or [])
            for name, spec in node["properties"].items():
                if isinstance(spec, dict) and (isinstance(spec.get("properties"), dict)
                                               and not isinstance(spec.get("type"), str)
                                               or spec.get("type") == "object"):
                    walk(spec, path+[name], name in req)
                else:
                    out.append({"name": name, "path": path+[name], "type": (spec or {}).get("type") if isinstance(spec, dict) else None,
                                "description": (spec or {}).get("description", "") if isinstance(spec, dict) else "",
                                "required": name in req})
            for name in node.get("required") or []:
                if not any(f["path"] == path+[name] for f in out):
                    out.append({"name": name, "path": path+[name], "type": None, "description": "",
                                "required": True})
        elif isinstance(node.get("required"), list):
            walk(node["required"], path, True)
            for key in ("properties", "fields", "required_fields"):
                if isinstance(node.get(key), (dict, list)) and key != "required":
                    walk(node[key], path, False)
        else:
            for key in ("fields", "required_fields"):
                if isinstance(node.get(key), (dict, list)):
                    walk(node[key], path, True)
            if not any(key in node for key in ("fields", "required_fields", "properties", "type")):
                for name in node:
                    if isinstance(name, str) and not name.startswith("$"):
                        out.append({"name": name, "path": path+[name], "type": None, "description": "",
                                    "required": True})

    for key in ("output_contract", "output", "expected_output"):
        node = case.get(key)
        if isinstance(node, (dict, list)):
            walk(node, [], True)
            break
    seen, fields = set(), []
    for f in out:
        key = tuple(f["path"])
        if key not in seen and f["name"] not in ENVELOPE:
            seen.add(key)
            fields.append(f)
    return fields


def channel_for(field):
    """(channel, target) for a field name: the document channel and, for table fields naming one
    table ('table2_rows'), the label the task means."""
    name = flatten_name(field["name"])
    for channel, keys in HINTS:
        if any(k in name for k in keys):
            label = None
            m = re.search(r"table\s*(\d+)", name)
            if channel == "tables" and m:
                label = f"Table {m.group(1)}"
            return channel, label
    return None, None


def pages_near(task, *words):
    """Pages the task text mentions on a line that also talks about these things ('the headings on
    PDF page 7' names page 7 for headings, not the pages other questions live on)."""
    pages = set()
    for line in (task or "").splitlines():
        if not re.search("|".join(words), line, re.I):
            continue
        for m in re.finditer(r"(?:PDF\s*)?pages?\s*(\d+)(?:\s*[-–]\s*(\d+))?", line, re.I):
            pages.update(range(int(m.group(1)), int(m.group(2) or m.group(1))+1))
    return pages


def fill(channel, label, doc, folder, refs, pdf_name, task=""):
    """The auto value for one field: plain contract data plus inline anchors; also its sources."""
    import evidence
    front, sections = doc["front_matter"], doc["sections"]
    sha = (evidence.document(folder).get("sha256") or "")[:10]

    def bid(n):
        return f"{sha}-p1-b{n}" if isinstance(n, int) else n

    def src(block_id, page, bbox, quote):
        return {"field": "", "file": pdf_name, "page": page, "bbox": bbox, "block_id": block_id,
                "quote": " ".join((quote or "").split())[:120] or None}

    def with_sources(value, sources):
        return value, sources

    if channel == "title":
        t = front.get("title") or {}
        if not t.get("text"):
            return None
        anchor = t.get("block") or (bid(t["blocks"][0]) if isinstance(t.get("blocks"), list) and t["blocks"] else None)
        return with_sources(t["text"], [src(anchor, 1, t.get("bbox"), t["text"])] if anchor else [])
    if channel == "authors":
        if not front.get("authors"):
            return None
        return with_sources([a["text"] for a in front["authors"]],
                            [src(bid(a.get("block", a.get("blocks"))), 1, a.get("bbox"), a["text"])
                             for a in front["authors"][:12]])
    if channel == "affiliations":
        if not front.get("affiliations"):
            return None
        return with_sources([a["text"] for a in front["affiliations"]],
                            [src(bid(a.get("block", a.get("blocks"))), 1, a.get("bbox"), a["text"])
                             for a in front["affiliations"][:12]])
    if channel == "abstract":
        a = front.get("abstract")
        if not a:
            return None
        anchor = (a.get("paragraph_blocks") or [a.get("block")])[0]
        return with_sources(a["text"], [src(anchor, a.get("page"), None, a["text"][:120])])
    if channel == "headings":
        base = [s for s in sections if not s.get("synthetic")]
        wanted_pages = pages_near(task, "heading", "section", "章节", "标题") or refs.get("pages")
        if refs.get("sections") or wanted_pages:  # the task names sections or a page: task-shaped answer
            rows = []
            for s in base:
                if not s.get("number"):
                    continue
                if wanted_pages and s.get("page") not in wanted_pages:
                    continue
                if refs.get("sections") and not any(re.sub(r"[\s_]+", "", r.lower()).startswith(
                        re.sub(r"[\s_]+", "", (s.get("number") or "").lower())) for r in refs["sections"]):
                    continue
                words = ""
                for it in s["items"]:
                    if it["type"] == "paragraph" and it.get("text"):
                        words = " ".join(it["text"].split()[:6])
                        break
                rows.append({"number": s["number"], "title": s["title"], "page": s["page"],
                             "next_paragraph_first_6_words": words, "block_id": s["block"]})
        else:
            rows = [{"number": s["number"], "title": s["title"], "level": s["level"], "page": s["page"],
                     "block_id": s["block"]} for s in base]
        if not rows:
            return None
        # a title can span several blocks; the quote check needs text of the anchored block, so no quote here
        return with_sources(rows, [src(s["block"], s["page"], None, None) for s in base[:30]])
    if channel == "tables":
        wanted = (label or "").lower()
        if wanted:  # the task names one table: row-keyed values it can quote field-by-field
            item = next((it for s in sections for it in s["items"] if it["type"] == "table"
                         and flatten_name(it.get("label")) == flatten_name(wanted)), None)
            if not item:
                return None
            import evidence
            index = evidence.document(folder)
            sha = (index.get("sha256") or "")[:10]
            grid, cell_sources = {}, []
            for key_name, cell in item["cells"].items():  # keys are the grid position: r<row>c<col>
                name = cell.get("row_header")
                if name in (None, ""):
                    continue
                name = re.sub(r"[{}^]|_(?=[A-Za-z])", "", name)  # printed subscripts: BERT_{BASE} -> BERTBASE
                path = cell.get("header_path") or []
                col = f"{path[-2].lower()}_{path[-1].lower()}" if len(path) > 1 else (path[0].lower() if path else "value")
                grid.setdefault(name, {})[col] = cell.get("text")
                pos = re.match(r"r(\d+)c(\d+)", key_name)
                if len(cell_sources) < 40 and pos and (cell.get("text") or "").strip() and col != "system":
                    cell_id = f"{item['block_ids'][0]}#{pos.group(1)},{pos.group(2)}"
                    cell_sources.append(src(cell_id, item["page"], cell.get("bbox"), cell.get("text")))
            return with_sources(grid, [src(item["block_ids"][0], item["page"], item["bbox"], None)] + cell_sources)
        rows, sources = [], []
        for s in sections:
            for it in s["items"]:
                if it["type"] != "table":
                    continue
                row = {"label": it["label"], "page": it["page"], "rows": it["rows"], "cols": it["cols"],
                       "header_rows": it.get("header_rows"), "block_id": it["block_ids"][0]}
                row["cells"] = it["cells"]  # no specific table named: every grid in full
                rows.append(row)
                sources.append(src(it["block_ids"][0], it["page"], it["bbox"], None))
        return with_sources(rows, sources) if rows else None
    if channel == "formulas":
        rows = [{"number": it.get("number"), "linear": it.get("linear") or it["text"], "page": it["page"],
                 "block_id": it["block_ids"][0]} for s in sections for it in s["items"] if it["type"] == "formula"]
        if not rows:
            return None
        rows = [r for r in rows if refs.get("equations") and str(r["number"]) in refs["equations"]] or \
               ([r for r in rows if r["number"]] or rows)
        # linear form is a normalisation, not the block's raw text: anchor without a quote
        return with_sources(rows, [src(r["block_id"], r["page"], None, None) for r in rows[:20]])
    if channel == "figures":
        rows = [{"label": it["label"], "text": it["text"], "page": it["page"], "block_id": it["block_ids"][0]}
                for s in sections for it in s["items"] if it["type"] == "caption" and it.get("label", "").startswith(("Figure", "图"))]
        if not rows:
            return None
        named = [f for f in refs.get("figures", []) if any(flatten_name(f) == flatten_name(r["label"]) for r in rows)]
        if len(named) == 1:  # the task asks for one figure: page + caption, ready to quote
            r = next(r for r in rows if flatten_name(r["label"]) == flatten_name(named[0]))
            return with_sources({"page": r["page"], "caption": r["text"]},
                                [src(r["block_id"], r["page"], None, r["text"])])
        return with_sources(rows, [src(r["block_ids"][0], r["page"], None, r["text"]) for r in rows[:20]])
    if channel == "references":
        if not doc["references"]:
            return None
        rows = [{"number": r.get("number"), "text": r["text"], "page": r["page"], "block_id": r["block_ids"][0]}
                for r in doc["references"]]
        # entries can span blocks; the entry text lives in the rows, the anchor needs no quote
        return with_sources(rows, [src(r["block_ids"][0], r["page"], None, None) for r in doc["references"][:40]])
    if channel == "body":
        rows, sources = [], []
        for s in sections:
            if s.get("synthetic"):
                continue
            paras = [it for it in s["items"] if it["type"] == "paragraph" and it.get("text")]
            if not paras:
                continue
            rows.append({"section": f"{s['number']} {s['title']}".strip(),
                         "text": " ".join(p["text"] for p in paras),
                         "block_ids": [bid for p in paras for bid in p["block_ids"]]})
            # a merged paragraph can span blocks, so no quote: the anchors speak for themselves
            first = paras[0]
            sources.append(src(first["block_ids"][0], first["page"], first["bbox"], None))
        if not rows:
            return None
        return with_sources(rows, sources[:40])
    if channel == "margins":
        rows = [{"page": m["page"], "printed": m.get("printed"), "header": m.get("header")}
                for m in (evidence.document(folder).get("page_numbers") or [])]
        marks = [m for m in doc["margins"] if m["which"] == "page_number"] or doc["margins"]
        return with_sources(rows, [src(m["block_ids"][0], m["page"], m["bbox"], m["text"]) for m in marks[:5]]) \
            if rows else None
    if channel == "footnotes":
        if not doc["footnotes"]:
            return None
        return with_sources([{"page": f["page"], "text": f["text"][:300], "block_id": f["block_ids"][0]}
                             for f in doc["footnotes"]],
                            [src(f["block_ids"][0], f["page"], None, f["text"]) for f in doc["footnotes"][:20]])
    return None


def keyword_blocks(name, doc, task, limit=5):
    """Top document items by keyword overlap with the field name and the task text — the worklist's
    pre-fetched evidence, so the agent starts from candidates, not from zero."""
    import evidence
    words = {w for w in re.findall(r"[a-zA-Z]{3,}|[0-9]+(?:\.[0-9]+)?|[\u4e00-\u9fff]{2,}", name + " " + (task or ""))}
    words -= {"the", "and", "for", "with", "from", "that", "this", "which", "what", "list", "all", "value",
              "values", "field", "fields", "answer", "results", "result", "following", "paper", "task",
              "provide", "extract", "each", "into", "have", "has"}
    scored = []
    for s in doc["sections"]:
        for it in s["items"]:
            text = it.get("text") or (it.get("linear") or "")
            if not text:
                continue
            hit = sum(1 for w in words if w.lower() in text.lower())
            if hit:
                scored.append((hit, it, s))
    scored.sort(key=lambda x: -x[0])
    out = []
    for hit, it, s in scored[:limit]:
        quote = " ".join((it.get("text") or it.get("linear") or "").split())[:110]
        out.append({"section": f"{s['number']} {s['title']}".strip(), "type": it["type"], "page": it["page"],
                    "block_id": it["block_ids"][0], "bbox": it["bbox"], "quote": quote, "keyword_hits": hit})
    return out


def build_worklist(pending, doc, task, index_dir, budget=6000):
    """worklist.md for the fields no channel matched: what the field wants, why it is pending, the
    best candidate blocks, and the exact commands to drill down. Bounded to `budget` bytes."""
    lines = [f"# Worklist — {len(pending)} field(s) not auto-fillable", "",
             "These contract fields need a judgement the parser cannot make. For each: verify against the",
             "candidate blocks (or find better ones), then put the value + evidence into answers.json and run",
             "the commit step. Do not leave a field empty without writing it into `uncertainty`.", ""]
    failed = (doc.get("meta") or {}).get("index_status") == "failed"
    for f in pending:
        lines += [f"## {f['name']}" + (f" ({f['type']})" if f.get("type") else ""),
                  f"description: {f['description']}" if f.get("description") else "no description in the contract",
                  "why pending: " + ("extraction failed — the PDF could not be read (see result.json degradations); "
                                     "nothing can be anchored" if failed else "no document channel matches the field name")]
        for c in keyword_blocks(f["name"], doc, task):
            lines.append(f"- p{c['page']} `{c['block_id']}` [{c['type']} in {c['section']}] "
                         f"keywords={c['keyword_hits']} “{c['quote']}”")
        lines.append(f"- search wider: python -B evidence.py find {index_dir} '<regex>'   "
                     f"single block: python -B evidence.py block {index_dir} <block_id>")
        lines.append("")
    text = "\n".join(lines)
    if len(text.encode("utf-8")) > budget:
        text = text[:budget-40] + "\n\n…(worklist truncated to its byte budget; use evidence.py find)"
    return text


def verify(result, case, folders):
    """Strict verification of result.json against the contract and the index. Returns the report dict.

    Unlike the old evidence check, an anchored-looking object is not required — every contract field
    that carries a value must carry at least one resolvable anchor, or it is an error. Quotes are
    matched with ligature/dehyphenation tolerance."""
    import math
    from evidence import block_text, detail, document, page_of
    errors, equivalences = [], {"exact": 0, "ligature": 0, "dehyphenated": 0}
    if result.get("case_id") != case.get("case_id"):
        errors.append("case_id missing or differs from the input")
    fields = contract_fields(case)
    for f in fields:
        node = result
        missing = False
        for key in f["path"]:
            if not isinstance(node, dict) or key not in node:
                missing = True
                break
            node = node[key]
        if missing:
            if f["required"]:
                errors.append(f"missing required field: {f['name']}")
            continue
        if node in (None, "", [], {}):
            if f["required"] and not any(u.get("field") == f["name"] for u in result.get("uncertainty", [])) \
                    and not any(p.get("field") == f["name"] for p in result.get("pending_human", [])):
                errors.append(f"required field empty and not explained in uncertainty/pending_human: {f['name']}")
            continue
    anchors, texts = {}, {}
    for folder in folders:
        for rec in document(folder)["pages"]:
            page = page_of(folder, rec["page"])
            page_tables = detail(folder, rec["page"], "tables").get("tables", {})
            for b in page["blocks"]:
                anchors[b["id"]] = (folder, page, b)
                texts[b["id"]] = block_text(b, folder, rec["page"])
                for cell in page_tables.get(str(b["n"]), {}).get("cells", []):
                    anchors[f"{b['id']}#{cell['row']},{cell['col']}"] = (folder, page, cell)
                    texts[f"{b['id']}#{cell['row']},{cell['col']}"] = cell["text"]

    def inspect(obj, path):
        if isinstance(obj, list):
            for v in obj:
                inspect(v, path)
            return
        if not isinstance(obj, dict):
            return
        anchor = obj.get("block_id")
        if isinstance(anchor, str):
            if anchor not in anchors:
                errors.append(f"unknown block_id: {anchor} ({path})")
            else:
                folder, page, b = anchors[anchor]
                if obj.get("page") is not None and obj["page"] != page["page"]:
                    errors.append(f"wrong page: {anchor} ({path})")
                bbox = obj.get("bbox")
                if bbox is not None:
                    if not (isinstance(bbox, list) and len(bbox) == 4 and all(isinstance(x, (int, float)) and math.isfinite(x) for x in bbox)
                            and -.1 <= bbox[0] < bbox[2] <= page["width"]+.1 and -.1 <= bbox[1] < bbox[3] <= page["height"]+.1
                            and max(bbox[0], b["bbox"][0]) < min(bbox[2], b["bbox"][2])
                            and max(bbox[1], b["bbox"][1]) < min(bbox[3], b["bbox"][3])):
                        errors.append(f"invalid/disjoint bbox: {anchor} ({path})")
                quote = obj.get("quote")
                if quote and isinstance(quote, str):
                    how = quote_match(quote, texts.get(anchor, ""))
                    if how:
                        equivalences[how] += 1
                    else:
                        errors.append(f"quote not found in indexed text: {anchor} ({path})")
        elif anchor is not None:
            errors.append(f"block_id must be a string: {anchor!r} ({path})")
        for k, v in obj.items():
            if k not in ("block_ids",):
                inspect(v, f"{path}.{k}" if path else k)

    inspect(result, "")
    filled = [f["name"] for f in fields
              if any(s.get("field", "").startswith(f["name"]) for s in result.get("sources", []))]
    for f in fields:
        if f["name"] in ENVELOPE:
            continue
        node = result
        for key in f["path"]:
            node = node.get(key) if isinstance(node, dict) else None
        if node not in (None, "", [], {}) and f["name"] not in filled:
            errors.append(f"field carries a value but no source anchor: {f['name']}")
    return {"errors": errors[:80], "error_count": len(errors), "quote_equivalence": equivalences,
            "anchored_fields": len(filled), "contract_fields": len(fields)}


def envelope(case, doc, fields, answers, runtime_info, degradations, auto_values, source_list,
             changes, verify_report=None):
    """The full result object: contract fields first, then the honest bookkeeping around them."""
    result = {"case_id": case.get("case_id")}
    for f in fields:
        node = result
        for key in f["path"][:-1]:
            node = node.setdefault(key, {})
        node[f["path"][-1]] = answers.get(f["name"], auto_values.get(f["name"]))
    provenance = {f["name"]: ("agent" if f["name"] in answers else
                              ("auto" if f["name"] in auto_values else "pending")) for f in fields}
    unexplained = [f["name"] for f in fields if provenance[f["name"]] == "pending"]
    result["_provenance"] = provenance
    result["sources"] = source_list
    result["uncertainty"] = answers.get("uncertainty", [])
    result["pending_human"] = [{"field": name} for name in unexplained] + answers.get("pending_human", [])
    result["changes"] = changes
    result["limitations"] = [{"note": "front matter, headings and captions are heuristics; each item carries its block for verification"},
                             {"note": f"coverage self-check: {doc['coverage']['chars']['unassigned']} unassigned characters of "
                                      f"{doc['coverage']['chars']['total']} extracted (listed in document.json)"}]
    result["errors"] = []
    result["degradations"] = degradations
    result["runtime"] = runtime_info
    result["artifacts"] = []
    ok = bool(verify_report and not verify_report["errors"])
    result["status"] = "success" if (ok and not unexplained and fields) else "partial"
    result["status_reason"] = ("all contract fields filled and machine-verified" if result["status"] == "success"
                               else f"{len(unexplained)} field(s) pending (worklist.md); "
                                    f"{len(auto_values)} auto-filled and anchored"
                                    + ("" if ok else f"; verification reported {verify_report['error_count']} error(s)" if verify_report else ""))
    return result
