"""Whole-document structured export: document.json + document.md from a page index.

The index (read_pdf.py) is page- and block-granular; this module assembles it into one document
object — sections carrying their paragraphs, tables, formulas and captions in reading order,
per-entry references, footnotes, margins — with an anchor (page, bbox, block ids) on every item,
and a coverage self-check that accounts for every extracted character so nothing silently drops
between channels. Nothing is re-derived from the PDF: this is pure assembly over the index.
"""
import argparse
import json
import re
import sys
from pathlib import Path

import evidence
from evidence import detail, page_of
from layout import caption_label
from textnorm import expand

REF_ENTRY = re.compile(r"^\s*(?:\[(\d{1,3})\]|(\d{1,3})\.)\s*")
ENDS_SENTENCE = re.compile(r"[.!?。！？；;：:\)\]”」]\s*$")
LOW_START = re.compile(r"[a-z0-9(“\"'$\u00df-\u024f\u4e00-\u9fff]")
BLOCK_ID = re.compile(r"[0-9a-f]+-p(\d+)-b(\d+)$")
REGION_KINDS = ("image_region", "figure_region")


def flow_text(folder, page, block):
    """Reading text of a block: the index's dehyphenated flow when it exists, expanded text otherwise."""
    shown = next((s for s in detail(folder, page, "spans").get("blocks", []) if s.get("n") == block["n"]), None)
    if shown and shown.get("text_flow"):
        return shown["text_flow"]
    return expand(block.get("text") if "text" in block else "\n".join(l["text"] for l in block.get("lines", [])))


def flat_blocks(folder, index):
    """Every block of every indexed page in reading order ((page, n) is the assembly order)."""
    out = []
    for rec in index["pages"]:
        page = page_of(folder, rec["page"])
        if page:
            out.extend((rec["page"], b) for b in page["blocks"])
    return out


def where(block_id):
    """(page, block n) for a block id like abc123-p7-b12."""
    m = BLOCK_ID.match(block_id or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def table_payload(folder, page, block):
    """Cells, header paths and the grid for one table block (candidates stay candidates)."""
    info = detail(folder, page, "tables").get("tables", {}).get(str(block["n"]), {})
    cells = {}
    for c in info.get("cells", []):
        cells[f"r{c['row']}c{c['col']}"] = {k: c.get(k) for k in
                                            ("text", "value", "unit", "row_header", "header_path", "col_span", "bbox")}
    return {"type": "table", "label": block.get("label", ""), "kind": block["kind"], "rows": block.get("rows"),
            "cols": block.get("cols"), "header_rows": block.get("header_rows"), "cells": cells,
            "bbox": block["bbox"], "block_ids": [block["id"]], "page": page, "pages": [page],
            "source": info.get("source", ""), "chars": sum(len(c.get("text") or "") for c in cells.values())}


def md_table(payload):
    """Markdown grid; merged cells (col_span) need HTML, the rest stays a pipe table."""
    if any(c.get("col_span") and c["col_span"] > 1 for c in payload["cells"].values()):
        cols = payload["cols"] or 1
        rows = sorted({int(k[1:k.index("c")]) for k in payload["cells"]})
        head = "".join("<th>c%d</th>" % c for c in range(1, cols+1))
        body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % (payload["cells"].get("r%dc%d" % (r, c)) or {}).get("text", "")
                                               for c in range(1, cols+1)) for r in rows)
        return "<table><tr>%s</tr>%s</table>" % (head, body)
    grid = []
    for key in sorted(payload["cells"], key=lambda k: (int(k[1:k.index("c")]), int(k[k.index("c")+1:]))):
        r, c = int(key[1:key.index("c")]), int(key[key.index("c")+1:])
        while len(grid) < r:
            grid.append([])
        while len(grid[r-1]) < c:
            grid[r-1].append("")
        grid[r-1][c-1] = (payload["cells"][key].get("text") or "").replace("|", "\\|")
    if not grid:
        return "(empty table)"
    return "\n".join(["| " + " | ".join(grid[0]) + " |", "|" + "---|"*len(grid[0])] +
                     ["| " + " | ".join(row) + " |" for row in grid[1:]])


def continues(prev, nxt):
    """A paragraph continues: the previous one has no sentence end, the next opens lowercase/CJK."""
    return bool(prev.get("text")) and bool(nxt.get("text")) and not ENDS_SENTENCE.search(prev["text"][-3:]) \
        and bool(LOW_START.match(nxt["text"]))


def merge_in_place(items):
    """Join cross-column and cross-page paragraph continuations in reading order; merges carry the flag."""
    out = []
    for item in items:
        if item["type"] == "paragraph" and out and out[-1]["type"] == "paragraph" and continues(out[-1], item):
            prev = out[-1]
            out[-1] = {"type": "paragraph", "text": prev["text"]+" "+item["text"],
                       "block_ids": prev["block_ids"]+item["block_ids"], "page": prev["page"],
                       "pages": sorted(set(prev["pages"]) | set(item["pages"])),
                       "bbox": [round(v, 1) for v in (min(prev["bbox"][0], item["bbox"][0]), min(prev["bbox"][1], item["bbox"][1]),
                                                      max(prev["bbox"][2], item["bbox"][2]), max(prev["bbox"][3], item["bbox"][3]))],
                       "merge": "heuristic"}
            out[-1]["chars"] = len(out[-1]["text"])
        else:
            out.append(item)
    return out


def route_block(folder, page, block):
    """One document item per block, typed by its channel; None for pure layout regions."""
    kind = block["kind"]
    if kind == "equation_number":
        text = (block.get("text") or "").strip()
        return {"type": "equation_number", "text": text, "block_ids": [block["id"]], "page": page,
                "pages": [page], "bbox": block["bbox"], "chars": len(text)}
    if kind == "formula":
        text = flow_text(folder, page, block)
        item = {"type": "formula", "text": text, "linear": block.get("linear") or block.get("text_linear") or text,
                "block_ids": [block["id"]], "page": page, "pages": [page], "bbox": block["bbox"], "chars": len(text)}
        for key in ("number", "linear_quality"):
            if block.get(key):
                item[key] = block[key]
        return item
    if kind in ("caption", "figure_text", "panel_label"):
        text = flow_text(folder, page, block)
        return {"type": "caption", "text": text, "label": block.get("label") or caption_label(text.split("\n")[0]) or "",
                "caption_kind": kind, "block_ids": [block["id"]], "page": page, "pages": [page],
                "bbox": block["bbox"], "chars": len(text)}
    if kind == "footnote":
        text = flow_text(folder, page, block)
        return {"type": "footnote", "text": text, "block_ids": [block["id"]], "page": page, "pages": [page],
                "bbox": block["bbox"], "chars": len(text)}
    if kind in ("running_header", "running_footer", "page_number"):
        text = expand(block.get("text") or (block["lines"][0]["text"] if block.get("lines") else "")).strip()
        return {"type": "margins", "which": kind.replace("running_", ""), "text": text,
                "block_ids": [block["id"]], "page": page, "pages": [page], "bbox": block["bbox"], "chars": len(text)}
    if kind in ("table", "table_candidate"):
        item = table_payload(folder, page, block)
        if kind == "table_candidate":
            item["note"] = "candidate: image or whitespace grid, not vector rules"
        return item
    if kind == "text":
        text = flow_text(folder, page, block)
        return {"type": "paragraph", "text": text, "block_ids": [block["id"]], "page": page, "pages": [page],
                "bbox": block["bbox"], "chars": len(text)}
    return None  # image_region / figure_region / needs_ocr / rotated_text / native_text_unverified / heading


def split_references(folder, flat, ref):
    """Per-entry reference list. Numbered styles ([n] or n.) split at their markers; author-year styles
    (ACL and friends) have one entry per paragraph block — splitting those by line would shred them."""
    if not ref or not ref.get("block"):
        return []
    try:
        i = next(i for i, f in enumerate(flat) if f[1]["id"] == ref["block"])
    except StopIteration:
        return []
    blocks = []
    for page, b in flat[i+1:]:
        if b["kind"] in ("heading", "heading_candidate"):
            break
        if b["kind"] == "text":
            blocks.append((page, b))
    numbered = any(REF_ENTRY.match(line) for _, b in blocks
                   for line in ([l["text"] for l in b.get("lines", [])] or [b.get("text", "")]))
    entries = []
    if numbered:
        current = None
        for page, b in blocks:
            lines = [l["text"] for l in b.get("lines", [])] or [b.get("text", "")]
            for line in lines:
                m = REF_ENTRY.match(line)
                if m:
                    current = {"number": int(m.group(1) or m.group(2)), "text": line[m.end():].strip(),
                               "page": page, "pages": [page], "block_ids": [b["id"]]}
                    entries.append(current)
                elif current is not None:
                    current["text"] += " " + line.strip()
                    current["pages"] = sorted(set(current["pages"]) | {page})
                    if b["id"] not in current["block_ids"]:
                        current["block_ids"].append(b["id"])
                elif line.strip():
                    entries.append({"number": None, "text": line.strip(), "page": page,
                                    "pages": [page], "block_ids": [b["id"]]})
    else:
        left = blocks[0][1]["bbox"][0] if blocks else 0
        for page, b in blocks:
            text = flow_text(folder, page, b)
            if not text.strip():
                continue
            if entries and b["bbox"][0] - left > 3:  # indented continuation line of the previous entry
                prev = entries[-1]
                prev["text"] += " " + text.strip()
                prev["pages"] = sorted(set(prev["pages"]) | {page})
                if b["id"] not in prev["block_ids"]:
                    prev["block_ids"].append(b["id"])
            else:
                entries.append({"number": None, "text": text.strip(), "page": page, "pages": [page],
                                "block_ids": [b["id"]]})
    for e in entries:
        e["text"] = " ".join(e["text"].split())
        e["chars"] = len(e["text"])
        e["quote"] = e["text"][:100]
    return entries


def anomalies(folder, index):
    """Everything the extraction flagged: fatal errors, page issues, unreadable regions."""
    out = [{"page": e.get("page"), "issue": e.get("reason", str(e))} for e in index.get("errors", [])]
    for rec in index["pages"]:
        page = page_of(folder, rec["page"])
        if not page:
            continue
        for b in page["blocks"]:
            if b["kind"] in ("needs_ocr", "rotated_text", "native_text_unverified"):
                out.append({"page": rec["page"], "block_id": b["id"], "kind": b["kind"], "bbox": b["bbox"],
                            "text": (b.get("text") or "")[:120]})
    return out


_BUILD_CACHE = {}


def build(folder, index=None):
    """The whole document as one object: every block lands in exactly one channel, or is listed."""
    folder = Path(folder)
    key = str(folder)
    if key in _BUILD_CACHE and index is None:
        return _BUILD_CACHE[key]
    index = index or evidence.document(folder)
    outline = index.get("outline") or {}
    flat = flat_blocks(folder, index)
    doc = {"meta": {"source_file": index.get("source_file"), "sha256": index.get("sha256"),
                    "pages": index.get("page_count"), "backend": index.get("backend"),
                    "index_status": index.get("status"), "body_size": outline.get("body_size")},
           "sections": [], "references": [], "footnotes": [], "margins": [], "anomalies": anomalies(folder, index)}
    unassigned, regions, title_chars = [], 0, 0
    front = outline.get("title") or {}
    front_ids = {f"{index.get('sha256', '')[:10]}-p1-b{n}" for n in front.get("block_ids", [])}
    starts = [(where(s["block"]), s) for s in outline.get("sections") or [] if where(s["block"])]
    starts = [(p, s) for p, s in starts if p]
    if starts:
        bounds = [((0, 0), starts[0][0])] + [(starts[i][0], starts[i+1][0]) for i in range(len(starts)-1)] \
            + [(starts[-1][0], (10**9, 10**9))]
    else:  # no heading survived validation: the whole document is one untitled section
        bounds = [((0, 0), (10**9, 10**9))]
    heads = [None] + [s for _, s in starts]
    for (lo, hi), s in zip(bounds, heads):
        items = []
        for page, b in flat:
            if not lo < (page, b["n"]) < hi:
                continue
            if b["kind"] in ("running_header", "running_footer", "page_number"):
                doc["margins"].append(route_block(folder, page, b))
                continue
            if b["kind"] == "footnote":
                doc["footnotes"].append(route_block(folder, page, b))
                continue
            if b["kind"] in ("heading", "heading_candidate"):
                title_chars += len(b.get("text") or " ".join(l.get("text", "") for l in b.get("lines", [])))
                continue  # a dedicated heading block opens the section itself; its text is the heading channel
            if s is None and b["id"] in front_ids:
                continue  # title/author/affiliation lines: already the front_matter channel
            item = route_block(folder, page, b)
            if item is None:
                if b["kind"] in REGION_KINDS:
                    regions += 1
                elif b.get("text") or b.get("lines"):
                    unassigned.append({"page": page, "block_id": b["id"], "kind": b["kind"],
                                       "text": (b.get("text") or " ".join(l.get("text", "") for l in b.get("lines", [])))[:60],
                                       "chars": len(b.get("text") or " ".join(l.get("text", "") for l in b.get("lines", [])))})
                continue
            if item["type"] == "equation_number" and items and items[-1]["type"] == "formula" \
                    and not items[-1].get("number"):
                items[-1]["number"] = item["text"].strip("()")
                continue
            items.append(item)
        items = merge_in_place(items)
        if s is None:
            if not any(it["type"] in ("paragraph", "table", "formula", "caption") for it in items):
                continue  # nothing readable before the first heading (margins/footnotes already moved out)
            section = {"number": "", "title": "(before the first heading)", "level": 0,
                       "page": items[0]["page"], "pages": sorted({p for it in items for p in it["pages"]}),
                       "block": items[0]["block_ids"][0], "items": items, "synthetic": True}
        else:
            section = {"number": s.get("number", ""), "title": s.get("title", ""), "level": s.get("level", 1),
                       "page": s.get("page"), "pages": s.get("pages", []), "block": s["block"], "items": items}
        doc["sections"].append(section)
    front = outline.get("title") or {}
    abstract = outline.get("abstract") or {}
    doc["front_matter"] = {"title": front.get("title"), "authors": front.get("authors", []),
                           "affiliations": front.get("affiliations", []),
                           "undetermined": front.get("undetermined", []),
                           "confidence": front.get("confidence", "heuristic"),
                           "abstract": ({"text": " ".join(" ".join(p["text"] for p in abstract.get("paragraphs", [])).split()),
                                         "page": abstract.get("page"), "block": abstract.get("block"),
                                         "paragraph_blocks": [p["block"] for p in abstract.get("paragraphs", [])][:8]}
                                        if abstract else None)}
    doc["references"] = split_references(folder, flat, outline.get("references"))
    chars = {"paragraph": 0, "table": 0, "caption": 0, "formula": 0, "footnote": 0, "margins": 0,
             "references": 0, "heading": sum(len(s.get("title", "")) for s in doc["sections"]) + title_chars,
             "front_matter": len((front.get("title") or {}).get("text", "")) + sum(len(a["text"]) for a in front.get("authors", []))
             + sum(len(a["text"]) for a in front.get("affiliations", []))
             + len(doc["front_matter"]["abstract"]["text"] if doc["front_matter"]["abstract"] else ""),
             "unassigned": sum(u.get("chars", 0) for u in unassigned)}
    for s in doc["sections"]:
        for it in s["items"]:
            chars[it["type"]] = chars.get(it["type"], 0) + it.get("chars", 0)
    chars["footnote"] = sum(f["chars"] for f in doc["footnotes"])
    chars["margins"] = sum(m["chars"] for m in doc["margins"])
    chars["references"] = sum(r.get("chars", 0) for r in doc["references"])
    chars["total"] = sum(chars.values())
    doc["coverage"] = {"chars": chars, "regions_without_text": regions, "unassigned_count": len(unassigned),
                       "unassigned": unassigned[:100],
                       "note": "channels partition the extracted characters; unassigned lines are listed, never dropped silently"}
    if index is not None or len(_BUILD_CACHE) < 4:
        _BUILD_CACHE[key] = doc
    return doc


def render(doc):
    """The readable twin of document.json: the whole document in reading order, anchors omitted."""
    front = doc["front_matter"]
    out = [f"# {front['title']['text'] if front.get('title') else '(title not detected / 未检出标题)'}", ""]
    if front.get("authors"):
        out.append(" ".join(a["text"] for a in front["authors"]) + "\n")
    if front.get("affiliations"):
        out.extend(a["text"] for a in front["affiliations"])
        out.append("")
    abstract_is_section = any((s.get("title") or "").strip().lower().startswith(("abstract", "摘要"))
                              for s in doc["sections"])
    if front.get("abstract") and not abstract_is_section:
        out += ["## Abstract", front["abstract"]["text"], ""]
    for s in doc["sections"]:
        if not s.get("synthetic"):
            out.append("#"*(min(s.get("level") or 1, 4)+1) + " " + f"{s['number']} {s['title']}".strip())
            out.append("")
        for it in s["items"]:
            if it["type"] == "equation_number":
                continue  # attached to its formula when adjacent; a stray number is not document prose
            if it["type"] == "paragraph":
                out += [it["text"], ""]
            elif it["type"] == "table":
                out += [f"**{it.get('label') or 'Table'}** (p{it['page']})", md_table(it), ""]
            elif it["type"] == "formula":
                out += ["```", (it.get("linear") or it["text"]) + (f" ({it['number']})" if it.get("number") else ""), "```", ""]
            elif it["type"] == "caption":
                label, text = it.get("label") or "", it["text"]
                if label and text.startswith(label):
                    text = text[len(label):].lstrip(" :：")
                out += [f"*{(' ' + text) if label else text}*".strip(), ""]
    if doc["footnotes"]:
        out += ["## Footnotes", ""]
        out += [f"- p{f['page']}: {f['text']}" for f in doc["footnotes"]] + [""]
    if doc["references"]:
        out += ["## References", ""]
        out += [(f"{r['number']}. " if r.get("number") else "- ") + r["text"] for r in doc["references"]]
        out.append("")
    if doc["margins"]:
        seen = {}
        for m in doc["margins"]:
            seen.setdefault((m["which"], m["text"]), []).append(m["page"])
        out += ["## Running headers / footers", "", "| pages | kind | text |", "|---|---|---|"]
        out += [f"| {','.join(str(p) for p in pages)} | {which} | {text[:60]} |"
                for (which, text), pages in seen.items()] + [""]
    cov = doc["coverage"]["chars"]
    out += ["## Coverage self-check", "",
            f"extracted characters: {cov['total']}; unassigned: {cov['unassigned']} "
            f"({cov['unassigned']/max(1, cov['total'])*100:.1f}%); channels: " +
            ", ".join(f"{k} {v}" for k, v in sorted(cov.items()) if k not in ("total", "unassigned") and v)]
    if doc["anomalies"]:
        out += ["", f"extraction anomalies: {len(doc['anomalies'])} (needs_ocr / rotated / errors — see document.json)"]
    return "\n".join(out)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("index", type=Path, help="index directory built by read_pdf.py")
    p.add_argument("--out", type=Path, default=Path("/app/output"), help="where document.json/document.md go")
    args = p.parse_args()
    doc = build(args.index)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out/"document.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    (args.out/"document.md").write_text(render(doc), encoding="utf-8")
    cov = doc["coverage"]["chars"]
    print(json.dumps({"sections": len(doc["sections"]),
                      "paragraph_chars": cov["paragraph"], "table_chars": cov["table"],
                      "references": len(doc["references"]), "footnotes": len(doc["footnotes"]),
                      "tables": sum(1 for s in doc["sections"] for it in s["items"] if it["type"] == "table"),
                      "anomalies": len(doc["anomalies"]), "coverage_unassigned_chars": cov["unassigned"],
                      "coverage_total_chars": cov["total"],
                      "document_json_bytes": (args.out/"document.json").stat().st_size,
                      "document_md_bytes": (args.out/"document.md").stat().st_size}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
