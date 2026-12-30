# M5 text replacement safety review

The initial 23 generated cases exposed 20 failures in the editor at `499130a`. The revised candidate-based implementation passed **40 edge cases in 1.65 s**. A separate run including the reference pages, content, operations and image placement regressions passed **158 tests in 9.27 s**. These runs tested source code on the development PC. See [the Riverwalk brief](TEXT_FIDELITY.md) for the owner-facing exercise and [the dialog review](TEXT_CHOICE.md) for desktop coverage.

## Reproduce

Run from the repository root in PowerShell. The [tests](../tests/test_text_edge.py) generate the PDFs under pytest temporary directories. They use a private local application data folder for Windows DPAPI checkpoints. The embedded subset comes from ReportLab's local Vera.ttf. No owner files, installed fonts or external font downloads are needed to make the fixtures.

```powershell
.venv/Scripts/python -m pytest -q tests/test_text_edge.py -W error --tb=short
.venv/Scripts/python -m pytest -q -s tests/test_text_edge.py -k advance_sweep
.venv/Scripts/python -m pytest -q tests/test_text_edge.py tests/test_text_fidelity.py tests/test_content_review.py tests/test_operations.py tests/test_placement_edge.py -W error --tb=short
```

The host ran Windows 11 x64 build 22631, Python 3.13.6, PyMuPDF 1.28.2, pypdfium2 5.16.1, pypdf 7.4.2, ReportLab 5.2.0 and Pillow 13.0.0. Timings describe single local runs.

## What changed

| Risk | Observation and verified behaviour |
|---|---|
| Wrong repeated word or shared stream | The selected middle of three Courier words shares content with another page. A conflicting live font alias and an escaped font name exercise resource lookup. PDFium rendered the saved pages exactly like the references at 2×, including unchanged neighbours, the other page, DeviceGray and DeviceCMYK ink. A five-letter edit fitted into four cells at 12.8 pt and restored the 16 pt suffix. |
| Partial selection through hidden content | A clip exposing `TARG` in `TARGET` previously allowed a replacement that left hidden `ET`. Preview and edit now refuse the partial crop, both clipping operators, an edge crop that clipped the baseline, opaque graphics, a wide overlaid stroke, text covered by an annotation and white-on-white ink in these fixtures. |
| Misleading extraction | A custom encoding changed `EDIT` to `QDIT` while another occurrence of `EDIT` on the page fooled the former check. A marked span with `ActualText` retained the old label after a visual change. A Vera subset with equal-width I and J swapped in its Unicode map could extract `EDIT` while PDFium painted `EDJT`. All three cases are refused. |
| Unsupported appearance | Mixed ink or face within a token, invisible or faded text, duplicate draws, a blend mode, shear, horizontal scaling and custom tracking are rejected even when font substitution is authorised. |
| Ambiguous inheritance | A missing page resource entry safely inherited Times-BoldItalic from its parent. Explicit null on the page or an intermediate node made PDFium use a different face from MuPDF. Both null cases now fail before commit. |
| Old PDFs and stale selections | A simple Helvetica dictionary without an encoding accepted plain ASCII and refused an ambiguous apostrophe and accented letter. A reused content stream was edited only at its second position. Literal and commented text resembling operators survived. Reusing an obsolete wider word box was refused. |
| Embedded fonts | Replacing `TARGéT` with `Café` reused the original font program byte for byte, including the subset's code 01 for é. The recovered PDF matched a freshly generated reference. A missing Ü was refused and preserved the prior checkpoint and redo branch. |
| Explicit substitution | The TimesNewRomanPS-BoldItalicMT fixture required boolean true to insert Times-BoldItalic. Missing consent, false, integer 1, a truthy string and a list failed. After recovery the prefix, suffix and sibling page retained the original font. PDFium matched the independently positioned result. |
| Replay | A record prepared for equal-sized words with different original text or ink was declined during recovery and its encrypted checkpoint survived unchanged. An older record without appearance fields reproduced its historical black Helvetica result through recovery, undo, redo and saving a copy. |

The saved-copy tests reopen files in a separate PDFium renderer and use strict pypdf extraction where applicable. Successful fixtures compare source bytes to the original. Refusal checks cover live state, content and journals. The normal save path is an editing feature and provides no guarantee of secure redaction.

## Viewer-dependent character advances

At 14 pt in Helvetica, replacing eight Xs with a division sign shifted the next word left by 0.49 pt in PDFium. Replacing them with a micro sign shifted it right by 0.28 pt. MuPDF reported a change below 0.001 pt in both cases. Checking the extracted string alone missed both effects.

The sweep measures the origin of a trailing Z after each printable WinAnsi character at 20 pt. It compares PDFium to MuPDF and ReportLab advances in thousandths of an em. The latter two agreed for all **2,592 measurements** across 12 faces with 216 characters each. PDFium differed on **37** measurements, all within the five entries below. The four Courier faces agreed throughout.

| WinAnsi code | Character | Affected faces | Helvetica regular width in MuPDF and ReportLab | Helvetica regular width in PDFium |
|---|---|---:|---:|---:|
| AF | ¯ macron | 8 | 333 | 552 |
| B1 | ± plus or minus | 8 | 584 | 549 |
| B5 | µ micro | 7 | 556 | 576 |
| B7 | · middle dot | 6 | 278 | 333 |
| F7 | ÷ division | 8 | 584 | 549 |

The editor conservatively refuses those five bytes in either the old or new selection for nonembedded Helvetica and Times variants. The largest observed difference was 4.38 pt per macron in 20 pt Helvetica. The sweep checks for further discrepancies when the pinned rendering stack changes.

## Limits

The results cover the generated pages, chosen resolutions and installed library versions. A bounded visibility comparison can miss very small changes. Conservative checks can reject editable material, including tagged spans and graphics whose bounding boxes intersect the ink. The sample validates one embedded single-byte subset and a small set of legacy fonts. Complex scripts, arbitrary font programs, multi-byte encodings, paragraph reflow, print-colour equivalence and other PDF viewers require separate evaluation. The tests do not establish Acrobat parity or clean-machine readiness.
