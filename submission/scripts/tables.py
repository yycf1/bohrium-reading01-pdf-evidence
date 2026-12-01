"""Table structure from vector rules and words: ruled grids, horizontal-rule-only tables, header trees."""
import re
from statistics import median

from layout import rect_union
from textnorm import expand

CAPTION = re.compile(r"^(?:Table|Tab\.|表)\s*(S?\d+)", re.I)
FIGURE = re.compile(r"^(?:Figure|Fig\.|图)\s*(S?\d+)", re.I)
NUMBER = re.compile(r"^[\s\-–—±+~≈<>≤≥.]*(?:\d[\d,]*(?:\.\d+)?[a-zA-Zµ%°²³]*)(?:\s*[–\-~±/]\s*\d[\d,]*(?:\.\d+)?[a-zA-Z%]*)*[\s%]*$")
PLAIN = re.compile(r"^[+−\-]?\d[\d,]*(?:\.\d+)?%?$")


def numeric(text):
    """Numbers, ranges and dashes (missing values) as opposed to labels."""
    text = (text or "").strip()
    return bool(NUMBER.match(text)) or text in ("-", "–", "—", "−")


def strokes(drawings):
    """Horizontal vector strokes as [x0, y, x1, thickness]."""
    out = []
    for d in drawings:
        for it in d["items"]:
            if it[0] == "l":
                a, b = it[1], it[2]
                if abs(a.y-b.y) <= 1.5 and abs(b.x-a.x) >= 3:
                    out.append([min(a.x, b.x), (a.y+b.y)/2, max(a.x, b.x), d.get("width") or .5])
            elif it[0] == "re":
                r = it[1]
                if r.height <= 1.5 and r.width >= 3:
                    out.append([r.x0, (r.y0+r.y1)/2, r.x1, r.height])
            elif it[0] == "qu":
                q = it[1]
                xs, ys = [p.x for p in q], [p.y for p in q]
                if max(ys)-min(ys) <= 1.5 and max(xs)-min(xs) >= 3:
                    out.append([min(xs), sum(ys)/4, max(xs), max(ys)-min(ys)])
    return out


def vertical_strokes(drawings):
    """Ignore glyph outlines and collect only drawn vertical segments."""
    vertical = []
    for drawing in drawings:
        for item in drawing["items"]:
            if item[0] == "l":
                a, b = item[1:3]
                if abs(a.x-b.x) <= .6 and abs(a.y-b.y) >= 4:
                    vertical.append(((a.x+b.x)/2, min(a.y, b.y), max(a.y, b.y)))
    return vertical


def rule_runs(all_strokes, lines, min_width=40):
    """Same-width horizontal rules grouped into top-to-bottom runs that hold nothing but table content."""
    rules = sorted((s for s in all_strokes if s[2]-s[0] >= min_width), key=lambda s: (s[0], s[2], s[1]))
    groups = []
    for r in rules:
        for g in groups:
            if abs(g[0][0]-r[0]) <= 3 and abs(g[0][2]-r[2]) <= 3:
                g.append(r)
                break
        else:
            groups.append([r])
    runs = []
    for g in groups:
        g.sort(key=lambda s: s[1])
        start = 0
        for i in range(1, len(g)):
            if separated(g[i-1], g[i], lines):
                if i-start >= 2:
                    runs.append(g[start:i])
                start = i
        if len(g)-start >= 2:
            runs.append(g[start:])
    return runs


def separated(upper, lower, lines):
    """True when the band between two rules holds text wider than the rules or a caption."""
    for n in lines:
        b = n["bbox"]
        if min(b[2], upper[2])-max(b[0], upper[0]) <= 0:
            continue  # text of another column
        if upper[1]+1 < (b[1]+b[3])/2 < lower[1]-1 and (b[0] < upper[0]-6 or b[2] > upper[2]+6
                                                         or CAPTION.match(n["text"].strip()) or FIGURE.match(n["text"].strip())):
            return True
    return False


def column_of(word, cuts):
    x = (word["bbox"][0]+word["bbox"][2])/2
    return sum(1 for c in cuts if x > c[2])


def straddles(row, cuts, thr):
    """A row with a cell crossing a column cut: a word over a cut, or a word-space-wide gap over a cut."""
    ws = row["words"]
    return (any(w["bbox"][0] < c[2] < w["bbox"][2] for w in ws for c in cuts)
            or any(b["bbox"][0]-a["bbox"][2] <= thr and a["bbox"][2] < c[2] < b["bbox"][0] for a, b in zip(ws, ws[1:]) for c in cuts))


def whitespace(line, x, thr):
    """True when a row has words on both sides of x and a gap wider than a word space between them."""
    left = [w for w in line["words"] if w["bbox"][2] <= x]
    right = [w for w in line["words"] if w["bbox"][0] >= x]
    return bool(left and right) and right[0]["bbox"][0]-left[-1]["bbox"][2] > thr and not any(w["bbox"][0] < x < w["bbox"][2] for w in line["words"])


def separators(lines, thr, low, high):
    """x positions between columns, from the rows that fill most columns (section rows and sparse rows do not
    vote): a cut is where 80 % of those rows show a gap wider than a word space, sitting where the most agree."""
    counts = [sum(1 for a, b in zip(line["words"], line["words"][1:]) if b["bbox"][0]-a["bbox"][2] > thr) for line in lines]
    full = [line for line, c in zip(lines, counts) if c >= .8*max(counts)] or lines
    scored, current = [], []
    for k in range(int((high-low)*2)+1):
        x = low+k*.5
        votes = [line for line in full if any(w["bbox"][2] <= x for w in line["words"]) and any(w["bbox"][0] >= x for w in line["words"])]
        agree = sum(whitespace(line, x, thr) for line in votes)
        if agree >= min(2, len(full)) and agree >= .8*len(votes):
            current.append((x, agree))
            continue
        if current:
            scored.append(current)
            current = []
    if current:
        scored.append(current)
    cuts = []
    for run in scored:
        best = max(a for _, a in run)
        xs = [x for x, a in run if a == best]
        if not cuts or sum(xs)/len(xs)-cuts[-1][2] > 2:
            cuts.append([run[0][0], run[-1][0], sum(xs)/len(xs)])
    return cuts


def cut_cells(row, cuts, thr, strict=False):
    """Split a row's words at the cuts inside word gaps wider than a word space; a cell that spans columns keeps
    its small internal gaps."""
    ws = row["words"]
    cells, group = [], [ws[0]]
    for a, b in zip(ws, ws[1:]):
        gap = b["bbox"][0]-a["bbox"][2]
        if gap > thr and any(a["bbox"][2]-.6 <= hi and b["bbox"][0]+.6 >= lo for lo, hi, _ in cuts):
            cells.append(group)
            group = []
        group.append(b)
    cells.append(group)
    return cells


def zone(xs, i, region):
    """Horizontal zone of the i-th cell of a header level: halfway to its neighbours, or the table edge."""
    left = region[0] if i == 0 else (xs[i-1][1]+xs[i][0])/2
    right = region[2] if i == len(xs)-1 else (xs[i][1]+xs[i+1][0])/2
    return left, right


def covers(left, right, bounds):
    return [j for j in range(len(bounds)-1) if left <= (bounds[j]+bounds[j+1])/2 <= right]


def cell_bounds(words):
    return min(w["bbox"][0] for w in words), max(w["bbox"][2] for w in words)


def header_bands(lines, cuts, threshold):
    """Reduce staggered baselines when blank space is reserved by another header cell."""
    bands = [cut_cells(line, cuts, threshold, True) for line in lines]
    spans = {}
    if len(bands) != 3:
        return bands, spans

    def by_column(band):
        if any(len({column_of(w, cuts) for w in cell}) != 1 for cell in band):
            return {}
        columns = {column_of(cell[0], cuts): cell for cell in band}
        return columns if len(columns) == len(band) else {}

    upper, middle, lower = map(by_column, bands)
    if not middle:
        return bands, spans
    if len(upper) >= 2 and upper.keys() == lower.keys() and not (upper.keys() & middle.keys()):
        # Two-line labels occupy distinct columns from the vertically centred one-line labels.
        combined = middle | {col: cell+lower[col] for col, cell in upper.items()}
        return [[combined[col] for col in sorted(combined)]], spans
    if len(middle) == 1 and len(bands[0]) < len(bands[2]):
        col, cell = next(iter(middle.items()))
        left, right = cell_bounds(cell)
        outer = (col == 0 and all(cell_bounds(c)[0] > right+threshold for b in (bands[0], bands[2]) for c in b)
                 or col == len(cuts) and all(cell_bounds(c)[1] < left-threshold for b in (bands[0], bands[2]) for c in b))
        if outer:
            first = sorted([*bands[0], cell], key=lambda c: cell_bounds(c)[0])
            return [first, bands[2]], {id(cell): (col, 2)}
    return bands, spans


def build_header(lines, cuts, thr, bounds, region):
    """Header lines become levels. A line whose every cell has a single-column cell right above it is the wrapped
    second line of those cells; any other line opens the next level. Each cell then covers the columns whose centre
    lies in its zone; a zone stops short of the edge when the level below holds a cell that is not under it."""
    levels = []
    bands, row_spans = header_bands(lines, cuts, thr)
    for cells in bands:
        if levels:
            xs = [cell_bounds(c) for c in levels[-1]]
            targets = []
            for c in cells:
                left, right = cell_bounds(c)
                cx = (left+right)/2
                j = next((j for j in range(len(xs)) if zone(xs, j, region)[0] <= cx <= zone(xs, j, region)[1]), None)
                if j is None or id(levels[-1][j]) in row_spans or len(covers(*zone(xs, j, region), bounds)) != 1:
                    break
                targets.append(j)
            if len(targets) == len(cells) and len(set(targets)) == len(targets):
                for j, cell in zip(targets, cells):
                    levels[-1][j].extend(cell)
                continue
        levels.append(cells)
    out = []
    for k, level in enumerate(levels):
        xs = [cell_bounds(c) for c in level]
        for i, ws in enumerate(level):
            if id(ws) in row_spans:
                col, span = row_spans[id(ws)]
                out.append({"row": k+1, "col": col+1, "col_span": 1, "row_span": span, "words": ws})
                continue
            cols = covers(*zone(xs, i, region), bounds)
            first, last = i == 0, i == len(level)-1
            if cols and (first and xs[i][0] > region[0]+6 or last and xs[i][1] < region[2]-6):
                # a centred cell at the end of its level spans the run of columns it is centred on, not everything
                # out to the table edge (a row-spanning "Tasks" beside it is a cell of its own)
                runs = [[a, b] for a in cols for b in cols if a <= b]
                if first and not last:
                    runs = [[a, cols[-1]] for a in cols]
                elif last and not first:
                    runs = [[cols[0], b] for b in cols]
                centre = (xs[i][0]+xs[i][1])/2
                a, b = min(runs, key=lambda r: (abs((bounds[r[0]]+bounds[r[1]+1])/2-centre), -(r[1]-r[0])))
                cols = list(range(a, b+1))
            cols = cols or [column_of(ws[0], cuts)]
            out.append({"row": k+1, "col": cols[0]+1, "col_span": len(cols), "words": ws})
    return out, len(levels)


def fold_data(lines, cuts, thr, size, rules, region):
    """A data line that fills a single column the row above fills too, right below it with no rule between and with a
    long cell above, is the wrapped remainder of that cell rather than a row of its own."""
    rows = []
    for line in lines:
        prev = rows[-1] if rows else None
        fills = {column_of(w, cuts) for w in line["words"]}
        above = {column_of(w, cuts) for w in prev["words"]} if prev else set()
        pitch = line["y"]-prev["y"] if prev else 0
        cx = (line["words"][0]["bbox"][0]+line["words"][-1]["bbox"][2])/2
        long_above = prev is not None and any(
            max((w["bbox"][2] for w in prev["words"] if column_of(w, cuts) == col), default=0)
            - min((w["bbox"][0] for w in prev["words"] if column_of(w, cuts) == col), default=0) >= 30 for col in fills)
        if (prev and len(fills) == 1 and fills <= above and long_above and not straddles(line, cuts, thr)
                and 0 < pitch <= 1.35*size and not any(prev["y"] < y < line["y"] for y in rules)
                and not all(numeric(w["t"]) for w in line["words"])
                and abs(cx-(region[0]+region[2])/2) >= .12*(region[2]-region[0])):
            prev["words"] = sorted(prev["words"]+line["words"], key=lambda w: w["bbox"][0])
            continue
        rows.append(line)
    return rows


def row_groups(lines, rules, cuts):
    """Attach a centred first-column marker to its rule-delimited data rows."""
    result = []
    bounds = [-float("inf"), *rules, float("inf")]
    for top, bottom in zip(bounds, bounds[1:]):
        band = [line for line in lines if top <= line["y"] < bottom]
        markers = [w for line in band for w in line["words"]
                   if column_of(w, cuts) == 0 and re.fullmatch(r"\([A-Z]\)", w["t"])]
        if len(markers) != 1:
            result.extend(band)
            continue
        marker = markers[0]
        rows = [line | {"words": [w for w in line["words"] if w is not marker]} for line in band]
        rows = [line for line in rows if line["words"]]
        if len(rows) < 2 or any(not any(numeric(w["t"]) for w in line["words"])
                                or any(column_of(w, cuts) == 0 for w in line["words"]) for line in rows):
            result.extend(band)
            continue
        first, last = rows[0]["y"], rows[-1]["y"]
        if not first <= marker["y"] <= last or abs(marker["y"]-(first+last)/2) > .25*(last-first):
            result.extend(band)
            continue
        for line in rows:
            line["row_group"] = marker["t"]
        rows[0].update(group_word=marker, group_span=len(rows))
        result.extend(rows)
    return result


def ruled_merge(words, row, cells, cuts, vertical):
    """Use bounding vertical strokes for a centred prose cell spanning empty columns."""
    if len(words) < 3 or sum(len(w["t"]) for w in words) < 16:
        return None
    x0, x1 = cell_bounds(words)
    if sum(x0 < cut[2] < x1 for cut in cuts) < 2:
        return None
    active = [x for x, y0, y1 in vertical if y0-.5 <= row["y"] <= y1+.5]
    left = max((x for x in active if x < x0), default=None)
    right = min((x for x in active if x > x1), default=None)
    if left is None or right is None or abs((left+right-x0-x1)/2) > .10*(right-left):
        return None
    if any(other is not words and left < (sum(cell_bounds(other))/2) < right for other in cells):
        return None
    columns = [min(range(len(cuts)), key=lambda j: abs(cuts[j][2]-x)) for x in (left, right)]
    first, end = columns
    if first >= end or any(not cuts[j][0]-3 <= x <= cuts[j][1]+3 for j, x in zip(columns, (left, right))):
        return None
    return list(range(first+1, end+1))


def grid(words, region, rules=(), vertical=()):
    """Rows, columns and cells of the words inside a ruled region."""
    if len(words) < 4:
        return None
    size = median(w["size"] for w in words)
    lines = []
    for w in sorted(words, key=lambda w: (w["y"], w["bbox"][0])):
        if lines and abs(lines[-1]["y"]-w["y"]) <= .45*size:
            lines[-1]["words"].append(w)
        else:
            lines.append({"y": w["y"], "words": [w]})
    for line in lines:
        line["words"].sort(key=lambda w: w["bbox"][0])
        line["y"] = median(w["y"] for w in line["words"])
    thr = max(4., .6*size)
    cuts = separators(lines, thr, region[0], region[2])
    if not cuts:
        return None
    bounds = [region[0], *(c[2] for c in cuts), region[2]]
    # header: leading lines up to the one that follows a full-width inner rule and looks like data (two numeric
    # cells, or a single section cell); without any inner rule, up to the first line with two numeric cells
    count = 0
    for i, line in enumerate(lines):
        cells = cut_cells(line, cuts, thr, True)
        after_rule = i > 0 and any(lines[i-1]["y"] < y < line["y"] for y in rules)
        numeric_cells = sum(numeric(" ".join(w["t"] for w in c)) for c in cells)
        # data starts after a rule unless the line splits the header further (more cells, nothing numeric);
        # in a table without inner rules, at the first line with numbers in several cells
        refines = i > 0 and len(cells) > max(len(cut_cells(h, cuts, thr, True)) for h in lines[:i]) and not numeric_cells
        if (after_rule and not refines) or (not rules and (len(cells) == 1 or numeric_cells)):
            break
        count += 1
    data = row_groups(fold_data(lines[count:], cuts, thr, size, sorted(rules), region), sorted(rules), cuts)
    header_lines = lines[:count]
    annotation = []
    if len(header_lines) > 1:
        last = cut_cells(header_lines[-1], cuts, thr, True)
        strings = [" ".join(w["t"] for w in cell) for cell in last]
        counts = [bool(re.fullmatch(r"\d+(?:\.\d+)?[kKmM]", text)) for text in strings]
        if sum(counts) >= 3 and all(is_count or text in ("-", "–", "—")
                                    for is_count, text in zip(counts, strings)):
            annotation = header_lines[-1:]
            header_lines = header_lines[:-1]
    header, levels = build_header(header_lines, cuts, thr, bounds, region)
    cells = list(header)
    for i, line in enumerate([*annotation, *data]):
        number = levels+i+1
        if "group_word" in line:
            cells.append({"row": number, "col": 1, "col_span": 1, "row_span": line["group_span"],
                          "words": [line["group_word"]], "row_group": line["row_group"]})
        line_cells = cut_cells(line, cuts, thr, False)
        for ws in line_cells:
            b = rect_union([w["bbox"] for w in ws])
            cols = [j for j in range(len(bounds)-1) if min(b[2], bounds[j+1])-max(b[0], bounds[j]) > 1.5]
            if not cols:
                cols = [min(column_of(ws[0], cuts), len(cuts)-1)]
            cols = ruled_merge(ws, line, line_cells, cuts, vertical) or cols
            cell = {"row": number, "col": cols[0]+1, "col_span": len(cols), "words": ws, "bbox": b}
            if "row_group" in line:
                cell["row_group"] = line["row_group"]
            if i < len(annotation):
                cell["row_role"] = "header_annotation"
            cells.append(cell)
    for c in cells:
        c.setdefault("bbox", rect_union([w["bbox"] for w in c["words"]]))
        c["text"] = expand(" ".join(w["t"] for w in c["words"]))
    return {"rows": levels+len(annotation)+len(data), "cols": len(bounds)-1, "cells": cells, "header_rows": levels}


def finish(structure, caption, source):
    """Header paths, row headers, values and a flat text for a validated grid."""
    cells = structure["cells"]
    header = structure["header_rows"]
    lookup = {(c["row"], c["col"]): c for c in cells if c["row"] <= header}
    for c in cells:
        words = c.pop("words", None)
        if words:
            linear = " ".join(w.get("linear", w["t"]) for w in words)
            if linear != c["text"]:
                c["linear"] = linear
        path = []
        for h in range(1, header+1):
            for (r, col), hc in lookup.items():
                if r == h and col <= c["col"] < col+hc["col_span"] and hc["text"] and (not path or path[-1] != hc["text"]):
                    path.append(hc["text"])
        c["header_path"] = path
    data = [c for c in cells if c["row"] > header and c.get("row_role") != "header_annotation"]
    row_header_cols = []
    for j in range(1, structure["cols"]+1):
        column = [c for c in data if c["col"] == j and c["col_span"] == 1 and c["text"]]
        # leading columns that read as labels (words, not values or big-O formulas)
        if column and sum(not numeric(c["text"]) and not re.match(r"^[Oo]\(", c["text"]) and bool(re.search(r"[A-Za-z一-鿿]", c["text"])) for c in column) >= .6*len(column):
            row_header_cols.append(j)
        else:
            break
    for c in cells:
        label = [x.get("linear") or x["text"] for x in data if x["row"] == c["row"] and x["col"] in row_header_cols and x["text"]]
        c["row_header"] = " | ".join(dict.fromkeys(label)) or c.get("row_group", "")
        c["value"] = float(c["text"].rstrip("%").replace(",", "")) if PLAIN.match(c["text"]) else None
        c["unit"] = "%" if "%" in c["text"] and c["value"] is not None else None
        c["source"] = source
    structure.update(row_header_cols=row_header_cols, confidence="caption" if caption else "content",
                     label=f"Table {CAPTION.match(caption).group(1)}" if caption else "")
    structure["header_paths"] = [next((c["header_path"] for c in cells if c["row"] > header and c["col"] == j), []) for j in range(1, structure["cols"]+1)]
    structure["text"] = table_text(structure)
    return structure


def table_text(structure):
    grid_rows = {}
    for c in structure["cells"]:
        grid_rows.setdefault(c["row"], {})[c["col"]] = c["text"]
    return "\n".join(" | ".join(row.get(j, "") for j in range(1, structure["cols"]+1)) for _, row in sorted(grid_rows.items()))


def plausible(structure, caption):
    """False boxes from PyMuPDF and stray rules are dropped here: too small, too empty or not tabular."""
    cells = structure["cells"]
    filled = [c for c in cells if c["text"]]
    rows, cols = structure["rows"], structure["cols"]
    share = sum(numeric(c["text"]) for c in filled)/max(1, len(filled))
    structure["numeric_share"] = round(share, 2)
    if rows < 2 or cols < 2 or len(filled) < 4:
        return False
    return True if caption else len(filled)/(rows*cols) >= .5 and share >= .25


def nearby_caption(region, captions, pattern, limit):
    """The closest caption line of one kind above or below a region, within `limit` points."""
    best = None
    for item in captions:
        if not pattern.match(item["text"].strip()):
            continue
        b = item["bbox"]
        if min(region[2], b[2])-max(region[0], b[0]) <= 0:
            continue
        gap = max(region[1]-b[3], b[1]-region[3], 0)
        if gap <= limit and (best is None or gap < best[0]):
            best = (gap, item)
    return best[1] if best else None


def accept(structure, region, captions):
    """Confirm or demote a candidate using the captions around it."""
    table = nearby_caption(region, captions, CAPTION, 80)
    if nearby_caption(region, captions, FIGURE, 30) and not table:
        return False, None
    return plausible(structure, table["text"] if table else ""), table


def ruled(all_strokes, lines, captions, taken, vertical=()):
    """Tables delimited by horizontal rules only, which no built-in strategy resolves into cells."""
    words = [w for n in lines for w in n["words"]]
    out = []
    for run in rule_runs(all_strokes, lines):
        region = [run[0][0]-1, run[0][1]-1, run[0][2]+1, run[-1][1]+1]
        if region[3]-region[1] < 8 or any(min(region[2], t[2])-max(region[0], t[0]) > .5*(region[2]-region[0]) for t in taken):
            continue
        if len(run) < 3 and not nearby_caption(region, captions, CAPTION, 60):
            continue
        inside = [w for w in words if region[0]-1 <= (w["bbox"][0]+w["bbox"][2])/2 <= region[2]+1 and region[1] <= w["bbox"][1] and w["bbox"][3] <= region[3]+1]
        dividers = [r for r in vertical if region[0] < r[0] < region[2] and r[1] < region[3] and r[2] > region[1]]
        structure = grid(inside, region, [s[1] for s in run[1:-1]], dividers)
        if not structure:
            continue
        structure.update(kind="table_candidate", bbox=region, rules=[s[1] for s in run], source="rules")
        accepted, caption = accept(structure, region, captions)
        if not accepted:
            continue
        if caption:
            structure["caption_bbox"] = caption["bbox"]
        out.append(finish(structure, caption["text"] if caption else "", "rules"))
    for s in out:
        s["kind"] = "table" if s["label"] else "table_candidate"
    return out


def builtin(page, captions, taken=()):
    """PyMuPDF's fully ruled grids after the same false-box filter, outside regions already reconstructed."""
    out = []
    try:
        found = page.find_tables(strategy="lines_strict").tables
    except (AttributeError, RuntimeError, ValueError) as err:
        return out, f"ruled-grid extraction unavailable: {err}"
    for t in found:
        values = t.extract()
        cells = []
        for i, row in enumerate(t.rows):
            for j, rect in enumerate(row.cells):
                if rect is not None:
                    cells.append({"row": i+1, "col": j+1, "col_span": 1, "bbox": [round(v, 3) for v in rect], "text": expand(values[i][j] or "")})
        if not cells or any(min(t.bbox[2], k[2])-max(t.bbox[0], k[0]) > 0 and min(t.bbox[3], k[3])-max(t.bbox[1], k[1]) > 0
                            and (min(t.bbox[2], k[2])-max(t.bbox[0], k[0]))*(min(t.bbox[3], k[3])-max(t.bbox[1], k[1])) > .5*(t.bbox[2]-t.bbox[0])*(t.bbox[3]-t.bbox[1]) for k in taken):
            continue
        structure = {"kind": "table_candidate", "bbox": [round(v, 3) for v in t.bbox], "cells": cells,
                     "rows": len(values), "cols": t.col_count, "source": "pymupdf:lines_strict"}
        present = {(c["row"], c["col"]) for c in cells}
        for c in cells:
            c["col_span"] = 1+sum(1 for j in range(c["col"]+1, structure["cols"]+1) if (c["row"], j) not in present)
        header = 0
        for i in range(1, min(structure["rows"], 4)):
            row = [c for c in cells if c["row"] == i and c["text"]]
            if not row or sum(numeric(c["text"]) for c in row) >= .5*len(row):
                break
            header = i
        structure["header_rows"] = header
        accepted, caption = accept(structure, structure["bbox"], captions)
        if not accepted:
            continue
        if caption:
            structure["caption_bbox"] = caption["bbox"]
        out.append(finish(structure, caption["text"] if caption else "", "pymupdf:lines_strict"))
    for s in out:
        s["kind"] = "table" if s["label"] else "table_candidate"
    return out, None


def merge_continuations(records, write):
    """Join adjacent segments with repeated headers and compatible column geometry."""
    parents = {}
    datasets = {d["page"]: d for d in records}
    changed = set()
    for data, nxt in zip(records, records[1:]):
        if nxt["page"] != data["page"]+1:
            continue
        for b in data["blocks"]:
            if b["kind"] != "table" or b["bbox"][3] < .75*data["height"]:
                continue
            root, first_block = parents.get((data["page"], b["n"]), (data, b))
            first_info = root["tables"]["tables"][str(first_block["n"])]
            header_rows = first_info["header_rows"]
            if not header_rows:
                continue
            for u in nxt["blocks"]:
                if (u["kind"] not in ("table", "table_candidate") or u["bbox"][1] > .24*nxt["height"]
                        or abs(u["bbox"][0]-b["bbox"][0]) > 6 or abs(u["bbox"][2]-b["bbox"][2]) > 6
                        or u["cols"] != b["cols"] or u.get("continued_from")
                        or u["label"] and u["label"] != first_block["label"]):
                    continue
                second_info = nxt["tables"]["tables"][str(u["n"])]
                if second_info["header_rows"] != header_rows:
                    continue
                def header_cells(info):
                    return sorted((c["row"], c["col"], c["col_span"], " ".join(c["text"].split()),
                                   c["bbox"][0], c["bbox"][2])
                                  for c in info["cells"] if c["row"] <= header_rows)

                head, repeat = header_cells(first_info), header_cells(second_info)
                if (not head or len(head) != len(repeat) or any(
                    a[:4] != r[:4] or abs(a[4]-r[4]) > 6 or abs(a[5]-r[5]) > 6 for a, r in zip(head, repeat)
                )):
                    continue
                offset = first_block["rows"]-header_rows
                added = u["rows"]-header_rows
                first_block.setdefault("segments", []).append({"page": nxt["page"], "block": u["n"], "bbox": u["bbox"], "rows": added})
                first_block["rows"] += added
                first_info.update(segments=first_block["segments"], rows=first_block["rows"])
                u.update(kind="table", label=first_block["label"],
                         continued_from={"page": root["page"], "block": first_block["n"]}, header_inherited=False,
                         merge_evidence=["matching horizontal extent and header cell positions within 6 pt",
                                         "adjacent page edges", "repeated header text"])
                second_info.update({k: u[k] for k in ("kind", "label", "continued_from", "header_inherited", "merge_evidence")})
                for c in second_info["cells"]:
                    c["repeated_header"] = c["row"] <= header_rows
                    if not c["repeated_header"]:
                        c["row"] += offset
                parents[(nxt["page"], u["n"])] = (root, first_block)
                changed.update((root["page"], nxt["page"]))
                break
    for number in sorted(changed):
        write(datasets[number])
