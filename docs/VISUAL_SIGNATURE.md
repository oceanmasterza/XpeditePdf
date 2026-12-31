# Add a visual signature

This Editor command places editable handwriting on a page. **Anyone with the PDF can copy, change or remove this mark. It provides no certificate, timestamp, identity check or protection against later changes.**

1. Open a trusted, editable PDF in Editor. Choose **Pages → Add visual signature** or search for `initials` in Find command.
2. Draw in the white pad using blue or charcoal ink. Keyboard users can press Space to start a stroke, move with the arrow keys and press Space to finish. Shift increases the step. Use **Undo stroke** and **Redo stroke** to revise it.
3. Click on the page or drag the dashed box. Set **Box width** to resize proportionally. **Left** and **Top** measure from the displayed page edges in points. The box keeps a 3 to 1 ratio. The saved stroke is one point wide.
4. Review the page preview. Add an optional comment, then click **Add signature**. Cancel discards an unapplied draft. Use Undo to remove an applied mark.
5. Save a new copy and reopen it with annotations visible. Check the location and use print preview before printing. Keep the original file.

The PDF contains a printable Ink annotation with a comment explaining its limitations. The box outline is excluded. The app does not create a reusable signature library. Like other ink marks, the strokes can be present in recovery data, saved versions and exported copies. Use synthetic marks when testing. Existing read-only restrictions still apply, including PDFs with form or signature information. This command cannot fill a certificate field.

## Evidence and remaining checks

The [source tests](../tests/test_signature.py) use synthetic strokes only. They compare raw coordinates and PDFium output on rotated, cropped and scaled pages. See [test results](TEST_RESULTS.md). Both portable and installed Editor passed synthetic keyboard placement and reopening with two marks. Physical pen input, printing and independent usability review remain open. Certificate signing and trust reports are separate requirements.
