# Save and restore a reading workspace

Use **Tabs and windows → Save workspace** in Reader or Editor. Confirm the number of views, windows and skipped files. There is one shared saved workspace per Windows account, including portable launches. **Restore workspace** opens additional Reader windows and leaves existing work in place. **Forget workspace** removes the saved record and any interrupted stage. Forget before uninstalling if you want these files removed.

Saving is explicit. Ordinary launch, reading, closing windows and uninstalling do not save reading positions. Restore checks the stored paths only after confirmation. It opens each window's selected file, then other PDFs when you visit those tabs. Reopening the same PDF in two tabs can give you two different locations. Only the windows of the current application process are captured.

## What is stored

* The order of the windows and tabs, the chosen tab in each window and the window where you chose Save.
* Each PDF's absolute path, file identity, size, modification time, Windows change time, page count, current page, zoom, scrolling mode and relative position.
* The saved record excludes document text, thumbnails, search terms, selections, passwords, comments and the contents of edits. File and folder names can themselves be sensitive.

The app includes only previously loaded, unchanged, unrestricted local originals whose page geometry is available. Skipped views include unvisited tabs, unsaved edits, protected files, forms, documents awaiting recovery, presentations and active jobs. After editing, even a clean Save copy or an Undo can leave a working revision different from the original. Open the desired file in a fresh tab to include it. Confirming a replacement retires the entire previous saved workspace. No eligible tabs means the previous record stays intact.

## Failure behaviour

A changed or missing file can be skipped. The first surviving tab at or after the old position becomes active, falling back to the nearest preceding tab. If a file changes after the initial check, the affected tab can show a welcome page and a notice. Use Open to handle an interrupted edit or password prompt yourself. The existing windows and their undo and recovery records remain independent.

The implementation uses Windows user-scoped [DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata). The same account, including some roaming profiles, may be able to read the data. The account and application environment must be trusted. Forget cannot erase backups, other apps' histories or memory copies.

The files are in `%LOCALAPPDATA%\PDFToRuleThemAll\Workspace`. A short-lived operation.lock excludes concurrent changes. An interrupted write can leave saving-v1.bin, which is never restored. Only a validated saved-v1.bin is read. A new Save prepares and flushes protected bytes before replacing the prior record. The desktop validates the bounded versioned schema, asks for confirmation and checks file locations. Each new worker validates its own record, holds local path components, locks the final file and checks the recorded identity before opening. It checks the source again before handing the result to the tab. It never takes over a workspace view in a tab already bound to another document.

Only ordinary fixed local drives are supported. Redirected paths, recall-on-access files and locations where Windows denies the necessary directory checks are refused. Use private NTFS directories. [FILE_BASIC_INFO.ChangeTime](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_basic_info) helped detect a same-size rewrite with restored modification time. Metadata-only changes can also cause a view to be skipped. This evidence cannot establish file integrity against deliberate substitution. A portable copy and the installer share the same per-account data.

One snapshot can contain up to 16 windows, 128 views and 256 KiB of unprotected JSON. Oversized snapshots are rejected as a whole. Source checks run locally, and opening a saved file uses the same cancellation behaviour as ordinary Open. Another user action can supersede a deferred positioning correction. Different viewport proportions or the edge of a page can constrain the restored position. Search, selection, night colours, Windows display placement and presentation state are outside this version.

## Sources and checks

Reviewed on 29 December 2026. [Okular's shell](https://github.com/KDE/okular/blob/master/shell/shell.cpp#L575-L601) stores an ordered set of URLs and an active tab. Its [document viewport](https://github.com/KDE/okular/blob/master/core/document.h#L1327-L1352) uses normalised coordinates. [SumatraPDF's restore loop](https://github.com/sumatrapdfreader/sumatrapdf/blob/master/src/SumatraPDF.cpp#L17353-L17457) retains each tab's state for lazy loading. This implementation adopts those behaviours and records the relative position in the viewport as well as on the sheet. It uses the existing Qt views, document workers and Windows data protection. No new dependencies.

The generated checks in tests/test_saved_workspace.py, test_view_position.py, test_workspace_stamp.py, test_workspace_store.py and test_workspace_open.py cover both layouts, large virtual positions, pending views, document replacement and interrupted edits. See [test results](TEST_RESULTS.md) for builds and execution status.
