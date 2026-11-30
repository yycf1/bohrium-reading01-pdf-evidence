"""Generate original example PDFs locally. Requires PyMuPDF. No downloaded assets."""
import argparse
import json
from pathlib import Path

import pymupdf as pdf


def write_text(page, x, y, text, size=10):
    page.insert_text((x, y), text, fontsize=size, fontname="helv")


def make(destination):
    destination.mkdir(parents=True, exist_ok=True)
    doc = pdf.open()
    page = doc.new_page(width=600, height=600)
    write_text(page, 45, 48, "Methods and outcomes of the optical calibration trial", 18)
    left = ["Amber filter was positioned first.", "Baseline drift was recorded next.", "Control readings preceded alignment."]
    right = ["Detector gain remained fixed.", "Exposure followed the alignment.", "Frames were averaged in pairs."]
    low_left = ["Glass plates were replaced.", "Humidity was monitored hourly.", "Illumination stayed constant."]
    low_right = ["Joint estimates used both plates.", "Kernel width was held fixed.", "Lamp power was recorded last."]
    for start, columns in [(92, (left, right)), (350, (low_left, low_right))]:
        for i, (a, b) in enumerate(zip(*columns)):
            write_text(page, 45, start + 27*i, a)
            write_text(page, 330, start + 27*i, b)
    page.draw_rect((65, 192, 525, 270), color=(0.1, 0.25, 0.4))
    page.draw_line((85, 254), (504, 212), color=(0.15, 0.48, 0.5), width=2)
    caption = "Figure 1. Calibration signal across the full detector assembly in the reference configuration."
    write_text(page, 47, 291, caption, 11)
    write_text(page, 293, 575, "101", 9)
    page = doc.new_page(width=600, height=600)
    write_text(page, 49, 52, "Table 1. Optical trial settings", 16)
    xs, ys = [50, 185, 320, 455], [90, 132, 174, 216]
    for x in xs:
        page.draw_line((x, ys[0]), (x, ys[-1]))
    for y in ys:
        page.draw_line((xs[0], y), (xs[-1], y))
    for y, row in zip(ys, [("Run", "Delay (ms)", "Power (mW)"), ("Dry", "12", "7"), ("Wet", "7", "12")]):
        for x, value in zip(xs, row):
            write_text(page, x+12, y+25, value)
    write_text(page, 50, 287, "Signal gain = 10", 13)
    write_text(page, 144, 280, "-3", 9)
    write_text(page, 445, 287, "(1)", 12)
    write_text(page, 293, 575, "102", 9)
    doc.save(destination / "optics.pdf")
    doc.close()
    scan_source = pdf.open()
    scan = scan_source.new_page(width=480, height=260)
    write_text(scan, 40, 110, "Measured delay was 28 ms.", 20)
    image = scan.get_pixmap(matrix=pdf.Matrix(2, 2)).tobytes("png")
    with pdf.open() as image_doc:
        mixed_page = image_doc.new_page(width=480, height=350)
        write_text(mixed_page, 38, 46, "Instrument log", 14)
        mixed_page.insert_image((0, 70, 480, 330), stream=image)
        image_doc.save(destination / "mixed.pdf")
    scan_source.close()
    case = {"case_id": "local-optics-example", "output_contract": {
        "type": "object", "required": ["case_id", "ordered_text", "settings", "sources", "status", "uncertainty", "changes"]}}
    (destination / "case.json").write_text(json.dumps(case, indent=2), encoding="utf-8")
    (destination / "task.md").write_text(
        "Read optics.pdf. List the 12 body sentences on page 1 in reading order. "
        "For the Wet run on page 2, extract delay and power with their units. "
        "Give page and bounding-box evidence. Follow case.json.", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    make(parser.parse_args().directory)
