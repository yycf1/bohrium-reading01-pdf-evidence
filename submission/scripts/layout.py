"""Resolve horizontal LTR reading regions and type every text line. Coordinates use PDF points, top left."""
import re
from collections import Counter
from statistics import median

from linear import formula_linear, link_fragments, math_share, overlap
from textnorm import expand

CAPTION = re.compile(r"^(?:(fig(?:ure)?s?|tab(?:le)?s?|eq(?:uation)?s?|alg(?:orithm)?s?|scheme)s?[.\s]*(S?\d+)|(图|表)\s*(S?\d+))\s*([.:：—\-|]?)\s*",
                     re.I)
CAPTION_VERB = re.compile(r"^(?:shows?|illustrates?|presents?|summari[sz]es?|depicts?|displays?|reports?|lists?|gives?|compares?|contains?|provides?|and\b|with\b|for\b|in\b|is\b|was\b|were\b|are\b)\b", re.I)
KNOWN = re.compile(r"^(?:abstract|references|bibliography|acknowledg(?:e)?ments?|appendix|supplementary|摘要|参考文献|致谢|目录)$", re.I)
NUMBERED = re.compile(r"^\d{1,2}(?:\.\d+)*\.?\s+[A-Z一-鿿]")
MARKER = re.compile(r"^[*†‡§¶|∗]+")
EQUATION_NUMBER = re.compile(r"[\(（\[]\s*(?:\d+[a-z]?|[A-Z]?\d+)\s*[\)）\]]")
SENTENCE_END = (".", ",", ";", "。", "，", "；")


def rect_union(boxes):
    return [round(f(b[i] for b in boxes), 3) for i, f in enumerate((min, min, max, max))]


def center(r):
    return (r[1] + r[3]) / 2


def contains(box, point):
    x, y = point
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def area(r):
    return max(0, r[2]-r[0])*max(0, r[3]-r[1])


def caption_label(text):
    """'Figure 1', 'Table 2', '图 3' for a line that opens a caption, else None."""
    m = CAPTION.match(text.strip())
    if not m or len(text.strip()) > 220:
        return None
    name = ("Figure " if m[3] == "图" or m[1] and m[1].lower().startswith(("fig", "scheme")) else "Equation " if m[1] and m[1].lower().startswith("eq")
            else "Table ")
    return name+(m[2] or m[4])


def opens_caption(n, body):
    """'Table 2:' or 'Fig. 1 |' opens a caption at any size. A bare label is a caption only when it is set
    smaller than the body text, or when the line is short and reads as a title rather than a sentence
    ('Fig. 2 shows ...', 'in Fig. 3a' are references in running text)."""
    t = n["text"].strip()
    m = CAPTION.match(t)
    if not m or len(t) > 220:
        return False
    rest = t[m.end():]
    if m[5] in (":", "：", "|"):
        return True
    if n["size"] <= .9*body:
        return True
    return len(t) < 90 and not CAPTION_VERB.match(rest) and not re.match(r"[a-z](?![a-z]*\s*[:.|])", rest)


def figure_groups(structures, width, height):
    """Drawing clusters and pictures within 40 pt of each other form one figure; its box plus 18 pt is where
    short labels (axis ticks, legends, panel letters) belong to the figure rather than to the text."""
    seeds = [list(s["bbox"]) for s in structures if s["kind"] in ("figure_region", "image_region")
             and area(s["bbox"]) >= 100 and s["bbox"][2]-s["bbox"][0] > 1 and s["bbox"][3]-s["bbox"][1] > 1]
    groups = []
    for box in seeds:
        hit = next((g for g in groups if not (box[0] > g["bbox"][2]+40 or box[2] < g["bbox"][0]-40 or box[1] > g["bbox"][3]+40 or box[3] < g["bbox"][1]-40)), None)
        if hit is None:
            groups.append({"bbox": list(box), "area": 0.0})
            hit = groups[-1]
        hit["bbox"] = rect_union([hit["bbox"], box])
        hit["area"] += area(box)
    return [g for g in groups if g["area"] >= .004*width*height], seeds


def width_of(edges, n):
    """Width of the column a line sits in: twice its distance to the right margin it ends at, or its own width."""
    right = min((e for e in edges if e >= n["bbox"][2]-3), default=n["bbox"][2])
    return max(n["bbox"][2]-n["bbox"][0], 2*(right-n["bbox"][0]))


def role(n, body, edges, height):
    t, b = n["text"].strip(), n["bbox"]
    if re.fullmatch(r"(?:[-–]\s*)?\d{1,5}(?:\s*[-–])?", t) and (b[3] < .09*height or b[1] > .88*height):
        return "page_number"
    if opens_caption(n, body):
        return "caption"
    if EQUATION_NUMBER.fullmatch(t) and (n["at_equation_edge"] or any(abs(b[2]-e) <= 4 for e in edges)):
        return "equation_number"
    if re.match(r"^[\(（][a-zA-Z][\)）]\s+\S", t) and n["first"] and len(t) < 200:
        return "panel_label"
    if KNOWN.match(t):
        return "heading"
    wide = n["bbox"][2]-n["bbox"][0] >= .85*n.get("column_width", width_of(edges, n))
    if (NUMBERED.match(t) and len(t) < 80 and not t.endswith(SENTENCE_END) and not wide
            or len(t) < 110 and n["size"] > 1.17*body):
        return "heading_candidate"
    if n["size"] <= .9*body and (b[1] > .72*height or n["below_table"] or MARKER.match(t) or n["marked"]):
        return "footnote"
    return "text"


def body_size(lines, regions, height, fallback=None):
    """Character-weighted dominant size of lines outside figures, tables and the page margins."""
    counter = Counter()
    for n in lines:
        b = n["bbox"]
        if any(contains(r, ((b[0]+b[2])/2, center(b))) for r in regions) or b[1] < .08*height or b[3] > .92*height:
            continue
        counter[round(n["size"], 1)] += len(n["text"].strip())
    if sum(counter.values()) >= 300:
        page_body = max(counter, key=lambda k: (counter[k], k))
        # A reference list page is mostly small reference entries; its char-weighted "body" drops below
        # the real body of the document and every concluding paragraph line then looks like a heading.
        # When the document-wide body is known and this page's dominant size is 15%+ smaller, keep the
        # document body: references are the exception, not the body.
        if fallback and page_body < .85*fallback:
            return fallback
        return page_body
    return fallback or (median([n["size"] for n in lines]) if lines else 10)


def right_edges(lines):
    """Right margins that justified body lines end at (one per column)."""
    counts = Counter(round(n["bbox"][2]) for n in lines if len(n["text"]) >= 40)
    return [x for x, c in counts.items() if c >= 3]


def gutter(items, low, high):
    lines = [n["bbox"] for n in items if n["kind"] in ("text", "heading", "heading_candidate", "footnote", "caption")
             and low-1 <= n["bbox"][0] and n["bbox"][2] <= high+1]
    if len(lines) < 4:
        return None
    width = high-low
    tolerance = max(6, 1.25*median(b[3]-b[1] for b in lines))
    best_score, best = 0, None
    for step in range(21, 80):
        x = low+width*step/100
        left = [b for b in lines if b[2] < x-2]
        right = [b for b in lines if b[0] > x+2]
        if min(len(left), len(right)) < 2:
            continue

        # A true gutter has multiple opposed text rows and relatively few crossing rows.
        def supported(a, b):
            return sum(any(abs(center(p)-center(q)) <= tolerance for q in b) for p in a)
        pairs = min(supported(left, right), supported(right, left))
        crossing = len(lines)-len(left)-len(right)
        if pairs < 2 or pairs*2 < crossing:
            continue
        score = pairs/(1+.12*crossing) - abs(step-50)*.002
        if score > best_score:
            best_score, best = score, x
    return best


def reading_order(items, width, no_columns=False):
    sort_y = lambda n: (round(n["bbox"][1], 1), n["bbox"][0])
    if no_columns:
        return sorted(items, key=sort_y)

    def region(nodes, left_edge, right_edge, depth=0):
        cut = gutter(nodes, left_edge, right_edge) if depth < 3 else None
        if cut is None:
            return sorted(nodes, key=sort_y)
        # only objects that really span the gutter divide the page into bands; a caption beside a wide figure
        # stays in its own column so that a caption running over into the next column reads in sequence
        across = sorted((n for n in nodes if n["bbox"][0] < cut < n["bbox"][2]), key=sort_y)
        across_ids = {id(n) for n in across}
        rest = sorted((n for n in nodes if id(n) not in across_ids), key=lambda n: center(n["bbox"]))
        out, start = [], 0
        for barrier in [*across, None]:
            end = start
            while end < len(rest) and (barrier is None or center(rest[end]["bbox"]) < center(barrier["bbox"])):
                end += 1
            band = rest[start:end]
            lhs = [n for n in band if (n["bbox"][0]+n["bbox"][2])/2 < cut]
            rhs = [n for n in band if (n["bbox"][0]+n["bbox"][2])/2 >= cut]
            out.extend(region(lhs, left_edge, cut, depth+1))
            out.extend(region(rhs, cut, right_edge, depth+1))
            if barrier is not None:
                out.append(barrier)
            start = end
        return out
    return region(items, 0, width)


def continues(previous, n, body):
    """A line that carries on a caption or footnote: same left margin, size and normal pitch, no footnote marker."""
    a, b = previous["bbox"], n["bbox"]
    return (abs(a[0]-b[0]) <= 3 and abs(previous["size"]-n["size"]) <= .3 and 0 <= b[1]-a[3] < 1.1*body
            and n["size"] >= .93*previous["size"] and not MARKER.match(n["text"].strip()) and not n["marked"])


def type_lines(visible, tables, body, height, bars, width=0):
    """Assign kinds, grow captions and footnotes across PDF blocks, split notes after captions, find display formulas."""
    edges, groups = right_edges(visible), {}
    widest = {left: max((n["bbox"][2]-n["bbox"][0] for n in visible if (n["bbox"][0] > width*.5) == left), default=width) for left in (True, False)}
    fonts = Counter()
    for n in visible:
        spans = [s for s in n["spans"] if s["text"].strip()]
        if spans:
            fonts[max(spans, key=lambda s: len(s["text"]))["font"]] += len(n["text"])
    body_font = max(fonts, key=fonts.get) if fonts else None
    for n in visible:
        spans = [s for s in n["spans"] if s["text"].strip()]
        # bold by flag, or set in a font of its own at body size (a bold face MuPDF does not flag as bold)
        n["bold"] = bool(spans) and all(s["flags"] & 16 for s in spans)
        face = max(spans, key=lambda s: len(s["text"]))["font"] if spans else body_font
        n["own_face"] = (bool(spans) and not n["bold"] and not any(s["flags"] & 2 for s in spans)
            and fonts[face] < .2*sum(fonts.values())  # a minority face: used for headings, not for body words
            and abs(n["size"]-body) <= .15*body and math_share(n) < .2 and n["size"] > .9*body)
        n["marked"] = bool(spans) and spans[0].get("script") == "superscript"
        b = n["bbox"]
        n["below_table"] = any(0 <= b[1]-t[3] < 30 and t[0]-5 < (b[0]+b[2])/2 < t[2]+5 for t in tables)
        groups.setdefault(n.get("group"), []).append(n)
    firsts = {id(min(members, key=lambda n: n["bbox"][1])) for members in groups.values()}
    for n in visible:
        n["first"] = id(n) in firsts
        x0, _, _, _ = n["bbox"]
        n["at_equation_edge"] = bool(EQUATION_NUMBER.fullmatch(n["text"].strip()) and any(
            x0-other["bbox"][2] >= 22
            and abs(center(n["bbox"])-center(other["bbox"])) <= 0.6*body
            and (math_share(other) >= .2 or other.get("scripts") and "=" in other["text"])
            for other in visible))
        n["kind"] = "figure_text" if n["in_figure"] and not opens_caption(n, body) else role(n, body, edges, height)
    ordered = sorted(visible, key=lambda n: (n["bbox"][1], n["bbox"][0]))
    for i, n in enumerate(ordered):
        if n["kind"] != "text":
            continue
        # the nearest line above in the same column, whatever its PDF text block: captions and footnotes often
        # continue in another block ("Table 2:" alone on a line, a caption that runs over three lines)
        previous = next((p for p in reversed(ordered[:i]) if p["bbox"][3] <= n["bbox"][1]+2
                         and min(p["bbox"][2], n["bbox"][2]) > max(p["bbox"][0], n["bbox"][0])), None)
        if previous is not None:
            if previous["kind"] == "caption" and MARKER.match(n["text"].strip()):
                n["kind"] = "footnote"  # an unnumbered note printed right after a caption
            elif (previous["kind"] == "caption" or previous["kind"] == "footnote" and n["size"] <= .9*body) and continues(previous, n, body):
                n["kind"] = previous["kind"]
        starts = n["first"] or not n["own_face"] and (previous is None or not (previous["bold"] or previous["own_face"]))
        narrow = n["bbox"][2]-n["bbox"][0] < widest.get((n["bbox"][0] > width*.5), width) * .85
        # A heading face must stand out: bold, or clearly larger than body. Word-processed CJK documents
        # set every line as its own PDF block (own_face always true), so own_face alone is not evidence of
        # a heading; without this guard every short line that does not end a sentence becomes a candidate.
        standout = n["bold"] or n["size"] > 1.08*body
        if (n["kind"] == "text" and standout and (n["own_face"] or n["bold"]) and starts and (len(n["text"].strip()) < 60 or narrow)
                and not n["text"].strip().endswith(SENTENCE_END) and n["size"] >= .95*body):
            n["kind"] = "heading_candidate"  # a line set in a heading face that starts a block, also mid-column
    for n in ordered:
        if n["kind"] == "heading_candidate" and NUMBERED.match(n["text"].strip()) and len(n["text"].strip()) >= 80:
            n["kind"] = "text"
    caption_sizes = {round(n["size"], 1) for n in ordered if n["kind"] == "caption"}
    for n in ordered:
        if n["kind"] == "text" and round(n["size"], 1) in caption_sizes and n["size"] < body*.97:
            other = [c for c in ordered if c["kind"] == "caption" and abs(c["size"]-n["size"]) <= .3
                     and min(c["bbox"][3], n["bbox"][3])-max(c["bbox"][1], n["bbox"][1]) > 4 and c["bbox"][2] < n["bbox"][0]]
            if other and n.get("first"):
                n["kind"] = "caption"  # the caption of a two-column figure runs on in the next column
                for follower in groups[n.get("group")]:
                    if follower["bbox"][1] > n["bbox"][1] and abs(follower["size"]-n["size"]) <= .3 and follower["kind"] == "text":
                        follower["kind"] = "caption"
    for members in groups.values():
        shares = [math_share(m) for m in members]
        crossed = [any(overlap(bar, m["bbox"], 1) for bar in bars) for m in members]
        relations = any(m.get("scripts") and re.search(r"[=≈≤≥<>]", m["text"]) and len(m["text"]) < 60 for m in members)
        if (len(members) <= 6 and all(s >= .12 or len(m["text"].strip()) <= 3 for s, m in zip(shares, members))
                and (max(shares, default=0) >= .3 or any(crossed) or relations)):
            for m in members:
                if m["kind"] in ("text", "figure_text"):
                    m["kind"] = "formula"
    link_fragments(visible, bars)


def joins(prev, n, body, edges=()):
    """Whether line `n` continues the block being built (same kind, same column block, normal pitch)."""
    kind, same_group = n["kind"], n.get("group") == prev.get("group")
    if kind == prev.get("kind") == "formula" and prev and n.get("formula_id") is not None and n["formula_id"] == prev["lines"][-1].get("formula_id"):
        return True
    if not same_group and kind == prev.get("kind") == "text" and prev and len(prev["lines"]) == prev["lines"][0].get("block_lines", 2):
        # word-processed PDFs put every line in its own text block: a justified line continues in the next
        # line of the same left margin and size, whatever block it is in
        last = prev["lines"][-1]
        right = min((e for e in edges if e >= last["bbox"][2]-3), default=last["bbox"][2])
        return (abs(n["bbox"][0]-last["bbox"][0]) <= 3 and abs(n["size"]-last["size"]) <= .3
                and last["bbox"][2] >= right-2.5*last["size"] and 0 <= n["bbox"][1]-last["bbox"][3] <= .9*n["size"]
                and not n.get("first_line_indent", False))
    if not same_group or kind != prev.get("kind"):
        return bool(prev) and kind == prev.get("kind") == "caption" and continues(prev, n, body)
    last, pitch = prev["lines"][-1], n["bbox"][1]-prev["lines"][-1]["bbox"][3]
    if kind == "text":
        return n["bbox"][1] >= last["bbox"][1]+1 and pitch < 1.1*body and abs(n["bbox"][0]-last["bbox"][0]) < 2.8*body
    if kind == "figure_text":
        return 0 <= pitch < 1.3*n["size"]
    if kind in ("caption", "footnote"):
        return 0 <= pitch < 1.3*n["size"] and continues(last, n, body)
    if kind in ("heading", "heading_candidate"):
        return (not NUMBERED.match(n["text"].strip()) and abs(prev["size"]-n["size"]) <= .2 and prev.get("bold") == n.get("bold")
                and abs(prev["bbox"][0]-n["bbox"][0]) <= 3 and 0 <= pitch < 1.4*n["size"])
    return kind == "formula" and 0 <= pitch < 2.5*n["size"]


def assemble(lines, structures, width, height, no_columns=False, body=None, fallback=None, bars=()):
    """Visible lines get kinds and are ordered, then consecutive lines of one kind become blocks."""
    tables = [s["bbox"] for s in structures if s["kind"] in ("table", "table_candidate")]
    figures = [g["bbox"] for g in figure_groups(structures, width, height)[0]]
    if body is None:
        body = body_size(lines, tables+figures, height, fallback)
    groups, seeds = figure_groups(structures, width, height)
    counts = Counter(n.get("group") for n in lines)
    single = sum(c for g, c in counts.items() if c == 1)/max(1, sum(counts.values())) >= .5  # one PDF block per line: word-processed
    visible = []
    for n in lines:
        b = n["bbox"]
        if any(contains(t, ((b[0]+b[2])/2, center(b))) for t in tables) or n.get("dir", (1, 0))[0] < .9:
            continue  # inside a table; or rotated text, which is kept as one structure of its own
        n["block_lines"] = counts[n.get("group")] if single else 2
        c = ((b[0]+b[2])/2, center(b))
        # text inside a drawing cluster or picture, or a short label within 18 pt of a figure (axis ticks, legends)
        reach = 30 if len(n["text"]) <= 25 else 18
        n["in_figure"] = any(contains(f, c) for f in seeds) or (len(n["text"]) <= 40 and any(contains([g["bbox"][0]-reach, g["bbox"][1]-reach, g["bbox"][2]+reach, g["bbox"][3]+reach], c) for g in groups))
        visible.append(n)
    type_lines(visible, tables, body, height, bars, width)
    edges = right_edges(visible)
    # the text of one figure becomes a single block; every line keeps its own box
    merged, owners = [], {}
    for n in visible:
        if n["kind"] != "figure_text":
            continue
        c = ((n["bbox"][0]+n["bbox"][2])/2, center(n["bbox"]))
        owner = next((i for i, f in enumerate(figures) if contains([f[0]-18, f[1]-18, f[2]+18, f[3]+18], c)), None)
        owners.setdefault(owner, []).append(n)
    for owner, members in owners.items():
        members.sort(key=lambda n: (n["bbox"][1], n["bbox"][0]))
        merged.append({"kind": "figure_text", "bbox": rect_union([n["bbox"] for n in members]) if owner is None else list(figures[owner]),
                       "text": "\n".join(n["text"] for n in members), "size": body, "merged_lines": members})
    keep = [n for n in visible if n["kind"] != "figure_text"]
    ordered = reading_order([*keep, *merged, *structures], width, no_columns)
    blocks = []
    for n in ordered:
        if "merged_lines" in n:
            blocks.append(n)
            continue
        if "group" not in n:
            blocks.append(n)
            continue
        prev = blocks[-1] if blocks else {}
        if joins(prev, n, body, edges):
            prev["lines"].append(n)
            prev["text"] += "\n"+n["text"]
            prev["bbox"] = rect_union([prev["bbox"], n["bbox"]])
        else:
            blocks.append({**{k: n[k] for k in ("kind", "bbox", "text", "size", "bold", "group")}, "lines": [n]})
    for block in blocks:
        block.pop("bold", None)
        block.pop("group", None)
        if "merged_lines" in block:
            block["lines"] = block.pop("merged_lines")
        if block["kind"] not in ("caption", "heading", "heading_candidate", "footnote", "formula", "figure_text"):
            block.pop("size", None)
        if block["kind"] == "caption":
            block["label"] = caption_label(block["text"].split("\n")[0])
        if block["kind"] == "formula":
            block["linear"], block["linear_quality"] = formula_linear(block["lines"], bars)
            number = next((b for b in blocks if b["kind"] == "equation_number" and b["bbox"][1] < block["bbox"][3]
                           and b["bbox"][3] > block["bbox"][1] and 0 <= b["bbox"][0]-block["bbox"][2] < 80), None)
            if number is not None:
                block["number"] = number["text"].strip()
        for line in block.get("lines", []):
            for key in ("group", "in_figure", "bold", "marked", "first", "below_table", "formula_id", "ref", "block_lines"):
                line.pop(key, None)
    return blocks, body
