# Search index review

For the subsequent R05 build see [device and rotation checks](SEARCH_DEVICE.md), [mixed documents](SEARCH_MIXED.md), [controls](FIND_PAGES.md) and [measurements](PERFORMANCE.md).

28 December 2026 on Windows 11 x64, source worktree based on `c865189`, Python 3.13.6 and PyMuPDF 1.28.2.

**Found and corrected a false negative.** After a full miss populated the index, an ASCII search for `non breaking` missed text containing a nonbreaking space. Native `Page.search_for` returned one match. The binding wrote the space as the six ASCII characters `\u00a0`. Removing punctuation left `NONU00A0BREAKING`, which wrongly excluded the page. Buffers with backslashes now fall back to native search. The regression includes the original nonbreaking space and a separate page with literal escape text and a Windows path.

The oracle in `tests/test_search_review.py` scans the live document directly with unmodified `Page.search_for` defaults. Each comparison checks the selected page, every rectangle transformed for page rotation, and absence of spurious hits. The tests cover cold and warmed searches, changed queries, forward and reverse wraps, continuation offsets, cancellation between pages, whitespace, line breaks, hyphens, punctuation, ligatures, accents, CJK, cropped glyphs, explicit clipping paths, all quarter turns, hidden comments and invisible, white or transparent text.

The manual edit regression indexes an absent word, changes “library” to “school”, then verifies results through undo, redo, move, rotation, duplication, deletion and append. Mixed image scans acquire searchable text after real offline OCR and retain correct targets on replay. All fixtures are generated in temporary directories.

```powershell
.venv/Scripts/python -m pytest -q tests/test_search_review.py tests/test_operations.py tests/ocr/test_range.py -W error --tb=short
```

33 passed, including 14 independent search checks. A one-page miss originally returned an empty result after its final progress callback requested cancellation. The updated engine checks cancellation again before returning. Regressions exercise cancellation in that callback, after a native hit and before a continuation response. These checks establish parity with the pinned engine on the tested inputs. Native text extraction quality, desktop responsiveness and large-corpus coverage are separate questions.
