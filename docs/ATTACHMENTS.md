# Review attachments

In Reader or Editor choose **Tabs and windows > Attachments**. Select an entry and choose **Save attachment**. The suggested filename uses the open document and row number. XpeditePdf never uses an embedded path as a destination or opens the extracted file. Choose a new .bin filename. Treat all extracted bytes as untrusted.

The list includes embedded files in the document name tree (including nested nodes), document-level associated files and page FileAttachment annotations. It shows each location, so one file may appear several times. The portfolio heading indicates a PDF Collection entry. Names and reported sizes come from the PDF. Control characters are replaced for display. An index entry can contain a path or look like a command. It is displayed as text only.

The worker rechecks the document revision and selected record, reads in chunks, compares any declared byte count, and verifies the staged bytes by SHA-256 before publishing. Matching bytes do not establish that the file is safe. A malformed name tree, missing embedded stream or conflicting byte count can stop the operation. Extraction requires an unrestricted document with copying allowed.

## Limits

- Up to 10,000 entries, 512 characters per label, two million label characters overall and 256 MiB decoded per extraction.
- This is a list of file references, not a full inspection of all PDF objects. It does not recursively inspect the contents of an embedded PDF or archive. It omits files associated only with other objects such as structure elements.
- No portfolio layout editor, preview or execution. The export checks do not verify an author's identity. Ordinary Save copy preserved both payloads, the Collection marker and both paths in the synthetic nested test. Other portfolio structures still need coverage.


## Add files in Editor

Choose **Tabs and windows > Attach files to a copy**. Select up to 32 files totalling at most 32 MiB, then choose a new PDF name. Open that copy to review the additions. Each entry has a separate numbered key. Only the final filename goes into the PDF, including its extension. Anyone who receives that PDF can read the embedded data.

This creates the first document attachment index in an editable PDF 1.7. Reopen a saved copy first if there are edits. An existing index, a portfolio or an indirect Names dictionary prevents adding files. The worker checks names, sizes and decoded bytes in strict pypdf. It removes the new index only in a disposable in-memory view of the staged copy and compares the remaining PDF objects and streams with the original before publishing.
