# A06 character spacing review

The [independent reference tests](../tests/test_tracking_reference.py) passed **50/50** in 2.31 s on the Windows source tree after `7f1292a`. The same 50 cases failed against the archived `7f1292a` engine. It rejected nonzero character spacing and lacked the preview argument. The updated engine retained the surrounding text, restored the original font size and spacing after the replacement, and left every source byte unchanged.

Run from the repository root in PowerShell. The tests create their own ReportLab PDFs and private Windows recovery profiles. No desktop interaction is required.

```powershell
.venv/Scripts/python -m pytest -q -W error --tb=short tests/test_tracking_reference.py
.venv/Scripts/ruff check tests/test_tracking_reference.py
.venv/Scripts/ruff format --check tests/test_tracking_reference.py
```

## Method

The source has one 18 pt text run, “Permit October filed”, with character spacing set by the PDF `Tc` operator. A second text object, “Annex approved”, inherits both the font and the spacing. The two lines are blue on a tinted background. Four cases run for each of the 12 standard Western Helvetica, Times and Courier faces. Each case selects October from a rendered page and checks the reported source style, preview size and spacing, live selection after editing, and saved copy. Passing `None` to preview and omitting the edit argument must preserve the source spacing.

ReportLab independently typesets the expected PDF at three absolute origins for the prefix, month and suffix. The original advance equals the width of October plus seven character spacings. The last character contributes a spacing too. The available glyph width equals that original advance minus the new spacing times the new character count. The fitted size equals 18 pt times the ratio of available width to ReportLab's untracked replacement width, capped at 18 pt. The suffix starts at its original position regardless of the new size.

* PDFium compares every RGB pixel at 144 dpi. A 420 × 168 pt page renders to 840 × 336 pixels before rotation.
* PDFium also compares non-space Unicode characters and both coordinates of their origins in PDF page space. The tolerance is 0.001 pt. Its extracted word list must match the independent reference.
* Strict pypdf compares page rotation, words in content order, and the effective `Tf` and `Tc` values for the text operands, including spaces. Numeric tolerance is 0.00001 pt because ReportLab rounds fractional sizes when serialising them.

## Results

| Page rotation | Source spacing | Requested spacing | New word | Fitted size in pt | Exact pages | Largest origin error in pt |
|---|---:|---:|---|---:|---:|---:|
| 0° | +0.75 | Keep | August | 18 | 12/12 | 0.000046 |
| 90° | −0.50 | Keep | September | 13.2950–14.2113 | 12/12 | 0.000031 |
| 180° | +0.75 | −0.25 | August | 18 | 12/12 | 0.000016 |
| 270° | −0.50 | +0.50 | September | 11.4549–12.5185 | 12/12 | 0.000031 |

All 1,512 non-space glyph origins matched within tolerance. Two additional Helvetica cases kept the text October while changing only its spacing. One reset +0.75 pt to zero. The other changed −0.50 pt to +0.50 pt and fitted the word at approximately 16.03205 pt. Both recovered the unsaved change from an encrypted Windows journal after closing the session. Undo, redo and verification of the saved copy passed.

**Rotated text extraction remains a compatibility issue.** In the 90° fixture PDFium extracted the second line first from the single-run original. It extracted the first line first from the split reference and the saved copy. At 180°, the single-run original read “Permit October filed” and the split reference and saved copy read “filed August Permit”. Both effects occurred on all 12 faces. Drawing identical words in separate ReportLab objects reproduced the same order changes without any edit. The visual and glyph positions matched, and pypdf kept logical order throughout. Applications using PDFium plain-text order may therefore copy or search these pages differently.

Local diagnostic copies and measurements are under `build/typeproof/spacing-ijfyl5_4`. An additional 48-case probe in `build/typeproof/spacing-44gt52fx` also matched the independent references for positive-to-positive and negative-to-negative changes and two spacing-only changes across all 12 faces. Those local probes are separate from the 50 automated tests.

Recorded 28 December 2026 on Windows 11 x64 build 22631, CPython 3.13.6, PyMuPDF 1.28.2, pypdfium2 5.16.1, pypdf 7.4.2, ReportLab 5.2.0 and Pillow 13.0.0. The measured source hashes begin with `a56d4092` for typography, `fee8aa40` for text stream parsing and `00adc4c7` for the engine. Ruff checks passed. This review covers simple WinAnsi runs and short words. Other encodings, paragraph layout, arbitrary transformations and packaged desktop interaction need separate evidence.
