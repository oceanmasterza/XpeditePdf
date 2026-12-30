# A06 character spacing review

The [13 focused regressions](../tests/test_tracking_edge.py) passed in 0.93 s. A separate combined run of the tracking and earlier typography tests passed 185 cases in 8.53 s. Ruff checks passed. These are source tests on Windows 11 x64 build 22631, Python 3.13.6, PyMuPDF 1.28.2, pypdfium2 5.16.1, pypdf 7.4.2 and ReportLab 5.2.0. The baseline was `7f1292a`, which rejected even modest nonzero PDF character spacing. The previous 40 text edge tests passed on that baseline.

## Run locally

Use PowerShell from the repository root. Each case creates its own PDF and temporary Windows recovery profile. The embedded Vera subset uses the font bundled with ReportLab. No owner documents or external fonts are needed.

```powershell
.venv/Scripts/python -m pytest -q tests/test_tracking_edge.py -W error --tb=short
.venv/Scripts/python -m pytest -q tests/test_tracking_edge.py tests/test_text_edge.py tests/test_text_fidelity.py tests/test_tracking_reference.py -W error --tb=short
```

## What the tests measure

* The synthetic ticket places 16 pt Courier at PDF coordinates (40, 150). It uses different combinations of page and text scaling, character spacing before the text object, rotated pages and separate string or array operands. The final word inherits the current position from previous drawing commands. This exposes changes to the following text even when the edited word looks correct.
* PDFium independently reads every non-space glyph origin in the saved copy. The tests compare every surrounding glyph with the original within 0.002 pt. The expected step between edited glyphs is 0.6 times the displayed Courier size plus the requested point spacing. Strict pypdf checks the words and rotation. The original file stays byte-identical.
* An omitted spacing argument or explicit `None` preserves the existing value. Zero resets the selected text. A negative value tightens it. Preview, application and inspection after the edit agree on point units. A change to spacing alone survives recovery, undo, redo and saving.
* Invalid types, non-finite values, excessively large integers and values outside 6% of either the source or fitted size leave a dirty session, its encrypted checkpoint and redo branch intact. Existing 2 pt spacing at 16 pt remains unsupported. A rounding error initially rejected the exact boundary of 0.66 pt at 11 pt. The revised check accepts both signs and rejects 0.660001 pt.
* A single-letter target has identical bounds under two different source spacings. Recovery detects the stale advance even when the requested spacing is identical and the original text still matches.

An additional local probe used the same Courier layout with seven pairs of page and text scale factors, three starting spacings, five requested settings, three operand shapes and three replacement lengths. The array shape included numeric adjustments of 15 and −34 thousandths of an em. Of 945 combinations, 882 edits passed the independent geometry check and 63 exceeded the fitted spacing limit. No accepted case moved a checked origin by more than 0.002 pt. This exploratory run is separate from the automated test counts.

## Embedded font drift and recovery

The original spacing implementation allowed a 16 pt Vera label made of four repetitions of `CODE` to become sixteen uppercase Is. With 0.25 pt initial spacing and 0.4 pt requested, PDFium shifted the following labels 0.192 pt left. The font declares 294.9219 thousandths of an em for I. MuPDF advanced by 295 and PDFium by 294. The small difference accumulated across the line.

The revised engine checks the displacement implied by native, truncated and fractional widths when another glyph follows on the same baseline. It declines the risky replacement during preview and application, with omitted or explicit spacing. Reordering the same letters to four repetitions of `DECO` at −0.1 pt still succeeds and preserves the later glyph origins. See also [the earlier standard font review](TEXT_EDGE.md).

**Recovery limitation.** A valid version 1 Courier record replays alongside new version 2 edits. A version 1 record with the known Vera displacement is refused. The encrypted checkpoint remains byte-identical and the source stays open without the unsafe edit. The checkpoint is preserved for future recovery work. The conservative same-baseline check may also decline edits where later text has its own absolute position.

The tests cover supported horizontal runs and uniform scaling. They do not verify complex script shaping, word spacing, arbitrary kerning edits, paragraph reflow, other viewers, desktop controls or packaged binaries.
