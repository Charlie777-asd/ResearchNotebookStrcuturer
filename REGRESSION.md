# Cross-format integrity and release checks

Run `python scripts/run_regressions.py` from the repository root. For Chrome, build the editor with `npm run build --prefix frontend/casual-docs`, set `QA_CHROME` to Chrome and `QA_PLAYWRIGHT_MODULE` to Playwright, and add `--browser`. The harness uses loopback and blocks external requests. `QA_OUTPUT` selects the browser artifact directory, which defaults to `output/stabilization/`.

The defaults use synthetic documents with independent expected values. Optional local fixtures extend the same run.

| Variable | Coverage |
| --- | --- |
| `RLE_JOURNAL_PDF` | Published PLOS glyph inventory, section placement, and reconstruction |
| `QA_JOURNAL_PDF` | King Saud front matter, three table grids, three captioned figures, formula provenance, seven exports and recovery |
| `QA_CMDS_DOCX`, `QA_CMDS_PDF` | Native package preservation and scientific PDF reconstruction |
| `QA_ALL_FORMATS=1` | All seven CMDS exports |
| `QA_COMPANION=1` | Unpacked extension and actual paired-tab IDs in supported desktop Chrome |
| `QA_LEAF_DOCX` | Leaf notes organization, exact cell count, chart, duplicates, epoch conflict, template change |
| `QA_UNSEEN_PDF`, `QA_UNSEEN_MARKERS` | Independent PDF with externally defined expected strings separated by `|` |

## Preservation contract

- A single structured source defaults to Preserve & Format. Classification and review remain available through the explicit structuring modes. Distinct upload occurrences remain distinct even when filenames are equal.
- A single preserved Word source opens as its original package in the Document Editor. The unedited DOCX download reuses that package byte-for-byte. Word paragraph IDs and unique matching text connect the imported editor to the source inventory. Mixed-file assembly uses reconstructed content and may omit unsupported Word-only structures.
- Typed tables retain cell locations, empty cells, and supported merges. Consecutive PDF table fragments with a repeated header retain the original page locations. Scientific glyphs with unsupported nesting, encodings or uncertain ownership must remain reviewable. Do not treat selectable PDF text as evidence of native Office Math.
- `�` marks text that could not be serialized safely. Encoding review records retain the source block, field, offset and code point. Use Source Compare to resolve uncertain symbols. A failed opening offers retry and download and leaves the last valid autosave available.
- Export controls disclose when a format flattens or omits structure. Use native DOCX for Word-native objects or the Casual Docs print path for its paginated layout. Native editability does not apply to PDF, plain text or unsupported Word extensions.

## Compatibility and limits

| Input or feature | Compatible path | Status and scope |
| --- | --- | --- |
| Structured DOCX | Native editor and native DOCX | PASS for unedited package preservation. Native editing is bounded by SDK support. |
| Text-layer PDF | DOCX, PDF, RTF | PASS for independent text markers. The current CMDS re-import reconstructs its tables, figures, display equations and algorithms. Universal recovery from old or untagged exports is unsupported. |
| TXT, Markdown, HTML, CSV, RTF | Backend DOCX, PDF, RTF | PASS for numeric and Unicode markers within supported representations. RTF import retains readable text and basic boundaries. HTML is sanitized. CSV retains quoted cells and leading zeros in rectangular grids. |
| Scanned PDF | Source preview and optional OCR | PASS for scan survival in the source-review path. Automatic native reconstruction is UNSUPPORTED without a trustworthy text layer. |
| Images | Source Compare or embedded in a supported document | PASS for preview and supported embedded raster assets. Standalone notebook image import is UNSUPPORTED. |
| Custom DOCX / DOTX | Page and typography template import | PASS for supported styles. Word macros, unsupported geometry and unsupported package types are rejected. |
| LaTeX input, legacy DOC, arbitrary RTF drawings | — | UNSUPPORTED. LaTeX export is textual and does not package original image files. |
| Native figure placement and late continuation captions | Casual Docs and PDF | FAIL for guaranteed pairing at every page boundary. |
| Unusual formulas, nested PDF tables, and automatic OCR of scientific notation | Reconstructed manuscript | FAIL for full automated fidelity. Use source review. |

PDF, DOCX, and RTF are covered across all seven manuscript input formats by the Python marker matrix. Chrome additionally exercises the default Word package route and downloads all seven formats from a native CSV import. This is representative coverage. Feature combinations such as citation editing in an imported footnote and repeat conversion from every format have separate risks and remain unverified.

## Local and hosted release gates

`render.yaml` uses one Gunicorn worker and bounded parsing. The local simulation uses a 512 MB job cap. The default 24-page admission limit and geometry budget accept routine multi-page PDFs. Windows and loopback browser success do not establish Linux host compatibility. Production release requires measured Linux behavior and a decision on PyMuPDF compliance. No new dependencies or model weights are used. [PyMuPDF licensing](https://pymupdf.io/licensing) · [Casual Docs license](https://casualoffice.org/license/) · [Render Free](https://render.com/docs/free)
