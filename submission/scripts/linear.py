"""Script geometry by baseline, accent repair and formula linearisation (^{}, _{}, fractions, radicals)."""
import re
import unicodedata

from textnorm import expand

MATH_FONT = re.compile(r"CMMI|CMSY|CMEX|MSBM|MSAM|CMMIB|CMBSY|Euclid|MTMI|MTSY|MTEX|Symbol|STIX|XITS|AsanaMath|Math|MthSy|MthIt", re.I)
MATH_CHAR = re.compile(r"[\u0370-\u03ff\u1d26-\u1d6a\u2200-\u22ff\u2190-\u21ff]")
SPACING_ACCENT = {"\u00b4": "\u0301", "\u02cb": "\u0300", "\u02c6": "\u0302", "\u005e": "\u0302", "\u00af": "\u0304",
                  "\u00a8": "\u0308", "\u02c7": "\u030c", "\u02d8": "\u0306", "\u02d9": "\u0307", "\u00b8": "\u0327",
                  "\u02dd": "\u030b", "\u02db": "\u0328", "\u02da": "\u030a", "\u02dc": "\u0303", "\u02c0": "\u030f",
                  "\u02c1": "\u0311", "\u02c5": "\u0330", "\u02c2": "\u0313", "\u02c3": "\u0314"}
ACCENT_CHARS = set(SPACING_ACCENT) | {chr(c) for c in range(0x300, 0x370)}
PRIMES = "\u2032\u2033\u2034\u2035\u2057"
BIG_OPS = "\u2211\u220f\u222b\u222e\u22c0\u22c1\u22c2\u22c3\u2a00-\u2a1b"
RADICAL = "\u221a"
DOUBLE_STRUCK = {"C": "\u2102", "H": "\u210d", "N": "\u2115", "P": "\u2119", "Q": "\u211a", "R": "\u211d", "Z": "\u2124"}
BIG_OPERATOR = {"P": "\u2211", "Q": "\u220f", "R": "\u2210", "S": "\u2211", "T": "\u220f"}


def combining(char):
    return char if "\u0300" <= char <= "\u036f" else SPACING_ACCENT.get(char)


def glyph(char, font):
    """Set symbols whose text layer is a plain letter: MSBM blackboard letters and CMEX display operators."""
    if "MSBM" in font:
        return DOUBLE_STRUCK.get(char, char)
    return BIG_OPERATOR.get(char, char) if "CMEX" in font and not char.islower() else char


def is_accent_span(span):
    t = span["text"].strip()
    return len(t) == 1 and t in ACCENT_CHARS


def attach_accents(lines):
    """An accent glyph typeset as its own run (pdfTeX writes the accent, then the letter, often on another
    baseline and with a misleading box) is moved in front of the letter: the first span of the next line of
    the same text block when that starts with a letter."""
    by_group = {}
    for line in lines:
        by_group.setdefault(line["group"], []).append(line)
    moved = set()
    for members in by_group.values():
        for line, following in zip(members, members[1:]):
            if not line["spans"] or not following["spans"]:
                continue
            tail = line["spans"][-1]
            if not (is_accent_span(tail) and tail.get("chars")):
                continue
            if not following["spans"][0].get("chars") or not following["spans"][0]["chars"][0]["c"].isalpha():
                continue
            tail["hat"] = True
            tail["origin"] = [following["spans"][0]["origin"][0]-.1, tail["origin"][1]]
            following["spans"].insert(0, tail)
            line["spans"].remove(tail)
            if not line["spans"]:
                moved.add(id(line))
    return [line for line in lines if id(line) not in moved]


def runs_of(spans):
    """Spans of one size on one baseline that sit next to each other form a run: "model", "-0.5", "pos,2i"."""
    rows = []
    for s in sorted(spans, key=lambda s: (s["origin"][1], s["origin"][0])):
        if rows and abs(rows[-1]["y"]-s["origin"][1]) <= .3*s["size"]:
            rows[-1]["spans"].append(s)
        else:
            rows.append({"y": s["origin"][1], "spans": [s]})
    runs = []
    for row in rows:
        for s in sorted(row["spans"], key=lambda s: s["origin"][0]):
            if runs and runs[-1][-1] in row["spans"] and abs(runs[-1][0]["size"]-s["size"]) <= .05 and -.5 <= s["bbox"][0]-runs[-1][-1]["bbox"][2] <= 2.5:
                runs[-1].append(s)
            else:
                runs.append([s])
    for run in runs:
        run.sort(key=lambda s: s["origin"][0])
    return runs


def mark_scripts(spans, bars=()):
    """Label sub/superscripts by geometry. pdfTeX drops a subscript by only ~10 % of the base size and raises a
    superscript by ~35 %, so a run is judged against the nearest preceding run of at least its size on a
    neighbouring baseline: raised 15-50 % of that size -> superscript, lowered 7-35 % -> subscript; anything else
    (a numerator or denominator set in script size) is a base of its own row."""
    spans = [s for s in spans if s["text"].strip()]
    for s in spans:
        s["radical"] = s["text"].strip() == RADICAL
    runs = runs_of(spans)
    for run in runs:
        first, last = run[0], run[-1]
        script, ref = None, None
        if not set(first["text"].strip()) <= set(PRIMES):
            near = [(other[-1], first["bbox"][0]-other[-1]["bbox"][2]) for other in runs
                    if other is not run and not other[0].get("accent") and other[0]["size"] >= first["size"]*.95
                    and abs(other[0]["origin"][1]-first["origin"][1]) <= .8*other[0]["size"] and -.5 <= first["bbox"][0]-other[-1]["bbox"][2] <= 2.5*other[0]["size"]]
            if near:
                n, gap = min(near, key=lambda item: (round(item[1], 1), abs(item[0]["origin"][1]-first["origin"][1])))
                r = (first["origin"][1]-n["origin"][1])/n["size"]
                if not any(min(last["bbox"][2], b[2])-max(first["bbox"][0], b[0]) > 0 and min(first["origin"][1], n["origin"][1])-1 < b[1] < max(first["origin"][1], n["origin"][1])+1 for b in bars):
                    script = ("superscript" if -.5 <= r <= -.15 or first["flags"] & 1 and r <= -.1 else
                              "subscript" if .07 <= r <= .35 else None)
                    ref = n
        for s in run:
            s["script"], s["ref"] = script, ref


def prepare(line, bars=()):
    """Mark sub/superscripts, compose accents, build words."""
    spans = [s for s in line["spans"] if s["text"].strip()]
    if not spans:
        line.update(words=[], scripts=False, text="")
        return
    order = sorted(spans, key=lambda s: (s["origin"][0], s["origin"][1]))
    mark_scripts(order, bars)
    line["scripts"] = any(s.get("script") for s in order)
    listed = line["spans"]
    for i, s in enumerate(listed):
        if not is_accent_span(s) or i+1 >= len(listed) or not listed[i+1]["chars"]:
            continue
        first = listed[i+1]["chars"][0]
        a, f = s["chars"][0]["bbox"], first["bbox"]
        above = abs((a[0]+a[2])/2-(f[0]+f[2])/2) <= .75*(f[2]-f[0]+.5) and s["origin"][1] < listed[i+1]["origin"][1]-.3*s["size"]
        if s.get("hat") or above and s["size"] <= .88*max(x["size"] for x in order):
            s["accent"] = True
            listed[i+1]["lead"] = unicodedata.normalize("NFC", first["c"]+combining(s["text"].strip()))
    words, current = [], None
    for s in order:
        if s.get("accent"):
            continue
        s["text"] = "".join(glyph(c["c"], s["font"]) if k or "lead" not in s else s["lead"] for k, c in enumerate(s["chars"]))
        for k, c in enumerate(s["chars"]):
            if c["c"].isspace():
                if current:
                    words.append(current)
                current = None
                continue
            if current and c["bbox"][0]-current["bbox"][2] > .25*s["size"]:
                words.append(current)
                current = None
            if current is None:
                current = {"t": "", "bbox": list(c["bbox"]), "size": 0, "y": None, "linear": "", "open": None}
            piece = s["lead"] if k == 0 and "lead" in s else glyph(c["c"], s["font"])
            current["t"] += piece
            if s.get("script") != current["open"]:
                current["linear"] += "}" if current["open"] else ""
                current["open"] = s.get("script")
                current["linear"] += ("^{" if s.get("script") == "superscript" else "_{") if s.get("script") else ""
            current["linear"] += piece
            b = current["bbox"]
            current["bbox"] = [min(b[0], c["bbox"][0]), min(b[1], c["bbox"][1]), max(b[2], c["bbox"][2]), max(b[3], c["bbox"][3])]
            if s["size"] > current["size"]:
                current["size"], current["y"] = s["size"], c["origin"][1]
    if current:
        words.append(current)
    for w in words:
        if w["open"]:
            w["linear"] += "}"
        del w["open"]
        if w["linear"] == w["t"]:
            del w["linear"]
        else:
            w["linear"] = expand(w["linear"])
    line["text"] = plain_text(line)
    line["words"] = sorted(words, key=lambda w: w["bbox"][0])
    line["text_linear"] = linear_spans([s for s in line["spans"] if not s.get("accent")]) if line["scripts"] or any("lead" in s for s in spans) else None
    for s in line["spans"]:
        for key in ("chars", "lead"):
            s.pop(key, None)


def plain_text(line):
    """Span texts in reading order: the main baseline left to right, with anything raised or lowered (a fraction,
    a detached accent) inserted where it sits. A gap wider than a space between neighbours becomes a space."""
    spans = [s for s in line["spans"] if not s.get("accent")]
    rows = []
    for s in sorted(spans, key=lambda s: (s["origin"][1], s["origin"][0])):
        if rows and abs(rows[-1][0]-s["origin"][1]) <= .35*s["size"]:
            rows[-1][1].append(s)
        else:
            rows.append([s["origin"][1], [s]])
    main = max(rows, key=lambda r: sum(len(x["text"]) for x in r[1]))[1] if rows else []
    main = sorted(main, key=lambda s: s["origin"][0])
    others = sorted((s for s in spans if s not in main), key=lambda s: (s["origin"][1], s["origin"][0]))
    ordered = []
    for s in main:
        ordered += [o for o in others if o["origin"][0] < s["origin"][0] and o not in ordered]
        ordered.append(s)
    ordered += [o for o in others if o not in ordered]
    text, previous = "", None
    for s in ordered:
        if previous is not None and s["bbox"][0]-previous["bbox"][2] > .15*s["size"] and not text.endswith(" "):
            text += " "
        text += expand(s["text"])
        previous = s
    return text


def span_text(s):
    t = expand(s["text"])
    return s["lead"]+t[1:] if "lead" in s and t else t


def linear_spans(spans, space=.15):
    """Spans in reading order with ^{}/_{} marks and composed accents. Scripts of one base share a marker, a script
    whose base is itself a script is nested inside it, and among two scripts on one base the lower one comes first."""
    out, pending, last = "", [], None

    def emit(group):
        nonlocal out
        if not group:
            return
        group = sorted(group, key=lambda s: (round(s["origin"][0]), -s["origin"][1]))
        out += "^{" if group[0]["script"] == "superscript" else "_{"
        for s in group:
            out += span_text(s).strip()
            emit_all([c for c in pending if c.get("ref") is s])
        out += "}"

    def emit_all(scripts):
        nonlocal out
        for kind in ("subscript", "superscript"):
            emit([s for s in scripts if s["script"] == kind])

    def flush():
        nonlocal out, pending, last
        top = [s for s in pending if not any(s.get("ref") is t for t in pending)]
        emit_all(top)
        if top:
            last = max(top, key=lambda c: c["bbox"][2])
        pending = []
    for s in spans:
        if s.get("script"):
            pending.append(s)
            continue
        flush()
        t = span_text(s)
        if last is not None and not t.startswith(" ") and not out.endswith(" ") and s["bbox"][0]-last["bbox"][2] > space*s["size"]:
            out += " "
        out += t
        last = s
    flush()
    return expand(out)


def math_share(line):
    """Share of characters set in a math font, a script or a math symbol."""
    total = count = 0
    for s in line["spans"]:
        t = s["text"].strip()
        if t:
            total += len(t)
            count += len(t) if s.get("script") or MATH_FONT.search(s["font"]) or MATH_CHAR.search(t) else 0
    return count/max(1, total)


def overlap(a, b, pad=0):
    return min(a[2], b[2])+pad > max(a[0], b[0])-pad and min(a[3], b[3])+pad > max(a[1], b[1])-pad


def absorb(target, fragment):
    """Take the spans and words of a short math fragment printed beside a text line into that line."""
    target["spans"] = sorted(target["spans"]+fragment["spans"], key=lambda s: (s["origin"][0], s["origin"][1]))
    target["words"] = sorted(target["words"]+fragment["words"], key=lambda w: w["bbox"][0])
    target["bbox"] = [min(target["bbox"][0], fragment["bbox"][0]), min(target["bbox"][1], fragment["bbox"][1]),
                      max(target["bbox"][2], fragment["bbox"][2]), max(target["bbox"][3], fragment["bbox"][3])]


def inline_owner(span):
    text = span["text"].strip()
    return len(text) == 1 and (text in BIG_OPS or text in DOUBLE_STRUCK.values())


def join_inline_owners(visible):
    """Read adjacent PDF runs of an inline formula on the prose baseline."""
    consumed = set()
    for line in sorted(visible, key=lambda item: item["bbox"][0]):
        if id(line) in consumed or line["kind"] not in ("text", "footnote"):
            continue
        prose = next((s for s in line["spans"] if re.search(r"[A-Za-z]{3,}\s+[A-Za-z]{3,}", s["text"])), None)
        if prose is None:
            continue
        y, size = prose["origin"][1], prose["size"]
        followers = []
        edge = line["bbox"][2]
        for part in sorted(visible, key=lambda item: item["bbox"][0]):
            if (part is line or id(part) in consumed or part["kind"] not in ("text", "formula", "footnote")
                    or part["bbox"][0] < edge-.95*size or part["bbox"][0] > edge+1.05*size
                    or part["bbox"][2] <= edge):
                continue
            starts_with_math = any(MATH_FONT.search(s["font"]) or MATH_CHAR.search(s["text"])
                                   for s in part["spans"][:2])
            shares_baseline = any(s["size"] >= .85*size and abs(s["origin"][1]-y) <= .10*size
                                  for s in part["spans"])
            if starts_with_math and shares_baseline:
                followers.append(part)
                edge = part["bbox"][2]
        if any(inline_owner(s) for part in (line, *followers) for s in part["spans"]):
            for part in followers:
                absorb(line, part)
                consumed.add(id(part))
            line["inline_baseline"] = (y, size)
    visible[:] = [line for line in visible if id(line) not in consumed]


def inline_with_owners(line):
    """Keep geometric limit/exponent sequences attached to the displayed operator."""
    y, size = line["inline_baseline"]
    spans = sorted((s for s in line["spans"] if s["text"].strip() and not s.get("accent")),
                   key=lambda s: (s["origin"][0], s["origin"][1]))
    rebuilt = False
    for i, operator in enumerate(spans):
        if not inline_owner(operator):
            continue
        group = []
        for s in spans[i+1:]:
            dy = s["origin"][1]-y
            if abs(dy) <= .12*size or inline_owner(s) or abs(dy) > .8*size or s["size"] > .9*size:
                break
            if dy > 0 and operator["text"].strip() in DOUBLE_STRUCK.values():
                break
            group.append(s)
        if not group:
            continue
        operator.update(script=None, ref=None)
        preceding = set()
        for s in group:
            if not s.get("script") or id(s.get("ref")) not in preceding:
                s.update(script="superscript" if s["origin"][1] < y else "subscript", ref=operator)
            preceding.add(id(s))
        rebuilt = True
    return linear_spans(spans) if rebuilt else None


def link_fragments(visible, bars):
    """Tie together what the PDF split: a display formula spread over several text blocks (numerator, denominator,
    the rest) gets one id; a short math fragment beside a text line (an inline fraction, a detached accent) joins
    that line; lines with a fraction or several baselines get their linear text rebuilt from geometry."""
    join_inline_owners(visible)
    full = [n for n in visible if n["kind"] in ("text", "caption", "footnote") and len(n["text"].strip()) >= 15]
    short = [n for n in visible if n["kind"] in ("formula", "text") and n not in full and len(n["text"].strip()) <= 40]
    gone = set()
    baseline = lambda n: max(n["spans"], key=lambda s: (s["size"], len(s["text"])))["origin"][1]
    for f in sorted(short, key=lambda n: n["bbox"][0]):
        # the text line whose baseline is closest among those it overlaps or abuts
        near = [t for t in full if min(t["bbox"][3], f["bbox"][3]) > max(t["bbox"][1], f["bbox"][1])
                and min(t["bbox"][2], f["bbox"][2])+8 > max(t["bbox"][0], f["bbox"][0])
                and ("inline_baseline" not in t or abs(t["inline_baseline"][0]-baseline(f)) <= .45*t["inline_baseline"][1])]
        if near:
            absorb(min(near, key=lambda t: abs(baseline(t)-baseline(f))), f)
            gone.add(id(f))
    visible[:] = [n for n in visible if id(n) not in gone]
    frags = sorted((n for n in visible if n["kind"] == "formula"), key=lambda n: n["bbox"][0])
    group = 0
    for f in frags:
        if "formula_id" in f:
            continue
        group += 1
        f["formula_id"], members = group, [f]
        changed = True
        while changed:
            changed = False
            for g in frags:
                if "formula_id" in g:
                    continue
                if any(min(g["bbox"][3], m["bbox"][3])+1 > max(g["bbox"][1], m["bbox"][1]) and min(g["bbox"][2], m["bbox"][2])+12 > max(g["bbox"][0], m["bbox"][0]) for m in members):
                    g["formula_id"], changed = group, True
                    members.append(g)
    groups = {}
    for n in visible:
        if "spans" in n:
            groups.setdefault(n.get("formula_id") if n["kind"] == "formula" else id(n), []).append(n)
    for members in groups.values():
        # scripts are judged across every fragment of one formula, then each line is re-read
        mark_scripts([s for n in members for s in n["spans"] if s["text"].strip()], bars)
        for n in members:
            n["scripts"] = any(s.get("script") for s in n["spans"])
            n["text_linear"] = linear_spans([s for s in n["spans"] if not s.get("accent")]) if n["scripts"] or any("lead" in s for s in n["spans"]) else None
    for n in visible:
        if "spans" not in n:
            continue
        inline = inline_with_owners(n) if "inline_baseline" in n else None
        if inline:
            n["text_linear"] = inline
            n["text"] = plain_text(n)
            continue
        bases = {round(s["origin"][1]) for s in n["spans"] if not s.get("script") and s["text"].strip()}
        if any(overlap([bar[0], bar[1]-.5, bar[2], bar[1]+.5], n["bbox"], 1) for bar in bars) or len(bases) > 1:
            n["text_linear"], n["linear_quality"] = formula_linear([n], bars)
            if n["kind"] != "formula":
                n["text"] = plain_text(n)


def formula_linear(lines, bars):
    """Linearise the spans of one formula (a display block, or a text line with an inline fraction):
    rows top-down, fractions from the rules between rows, radicals from their top rules."""
    spans = [s for line in lines for s in line["spans"] if s["text"].strip() and not s.get("accent")]
    if not spans:
        return "", "partial"
    box = [min(s["bbox"][0] for s in spans), min(s["bbox"][1] for s in spans), max(s["bbox"][2] for s in spans), max(s["bbox"][3] for s in spans)]
    bars = [[b[0], b[1]-.5, b[2], b[1]+.5] for b in bars]
    inside = [b for b in bars if overlap(b, box, 1)]
    vincula = [b for b in inside if any(s.get("radical") and abs(b[0]-s["bbox"][2]) <= 2.5 and s["bbox"][1]-1.5 <= b[1] <= s["origin"][1]+1.5 for s in spans)]
    state = {"quality": "full"}
    text = render(spans, [b for b in inside if b not in vincula], vincula, state)
    return text, state["quality"]


def limits_of(spans):
    """Short spans sitting right above or below a big operator are its limits: id(limit) -> operator."""
    ops = [s for s in spans if s["text"].strip() and s["text"].strip()[0] in BIG_OPS]
    found = {}
    for s in spans:
        if s in ops or s.get("script") or len(s["text"].strip()) > 6:
            continue
        for op in ops:
            cx = (s["bbox"][0]+s["bbox"][2])/2
            if op["bbox"][0]-4 <= cx <= op["bbox"][2]+4 and abs(s["origin"][1]-op["origin"][1]) <= 1.8*op["size"]:
                found[id(s)] = op
    return found


def render(spans, bars, vincula, state):
    """Everything above the topmost rule inside the box goes in parentheses over everything below it; what is
    beside the rule comes before and after. A rule with nothing on one side is not a fraction."""
    bars = [b for b in bars if any(overlap(b, s["bbox"], 2) for s in spans)]
    if not bars:
        return rows_text(spans, vincula, state)
    bar = min(bars, key=lambda b: ((b[1]+b[3])/2, b[0]))
    mid = (bar[1]+bar[3])/2
    over = lambda a, b: min(a[2], b[2])-max(a[0], b[0]) > 0
    is_op = lambda s: s["text"].strip()[:1] in BIG_OPS
    by_id = {id(s): s for s in spans}

    def across_rule(x, y):
        return any(over(x["bbox"], b) and min(x["origin"][1], y["origin"][1])-1 < (b[1]+b[3])/2 < max(x["origin"][1], y["origin"][1])+1 for b in bars)
    limits = {k: op for k, op in limits_of(spans).items() if not across_rule(op, by_id[k])}
    num, den, rest, part = [], [], [], {}

    def place(s, target):
        target.append(s)
        part[id(s)] = target
    for s in spans:
        if id(s) in limits:
            continue  # placed with its operator below
        covered = is_op(s) and bar[0]-2 <= s["bbox"][0] and s["bbox"][2] <= bar[2]+2
        if is_op(s) and not covered or not over(bar, s["bbox"]) or s["bbox"][3]-s["bbox"][1] > 1.4*s["size"] and s["bbox"][1] < mid < s["bbox"][3]:
            place(s, rest)  # an operator beside the rule, or a tall delimiter around it
        elif s.get("radical"):
            place(s, den if any(o is not s and over(bar, o["bbox"]) and o["origin"][1] > mid+.1*o["size"] for o in spans) else num)
        elif s["origin"][1] < mid-.1*s["size"]:
            place(s, num)
        elif s["origin"][1] > mid+.1*s["size"]:
            place(s, den)
        else:
            place(s, rest)
    for limit_id, op in limits.items():
        place(by_id[limit_id], part.get(id(op), rest))
    if not num or not den:
        state["quality"] = "partial"
        return render(spans, [b for b in bars if b is not bar], vincula, state)
    centre = (bar[0]+bar[2])/2
    left = [s for s in rest if (s["bbox"][0]+s["bbox"][2])/2 < centre]
    right = [s for s in rest if s not in left]
    others = [b for b in bars if b is not bar]
    frac = "("+render(num, [b for b in others if b[3] < mid], vincula, state)+")/("+render(den, [b for b in others if b[1] > mid], vincula, state)+")"
    scripts = {s.get("script") for s in num+den}
    if len(scripts) == 1 and None not in scripts and len({id(s.get("ref")) for s in num+den}) == 1:
        frac = ("^{" if scripts.pop() == "superscript" else "_{")+frac+"}"
    return render(left, [b for b in others if b[2] <= bar[0]+1], vincula, state)+frac+render(right, [b for b in others if b[0] >= bar[2]-1], vincula, state)


def rows_text(spans, vincula, state):
    """One row per baseline (scripts follow their base span, a radical its radicand), rows joined top-down."""
    bases = [s for s in spans if not s.get("script")]
    rows = []
    for s in sorted(bases, key=lambda s: (s["origin"][1], s["origin"][0])):
        if rows and abs(rows[-1]["y"]-s["origin"][1]) <= .35*s["size"]:
            rows[-1]["spans"].append(s)
        else:
            rows.append({"y": s["origin"][1], "spans": [s]})
    if not rows and spans:  # nothing but scripts: they keep their own order
        rows.append({"y": min(s["origin"][1] for s in spans), "spans": []})
    for s in spans:
        if s.get("script"):
            owner = next((r for r in rows if s.get("ref") in r["spans"]), rows[-1])
            owner["spans"].append(s)
    for r in rows:
        r["spans"].sort(key=lambda s: s["origin"][0])
    for s in [x for x in spans if x.get("radical")]:
        home = next((r for r in rows if s in r["spans"]), None)
        rule = next((v for v in vincula if abs(v[0]-s["bbox"][2]) <= 2.5), None)
        y = (rule[1]+rule[3])/2 if rule else None
        covered = [o for o in bases if o is not s and (rule and rule[0]-2 <= o["bbox"][0] and o["bbox"][2] <= rule[2]+2 and o["bbox"][1] >= y-1.5
                                                       or not rule and -.5 <= o["bbox"][0]-s["bbox"][2] <= 2.5 and abs(o["origin"][1]-s["origin"][1]) <= s["size"])]
        target = next((r for r in rows if covered and max(covered, key=lambda o: o["size"]) in r["spans"]), None)
        if home and target and target is not home:
            home["spans"].remove(s)
            target["spans"].append(s)
            target["spans"].sort(key=lambda x: x["origin"][0])
    rows = [r for r in rows if r["spans"]]
    for r in rows:
        r["y"] = min((s["origin"][1] for s in r["spans"] if not s.get("script")), default=min(s["origin"][1] for s in r["spans"]))
    rows.sort(key=lambda r: r["y"])
    if len(rows) > 1:
        state["quality"] = "partial"
    out, used = [], set()
    limits = limits_of(spans)
    for row in rows:
        ops = [s for s in row["spans"] if s["text"].strip() and s["text"].strip()[0] in BIG_OPS]
        marks = {}
        for s in ops:
            for other in rows:
                if any(id(x) == k and v is s for x in other["spans"] for k, v in limits.items()) and id(other) not in used:
                    marks[id(s)] = marks.get(id(s), "")+("_{" if other["y"] > row["y"] else "^{")+linear_spans(other["spans"])+"}"
                    used.add(id(other))
        text = linear_spans(row["spans"])
        for s in ops:
            if id(s) in marks:
                i = row["spans"].index(s)
                text = linear_spans(row["spans"][:i+1])+marks[id(s)]+linear_spans(row["spans"][i+1:])
        out.append(text)
    texts = {id(r): o for r, o in zip(rows, out) if id(r) not in used}
    live = [r for r in rows if id(r) in texts]
    weight = lambda r: sum(len(x["text"].strip()) for x in r["spans"])
    anchor = max(live, key=weight) if live else None
    if (anchor and weight(anchor) >= .6*sum(weight(r) for r in live) and any(re.search(r"[A-Za-z]{8,}", x["text"]) for x in anchor["spans"])
            and all(not any(re.search(r"[A-Za-z]{8,}", x["text"]) for x in r["spans"]) for r in live if r is not anchor)):
        # a prose line with raised or lowered pieces beside it: the prose reads left to right and each other
        # row is inserted where its first span sits (not before the whole line)
        others = [r for r in live if r is not anchor]
        pieces = []
        for s in [x for x in anchor["spans"] if not x.get("script")]:
            for r in list(others):
                if min(x["bbox"][0] for x in r["spans"]) < s["bbox"][0]:
                    pieces.append(texts[id(r)])
                    others.remove(r)
            pieces.append(linear_spans([s]+[x for x in anchor["spans"] if x.get("script") and x.get("ref") is s]))
        return "".join(pieces)+"".join(texts[id(r)] for r in others)
    return " ".join(texts[id(r)] for r in live)
