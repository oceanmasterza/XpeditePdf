# Process a list of PDFs

Check the version notes below before using a command in an older package. Use trusted local copies. Close any tabs editing them first. Create a new empty output directory on a fixed local NTFS volume. Use a fresh directory whenever the input list, order or settings change. By default the program skips existing files. To verify earlier results, enable [restart receipts](#restart-an-interrupted-batch) from the first run.

## Run from PowerShell

In a package containing Batch.exe, open PowerShell in the folder containing Reader.exe. Replace the example paths with your own. Start with a few copies.

~~~powershell
.\Batch.exe text C:\Work\A.pdf C:\Work\B.pdf --output C:\Results\Text
.\Batch.exe compress C:\Work\A.pdf C:\Work\B.pdf --output C:\Results\Smaller
.\Batch.exe ocr C:\Work\Scan.pdf --language eng+spa --output C:\Results\Scans
.\Batch.exe translate C:\Work\A.pdf --pair en-es --output C:\Results\Spanish
~~~

From a development checkout, replace .\Batch.exe with .\.venv\Scripts\python.exe -B -m tools.batch. For long lists use --stdin instead of positional filenames. Supply a UTF-8 JSON array of PDF path strings, at most 16 MiB, then close the input stream. Relative paths are relative to the working directory. No directories are scanned. Paths supplied directly as command arguments can appear in shell history or process listings.

* Compress uses the [Editor compression checks](COMPRESSION.md). It rewrites the current PDF and can discard earlier revisions. Keep the original. The worker reports original and written byte counts. Progress during verification counts PDF objects. If a checked attempt would be no smaller, **unchanged** with code **not_smaller** means no result or receipt was saved. This contributes to exit code 1. Review those items individually. Compression requires a build after 3ab4082.
* JSON in builds after 3dbe932 writes a UTF-8 array of page records, each with a one-based page number in **page** and extracted content in **text**. Blank pages keep their place. Example command in PowerShell is `.\Batch.exe json C:\Work\A.pdf --output C:\Results\Pages`. This export omits layout coordinates and table structure. Scans need a searchable layer first.
* **Word positions as JSON** is available in source after 8ce8c58. Use `.\Batch.exe words C:\Work\A.pdf --output C:\Results\Words` in a package with this option. The first file is 000001-words.json. Use OCR first for image-only scans. A recognized word can be invisible, wrong or partially clipped. Check the visible page before using its data.
* Text writes UTF-8 with form feeds between pages. For [plain text created by XpeditePdf](CREATE_CHOICE.md#from-text), matching page information lets the exporter join automatic page continuations while retaining explicit form feeds. Image-only pages may have no text.
* OCR writes a PDF copy using the same [offline OCR](OCR.md) range logic as Editor. Review all output. Pages with any text are skipped, even when only a footer or invisible text exists. A recognized count of zero can mean the copy has no new searchable text. Open questionable scans individually in Editor. Codes are eng, spa, fra and deu.
* Translate writes bilingual HTML with one section per page, using the [local translation pack](LANGUAGES.md). Choose en-es or es-en. Image-only pages need OCR first. Check names, quantities, source language and omissions. No automatic direction change.

The list limit is 100,000 entries. The limit is a guard, not a tested throughput guarantee. Processing is serial with one new PDF worker per input. Use normal, single-link, local PDFs. Protected or restricted files, forms, reparse points and files with detected recovery records require individual review. Recovery checks run at specific times. Edits made in another application or after the last check may go undetected.

## Read progress and retry

Each standard output line is a JSON object. Match the one-based index to the original list. The last line reports totals. For example, the first text result is 000001-text.txt. The second translation is 000002-translate.html. The third OCR copy is 000003-ocr.pdf. Filenames deliberately omit original titles.

* **completed** means the worker acknowledged publication. Inspect the output before relying on it.
* **existing** leaves the file alone. It may be unrelated or obsolete.
* **failed** gives a short code. For **unconfirmed**, inspect the target name before retrying. A file may exist even though the receipt was lost.
* **review** means the copy needs inspection. Code **review** signals pending or uncertain recovery information. Retain the copy and check the original in the app.
* In builds after e3b2b78, **review** with code **check_text_layer** reports skipped OCR pages that may lack searchable text. **mixed** lists pages with text and substantial image coverage. **unclassified** lists pages where image analysis failed. Both use one-based page numbers. Check a phrase from each page against the visible scan. Fully indexed scans can trigger the same warning. This warning sets exit code 1 even though a copy was saved.
* **cancelled** denotes an interrupted item. **pending** denotes unstarted items.

In source after 04ca111, add --pause-file to enable pausing. Create .astra-pause in the output directory to wait before the next document. The current document can finish first. A paused event identifies the next index. Remove your marker to continue. With --stop-file enabled, .astra-stop also works while paused. The Python API accepts a threading.Event as pause. Set the event to hold and clear it to continue. The process must stay open.

Press Ctrl+C while processing or use --stop-file and create a file named .astra-stop in the output directory. The program never removes the marker. Move it aside before retrying. A publication that finishes during cancellation can still succeed. Preserve the original list order when repeating a job. A retry skips occupied names without validating them. For verified restart, compare each existing output with its source, and retry uncertain items in a fresh directory. The default retry does not use receipts.

Exit codes are 0 for all completed or verified, 1 for incomplete results including occupied names, 2 for invalid invocation or setup and 130 for cancellation with unfinished work.

## Restart an interrupted batch

In builds after c9be819, use --resume from the first run. Repeat the same command in the same Windows account with the same version and exact paths. Keep the ordered input list yourself. The program does not store or relaunch that list.

~~~powershell
.\Batch.exe text C:\Work\A.pdf C:\Work\B.pdf --output C:\Results\Text --resume --stop-file
~~~

The copy and its receipt are saved separately. Keep each .astra-*.receipt file with the output. A receipt contains protected counts and a fingerprint that covers the paths, operation, language settings, engine identifier and both file contents. Windows protects it for your account. The PDFs and exported documents themselves remain ordinary files. Use private directories. Verification reads the entire input and result again, which takes extra time on large jobs.

* **verified** means the saved pair matched this request and passed the recovery checks. The worker skipped that document. Review document quality separately.
* **existing** means a result is present without a matching usable receipt. **orphan** means only the receipt remains. Neither is replaced.
* **unreceipted** means a copy was published but the final checks or receipt write did not finish successfully. A crash between the two saves can also leave a copy without a receipt. Inspect it manually and use a fresh folder if necessary.
* A scan flagged for text layer review receives no receipt. Do not treat a later **existing** result as clearing the warning.

Validation is per item. It cannot establish that you supplied every original input or that the folder contains no other files. This is a local recovery aid. Anyone running as your Windows account can create protected records. A match does not certify authorship. Use resume=True for the same behavior in Python.

## Local Python API

~~~python
from core.batch import run
from threading import Event

if __name__ == "__main__":
    stop = Event()
    rows = run(
        ["A.pdf", "B.pdf"], "Results", "translate", pair="en-es", cancel=stop, progress=print
    )
~~~

Use a Windows process with a guarded entry point. Supply a list or tuple and an existing directory. Queue validation records source identities before processing begins. The caller may set the event from a different thread. Progress callbacks run synchronously and must return promptly without raising. The API returns one result per input. Invalid job settings can raise ValueError or OSError before any output.

## Reusable workflows

In builds after 4e0e2bd, open Editor and choose **Tabs and windows → Batch processing**, or press Ctrl+K and search for “workflow”. You can start from the welcome screen. Close any documents with unsaved changes to those inputs first. The batch reads saved files on disk.

1. On **Rules**, keep the default text export as your last rule. Choose **Add**. For the new first rule, type “Scan” in **Filename prefix** and select **OCR** and **Export text**. Change the OCR language if needed.
2. Choose **Save rules** and a new JSON filename in a private folder. **Load rules** restores a plan. Inspect the priority, size ranges and operations before running. The file contains readable prefixes and settings. It contains no input list, destination or executable commands.
3. On **Documents**, add trusted local PDFs. Choose a private, existing local NTFS output folder and run. Select a row to see its rule, steps and relative paths. **Pause** waits at a step boundary. **Stop** retains published copies. Closing the dialog while busy requests a stop and waits for the worker.
4. Check the results against the original PDFs. Repeating a workflow always checks [restart receipts](#restart-an-interrupted-batch). An identical run can show **Verified**. Review any warning before using the results.

The first matching rule wins. Prefixes ignore case. Size boundaries are inclusive byte counts, with zero maximum meaning unlimited. A rule with no prefix and both sizes zero matches everything and must be last. A PDF with no match is skipped. Plans support 1 to 16 rules. Use each operation at most once per rule. OCR precedes compression. Both create PDF copies that feed later steps. Text and translation can run in either order and read the latest PDF. Page text as JSON follows these operations. Word positions as JSON and then word positions as XML follow when selected. If compression cannot reduce a file, remaining exports read the previous PDF. A failed step, an occupied name or a review warning stops that document.

In 954179e, repeat a workflow in the same program. Switching between Editor and Batch.exe can produce a second results folder in that build. Later source uses both executables for identification. Keep them together. The job folder depends on the source path, source contents, plan and engine. A new version of the same PDF can create a separate result. Reordering the input list alone leaves previous jobs reusable. A folder includes intermediate PDFs, exports and protected receipts. Keep the whole folder private. A derived folder name can reveal repeated use of the same document. Keep enough space for the intermediate files.

### Run saved rules or watch an inbox

~~~powershell
.\Batch.exe flow C:\Work\Scan001.pdf C:\Work\Report.pdf --workflow C:\Plans\Office.json --output C:\Results
.\Batch.exe watch --inbox C:\Inbox --workflow C:\Plans\Office.json --output C:\Results --delay 60 --interval 30 --settle 5 --cycles 8 --pause-file --stop-file
~~~

The second command starts after 60 seconds and checks the inbox eight times. Each subsequent check starts 30 seconds after the previous cycle finishes. Omit --cycles to continue until stopped. Keep the command running. This local schedule does not register a Windows task or start after reboot. Use separate folders with neither inside the other. Input discovery is nonrecursive and limited to PDF filenames. Save incoming files with a temporary extension and rename to .pdf after closing them. The watcher compares two file observations five seconds apart in this example. A writer that closes a partial PDF for longer than the delay may appear finished.

A watch reads its rules once. Change them by stopping and restarting. A new or changed PDF is locked during processing. An unavailable or changing input is checked on later polls. A pending recovery record also permits another attempt. Other completed or failed versions are suppressed while their names remain in the folder. After correcting a permanent failure, restart the watch or supply the corrected PDF. JSON events identify the cycle and one-based position among sorted PDF names at that poll. Positions can change when files arrive. The summary counts attempts, including transient unavailability. Exit code 1 can therefore indicate an earlier issue even if a later attempt succeeded.

For Python callers use core.batch_flow.save_flow, load_flow and run_flow, or core.batch_watch.watch. Pass the dictionary returned by load_flow to run_flow(sources, output_dir, workflow) or watch(inbox, output_dir, workflow). Both accept cancel, pause and progress like the single-operation API. Use a guarded main module for Windows processes.

## Word positions XML

In source after c53c6f8, choose **Word positions as XML** in the Editor batch rules or run `.\Batch.exe xml C:\Work\A.pdf --output C:\Results\Words` in a supporting package. The first result is **000001-xml.xml**. Empty pages remain in the output. Positions use the [same displayed page coordinates](#word-positions-format) as the word JSON export. XML special characters are escaped. Scans need OCR first.

The [version 1 XML schema](astra-words-v1.xsd) describes the structure. Use [From XML](CREATE_CHOICE.md#from-xml) to recreate searchable text. The importer additionally checks page order, dimensions, word boxes, overlap, font coverage and size limits. A valid XML document can exceed those limits.

~~~xml
<?xml version="1.0" encoding="UTF-8"?>
<words version="1" unit="pt">
  <page number="1" width="612" height="792">
    <word left="36" top="42" right="68" bottom="56">A&amp;B</word>
  </page>
</words>
~~~

## Word positions format

To create a searchable text-only PDF, see [From JSON](CREATE_CHOICE.md#from-json).

The UTF-8 object identifies the schema as **astra.words**, version **1**, unit **pt**. Each entry in **pages** has its original one-based page number, displayed width and height, and an array of words in selection order. Empty pages retain an empty array. Each box gives left, top, right and bottom in points from the displayed upper left. Coordinates increase rightwards and downwards and include crop, scale and page rotation. The boxes are clipped to the page. They describe text extents, including whitespace around the ink. They do not specify glyph shapes, direction, lines, tables or background graphics.

~~~json
{"schema":"astra.words","version":1,"unit":"pt","pages":[
  {"page":1,"width":612,"height":792,"words":[{"text":"North","box":[36,42,68,56]}]}
]}
~~~
