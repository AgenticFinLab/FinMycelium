# Local OCR for scanned PDFs

Search uses native PDF text first. Pages with no usable text fall back to
[Tesseract](https://github.com/tesseract-ocr/tesseract), rendered locally by
Poppler's `pdftoppm`. This runs on CPU and makes no model or network requests.
Pages with an explicitly empty content stream are skipped.

## Install in the existing Conda environment

```console
conda install -c conda-forge tesseract poppler pypdf
tesseract --version
tesseract --list-langs
pdftoppm -v
```

The language list must contain `eng` for English reports. Tesseract and Poppler
are optional system dependencies: without them, native text still works and
unreadable scanned pages are recorded in the parse diagnostics. No Python OCR
wrapper or GPU runtime is required. `PyPDF2`, already in the workbench
requirements, remains a fallback when `pypdf` is not installed.

## Configuration

New runs use these defaults in `configs/search.yml`:

```yaml
pdf_ocr:
  enabled: true
  language: eng
  dpi: 200
  page_timeout: 30
  timeout: 120
```

`page_timeout` covers rendering and recognition together; `timeout` limits total
OCR time per PDF. Rendered images have a maximum dimension of `12 * dpi` pixels.
Each temporary image is removed after recognition. One page failing does not
discard other pages. Use `enabled: false` to disable OCR. For multiple languages,
use e.g. `eng+chi_sim` after installing the corresponding Tesseract language data.

Native paragraphs retain their text and page numbers. OCR paragraphs carry
`extraction: ocr`, original PDF page numbers and character offsets in recognized
text. `parsed.json` records the engine, options, missing executables and per-page
outcomes. A document with usable text and an unreadable scanned page is `partial`;
a document with no usable text is `empty`. OCR does not establish evidence
support or substantive gain: recovered passages still follow normal reading,
selection and review.

## Existing cached PDFs

Reading an unread PDF cached as `empty` tries local OCR when the binaries are
available. There is no repeat download. A usable result becomes a new parse
version with `raw_sha256` and `parent_version`; the original raw file and saved
parse remain intact. Existing successful/partial parses and versions with
nonempty inspected or selected ranges are not rewritten. After a version change,
an old explicit cursor is rejected and a new start location is returned.

Repeated reads reuse the recovered parse. A failed OCR attempt with the same
parser/configuration is not repeated automatically. Missing executables do not
consume that attempt, so installing them permits a later read of an empty cache.
This is a parse fallback, not a new recovery search or a change to stopping rules.

## Verify

From the repository root, run:

```console
python -m pytest -q tests/test_search_pdf_ocr.py
```

The tests cover mixed native/scanned pages, missing dependencies, failures,
timeouts, page locations, local cache recovery and preservation of old versions.
For a real scanned PDF, run this and replace `report.pdf` with its path:

```console
python - <<'PY'
from pathlib import Path
from finmy.search.sources import parse_source
result = parse_source(Path('report.pdf').read_bytes(), 'pdf')
print(result['status'], result['ocr'])
for block in result['blocks']:
    if block['text'].strip():
        print('PDF page', block['page'], block.get('extraction', 'native'))
        print(block['text'])
PY
```

Expected: recognized text with original PDF page numbers and `extraction: ocr`.
Inspect the scan when using exact names, numbers or a fee formula as evidence.
