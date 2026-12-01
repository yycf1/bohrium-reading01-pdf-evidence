"""Check outputs of the two short follow-up Agent tasks on public papers."""
import argparse
import json
import re
from pathlib import Path


def grade(result, case):
    if case == "nature":
        headings = ["Hybrid results", "Ablations", "Interpretation"]
        actual = result.get("headings")
        title = str(result.get("caption_title", "")).strip().rstrip(".")
        checks = {
            "heading_order": actual == headings,
            "caption_title": title == "Numerical results for the models (datasets A and B)",
        }
        regions = [(3, (39, 562, 98, 572)), (3, (306, 412, 345, 422)),
                   (3, (306, 616, 365, 625)), (3, (39, 359, 258, 368))]
    else:
        numbers = result.get("equation_numbers", {})
        formula = str(result.get("dot_product", "")).replace(r"\cdot", "·").replace(r"\sum", "∑")
        formula = re.sub(r"\s+", "", formula).replace("·", "")
        formula = formula.replace("∑^{d_{k}}_{i=1}", "∑_{i=1}^{d_{k}}")
        checks = {
            "page_4_labels": isinstance(numbers, dict) and numbers.get("4") == ["(1)"],
            "page_5_labels": isinstance(numbers, dict) and numbers.get("5") == ["(2)"],
            "dot_product": formula.rstrip(".,") == "qk=∑_{i=1}^{d_{k}}q_{i}k_{i}",
        }
        regions = [(4, (493, 473, 505, 484)), (5, (493, 568, 505, 579)),
                   (4, (330.4, 711.1, 397.3, 724.1))]
    evidence = [s for s in (result.get("sources") or []) if isinstance(s, dict)]

    def meets_region(source, region):
        page, rect = region
        box = source.get("bbox")
        return (source.get("page") == page and isinstance(box, list) and len(box) == 4
                and all(isinstance(v, (int, float)) for v in box)
                and max(rect[0], box[0]) < min(rect[2], box[2])
                and max(rect[1], box[1]) < min(rect[3], box[3])
                and isinstance(source.get("quote"), str) and bool(source["quote"].strip()))

    return {"correct": sum(checks.values()), "total": len(checks), "checks": checks,
            "evidence_regions_covered": sum(any(meets_region(s, r) for s in evidence) for r in regions),
            "evidence_regions_total": len(regions), "status": result.get("status")}


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("case", choices=("nature", "attention"))
    args.add_argument("result", type=Path)
    options = args.parse_args()
    record = json.loads(options.result.read_text(encoding="utf-8-sig"))
    print(json.dumps(grade(record, options.case), ensure_ascii=True))
