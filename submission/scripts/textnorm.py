"""Text normalisation shared by the indexer and the quote checker."""
import re

LIGATURES = {"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl", "\ufb05": "st", "\ufb06": "st"}
_LIGATURE = re.compile("[" + "".join(LIGATURES) + "]")
CJK = re.compile(r"[\u2e80-\u2eff\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uff00-\uffef]")
_LINE_HYPHEN = re.compile(r"(?<=[A-Za-z])[-\u00ad][ \t]*\r?\n[ \t]*(?=[a-z])")


def expand(text):
    """Expand the seven Latin ligatures only; CJK punctuation and everything else stays as extracted."""
    return _LIGATURE.sub(lambda m: LIGATURES[m.group()], text) if _LIGATURE.search(text) else text


def flow(text, corpus=None):
    """Paragraph text with repaired line breaks. A hyphen at a line end followed by a lowercase word is a
    syllable break unless the document itself prints the compound with its hyphen (`corpus`: the whole
    document text, in which both spellings are counted) or the left part is a prefix that keeps it.
    Returns (joined, joins); each join records the two spellings and the one chosen."""
    joins = []
    lines = text.split("\n")
    out = lines[0] if lines else ""
    for line in lines[1:]:
        if out.endswith("-") and line[:1].islower():
            left, right = out.rsplit(" ", 1)[-1][:-1], line.split(" ", 1)[0]
            hyphenated, joined = left+"-"+right, left+right
            if corpus is not None:
                count = lambda w: len(re.findall(r"(?<![\w-])"+re.escape(w)+r"(?![\w-])", corpus, re.I))
                h, j = count(hyphenated), count(joined)
                keep = h > j if h or j else left.lower() in PREFIXES
            else:
                keep = left.lower() in PREFIXES
            joins.append({"before": left+"- "+right, "after": hyphenated if keep else joined, "kept_hyphen": keep})
            out = out[:-1]+("-" if keep else "")+line
        elif out and line and CJK.match(out[-1]) and CJK.match(line[0]):
            out += line
        else:
            out += " "+line
    return out, joins


PREFIXES = {"non", "self", "cross", "multi", "semi", "fine", "state", "well", "long", "short", "high", "low", "large", "small",
            "real", "mid", "post", "anti", "auto", "two", "three", "single", "double", "zero", "few", "one", "end", "token",
            "sentence", "open", "closed", "weak", "strong", "full", "half", "deep", "wide", "scale", "grid", "knowledge",
            "context", "word", "character", "document", "human", "machine", "user", "design", "decision", "model", "based",
            "layer", "image", "video", "speech", "object", "scene", "relation", "edge", "node", "shared", "mixed", "joint",
            "mean", "sum", "top", "bottom", "left", "right", "first", "second", "third", "last", "next", "same", "specific",
            "constant", "fixed", "learned", "supervised", "unified", "forward", "backward", "student", "teacher", "input",
            "output", "question", "answer", "warm", "cold", "soft", "hard", "smooth", "flat", "batch", "weight", "sample",
            "stack", "blend", "match", "pair", "chain", "table", "column", "value", "query", "mask", "feature", "vector",
            "tensor", "sequence", "span", "speaker", "role", "policy", "agent", "reward", "action", "goal", "task", "domain",
            "source", "target", "reference", "ground", "truth", "pseudo", "ill", "most", "best", "least"}


def quote_forms(text):
    """Spellings accepted for a quote. Case stays strict; only whitespace, ligatures and line-end hyphens vary."""
    raw = " ".join(text.split())
    base = " ".join(expand(text).split())
    joined = " ".join(_LINE_HYPHEN.sub("", expand(text)).split())
    kept = " ".join(_LINE_HYPHEN.sub("-", text).split())  # raw text: no ligature shortcut across forms
    return {"exact": raw, "ligature": base, "dehyphenated": joined, "hyphenated": kept}


def quote_match(quote, text):
    """Name of the equivalence that lets `quote` occur in `text`, else None. A kept compound
    hyphen (non-probabilistic) must match the paper's line break non-\\nprobabilistic too."""
    q, t = quote_forms(quote), quote_forms(text)
    for name in ("exact", "ligature", "dehyphenated"):
        if q[name] and (q[name] in t[name] or q[name] in t["hyphenated"]):
            return name
    return None
