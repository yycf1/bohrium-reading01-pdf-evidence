"""Search evidence, render an original crop, or check the case result."""
import argparse
import json
import math
import re
import sys
from pathlib import Path


def load(p):
    return json.loads(Path(p).read_text(encoding="utf-8-sig"))


def records(folder):
    for rec in load(folder/"index.json")["pages"]:
        yield load(folder/rec["file"])


def search(args):
    pattern = re.compile(args.pattern, re.I)
    for page in records(args.index):
        for b in page["blocks"]:
            if pattern.search(b["text"]) or (args.kind and b["kind"] == args.kind):
                print(json.dumps({"page":page["page"], **{k:b[k] for k in ("id","kind","bbox","text")}},
                                 ensure_ascii=True))


def crop(args):
    import pymupdf as pdf
    with pdf.open(args.pdf) as doc:
        p = doc[args.page-1]
        p.set_rotation(0)
        rect = pdf.Rect(args.bbox) & p.rect if args.bbox else p.rect
        if rect.is_empty:
            raise ValueError("bbox falls outside page")
        if args.index:
            page = next(p for p in records(args.index) if p["page"] == args.page)
            if load(args.index/"index.json")["backend"] != "pymupdf":
                raise ValueError("overlay uses the PyMuPDF frame; render Poppler output with pdftoppm")
            for order,b in enumerate(page["blocks"],1):
                r = pdf.Rect(b["bbox"])
                p.draw_rect(r,color=(.08,.44,.62),width=.7)
                p.insert_text((max(0,r.x0-13),max(8,r.y0+7)),str(order),fontsize=7,color=(.65,.1,.04))
        args.out.parent.mkdir(parents=True,exist_ok=True)
        p.get_pixmap(matrix=pdf.Matrix(args.scale,args.scale),clip=rect,alpha=False).save(args.out)


def declared_fields(contract):
    if isinstance(contract,list):
        return [x if isinstance(x,str) else x.get("name",x.get("field")) for x in contract
                if isinstance(x,(str,dict))]
    if not isinstance(contract,dict):
        return []
    if isinstance(contract.get("required"),list):
        return contract["required"]
    for k in ("required_fields","fields"):
        if k in contract:
            return declared_fields(contract[k])
    if "properties" in contract or "type" in contract:
        return []
    return list(contract)


def check(args):
    case, result = load(args.case),load(args.result)
    errors,notes = [],[]
    if result.get("case_id") != case.get("case_id") or "case_id" not in result:
        errors.append("case_id missing or differs from the input")
    c = case.get("output_contract",{})
    for name in declared_fields(c):
        if isinstance(name,str) and name not in result:
            errors.append(f"missing required field: {name}")
    if isinstance(c,dict) and ("properties" in c or c.get("type")=="object"):
        try:
            import jsonschema
            for err in jsonschema.Draft202012Validator(c).iter_errors(result):
                errors.append(f"{list(err.path)}: {err.message}")
        except ImportError:
            notes.append("jsonschema unavailable; only top-level required fields were checked")
    if args.index:
        anchors = {}
        for folder in args.index:
            for p in records(folder):
                anchors.update({b["id"]:(p,b) for b in p["blocks"]})
        def inspect(obj):
            if isinstance(obj,list):
                for v in obj:
                    inspect(v)
            if not isinstance(obj,dict):
                return
            anchor = obj.get("block_id")
            if isinstance(anchor,str):
                if anchor not in anchors:
                    errors.append(f"unknown block_id: {anchor}")
                else:
                    page,b = anchors[anchor]
                    if "page" in obj and obj["page"] != page["page"]:
                        errors.append(f"wrong page: {anchor}")
                    bbox = obj.get("bbox")
                    if bbox is not None:
                        width,height = page["width"],page["height"]
                        if not (isinstance(bbox,list) and len(bbox)==4 and
                                all(isinstance(x,(int,float)) and math.isfinite(x) for x in bbox)
                                and -.1 <= bbox[0] < bbox[2] <= width+.1 and -.1 <= bbox[1] < bbox[3] <= height+.1
                                and max(bbox[0],b["bbox"][0]) < min(bbox[2],b["bbox"][2])
                                and max(bbox[1],b["bbox"][1]) < min(bbox[3],b["bbox"][3])):
                            errors.append(f"invalid/disjoint bbox: {anchor}")
                    quote = obj.get("quote")
                    norm = lambda s:" ".join(s.split())
                    if quote and isinstance(quote,str) and norm(quote) not in norm(b["text"]):
                        errors.append(f"quote not found in indexed text: {anchor}")
            for v in obj.values():
                inspect(v)
        inspect(result)
    print(json.dumps({"errors":errors,"notes":notes},ensure_ascii=True))
    return bool(errors)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action",required=True)
    p = sub.add_parser("find")
    p.add_argument("index",type=Path)
    p.add_argument("pattern")
    p.add_argument("--kind")
    p = sub.add_parser("crop")
    p.add_argument("pdf",type=Path)
    p.add_argument("page",type=int)
    p.add_argument("--bbox",nargs=4,type=float)
    p.add_argument("--index",type=Path,help="optional reading order overlay; omit for original evidence")
    p.add_argument("--scale",type=float,default=1.5)
    p.add_argument("--out",required=True,type=Path)
    p = sub.add_parser("check")
    p.add_argument("case",type=Path)
    p.add_argument("result",type=Path)
    p.add_argument("--index",action="append",type=Path)
    args = parser.parse_args()
    sys.exit({"find":search,"crop":crop,"check":check}[args.action](args) or 0)
