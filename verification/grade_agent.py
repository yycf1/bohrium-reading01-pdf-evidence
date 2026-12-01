"""Grade one agent result.json for the local BERT audit case against hand-verified gold.

Gold values were read from rendered crops of the original pages (gold/*.png), not from the skill.
Usage: python -I grade_agent.py <result.json> <paper.pdf> [--verbose]
"""
import argparse
import json
import re
import sys
from pathlib import Path

import pymupdf as pdf

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

LIG = {"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl", "\ufb05": "st", "\ufb06": "st"}
T2 = (7, (62, 60, 300, 242))   # Table 2 region on page 7
T1 = (6, (62, 62, 540, 160))   # Table 1 region on page 6
F1 = (3, (62, 252, 540, 317))  # Figure 1, including the two token definitions set in the caption
GOLD = {
    "headings": [
        {"number": "4.3", "title": "SQuAD v2.0", "words": "The SQuAD 2.0 task extends the", "region": (7, (60, 528, 300, 610))},
        {"number": "4.4", "title": "SWAG", "words": "The Situations With Adversarial Generations (SWAG)", "region": (7, (300, 412, 540, 450))},
        {"number": "5", "title": "Ablation Studies", "words": "In this section, we perform ablation", "region": (7, (300, 700, 540, 740))},
    ],
    "table2_rows": {
        "BERT_BASE (Single)": {"dev_em": "80.8", "dev_f1": "88.5", "test_em": None, "test_f1": None},
        "BERT_LARGE (Single)": {"dev_em": "84.1", "dev_f1": "90.9", "test_em": None, "test_f1": None},
        "BERT_LARGE (Ens.+TriviaQA)": {"dev_em": "86.2", "dev_f1": "92.2", "test_em": "87.4", "test_f1": "93.2"},
    },
    "table1_values": {"sst2_bert_large": "94.9", "sst2_train_examples": "67k", "mnli_m_mm_openai_gpt": "82.1/81.4"},
    "figure1": {"page": 3, "caption": "Figure 1: Overall pre-training and fine-tuning procedures for BERT. Apart from "
                                      "output layers, the same architectures are used in both pre-training and fine-tuning. "
                                      "The same pre-trained model parameters are used to initialize models for different "
                                      "down-stream tasks. During fine-tuning, all parameters are fine-tuned. "
                                      "[CLS] is a special symbol added in front of every input example, and [SEP] "
                                      "is a special separator token (e.g. separating questions/answers)."},
    "test_f1_above_91_5": ["#1 Ensemble - nlnet", "BERT_LARGE (Sgl.+TriviaQA)", "BERT_LARGE (Ens.+TriviaQA)"],
}


def expand(s):
    for k, v in LIG.items():
        s = s.replace(k, v)
    return s


def norm(s):
    """Lower-case, ligatures expanded, whitespace/hyphens/underscores dropped."""
    return re.sub(r"[\s\-\u2010-\u2015_]+", "", expand(str(s)).lower())


def key(s):
    return re.sub(r"[\s\-_.]+", "", expand(str(s)).lower())


def num(v):
    if v is None:
        return None
    s = str(v).strip()
    return None if s in {"-", "\u2013", "\u2014", "", "null", "None", "n/a", "N/A"} else s.rstrip("%")


def overlap(a, b):
    return max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("result", type=Path)
    ap.add_argument("paper", type=Path)
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()
    raw = args.result.read_text(encoding="utf-8-sig") if args.result.is_file() else ""
    try:
        r = json.loads(raw)
    except Exception as err:
        print(json.dumps({"error": f"result.json unreadable: {err}", "bytes": len(raw)}))
        return
    doc = pdf.open(args.paper)
    right, wrong, notes = 0, 0, []

    def check(label, ok, got, want, note=None):
        nonlocal right, wrong
        if ok:
            right += 1
        else:
            wrong += 1
            notes.append(f"WRONG {label}: got {got!r}, want {want!r}" + (f" ({note})" if note else ""))
        if args.verbose:
            print(("ok  " if ok else "BAD ") + f"{label}: {got!r}" + ("" if ok else f"   want {want!r}"))

    # 1. headings (3 x number/title/first six words), in reading order
    hs = r.get("headings") if isinstance(r.get("headings"), list) else []
    for i, g in enumerate(GOLD["headings"]):
        h = hs[i] if i < len(hs) and isinstance(hs[i], dict) else {}
        check(f"headings[{i}].number", norm(h.get("number")) == norm(g["number"]), h.get("number"), g["number"])
        check(f"headings[{i}].title", norm(h.get("title")) == norm(g["title"]), h.get("title"), g["title"])
        check(f"headings[{i}].words", norm(h.get("next_paragraph_first_6_words")) == norm(g["words"]),
              h.get("next_paragraph_first_6_words"), g["words"])
    if len(hs) != 3:
        notes.append(f"headings has {len(hs)} entries (expected 3)")

    # 2. table 2 cells
    t2 = r.get("table2_rows") if isinstance(r.get("table2_rows"), dict) else {}
    by_key = {key(k): v for k, v in t2.items()}
    for row, cells in GOLD["table2_rows"].items():
        got_row = next((v for k, v in by_key.items() if k == key(row)), None)
        if isinstance(got_row, list) and len(got_row) == 4:
            got_row = dict(zip(("dev_em", "dev_f1", "test_em", "test_f1"), got_row))
        if not isinstance(got_row, dict):
            check(f"table2_rows.{row}", False, got_row, cells, "row missing or not an object")
            continue
        for col, want in cells.items():
            g = num(got_row.get(col))
            if want is None:
                ok = g is None
                check(f"table2_rows.{row}.{col}", ok, got_row.get(col), None)
            else:
                check(f"table2_rows.{row}.{col}", g == want, got_row.get(col), want)

    # 3. table 1 values
    t1 = r.get("table1_values") if isinstance(r.get("table1_values"), dict) else {}
    for k, want in GOLD["table1_values"].items():
        got = next((v for kk, v in t1.items() if key(kk) == key(k)), None)
        check(f"table1_values.{k}", norm(got) == norm(want), got, want)

    # 4. figure 1
    f1 = r.get("figure1") if isinstance(r.get("figure1"), dict) else {}
    check("figure1.page", str(f1.get("page")).strip() == "3", f1.get("page"), 3)
    got_cap, want_cap = norm(f1.get("caption", "")), norm(GOLD["figure1"]["caption"])
    if got_cap == want_cap:
        check("figure1.caption", True, "exact", "exact")
    else:
        check("figure1.caption", False, f1.get("caption"), GOLD["figure1"]["caption"][:60] + "...")

    # 5. set of systems with Test F1 > 91.5
    got_set = sorted(key(x) for x in (r.get("test_f1_above_91_5") or []) if isinstance(x, str))
    want_set = sorted(key(x) for x in GOLD["test_f1_above_91_5"])
    check("test_f1_above_91_5", got_set == want_set, r.get("test_f1_above_91_5"), GOLD["test_f1_above_91_5"])

    # evidence: page, bbox overlap with the gold region, quote present on that page
    sources = [s for s in (r.get("sources") or []) if isinstance(s, dict)]
    ev = {"n": len(sources), "page_ok": 0, "bbox_ok": 0, "quote_ok": 0, "all_ok": 0}
    for s in sources:
        f = str(s.get("field", ""))
        region = None
        if f.startswith(("table2_rows", "test_f1_above_91_5")):
            region = T2
        elif f.startswith("table1_values"):
            region = T1
        elif f.startswith("figure1"):
            region = F1
        elif f.startswith("headings"):
            m = re.search(r"(\d+)", f)
            region = GOLD["headings"][int(m.group(1))]["region"] if m and int(m.group(1)) < 3 else (7, (60, 60, 540, 770))
        page_ok = region is not None and s.get("page") == region[0]
        bbox = s.get("bbox")
        bbox_ok = (page_ok and isinstance(bbox, list) and len(bbox) == 4
                   and all(isinstance(x, (int, float)) for x in bbox) and overlap(bbox, region[1]))
        quote_ok = False
        q = s.get("quote")
        if bbox_ok and isinstance(q, str):
            page_text = doc[region[0] - 1].get_textbox(pdf.Rect(bbox)+(-.8,-.8,.8,.8))
            if len(norm(q)) >= 4:
                quote_ok = norm(q) in norm(page_text)
            elif q.strip() and q.strip() not in {"-", "\u2013", "\u2014"}:
                # short quotes such as "4.3" or "67k": require a whole-token match on the page
                quote_ok = re.search(r"(?<![\w.])" + re.escape(q.strip()) + r"(?![\w.])", page_text) is not None
            else:
                quote_ok = True  # a bare dash cell: location is verified by page and box only
        ev["page_ok"] += page_ok
        ev["bbox_ok"] += bbox_ok
        ev["quote_ok"] += quote_ok
        ev["all_ok"] += page_ok and bbox_ok and quote_ok
    status = r.get("status")
    print(json.dumps({
        "result": str(args.result), "case_id": r.get("case_id"),
        "answers_correct": right, "answers_total": right + wrong,
        "headings_order": [h.get("number") for h in hs if isinstance(h, dict)],
        "status": status, "uncertainty_items": len(r.get("uncertainty") or []), "changes_items": len(r.get("changes") or []),
        "evidence": ev, "extra_keys": sorted(set(r) - {"case_id", "headings", "table2_rows", "table1_values", "figure1", "test_f1_above_91_5", "sources", "status", "uncertainty", "changes"}),
        "errors": notes,
    }, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
