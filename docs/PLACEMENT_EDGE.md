# Independent image placement review

The review began from `c23197d` and exercised the M5 working tree during integration after `71d0921`. The development host ran Windows 11 Pro x64 build 22631, Python 3.13.6, PyMuPDF 1.28.2, pypdfium2 5.16.1 and pypdf 7.4.2. The tests generate all PDFs and PNGs locally under a private temporary Windows profile.

**All 19 edge tests passed in 0.88 s.** A combined run covering both placement suites, existing edits, content review, OCR safeguards and recovery passed all 79 checks in 8.73 s. Both runs treated warnings as errors. Ruff formatting and lint checks passed.

## Reproduce

```powershell
.venv/Scripts/python -m pytest -q tests/test_placement_edge.py -W error --tb=short
.venv/Scripts/python -m pytest -q tests/test_placement_edge.py tests/test_placement_review.py tests/test_operations.py tests/test_content_review.py tests/ocr/test_range_review.py tests/test_recovery.py -W error --tb=short
.venv/Scripts/ruff check tests/test_placement_edge.py
.venv/Scripts/ruff format --check tests/test_placement_edge.py
```

## Accepted operations

* Two distinct page dictionaries share the same resource dictionary and indirect content array. One image stream appears twice within the array, with a translation between the two calls. Rewriting that stream in place would change four locations. After a local edit, recovery, undo and redo, PDFium's pixel difference covered only the selected 60 × 60 square. The other page was byte-identical when rendered. Both invoice labels survived strict pypdf extraction and the source file remained unchanged.
* Changing the replacement PNG on disk after the edit did not change the restored blue square. Windows DPAPI recovery used the checkpoint. Duplication, movement and a second independent placement edit also survived undo and redo. A later all-uses change on the original resource left the earlier local replacement intact.
* A cropped, rotated page used two names for one image. Its comment and literal text both contained strings resembling drawing instructions. Only the two real image calls appeared in the selector. The chosen box matched PDFium's exact changed rectangle in displayed coordinates and pypdf extracted the original literal text.
* Separate objects containing identical red samples exposed the limits of digest matching. In the generated fixture, the resources referenced objects 5 and 10. PyMuPDF reported object 10 for both via `get_image_info(xrefs=True)`, and `get_image_rects` returned both rectangles for either reference. Resolving each resource name separately preserved the correct identity.

## Findings

| Case | Outcome |
|---|---|
| Two draws at identical page bounds | The lower draw was hidden. The selector now refuses an individual choice and the explicit all-uses operation still works. |
| Full clipping or an opaque vector rectangle over the selected draw | The original implementation accepted the edit even though PDFium rendered identical before and after bytes. The bounded crop comparison now rejects both cases. A visible sibling on the same page still changes independently. |
| Inherited resources with a separate indirect XObject dictionary | An omitted page resource entry correctly inherits from the parent. Other page pixels remain identical. |
| Explicit null resource entry on a page or an intermediate page-tree node | MuPDF drew the source images but PDFium showed blank pages. Materialising local resources had made unrelated images and text appear in PDFium. The single-placement path now declines these inputs. |
| Soft masks, colour-key masks, inline images and form XObjects | No single-placement choice is offered. A direct request is also refused without a dirty revision. |
| Shared images with invisible, zero-opacity or covered text on another page | The conservative OCR guard rejects the local request and retains the original searchable text. |
| Stale or invalid placement references and simulated journal write failure | The working revision, previous encrypted checkpoint and redo branch remain intact. An invalid single-placement choice never becomes a global edit. |

An initial colour check expected pure green (0, 255, 0). PDFium produced (1, 255, 0) even on an untouched ICC-based control. The test uses mid-green (0, 128, 0), verified exactly in the same renderer. This isolates placement changes from that one-channel conversion difference.

The appearance check samples a bounded render of the target. A subtle change below that resolution may be refused. The tests compare complete page pixels for synthetic examples and do not prove visual equivalence on arbitrary documents or other viewers. They exercise source code on the development PC.
