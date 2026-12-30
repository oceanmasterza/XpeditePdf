# Tabs and windows

Open one or more local PDF files with **Open** or **Ctrl+O**. You can also drag files onto the reader, use **Ctrl+T** for the file picker or pass several paths to either executable. The first selection opens immediately. Other files in the batch wait until their tab is selected. A pending tab does not hold a file lock. If the file changes before you first select it, Reader opens the current contents.

The tab strip appears with the second document. Hover over a tab for its path. An asterisk marks unsaved edits. A dot signals a result waiting for you. Tabs can be dragged into a different order.

| Action | Control |
|---|---|
| Open more files | Ctrl+T or Ctrl+O |
| Next or previous tab | Ctrl+Tab or Ctrl+Shift+Tab |
| Switch in tab order | Ctrl+Page Down or Ctrl+Page Up |
| Open a new window | Ctrl+Shift+N |
| Open another view of the saved original | Tabs and windows → Open original in another window |
| Close the selected tab | Ctrl+W or Tabs and windows → Close tab |

The **Tabs and windows** button shows two overlapping sheets in the top bar. Each open document keeps its own page, zoom, search, history and recovery state. Opening an original in another window starts a separate session from the file on disk. Changes made in one view do not appear in the other. Use Save copy with different new names to keep both versions.

Close a tab with its cross or use the menu. Closing the final tab closes that window. A window with multiple tabs asks about every unsaved document before closing any of them. Cancelling preserves all tabs. While a task is running, return to its tab to finish or cancel it. If removing a recovery record cannot be confirmed, the app warns that the edits may be offered again.

## Limits

Each tab acquires its own worker and caches on first use. Memory grows with the number of documents visited. Close documents you no longer need. An inactive tab can finish a task already in progress. Its results and recovery prompts wait for that tab. Background tabs suspend speculative rendering. Session restoration after restarting the programs is not available. A recovery journal records supported edits. It does not save the list or layout of tabs.

## Regression coverage

Run `python -m pytest -q -W error tests/test_workspace.py tests/test_independent_sessions.py` with the project interpreter. To exercise two startup files in a desktop session, run `python -m tests.frozen_ocr --source --tabs` or see [packaged checks](FROZEN.md). The suite generates its own documents.

On Windows 11 build 22631 the source run followed the two files through page two, a search for October with two hits in the second file, menu close, return to page two and clean exit. Both inputs were byte-identical. All 12 workspace cases passed with QT_SCALE_FACTOR=1.5. A screenshot of the rotated second sheet confirmed the selected thumbnail, zoom and unsaved marker. Independent reopening of two saved copies checked distinct page rotations. Cancelling a multi-document close retained both editors. Recovery tests cover a sibling worker crash, competing saves and a missing discard acknowledgement. Duplicate accessible names include tab position and full path after reordering. Physical screen-reader testing is outstanding.

Review reproduced a stale OCR word list for page two being displayed or accepted on page four of a two-invoice document. The fix checks the active document, revision, page and readiness before showing and before applying. Both previously failing tests now preserve the source and second invoice. Queued menu commands also require the same selected document. An independent source review found no remaining issue in these three changes.

The [5b6df7b packages](TEST_RESULTS.md) passed the two-path, independent search, menu close and restored-page test in both distributions. The additional post-archive independent raster check compared all base pixels using PDFium and isolated the expected highlight rectangle. The 11 history cases passed in build/independent-raster.log. These comparisons cover generated inputs. Large batches and long-running memory use still need measurement.
## Find a command

In source after 274d326, press **Ctrl+K** or open **Tabs and windows → Find command**. Type a command, a shortcut or a few words. Choose a row with the arrow keys. Enter runs it and Escape closes the list. Tab moves between search, results, Run command and Cancel. The right column shows a shortcut or what you need to do first. Try **merge** for Append PDF, **Word** for DOCX or **night** for the reading colours. Change to Editor to use editing and export commands.

In the development source, selecting a result with an accessibility tool also moves the keyboard cursor to that row. If the selection is cleared, select a command again before pressing Enter.

Commands use the current tab and the same controls as the toolbars. A query never searches document text, file names or a recent-files list. Ctrl+F still finds words in the PDF. Standalone shortcuts such as copying a selection are outside this list. Close other dialogs and finish or cancel the current operation first. User-defined shortcuts remain open.

The design follows [SumatraPDF command search](https://www.sumatrapdfreader.org/docs/Command-Palette) and [KDE KCommandBar](https://api.kde.org/kcommandbar.html). Sources checked 29 December 2026. Existing Qt actions and buttons supply the commands. There is no extra runtime or history file.

### Evidence

In the 74-entry test workspace, nine rows matched export. Offscreen screenshots under build/colour-mode-lang/palette show light and dark results at 100% and 150%. The initial 20 tests passed at each scale. Independent review found that queued tab actions could run one event later, after another dialog appeared. Command search now dispatches once, with the final state check. The reviewer confirmed a later modal blocks action dispatch, while a subsequent event sees a completed operation. Closing the palette twelve times released twelve dialogs and 36 temporary menus. The new regression in tests/test_command_palette.py was included in the 157 checks at 150% in build/rapid1.log, with workspace, zoom, flow, page review and protected file handling. Native packaging check pending via tests.frozen_commands --bundle <application directory>.

## Customise toolbars

In development source, open **Tabs and windows → Customise toolbars**, right-click a toolbar or type **customize** in Find command. The first tab changes six reading and review tools shared by Reader and Editor. The second changes eight Editor tools. Select a row and press Space to show or hide the tool. Use Alt+Up or Alt+Down to change the order. The move buttons do the same thing. Leave at least one tool visible on each row. Navigation, zoom, the file bar and the footer stay in place.

Choose **Save layout** to update the tabs and windows of this running app. Separately launched apps pick up the saved layout when they next create a tab. Choose **Restore defaults** and then **Save layout** to start over. Cancel discards the entire draft, including a reset. Ctrl+K and existing shortcuts still work with hidden tools. Reader mode, document permissions and unavailable actions still apply.

The app saves command identifiers, order and visibility in `%LOCALAPPDATA%\PDFToRuleThemAll\toolbars-v1.json`. This file contains no document paths, searches or form values. Missing or invalid preferences fall back to the original layout. A failed save leaves the current toolbars alone and the dialog open to retry.
