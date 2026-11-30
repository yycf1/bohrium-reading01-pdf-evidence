# PDF evidence reader

The entry point is [SKILL.md](SKILL.md). Runtime tools read local files and do not need a service key. The parser is intended for left-to-right scientific manuscripts. Native Chinese text can be indexed; OCR language availability depends on the image. Use the task's language and requested evidence format in the final response.

## Runtime

Python 3.10+ with its standard library. The preferred backend is PyMuPDF (tested with 1.28.2); local installation: `python -m pip install pymupdf==1.28.2`. If unavailable, `--backend poppler` uses the preinstalled `pdfinfo` and `pdftotext -bbox-layout` commands. Poppler exposes word boxes; ruled-grid extraction and font baselines are available in the PyMuPDF backend. Optional tools are Tesseract 5 with installed language data, `pdftoppm` for Poppler scan rendering, and Python `jsonschema` for full JSON Schema validation. Use the evaluation image's declared versions. The example generator needs PyMuPDF.

Upstream tools and distribution conditions: [PyMuPDF](https://github.com/pymupdf/PyMuPDF), [Poppler](https://poppler.freedesktop.org/), [Tesseract](https://github.com/tesseract-ocr/tesseract), [jsonschema](https://github.com/python-jsonschema/jsonschema). None of their binaries, fonts or model data are bundled.

## Minimal example

From this directory:

```sh
python -B examples/make_example.py demo
python -B scripts/read_pdf.py demo/optics.pdf --out demo/index
python -B scripts/evidence.py find demo/index 'Wet'
python -B scripts/evidence.py crop demo/optics.pdf 2 --bbox 50 90 455 216 --out demo/table.png
```

Give an agent `demo/case.json` and `demo/task.md` with `demo/optics.pdf` and these instructions. It returns the requested body order, measured settings, evidence, status and limitations. Example of a single extracted cell in this **generated demonstration**: page 2, row 3, column 2, text `7`, unit `ms` from the Delay column. The row and column refer to the original grid including the header. Validate the agent's result with `python -B scripts/evidence.py check demo/case.json demo/result.json --index demo/index`. Keep formal results and the example separate.

For a segmentation comparison, rerun the same extraction with `--no-columns` into a different directory. Use `evidence.py crop ... --index DIRECTORY` to overlay the order on a rendered page. This isolates the layout algorithm; an agent-level comparison requires separate matched agent runs. For a mixed native/scan example, run on `demo/mixed.pdf` with the appropriate `--ocr-lang` and inspect the generated page issues.

## Reading output

`index.json` is checkpointed after each page, with source SHA-256, requested pages, elapsed seconds, backend and page-level warnings. Read only the page files listed in the current index. The `status` there describes extraction; the agent assigns the final task status. Boxes use `[left,top,right,bottom]`. Tables have one-based row and column indices; inferred grid cells and candidate headings require visual verification. Large photographs can trigger OCR review even when they contain no text. Illegible text, dense borderless tables and changing writing direction require original-page inspection. A failed OCR call or missing tool should result in the affected region being disclosed.

Maintenance: rerun the minimal example after changing layout logic or upgrading extraction tools. Include a page crop, expected reading order and dependency versions in reproducible issue reports.
