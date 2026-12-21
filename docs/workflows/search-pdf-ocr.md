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

`page_timeout` covers rendering and recognition together; `timeout` limits one
OCR pass. A later read can spend another pass on unfinished pages. Rendered images
have a maximum dimension of `12 * dpi` pixels.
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

Reading an `empty` PDF or an OCR-partial PDF resumes local recognition from the
cached raw bytes. V4 caches from the original OCR patch also work. There is no
repeat download, and completed native/OCR page blocks are reused exactly.
Each page is checkpointed under `ocr/<source_id>/`; interrupted continuations
can resume in another process. Checkpoints bind the raw hash, parser version
and OCR options. Fresh downloads use only one OCR pass in that read.

`timeout` pages get at most three attempts per configuration, including the
original attempt. Pages skipped by the document deadline spend no page attempt.
An exhausted page cannot prevent later pages from being tried. Non-timeout errors
and empty OCR output require changed options before another attempt. Installing
missing executables permits a later read. Changing OCR options retries unfinished
pages; it does not replace already recognized text. Search tasks retain their
saved configuration on resume, so changing `configs/search.yml` alone does not
change an existing task; ordinary timeout continuation needs no config change.

Additional text becomes a new immutable parse with `raw_sha256` and
`parent_version`. Old raw files, parsed versions, historical read coverage and
frozen handoffs remain intact. Live references to unchanged text are synchronized
at the version transition. This requires the same raw PDF and exact text on the
same page. Unchanged page text supplies positional context, including for
repeated words. On a changed page the entire old paragraph must be unique in
both versions and retain sentence boundaries, even across adjacent OCR blocks.
A new negation, a lost duplicate or a citation split between blocks requires
review. Multiple facts may still cite the same original location.

The transition carries selections, fact citations, presentation decisions and
gain classifications together. It preserves gain identities and all budget/stop
counters, and never marks newly recognized text as read or credits it as gain.
`ocr_reference_migrations` records old/new coordinates and unresolved references.
Affected supported facts with unresolved references become `planned` with
`citation_status: needs_review`; their previous statements and references remain
in the receipt. Delivery checks run normally on the next handoff.

When a read changes a previously inspected version (or an explicit cursor), it
still returns `source_version_changed` with no new inspected spans. Read again
using the query or returned `next_location` to inspect the additional text.
Older checkpoints with an already expanded OCR version are synchronized on the
next source read or finish source-pool preparation. Existing frozen packages are
not rewritten: a new handoff must be generated to reflect repaired references.
Successful PDFs without OCR ancestry and ordinary non-OCR partial bodies keep
their existing behavior. This adds no network request or model call.

Partial read feedback lists `pdf_ocr.pending_pages`. The BM25 replay/path guards
allow a read while bounded OCR continuation remains available. Recognition itself
does not mark evidence or credit substantive gain; normal reading and review still
apply. This adds no web search and changes no finalization thresholds.

## Verify

From the repository root, run:

```console
python -m pytest -q tests/test_search_pdf_ocr.py tests/test_search_pdf_ocr_resume.py tests/test_search_ocr_references.py
```

The tests cover mixed native/scanned pages, missing dependencies, failures,
timeouts, page locations, local cache recovery, interrupted page checkpoints,
V4 partial continuation, bounded retries and preservation of old versions.
The reference regression fixture comes from run `1e04d4594b594182814e1d7d557271b4`:
eight stale annotations and four false delivery gaps must disappear after
synchronization, with no additional usage or alteration of frozen files.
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
