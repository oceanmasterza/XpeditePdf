# Repair a damaged index

Reader and Editor offer **Repair PDF** when MuPDF has reconstructed the index of a readable PDF and the session permits copying. The original stays read-only. Ordinary PDFs, including valid compressed files, keep their normal controls.

Review the page count, images, links, other annotations, pages without drawing streams or annotations and possible losses. A page with no recorded drawing may be deliberately blank. Detached objects can include old revision data, images or metadata. Only the first candidate page numbers appear in a long list. Check the copy against a trusted version. Missing material that left no readable record cannot be counted.

Choose **Save repaired copy** and a new local filename. Reopen the copy, inspect the content and check document properties before sharing. Restored properties can include author details. Repair does not sanitize a file.

## Scope and checks

- Supports reconstructed PDF 1.2 through 1.7 files with a usable page tree. Protected files, signatures, forms, disconnected pages and unresolved drawing errors can prevent repair. A file that cannot open has no review.
- A worker checks referenced objects, text and rendered page previews. Saving repeats the review against the locked source. MuPDF writes a separate staged file with a rebuilt index and drops unreferenced objects.
- When MuPDF omits document properties, XpeditePdf can recover an explicit Info reference from a matching final cross-reference stream with intact termination and no previous revision. It does not choose a title by scanning detached dictionaries.
- XpeditePdf compares the reconstructed object graph and streams with the staged document, checks page count and references with strict pypdf and compares text and previews again. These checks detect changes during rewriting. They cannot establish the condition of the file before it was damaged or prove full print fidelity.
- Cancellation or failed verification leaves the original unchanged. Existing destinations are refused.

