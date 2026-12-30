# Existing PDF bookmarks

**Partial M3 support on Windows.** In Reader or Editor choose **Bookmarks** or press **Ctrl+B**. The tree starts near the current page. Type part of a title, including an accented word, to reveal the first matching entry. Use **F3** or **Shift+F3** to cycle through matches. The arrow buttons do the same. Other branches remain available for context. Press **Ctrl+F** to return to the search field. Clear the field to return to the initial selection.

Use the tree's arrow keys to expand or collapse branches. **Enter**, a double-click or **Go to page** navigates to a local page. **Esc** closes the dialog without moving. A dash means the entry cannot navigate directly. It may have children. Page numbers are physical positions in the current revision. Destination coordinates, page labels, zoom instructions, formatting and initial expansion preferences are ignored. Creating, editing and generating bookmarks remain open work.

## Behaviour and safety

- PyMuPDF 1.28.2 normally calls its recursive outline loader inside document initialization. The suite defers this operation in `core.engine._Document`. The native `outline` property and `get_toc()` remain available to code that explicitly requests them. Reader and Editor use neither to navigate.
- Only a Bookmarks request invokes `core.outline.read(session, cancel, progress)` in the document worker. An iterative walk visits first children and next siblings, checking cancellation between nodes. Estimates from the PDF's count field may exclude collapsed items. The final progress count reflects the entries actually returned. A native call can delay cancellation.
- Eligible targets use a direct destination or single local GoTo action. Legacy and name-tree destinations are resolved in the current PDF. The worker checks the resolved page range and cross-reference against the live page tree. No URI, script, launch, remote-file, additional or chained action is executed. A group or unresolved destination stays visible with no page target.
- JSON contains `items` in pre-order, each a zero-based depth, plain title and zero-based page or null. It also carries `count` in pages, `revision` and `warnings`. The dialog checks the source path, revision and page count again before `window.goto(page)`. It runs window-modal without a nested event loop.
- Repeated object references, cycles, direct item dictionaries and too-deep branches are skipped with warnings. Current safety limits are 100,000 entries, 64 levels and four million displayed title characters for one response. Titles longer than 512 characters are abbreviated, while strings over 8 KiB get a placeholder. Bidirectional override controls are stripped. Search uses case folding on the resulting title. Extremely deep or long titles may be elided by the view.
- Moving, duplicating or rotating ordinary pages retained the original bookmark page targets in the generated test. Deleting a targeted page previously left an orphan entry. Deletion in a document with an outline and appending a source with an outline now fail before changing the revision. Splitting and extracting such documents remain blocked. See [PDF splitting](SPLIT.md).

## Evidence

28 December 2026, worktree based on `c865189`, Windows 11 x64 build 22631, Core i9-12900KF, CPython 3.13.6, PyMuPDF 1.28.2, Qt 6.11.3. Run from the source root.

```powershell
.venv/Scripts/python -m pytest -q tests/test_outline.py tests/test_operations.py tests/test_review.py tests/test_split.py -W error --tb=short
```

111 passed, including 32 outline tests. The real worker and Qt controls navigated a four-page nested guide from Reader, then reopened its outline in dark Editor. Synthetic fixtures cover named, unsupported, damaged, deep and cyclic structures, cancellation, bounds, mouse, keyboard and stale revisions. Strict pypdf independently verified titles, hierarchy and page identity after editing and saving. Light and dark screenshots were inspected in memory. No private documents, external destinations or extra dependencies were used. Frozen builds, screen readers, broad DPI coverage and adversarial native parser testing remain unverified here.

### Timing sample

Generate local fixtures with `tests.test_outline.generate(path, count)`. Each is one blank page with flat local bookmarks. For each count, open three successive fresh sessions in one Python process and time only `read(session, Event(), lambda *_: None)` with `perf_counter`. The first fixture precedes the larger one. Working set is the process peak, including generation, session open and JSON encoding. The timings exclude IPC and display.

| Bookmarks | File bytes | Read times in ms | JSON bytes | Peak MiB |
|---:|---:|---|---:|---:|
| 1,000 | 115,225 | 17.70, 14.75, 14.42 | 20,947 | 49.7 |
| 100,000 | 12,256,272 | 1,502.73, 1,479.11, 1,440.52 | 2,288,949 | 127.0 |

The process reported 155 handles after each session closed. These fixtures isolate outline size from page count. They do not estimate performance for a book with 100,000 distinct destination pages.

An initial 100,000-row Qt tree took about 925 ms to construct and display. The view now groups more than 500 siblings into expandable ranges and searches all original titles. In five warm synthetic trials, median model and dialog construction through one event pass was 67.0 ms. Median search and event processing was 6.7 ms. The sample used Fusion, a 540 × 510 dialog, 100,000 titles of the form `Chapter 0` through `Chapter 99999`, current index 90,000 and query `Chapter 9`. These short trials cannot establish a UI freeze or endurance budget.

## Design references

Consulted 28 December 2026. [SumatraPDF commands](https://www.sumatrapdfreader.org/docs/Commands) and [its table of contents palette](https://www.sumatrapdfreader.org/docs/Command-Palette) informed selection near the current page and keyboard title navigation. [Qt's tree view](https://doc.qt.io/qtforpython-6/PySide6/QtWidgets/QTreeView.html) documents uniform row heights and tree behaviour. [PyMuPDF's tutorial](https://pymupdf.readthedocs.io/en/latest/tutorial.html) describes its table of contents interface. Recheck the deferred loader and native PDF bindings on library upgrades.
