"""Document-level structure from the page blocks: front matter, section tree, captions and references.

Everything here is heuristic and is reported as such: each item carries the block it came from so that an
agent can verify it against the page. Nothing is inferred that is not printed."""
import re
from collections import Counter

from layout import NUMBERED, caption_label
from textnorm import expand

LETTERED = re.compile(r"^([A-Z])(\.\d+)*\.?\s+\S")
BACK = re.compile(r"^(references|bibliography|acknowledg(?:e)?ments?|appendix|supplementary.*|参考文献|致谢)$", re.I)
REF_HEAD = re.compile(r"^(references|bibliography|参考文献)\s*$", re.I)
ABSTRACT_HEAD = re.compile(r"^(abstract|摘要)\s*$", re.I)
AFFILIATION = re.compile(r"university|institut|department|laborator|corporation|college|school|cent[ae]r|academy|hospital|foundation|company|gmbh|inc\.|ltd|research|@|大学|学院|研究所|研究院|实验室|科学院|公司|中心|医院", re.I)
NAME = re.compile(r"^[A-Z][A-Za-z'\-\u00c0-\u024f\.]+(?:\s+[A-Z][A-Za-z'\-\u00c0-\u024f\.]+){1,3}$")
CJK_NAME = re.compile(r"^[\u4e00-\u9fff]{2,4}([,，、]\s*[\u4e00-\u9fff]{2,4})+")
WORDS = re.compile(r"[\w'\-]+|[^\w\s]", re.U)
MARK = re.compile(r"[*∗†‡§¶\d]+")


def text_of(block):
    return block.get("text") if "text" in block else "\n".join(line["text"] for line in block.get("lines", []))


def first_words(text, n=6):
    text = expand(text.replace("-\n", ""))
    if re.search(r"[\u4e00-\u9fff]{6,}", text):
        return "".join(re.findall(r"[\u4e00-\u9fff]+|[A-Za-z0-9]+", text))[:n*2]
    return " ".join(WORDS.findall(text)[:n])


def name_line(t):
    """'Jacob Devlin, Ming-Wei Chang and Kenton Lee' (markers and digits ignored): every piece is a name."""
    pieces = [x.strip() for x in re.split(r",|;|&|\band\b", MARK.sub("", t)) if x.strip()]
    return bool(pieces) and all(NAME.match(piece) for piece in pieces)


def run_in(record, block):
    """A paragraph that opens with a bold phrase followed by regular text on the same line: the phrase is a
    run-in heading ('Model Architecture.'). A bold word alone (an author name) is not."""
    detail = next((s for s in record["spans"]["blocks"] if s["n"] == block["n"]), None)
    if not detail or not detail["lines"] or not detail["lines"][0]["spans"]:
        return None
    spans = detail["lines"][0]["spans"]
    is_bold = lambda s: bool(s["text"].strip()) and s["flags"] & 16 and not s["flags"] & 2
    bold = []
    for s in spans:
        if not s["text"].strip():
            bold.append(s["text"])
            continue
        if is_bold(s):
            bold.append(s["text"])
        else:
            break
    phrase, rest = "", "".join(s["text"] for s in spans[len(bold):]).strip()
    for piece in bold:
        if phrase and not phrase.endswith((" ", "-")) and not piece.startswith(" "):
            phrase += " "
        phrase += piece
    phrase = phrase.strip()
    if (rest and 3 <= len(phrase) <= 60 and len(rest) >= 10 and re.search(r"[A-Za-z\u4e00-\u9fff]", phrase)
            and not phrase.endswith((";", ",")) and "=" not in phrase and phrase.count(" ") <= 8):
        return phrase.rstrip(".:：").strip()
    return None


def heading_number(title):
    """(number, depth) for '4.3 SQuAD v2.0' -> ('4.3', 2); 'A.1 Details' -> ('A.1', 2); else None.

    A trailing period is kept out of the number: appendix headings are printed with one
    ("B.1 Detailed Descriptions for the GLUE Benchmark Experiments.")."""
    t = title.strip()
    m = NUMBERED.match(t)
    if m and not re.match(r"^\d{3,}", t):
        number = t.split()[0].rstrip(".")
        return number, number.count(".")+1
    m = LETTERED.match(t)
    if m and len(t) < 80 and not t.endswith((",", ";")) and not re.match(r"^[A-Z]\s+[a-z]", t):
        number = t.split()[0].rstrip(".")
        return number, number.count(".")+1
    return None


def candidates(records):
    """Heading candidates per page. A heading printed over two or three lines (the continuation unnumbered, of
    the same size, right below, also when the PDF puts it in a text block) is joined; a run-in heading that
    shares its line with the paragraph is cut to its bold phrase. Bullets, formulas, over-long lines and
    numbered lines inside the reference list are not headings."""
    out = []
    for page in records:
        heads = [b for b in page["blocks"] if b["kind"] in ("heading", "heading_candidate")]
        texts = [b for b in page["blocks"] if b["kind"] == "text" and "text" in b]
        ref_start = next((b["n"] for b in page["blocks"] if b["kind"] in ("heading", "heading_candidate") and REF_HEAD.match(text_of(b).strip())), None)
        skip, used = set(), set()
        for i, b in enumerate(heads):
            if b["n"] in skip:
                continue
            title = " ".join(text_of(b).split())
            ids = [b["id"]]
            if len(title) > 120 or title.startswith(("•", "▪", "-", "·")) or re.search(r"[ðþ∣]|=", title) or title.count("?") > 1:
                skip.add(b["n"])
                continue
            if b["kind"] == "heading_candidate" and heading_number(title) is None and run_in(page, b):
                title = run_in(page, b)  # the bold phrase of a run-in heading
            else:
                for _ in range(2):
                    below = [(c["bbox"][1]-b["bbox"][3], c) for c in heads[i+1:]+texts if c["n"] not in skip and c["n"] not in used
                             and c["bbox"][1] >= b["bbox"][3]-.5 and abs((c.get("size") or (max((s["size"] for d in page["spans"]["blocks"] if d["n"] == c["n"] for s in d["lines"][0]["spans"]), default=0)))-(b.get("size") or 0)) <= .2]
                    if not below:
                        break
                    gap, c = min(below, key=lambda item: item[0])
                    second = " ".join(text_of(c).split())
                    centred = (abs((c["bbox"][0]+c["bbox"][2])/2-(b["bbox"][0]+b["bbox"][2])/2) <= 15
                               or b["bbox"][0]-3 <= c["bbox"][0] and c["bbox"][2] <= b["bbox"][2]+3)
                    if (heading_number(second) is None and -.5 <= gap <= .6*(b.get("size") or 10) and len(second) <= 60
                            and (abs(c["bbox"][0]-b["bbox"][0]) <= 3 or centred) and not second.startswith((",", "and ", ";")) and not re.match(r"^\d", second)):
                        title, ids, skip, used = title+" "+second, ids+[c["id"]], skip | {c["n"]}, used | {c["n"]}
                        b = c
                    else:
                        break
            number = heading_number(title)
            # CJK body paragraphs misread as headings: enumeration conclusions ("(2) 高分异花岗岩...")
            # and Word-processed line blocks joined into long "titles". A real Chinese heading is short;
            # a mostly-CJK candidate that is long, same size as body and not bold is body text.
            cjk = len(re.findall(r"[\u4e00-\u9fff]", title))
            if (cjk >= 12 and len(title) >= 26 and cjk/max(1, len(title)) > .5
                    and not b.get("bold") and not (b.get("size") or 0) > 1.08*(b.get("body") or 10)):
                skip.add(b["n"])
                continue
            long_free = number is None and not BACK.match(title) and len(ids) == 1 and len(title) > 55
            if long_free:
                skip.add(b["n"])
                continue
            out.append({"page": page["page"], "block": b["n"], "id": ids[0], "ids": ids, "title": title, "size": b.get("size"),
                        "number": number, "bbox": b["bbox"], "in_refs": ref_start is not None and b["n"] > ref_start and number is not None and number[0][0].isdigit()})
    return out


def validate(cands):
    """Numbered headings must form a sequence: top-level numbers only move forward by one (a letter may open
    an appendix); a sub-number needs its parent somewhere before it. Others are rejected and demoted."""
    accepted, rejected, seen = [], [], {}
    last = {"digits": None, "letters": None}
    for c in cands:
        if c["number"] is None:
            c["level"] = None
            accepted.append(c)
            continue
        if c.get("in_refs"):
            c["why"] = "numbered line inside the reference list"
            rejected.append(c)
            continue
        number, depth = c["number"]
        root = number.split(".")[0]
        ok = True
        if depth == 1:
            kind = "letters" if root.isalpha() else "digits"
            prev = last[kind]
            ok = prev is None or (ord(root) > ord(prev) if root.isalpha() else int(root) == int(prev)+1)
            if ok:
                last[kind] = root
                if root.isalpha() and prev is not None:
                    seen = {}  # an appendix restarts the numbering
        else:
            chain = [number.rsplit(".", 1)[0]]
            while "." in chain[-1]:
                chain.append(chain[-1].rsplit(".", 1)[0])
            ok = all(a in seen.get(a.count(".")+1, {}) for a in chain)
        if ok:
            c["level"] = depth
            accepted.append(c)
            seen.setdefault(depth, {})[number] = c
        else:
            c["why"] = "number out of sequence"
            rejected.append(c)
    return accepted, rejected


def unnumbered_levels(accepted):
    """Unnumbered headings: a known back-matter title, or a line that shares its size with another candidate.
    The largest of those sizes is level 1, the rest level 2."""
    groups = Counter(round(c["size"] or 0, 1) for c in accepted if c["number"] is None)
    kept = []
    for c in accepted:
        if c["number"] is not None:
            c["level"] = c["number"][1]
            kept.append(c)
        elif BACK.match(c["title"]) or groups[round(c["size"] or 0, 1)] >= 2 and not c["title"].endswith((".", ",", ";", "。", "，")):
            kept.append(c)
    unnumbered = [c for c in kept if c["number"] is None]
    sizes = sorted({round(c["size"] or 0, 1) for c in unnumbered}, reverse=True)
    for c in unnumbered:
        c["level"] = 1 if sizes.index(round(c["size"] or 0, 1)) == 0 else 2
    return kept


def section_tree(records, headings):
    """Sections in reading order with page range and the first words of the paragraph that follows."""
    flat = [(p, b) for p in records for b in p["blocks"]]
    by_id = {b["id"]: (p, b) for p, b in flat}
    heads = sorted(headings, key=lambda c: (c["page"], c["block"]))
    sections = []
    for i, c in enumerate(heads):
        page, block = by_id[c["id"]]
        level = c["level"] or 1
        end = records[-1]["page"]
        for d in heads[i+1:]:
            if (d["level"] or 1) <= level:
                p2, b2 = by_id[d["id"]]
                opens_page = all(bb["kind"] in ("running_header", "running_footer", "page_number") for bb in p2["blocks"] if bb["n"] < b2["n"])
                end = p2["page"]-1 if opens_page and p2["page"] > page["page"] else p2["page"]
                break
        nxt = ""
        for p, b in flat:
            if (p["page"], b["n"]) <= (page["page"], block["n"]):
                continue
            if b["kind"] in ("heading", "heading_candidate"):
                break
            if b["id"] in c["ids"]:
                continue  # the second line of a two-line heading
            if b["kind"] == "text":
                nxt = first_words(text_of(b))
                break
        title = c["title"] if c["number"] is None else re.sub(r"^\S+\s+", "", c["title"])
        sections.append({"number": c["number"][0] if c["number"] else "", "title": title, "level": level,
                         "page": page["page"], "pages": [page["page"], max(end, page["page"])], "block": block["id"], "next": nxt})
    return sections


def front_matter(records, body):
    """Title, authors and affiliations: whatever stands above the Abstract, the first numbered heading or the
    first full paragraph on page 1."""
    page = records[0]
    out = {"title": None, "authors": [], "affiliations": [], "confidence": "heuristic", "undetermined": [], "block_ids": []}
    if page["page"] != 1:
        out["undetermined"].append({"reason": "PDF page 1 was not indexed"})
        return out
    blocks = [b for b in page["blocks"] if "text" in b or "lines" in b]
    marks = [b["bbox"][1] for b in blocks if b["n"] > 1 and (
        b["kind"] == "caption"
        or b["kind"] == "heading" and (ABSTRACT_HEAD.match(text_of(b).strip()) or BACK.match(text_of(b).strip()))
        or b["kind"] in ("heading", "heading_candidate") and heading_number(text_of(b)) and not AFFILIATION.search(text_of(b))
        or b["kind"] == "text" and len(b.get("lines", [])) >= 3 and abs((b.get("size") or body)-body) <= .3 and not AFFILIATION.search(text_of(b)))]
    limit = min(marks, default=page["height"]*.6)
    lines = []
    for b in blocks:
        if b["bbox"][1] >= limit:
            continue
        shown = b.get("lines") or [{"bbox": b["bbox"], "text": b.get("text", "")}]
        detail = next((s for s in page["spans"]["blocks"] if s["n"] == b["n"]), None)
        for i, line in enumerate(shown):
            if line["text"].strip() and line["bbox"][1] < limit:
                spans = detail["lines"][i]["spans"] if detail and i < len(detail["lines"]) else []
                lines.append({"text": line["text"].strip(), "bbox": line["bbox"], "block": b["n"],
                              "size": max((s["size"] for s in spans), default=body), "sup": bool(spans) and spans[0].get("script") == "superscript"})
    for b in page["blocks"]:
        for line in b.get("lines", [{"bbox": b["bbox"], "text": b.get("text", "")}]):
            if b["kind"] == "footnote" and b["bbox"][1] > page["height"]*.7 and re.match(r"^[*∗†‡§\d]", line["text"].strip()) and AFFILIATION.search(line["text"]):
                out["affiliations"].append({"text": line["text"].strip(), "bbox": line["bbox"], "block": b["n"], "note": "footnote at the bottom of page 1"})
    if not lines:
        return out
    top = max(line["size"] for line in lines)
    title = [line for line in lines if line["size"] >= top-.2]
    out["title"] = {"text": " ".join(line["text"] for line in title), "page": 1, "bbox": title[0]["bbox"],
                    "evidence": "largest font on page 1 (%.1f pt)" % top, "blocks": [line["block"] for line in title]}
    for line in lines:
        out["block_ids"].append(line["block"])
        if line in title:
            continue
        t, words = line["text"], line["text"].split()
        if (AFFILIATION.search(t) or line["sup"] or re.match(r"^\d{1,2}\s*[A-Z\u4e00-\u9fff]", t)
                or len(words) <= 4 and sum(1 for other in lines if other["text"] == t) > 1 or "@" in t):
            out["affiliations"].append({"text": t, "bbox": line["bbox"], "block": line["block"]})
        elif name_line(t) or CJK_NAME.match(t):
            out["authors"].append({"text": t, "bbox": line["bbox"], "block": line["block"]})
        else:
            out["undetermined"].append({"text": t[:80], "bbox": line["bbox"], "block": line["block"]})
    return out


def abstract(records):
    flat = [(p, b) for p in records for b in p["blocks"]]
    start = next((i for i, (_, b) in enumerate(flat) if b["kind"] == "heading" and ABSTRACT_HEAD.match(text_of(b).strip())), None)
    if start is None:
        return None
    paras = []
    for p, b in flat[start+1:]:
        if b["kind"] in ("heading", "heading_candidate"):
            break
        if b["kind"] == "text":
            paras.append({"page": p["page"], "block": b["id"], "text": text_of(b)})
    return {"page": flat[start][0]["page"], "block": flat[start][1]["id"], "paragraphs": paras}


def overlap(a, b):
    return min(a[2], b[2])-max(a[0], b[0]) > 0


def captions(records):
    """Captions with their figure or table: the picture or drawing cluster right above (or below) a figure
    caption, the table next to a table caption. Unpaired captions are listed, not guessed."""
    out = {"figures": [], "tables": [], "unpaired": []}
    for page in records:
        regions = [b for b in page["blocks"] if b["kind"] in ("figure_region", "image_region")]
        tables = [b for b in page["blocks"] if b["kind"] == "table"]
        for b in page["blocks"]:
            if b["kind"] != "caption":
                continue
            label = b.get("label") or caption_label(text_of(b).split("\n")[0]) or ""
            entry = {"label": label, "page": page["page"], "block": b["id"], "bbox": b["bbox"], "text": text_of(b)}
            if label.startswith(("Figure", "图")):
                above = [r for r in regions if 0 <= b["bbox"][1]-r["bbox"][3] < 60 and overlap(r["bbox"], b["bbox"])]
                below = [r for r in regions if 0 <= r["bbox"][1]-b["bbox"][3] < 40 and overlap(r["bbox"], b["bbox"])]
                near = min(above or below, key=lambda r: abs(r["bbox"][1]-b["bbox"][1])) if above or below else None
                if near is not None:
                    entry.update(region=near["id"], region_bbox=near["bbox"], region_kind=near["kind"])
                else:
                    out["unpaired"].append({"label": label, "page": page["page"], "block": b["id"]})
                out["figures"].append(entry)
            elif label.startswith(("Table", "表")):
                near = min((t for t in tables if 0 <= max(b["bbox"][1]-t["bbox"][3], t["bbox"][1]-b["bbox"][3]) < 80), key=lambda t: abs(t["bbox"][1]-b["bbox"][1]), default=None)
                if near is not None:
                    entry.update(table=near["id"], rows=near["rows"], cols=near["cols"])
                else:
                    out["unpaired"].append({"label": label, "page": page["page"], "block": b["id"]})
                out["tables"].append(entry)
    return out


def references(records):
    """The reference list: numbered entries are counted by their highest number; unnumbered ones by the text
    blocks that start at the list's left margin (the margin of the first entry)."""
    flat = [(p, b) for p in records for b in p["blocks"]]
    start = next((i for i, (p, b) in enumerate(flat) if b["kind"] in ("heading", "heading_candidate") and REF_HEAD.match(text_of(b).strip())), None)
    if start is None:
        return None
    left, blocks, pages, highest = None, [], [flat[start][0]["page"]], 0
    for p, b in flat[start+1:]:
        if b["kind"] in ("heading", "heading_candidate"):
            break
        if b["kind"] != "text":
            continue
        lines = [line["text"] for line in b.get("lines", [])] or [b.get("text", "")]
        for line in lines:
            m = re.match(r"^\s*(\d{1,3})\.[\s ]|^\s*\[(\d{1,3})\]", line)
            if m:
                highest = max(highest, int(m.group(1) or m.group(2)))
        if left is None:
            left = b["bbox"][0]
        if abs(b["bbox"][0]-left) <= 3:
            blocks.append(b)
        pages.append(p["page"])
    return {"page": flat[start][0]["page"], "block": flat[start][1]["id"], "entries": highest if highest >= 3 else len(blocks),
            "counting": "highest entry number" if highest >= 3 else "blocks at the list margin", "pages": [min(pages), max(pages)]}


def build(records, numbers):
    """The document outline. Blocks that turn out not to be headings are demoted to text in `records`;
    the set of pages touched is returned with the outline."""
    if not records:
        return {"title": None, "sections": [], "undetermined": ["no pages"]}, set()
    sizes = Counter()
    for page in records:
        for b in page["blocks"]:
            if b["kind"] == "text":
                sizes[round(b.get("size") or 0, 1)] += len(text_of(b))
    body = max((s for s in sizes if s), default=10, key=lambda s: sizes[s])
    front = front_matter(records, body)
    front_ids = {b["id"] for b in records[0]["blocks"] if b["n"] in front["block_ids"]}
    accepted, rejected = validate(c for c in candidates(records) if not front_ids.intersection(c["ids"]))
    kept = unnumbered_levels(accepted)
    gone = front_ids | {i for c in rejected for i in c["ids"]}
    changed = set()
    for page in records:
        for b in page["blocks"]:
            if b["kind"] in ("heading", "heading_candidate") and b["id"] in gone:
                b["kind"], changed = "text", changed | {page["page"]}
    kept = [c for c in kept if not (set(c["ids"]) & gone)]
    for page in records:
        for b in page["blocks"]:
            if b["kind"] == "text":
                phrase = run_in(page, b)
                if phrase and not any(c["id"] == b["id"] for c in kept):
                    kept.append({"page": page["page"], "block": b["n"], "id": b["id"], "ids": [b["id"]], "title": phrase, "size": b.get("size"),
                                 "number": None, "level": 3, "bbox": b["bbox"]})
    sections = section_tree(records, kept)
    return {"title": front, "abstract": abstract(records), "sections": sections, "captions": captions(records),
            "references": references(records), "rejected_headings": [{"title": c["title"][:60], "page": c["page"]} for c in rejected],
            "body_size": body, "page_numbers": numbers, "confidence": "heuristic"}, changed
