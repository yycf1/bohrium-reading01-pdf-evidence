"""Reproduce local checks. The optional BERT PDF is supplied by the caller."""
import argparse
import itertools
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pymupdf as pdf
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]/"submission"
EXPECTED = [
    "Amber filter was positioned first.", "Baseline drift was recorded next.", "Control readings preceded alignment.",
    "Detector gain remained fixed.", "Exposure followed the alignment.", "Frames were averaged in pairs.",
    "Glass plates were replaced.", "Humidity was monitored hourly.", "Illumination stayed constant.",
    "Joint estimates used both plates.", "Kernel width was held fixed.", "Lamp power was recorded last."]


def run(script,*args,code=0):
    proc = subprocess.run([sys.executable,"-X","utf8","-B",str(ROOT/script),*map(str,args)],
                          capture_output=True, encoding="utf-8", cwd=ROOT.parent)
    if proc.returncode != code:
        raise AssertionError((proc.args,proc.returncode,proc.stdout,proc.stderr))


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def page(folder,n=1):
    return load(folder/f"page-{n:04d}.json")


def order(blocks,expected):
    text = " ".join(b["text"].replace("\n"," ") for b in blocks)
    positions = [text.find(t) for t in expected]
    pairs = list(itertools.combinations(positions,2))
    return [sum(0<=a<b for a,b in pairs),len(pairs)]


def heldout(path):
    with pdf.open() as d:
        p = d.new_page(width=720,height=440)
        labels = [["Sodium filter.","Neon window.","Copper foil."],["Frost point.","Dew point.","Ice point."],
                  ["Warm stage.","Steady stage.","Cool stage."]]
        for i in range(3):
            for j in range(3):
                p.insert_text((50+220*j,80+32*i),labels[j][i],fontsize=12)
        p.set_rotation(90)
        p = d.new_page(width=720,height=440)
        names = ["Preparation was complete.","Measurements continued.","Analysis followed."]
        for i,t in enumerate(names):
            p.insert_text((70,84+42*i),t,fontsize=11)
        d.save(path)
    return [sum(labels,[]),names]


def comparison(pdf_path,directories,out):
    panels = []
    for label,d in zip(["Original PDF", "Row order (ablation)", "Column-aware order"],[None,*directories]):
        image_path = out/(label.split()[0].lower()+".png")
        options = ["--index",d] if d else []
        run("scripts/evidence.py","crop",pdf_path,1,"--scale",1.1,*options,"--out",image_path)
        with Image.open(image_path) as im:
            canvas = Image.new("RGB",(im.width,im.height+32),"white")
            canvas.paste(im,(0,32))
            ImageDraw.Draw(canvas).text((16,8),label,fill="black")
            panels.append(canvas)
    display = Image.new("RGB",(sum(p.width for p in panels),max(p.height for p in panels)),"white")
    x = 0
    for p in panels:
        display.paste(p,(x,0))
        x += p.width
    display.save(out/"comparison.png")


def verify(out,bert):
    out.mkdir(parents=True,exist_ok=True)
    run("examples/make_example.py",out/"input")
    src = out/"input"/"optics.pdf"
    data,ablation = out/"evidence",out/"ablation"
    get = lambda p,d,*args,code=0:run("scripts/read_pdf.py",p,"--out",d,*args,code=code)
    metrics = {}
    readings = []
    for _ in range(3):
        get(src,data)
        readings.append(order(page(data)["blocks"],EXPECTED))
    metrics["native_order_3_runs"] = readings
    assert readings == [[66,66]]*3
    get(src,ablation,"--no-columns")
    metrics["row_order_ablation"] = order(page(ablation)["blocks"],EXPECTED)
    assert metrics["row_order_ablation"][0]<66
    cells = next(b for b in page(data,2)["blocks"] if b["kind"]=="table")["cells"]
    expected = [["Run","Delay (ms)","Power (mW)"],["Dry","12","7"],["Wet","7","12"]]
    correct = 0
    with pdf.open(src) as doc:
        for cell in cells:
            correct += (cell["text"] == expected[cell["row"]-1][cell["column"]-1]
                        == doc[1].get_textbox(pdf.Rect(cell["bbox"])).strip())
        verified = sum(any(b["text"] == t and doc[0].get_textbox(pdf.Rect(b["bbox"])+(-1,-1,1,1)).strip()==t
                           for b in page(data)["blocks"]) for t in EXPECTED)
    metrics["grid_cells_with_crop"] = [correct,9]
    metrics["body_quotes_with_crop"] = [verified,12]
    assert correct==9 and verified==12
    anchor = next(b for b in page(data)["blocks"] if b["text"]==EXPECTED[0])
    # Exercise an alternate contract and verify that a bad quote is actually rejected.
    case = {"case_id":"alt-local","output_contract":{"type":"object","required":["case_id","answer","sources"]}}
    evidence = {"page":1,"bbox":anchor["bbox"],"block_id":anchor["id"],"quote":EXPECTED[0]}
    answer = {"case_id":"alt-local","answer":EXPECTED[0],"sources":[evidence]}
    alt_case,alt_answer=out/"alternate-case.json",out/"alternate-result.json"
    alt_case.write_text(json.dumps(case),encoding="utf-8")
    alt_answer.write_text(json.dumps(answer),encoding="utf-8")
    run("scripts/evidence.py","check",alt_case,alt_answer,"--index",data)
    evidence["quote"]="An unrelated sentence."
    (out/"bad-quote.json").write_text(json.dumps(answer),encoding="utf-8")
    run("scripts/evidence.py","check",alt_case,out/"bad-quote.json","--index",data,code=1)
    metrics["alternate_contract_and_negative_quote_check"] = True
    spans = [s for b in page(data,2)["blocks"] for line in b.get("lines",[]) for s in line["spans"]]
    assert any(s["text"]=="-3" and s.get("script")=="superscript" for s in spans)
    metrics["superscript_and_equation_number"] = any(b["kind"]=="equation_number" and b["text"]=="(1)"
                                                         for b in page(data,2)["blocks"])
    assert metrics["superscript_and_equation_number"]
    comparison(src,[ablation,data],out)
    other = out/"heldout.pdf"
    expected_pages = heldout(other)
    get(other,out/"heldout")
    metrics["heldout_rotated_three_columns_and_plain"] = [
        order(page(out/"heldout",i)["blocks"],labels) for i,labels in enumerate(expected_pages,1)]
    assert metrics["heldout_rotated_three_columns_and_plain"]==[[36,36],[3,3]]
    get(out/"absent.pdf",out/"absent",code=2)
    with pdf.open(src) as doc:
        doc.save(out/"locked.pdf",encryption=pdf.PDF_ENCRYPT_AES_256,user_pw="example",owner_pw="local-owner")
    get(out/"locked.pdf",out/"locked",code=2)
    assert all(load(out/key/"index.json")["status"]=="failed" for key in ("absent","locked"))
    metrics["missing_and_encrypted_reported"] = True
    get(out/"input"/"mixed.pdf",out/"scan-off")
    assert load(out/"scan-off"/"index.json")["status"]=="partial"
    assert "Instrument log" in [b["text"] for b in page(out/"scan-off")["blocks"]]
    metrics["mixed_page_retains_native_text_and_flags_raster"] = True
    if shutil.which("tesseract"):
        get(out/"input"/"mixed.pdf",out/"scan-on","--ocr-lang","eng")
        scan_page = page(out/"scan-on")
        assert any("28 ms" in b["text"] and any(l["method"]=="ocr" for l in b.get("lines",[]))
                   for b in scan_page["blocks"]),scan_page["issues"]
        metrics["mixed_page_ocr_read_28_ms"] = True
    if shutil.which("pdftotext") and shutil.which("pdfinfo"):
        get(src,out/"poppler","--backend","poppler")
        metrics["poppler_order"] = order(page(out/"poppler")["blocks"],EXPECTED)
        assert metrics["poppler_order"]==[66,66]
    if bert:
        get(bert,out/"real-paper","--pages","1,3-5")
        blocks = page(out/"real-paper")["blocks"]
        anchors = ["Abstract","We introduce a new language","Introduction","There are two existing"]
        metrics["bert_page1_landmark_pairs"] = order(blocks,anchors)
        text = " ".join(b["text"].replace("\n"," ") for b in blocks)
        assert metrics["bert_page1_landmark_pairs"]==[6,6]
        assert "Encoder Representations from Transformers." in text
        metrics["bert_same_baseline_fragment_order"] = True
    return metrics


if __name__=="__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("output",type=Path)
    ap.add_argument("--bert",type=Path)
    args = ap.parse_args()
    start = time.monotonic()
    out = args.output.resolve()
    result = verify(out,args.bert.resolve() if args.bert else None)
    result.update(pymupdf=pdf.VersionBind,elapsed_s=round(time.monotonic()-start,2))
    (out/"metrics.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(result,indent=2))
