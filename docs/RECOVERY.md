# Windows edit recovery

**2026-12-30 · A16, R19, Q06, Q07 partial.** The desktop and worker tests recovered an earlier edit after killing the PDF worker. This checkpoint design protects the last applied edit history for the same source file. Edit history covers the current session. Named versions preserve selected revisions across sessions. Neither feature can recover every interruption.

## What the user sees

If an edit takes more than a quarter of a second to checkpoint, XpeditePdf shows **Saving recovery data…**. The previous revision stays active until Windows finishes flushing the protected data and the worker confirms publication. Cancel can take time during disk operations. If cancellation arrives after the change has been applied, follow the message to reverse it with Undo, Redo or Edit history. A failed write leaves the previous checkpoint available.

XpeditePdf continues to use the existing PDFToRuleThemAll profile folder so earlier recovery records, saved versions and preferences remain accessible. Keep this folder when replacing the application.

Reopen the original PDF under the same Windows account. **Recover interrupted edits** lists abandoned sessions with the most recent first. Choose one to replay its edits, verify the result and use **Save copy**. Cancel keeps the session available for another attempt. The original PDF must still exist at its previous path and have matching file identity. The same applies to PDFs appended during editing. Replaced images and prepared OCR words travel in the journal, so the original replacement image file and a running OCR engine are unnecessary for replay.

A live window owns its own snapshot. A second window on the same document cannot restore that snapshot until the first owner exits or releases it. A failed claim or failed replay keeps the snapshot. Explicitly discarding the current changes and successfully saving a verified copy both request deletion of that window's checkpoint. Cleanup failures after save produce a warning and do not invalidate a published copy. Abandoned snapshots from other sessions are left alone.

## Edit history

In Editor, use **Pages > Edit history** after the first change. Each row describes the state immediately after a change. The page column shows physical positions at the time of the change. Select **Original** to go back before step 1. **Current** selects the working state. **Latest** selects the furthest state available by Redo. When the last saved state is still on this branch, **Saved** selects it. These buttons only select a row. Check the number of undo or redo steps before choosing **Restore step**. In current source, selecting a cell with an accessibility tool targets that row even when the keyboard cursor is elsewhere. Earlier packages can follow the cursor instead. Cancel leaves the document alone.

For example, rotate a sheet, duplicate a page, then add a header. Restore step 1 and check that only the rotation remains. Return to Edit history and restore step 3 to get the duplicate and header back. A new edit at step 1 discards the later steps. Keep a named version or save a separate PDF first if you need the later steps.

The list shows action names and page positions, without replacement text, paths or image data. **Earlier** and **Later** move between groups of 2,000 steps in long sessions. The worker reconstructs just the selected revision and updates recovery once. Cancelling before commit or a failed replay leaves the previous state available. Recovery restores the last applied list only. It does not restore the redo branch or retain a permanent archive of earlier states. Session records, small images, short OCR layers and corrected word lists still consume memory. Larger images and OCR layers use protected disk storage.

## Saved versions

In Editor, choose **Pages > Saved versions** after an edit. Enter a name such as *Before revised measurements*, then choose **Keep version**. This saves all changes through the current step. Versions with matching names stay separate. The list shows the time, number of edits, disk space and a short identifier. Keeping a version leaves pending edits marked as unsaved. Use **Save copy** to create a standalone PDF.

To try another branch, keep a version before using Undo. Save or discard the current work when ready, close the tab, and reopen the unchanged original. Choose **Pages > Saved versions**, select a row and choose **Restore version**. Restoring is disabled while the current tab has edits or redo steps. The restored changes have their own autosave and undo history. The version remains available even after saving, discarding or restoring it again.

To [compare the open document with an earlier version](COMPARE.md#compare-a-saved-version), select a version and choose **Compare**. This leaves current edits and redo steps available.

Select exactly one version before using Compare, Restore or Remove. Keyboard focus alone does not select a version. See [affected engineering builds](KNOWN_ISSUES.md) before testing older packages.

To remove a version, select it, choose **Remove version** and check the name and identifier before confirming. Cancel is the default. Removing a version leaves the original, exported copies and the current working history alone.

Versions use Windows account protection under %LOCALAPPDATA%\PDFToRuleThemAll\Versions. Each has its own encrypted title and edit data, including photos and OCR records. Each copy consumes disk space until explicitly removed. Keep the original and any appended PDFs unchanged at their original locations. A moved, replaced or inaccessible source can prevent access. In-use versions can be temporarily absent. Unreadable headers and versions for changed originals are counted separately. XpeditePdf checks the complete data on restore or removal. The dialog cannot remove damaged or mismatched records. There is no global version manager or automatic expiry.

## Worker contract

The public [Journal](../core/recovery.py) API is serial and belongs to the PDF worker. It uses the process's local Windows profile. No document-controlled folder or arbitrary restore path is accepted.

1. Construct `Journal(session.path, session.stamp)` immediately after opening and locking the source. This is memory-only. For writable originals call `scan()` once. Each result has an opaque `id`, `modified_ns` and a `changed` flag. Only unchanged entries qualify for restoration. Discovery never reads plaintext. On discovery failure the worker opens read-only.
2. Finish replaying the proposed history on an independent candidate document. Validate source identity and cancellation. Before swapping the live document, call `journal.write(past, cancel=event)`, or `journal.clear()` if the history matches the verified saved version. An empty history also clears the snapshot. A failed checkpoint must abort the edit, leaving the existing document and previous history intact.
3. A recovery request is allowed only in a fresh writable session. `journal.claim(id)` checks identity, reacquires the lease and decrypts the snapshot. Replay the returned operations using `Session._replay(history, cancel, checkpoint=False)`. Install that history and increment the revision only after replay succeeds. On cancellation or error call `journal.close()` to release the claim without erasing it.
4. After publishing a checked copy, call `journal.clear()`. The save operation handles a cleanup failure separately. On approved discard, clear only the outgoing session and only after an incoming document opens successfully if replacing the document. On shutdown, exceptional exit or failed handoff call `journal.close()`, which only releases the lease. A recovery prompt dismissal should do nothing.
5. Keep replay records and protected bytes inside the worker. The history list exposes step positions, operation names and page references. It omits file paths, text and image payloads. See [engine](../core/engine.py), [worker protocol](../core/worker.py), [bridge](../apps/bridge.py) and [window](../apps/window.py).

## Replacement image storage

A replacement image of 64 KiB or more is held in a temporary file protected with Windows DPAPI under the current account. Identical images can share a record within the tab. Undo and Redo still work after the original replacement photo has moved or been deleted. The worker reuses space when changes are discarded. It releases the file when the session closes, including after an unexpected worker exit.

The recovery checkpoint remains self-contained. A saved or discarded checkpoint may be gone while the open tab still needs its temporary data for Undo. Plan disk space for the working store, previous checkpoint and new staged checkpoint during edits. Keep using the current or a newer compatible build when restoring interrupted edits. Older readers of the recovery format cannot load the new image records.

Format 1 files remain readable. They use the existing user-protected JSON and inline image data. A new edit that references disk-backed images writes format 2. A short file signature and length precede the user-protected manifest. It binds the operation list and ordered image sizes and checksums to the source and session. The worker streams already protected image records into the checkpoint in 16 KiB chunks. It checks each record before use and refuses missing, corrupt or surplus data. The regular worker recovers one image at a time. Calling Journal.claim directly without a storage object materialises image bytes for compatibility.

## OCR history storage

A range spanning eight or more pages stores each recognised page separately, even if some pages are skipped. A single page with at least 128 words uses the same path in either OCR command. XpeditePdf compresses the word records, then protects them with the same Windows account and temporary storage as replacement images. Duplicate pages can share a record. A large range can still use substantial disk space. On replay the worker reads one page at a time, checks its contents and adds the original invisible layer without invoking recognition again. Correction and review load the relevant page. Many individual corrections can increase memory during replay.

A checkpoint containing these records uses format 3. It can include replacement images and short inline word lists. Restore with the same build or a compatible newer one. Previous builds cannot restore format 3. Formats 1 and 2 remain readable and can still require memory for all inline words when first opened. A stored page is limited to 64 MiB of uncompressed word data. The storage measurements exclude PDF decoding, rendering, recognition and the memory needed by a candidate document.

## Storage and safeguards

- The worker lazily creates `%LOCALAPPDATA%\PDFToRuleThemAll\Recovery` with mode 0700. On Windows, [Python 3.13 mkdir](https://docs.python.org/3.13/library/os.html#os.mkdir) applies an ACL for the current user and administrators when creating the folder. Existing ACLs are not rewritten. UNC profile paths, directory junctions and symbolic links at the application or recovery folder are rejected.
- Filenames contain truncated SHA-256 identifiers of the normalised source path and source metadata plus a random session ID. The source metadata consists of device ID, file ID, byte length and last-modification time in nanoseconds. The identifiers aid lookup and can reveal that multiple sessions refer to the same source. They are not proof of identical file contents. A full content hash over very large PDFs remains unevaluated.
- A separate [CreateFileW](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew) handle uses exclusive sharing, delete-on-close and open-reparse-point. An active lease prevents another window claiming the journal. Windows closes it on process exit. Discovery takes and releases a probe lease. Restore validates ownership again because another session may have claimed the file in the meantime.
- A versioned JSON envelope contains the source path and identity, session ID, ordered `past` operations and a SHA-256 consistency check over canonicalised records. An inline image is base64-encoded and appended file stamps round-trip as tuples. The operation allowlist and recovery fixtures must change alongside newly introduced edit kinds. Replay performs document-specific checks. No pickle or executable document data is used.
- Windows [CryptProtectData](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) and [CryptUnprotectData](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptunprotectdata) run without prompts, under user scope. The extra consistency check addresses Microsoft's note about corrupted output. It is not authentication against another process operating under the same account. The returned decrypted native buffer is cleared and Windows allocations released. Python plaintext objects may remain in process memory. Account or profile loss can make recovery impossible.
- The checkpoint is encrypted before staging. The worker writes and flushes a uniquely named file in the destination directory, calls `os.fsync`, rechecks cancellation and performs [os.replace](https://docs.python.org/3.13/library/os.html#os.replace) on its own snapshot. Ordinary errors and cancellation remove the staging file. On fixed local NTFS volumes the worker stages through a delete-on-close handle. Windows reclaims partial files even on worker death during streaming or flush. Only after flushing does the worker create a second link for the final rename. A forced exit between linking and rename, or during fallback staging on other volumes, can leave an encrypted `.checkpoint-*.tmp` file. This file is ignored. Disk power-loss durability is unverified.
- These references were consulted on 2026-12-28. Conditions verified locally are listed below.

## Verification

Windows 11 build 22631 x64, Python 3.13.6, Intel Core i9-12900KF, integration working tree based on 768d306. All tests redirected LOCALAPPDATA to temporary test directories and used generated documents.

```powershell
.venv/Scripts/ruff check core/recovery.py tests/test_recovery.py
.venv/Scripts/ruff format --check core/recovery.py tests/test_recovery.py
$env:QT_QPA_PLATFORM = 'offscreen'
.venv/Scripts/python -m pytest -q tests/test_recovery.py tests/test_desktop.py::test_kill_worker_recover_and_save tests/test_desktop.py::test_confirm_discard_clears_checkpoint
```

**22 passed in 2.39 seconds.** The [20 journal and engine cases](../tests/test_recovery.py) exercised the real Windows APIs, .NET ProtectedData interoperability, binary image round-trip, exclusive ownership, dismissal, stale documents, interrupted replay, forced process exit, interrupted replacement, protected-data and flush failures, locked outputs, malformed records, cancellation and save cleanup failure. The engine replayed text, image, highlight and rotation operations after the replacement PNG was deleted. The saved copy was independently read by pypdf and rendered by PDFium. Input bytes matched. The two [desktop cases](../tests/test_desktop.py) killed the worker, reopened the PDF, restored the rotation and saved a copy, then separately verified explicit discard cleanup.

### Isolated write measurements

Each case warmed up with one successful `Journal.write` to a temporary profile, then timed repeated writes of the same history with `time.perf_counter`. The history held a 90° rotation on page 0 and an optional image operation containing `bytes(range(256))` repeated to the indicated payload size. Numbers include serialisation, consistency check, DPAPI, flush and rename. They exclude document replay and UI. p95 uses nearest rank. Working set is the cumulative process peak reported by psutil across sequential cases on this host.

| Payload | Samples | Median ms | p95 ms | Peak MiB |
|---|---:|---:|---:|---:|
| Rotation only | 40 | 4.41 | 4.64 | 21.21 |
| Plus 1 MiB synthetic image | 10 | 80.75 | 82.09 | 30.26 |
| Plus 8 MiB synthetic image | 5 | 631.33 | 1,286.22 | 93.25 |

The snapshot rewrites all committed edits and image bytes on every change. Native protection and filesystem calls can defer cancellation. The new image record path avoids repeated encoding and protection for large replacements. Whole-history replay, temporary space and repeated disk writes still require attention. Preserve checkpoint ordering, cancellation and crash safety when changing storage.

## Open checks

Recovery restores the committed operation list only. The redo stack, previous saved baseline, viewport and selection are not stored. Recovery cannot follow renamed PDFs. There is no stale snapshot management UI or automated purge after an interrupted write. Verify full-machine power loss, actual disk exhaustion, very large histories, cross-account behaviour, same-size edits with deliberately restored timestamps, concurrent independent applications, clean Windows installation and backward compatibility before broader release. A failed explicit discard during worker shutdown may leave a previous snapshot for another prompt.
## Packaged Editor interruption

29 December 2026. Use the isolated harness on a development desktop. It creates its own nine-page document, directs recovery data to its test directory and terminates only the Editor it created, via its process handle, after the OCR checkpoint. The test requires an interactive desktop. Use a bundle with the worker exit protection.

    .venv/Scripts/python -B -W error -m tests.frozen_recovery --bundle build/start-investigation/worker-first/dist/XpeditePdf

Both the independent and integrated trials succeeded on the developer host. See build/recovery-ui/run-2ehc_eyo and run-0x7u0fqn/verified.json. This bundle was a startup experiment based on fb3a472. The harness verified 274 payload hashes. The first worker exited after its owner died, the source lock cleared and a fresh Editor recovered the 34,214-byte Windows-protected journal. Four scans yielded 320 words. Search found 8201. Save Copy cleared the journal before a normal close, and the second worker also exited. The original digest matched. pypdf and PDFium checks included all nine page renderings and the invoice hits on pages 1, 3, 5 and 9. This covers a completed checkpoint on one Windows account. Mid-write power loss remains open.

## Cancellation during checkpoint I/O

The recovery writer records each canonical edit record to the in-memory manifest as it computes the existing integrity digest. The reader accepts previous record key orderings. The protected envelope and version binding are unchanged. A cancel request after the buffered flush can now skip starting a disk sync. The reader checks for cancellation between reads of at most 1 MiB and before and after Windows decryption. An individual OS call, a single record encoding or a JSON parse already underway can still delay cancellation. Successful publication still requires a disk sync. Once the atomic replacement succeeds, use Undo to reverse a committed edit.
