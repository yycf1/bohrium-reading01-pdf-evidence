"""Resolve horizontal LTR reading regions. Coordinates use PDF points, top left."""
import re
from statistics import median


def rect_union(boxes):
    return [round(f(b[i] for b in boxes), 3) for i, f in enumerate((min, min, max, max))]


def center(r):
    return (r[1] + r[3]) / 2


def contains(box, point):
    x, y = point
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def role(text, size, body_size, box, height):
    t = text.strip()
    if re.fullmatch(r"(?:[-–]\s*)?\d{1,5}(?:\s*[-–])?", t) and (
        box[3] < height*.09 or box[1] > height*.88):
        return "page_number"
    if re.match(r"^(?:(?:fig(?:ure)?|tab(?:le)?)[.\s]*\d|[图表]\s*[一二三四五六七八九十\d])", t, re.I):
        return "caption"
    if re.fullmatch(r"[\(（]\s*[\dA-Za-z.]+\s*[\)）]", t):
        return "equation_number"
    if re.match(r"^(?:abstract|references|bibliography|摘要|参考文献)$", t, re.I):
        return "heading"
    if (len(t) < 110 and size > 1.17 * body_size) or re.match(r"^\d+(?:\.\d+)*\s+[A-Z\u4e00-\u9fff]", t):
        return "heading_candidate"
    return "text"


def gutter(items, low, high):
    lines = [n["bbox"] for n in items if n["kind"] in ("text", "heading", "heading_candidate")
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
        across = [n for n in nodes if n["bbox"][0] < cut < n["bbox"][2]]
        for n in nodes:
            if n["kind"] == "caption" and n not in across and any(
                a["kind"] in ("figure_region", "image_region", "table")
                and min(abs(n["bbox"][1]-a["bbox"][3]), abs(a["bbox"][1]-n["bbox"][3])) < 22
                for a in across):
                across.append(n)
        across.sort(key=sort_y)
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


def assemble(lines, structures, width, height, no_columns=False):
    body = median([n["size"] for n in lines if len(n["text"]) >= 8] or [10])
    tables = [s["bbox"] for s in structures if s["kind"] == "table"]
    visible = []
    for n in lines:
        b = n["bbox"]
        if any(contains(t, ((b[0]+b[2])/2, center(b))) for t in tables):
            continue
        n["kind"] = role(n["text"], n["size"], body, b, height)
        visible.append(n)
    ordered = reading_order([*visible, *structures], width, no_columns)
    blocks = []
    for n in ordered:
        prev = blocks[-1] if blocks else {}
        merge = (n["kind"] == prev.get("kind") == "text" and n.get("group") == prev.get("group")
                 and n["bbox"][1] >= prev["lines"][-1]["bbox"][1]+1
                 and n["bbox"][1]-prev["bbox"][3] < 1.1*body
                 and abs(n["bbox"][0]-prev["bbox"][0]) < 2.8*body)
        if merge:
            prev["lines"].append(n)
            prev["text"] += "\n"+n["text"]
            prev["bbox"] = rect_union([prev["bbox"], n["bbox"]])
        elif "group" in n:
            blocks.append({**{k:n[k] for k in ("kind","bbox","text","group")}, "lines":[n]})
        else:
            blocks.append(n)
    for block in blocks:
        block.pop("group", None)
        for line in block.get("lines", []):
            line.pop("group", None)
    return blocks
