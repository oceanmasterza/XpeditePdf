# Editing vector artwork

Choose **Editor → Pages → Edit vector path**. Use a trusted PDF and retain its original. Deleting artwork is not redaction. Earlier bytes may remain in a document or recovery record.

## Move the gauge on Pier inspection.pdf

1. Open the sample in Editor. Choose **Pages → Edit vector path** or search **Find command** for `move shape`.
2. Click the vertical orange gauge at the right of the pier drawing. Confirm the dashed outline surrounds just that part. The horizontal ticks and water curves are separate objects. Use the list to reach paths underneath other shapes.
3. Enter **8** in **Right (pt)**. Keep **Down** and **Clockwise** at zero and **Size** at 100%. Alternatively drag the outline to set both distances. The distances are relative to the original on the displayed page.
4. Choose **Preview**. Check the gauge moved to the right while the ticks, water, pier and instructions stayed fixed. **Show original** lets you compare before making a fresh preview. Changes to the controls invalidate the previous preview.
5. Choose **Apply**, then **Undo** and **Redo**. Save a new copy. Reopen it and check the drawing, selectable text and original file.

## Select several paths and snap to guides

Editor supports temporary selections across several paint operations. In **Pier inspection.pdf**, click the orange gauge and Ctrl-click the seven horizontal ticks in the artwork or the path list. The list also supports Shift for a continuous range. Check the count and outlines. To remove one member, Ctrl-click it again. Changing the selection resets the transform and deletion controls.

Drag any selected member to move the selection together. The dashed outline shows the proposed location over the original artwork. Drag that outline again for a further adjustment. **Fit**, **2×**, **3×** and **4×** change the view without changing the PDF. Scroll to reach objects beyond the enlarged viewport.

Enable **Snap to guides** and drag near another path. Pink lines show horizontal or vertical alignment. Within six display pixels the nearest edge or midpoint snaps to the page or another path’s edge or midpoint. The calculation uses control-point bounds with half the stroke width added on each side. It excludes selected paths as targets. The two axes snap independently. Switch snapping off for free movement or type an exact distance. Only the final numeric transform is saved. No guides are added to the PDF.

Preview and apply once for the entire selection. Undo, redo and recovery treat it as one change. If a member would cross the page edge or a protected link, the whole change is refused. The selection is temporary unless you explicitly group it.

## Keep paths together after saving

Use **Group** and **Ungroup** to manage a saved selection. Select the orange gauge and seven ticks, check **Group**, choose **Preview** and then **Apply**. The page should look identical. Save a copy and open it in XpeditePdf. In **Edit vector path**, clicking any tick now selects all eight paths. Move, resize, rotate or delete them together. The list places a group at its first member and leaves the actual painting order unchanged.

To edit a single point or change membership, select the group alone, check **Ungroup**, preview and apply. Grouping and ungrouping are separate edits and reset pending transform values. Nested groups are unsupported. You can move several groups together without merging them.

Groups belong to one page. XpeditePdf stores membership as comments in PDF content streams. Other viewers can display the artwork without understanding the comments. Another editor or optimizer may discard the comments and dissolve a group. Incomplete groups are treated as separate paths. Keep a copy before external processing.

## Add custom guides

Choose **Custom guides** to set your own alignment positions. To move the orange gauge eight points right, select just the gauge. Open **Custom guides**, enter `491` under **Vertical from left** and choose **Set guides**. Drag the gauge until its left edge meets the dashed teal line. Check **Right** is 8 and set **Down** to 0 before previewing.

Positions are measured from the displayed page's left and top edges in points. Enter up to 64 comma-separated positions per axis with up to two decimal places, for example `72, 144, 216.5`. Setting guides enables snapping. A nearby custom guide takes priority over automatic alignment within six display pixels on its axis. Turn snapping off to keep the lines visible while dragging freely. To remove all guides, choose **Clear both** then **Set guides**. Cancel preserves your previous guides. Closing the vector editor discards them. They are hidden in previews and excluded from saved files.

## Reshape one path

Select just one water curve and enable **Edit points**. Zoom in and drag a square to change the bend or a circle to move an endpoint. Use the point list to choose among overlapping handles. The pink point is the one being edited. With **Snap to guides** on, other points in this path also provide alignment targets. Enter **Right** and **Down** for precise offsets. Negative values move left and up.

Choose **Preview** and check both adjoining segments before applying. Changing the selected point resets the offsets. Apply each point change separately. Moving a rectangle corner turns that rectangle into a closed polygon. Only explicitly stored points are selectable. A shorthand curve may keep one control point tied to an endpoint.

## Resize artwork

Editor replaces **Size** with **Width** and **Height**. **Keep proportions** starts checked. Change either percentage to resize both dimensions together. Uncheck it for independent values. Rechecking it copies the width percentage to height.

In **Pier inspection.pdf**, select the orange gauge and its seven ticks. Uncheck **Keep proportions**. Set **Width** to 125% and **Height** to 100%. Preview the result. Check the ticks and gauge still meet and the tide curves are unchanged. Check clearance from the adjacent blue marks before applying.

The editor resizes along the displayed page axes, rotates around the selection center and finally applies the offsets. Percentages range from 1 to 1,000. For multiple paths the spaces between them resize too. A line with zero height stays flat when you change only its height. Use **Edit points** to change one endpoint.

## Change stacking order

Editor offers four options in **Keep stacking order**. Select a shape, group or several paths using the list to reach obscured artwork. **Bring forward** or **Send backward** moves the selection one paint step. **Bring to front** or **Send to back** places it above or below all other vector paths. Selected paths keep their relative order. Use **Preview** and **Show original** to check overlaps before applying. Reopen the tool to see the new list order. A change to separated shapes can look identical until you move one over the other.

Changing order resets the numeric controls. Apply moves and changes of order separately. The worker refuses to cross text or other unsupported page content. Special colors, dash settings, deeply nested graphics states and links can also prevent a change. Repeated changes can add graphics state wrappers to the saved content.

## Other operations

Negative offsets move left or up. Rotation and resizing use the center of the bounding box of path points, including curve controls. The stroke width stays fixed. To remove the selection, check **Delete**, preview and review the whole page before applying. Each edit retains the original paint order of other content. A single paint operation can contain several subpaths.

The picker uses fill rules and an enlarged target for thin strokes. It searches paths in reverse paint order. Dashes, caps, joins, occlusion by text or pictures and sharp corners can differ from the selection outline. Use the list and rendered preview to confirm the result. The preview uses the PDF worker and is limited to 1,400 pixels on the longer side. Fine changes can be refused when there is no visible difference at that resolution.

## Opacity and blending

Select one or more paths. Set **Opacity** to 1–100% to change both stroke and fill. Leave it at the minimum labelled **Opacity** to retain the original values. **Keep blend** leaves the existing blend mode intact. Try **Multiply** over a colored shape to darken the overlap or **Screen** to lighten it. Choose **Normal** to return to ordinary compositing.

Review the whole page with **Preview**. Applying paint changes resets pending movement, rotation and resizing. Apply geometry changes separately. Each selected path blends individually, including paths in a group. This tool does not create a transparency group. For a page tint, use [Page background](LAYERS.md).

Simple PDF graphics states containing fill alpha, stroke alpha and a named blend mode are supported. Soft masks and complex graphics states prevent editing. Changing the stacking order across transparency settings can be refused. If a blend looks identical at preview resolution, the tool declines the change.

## Scope and checks

The editor rewrites isolated, directly painted PDF lines, rectangles and Bézier paths. The page must have ordinary graphics state and supported streams. Clipping commands, tagged content, nested forms, special paints, inline images, complex graphics changes inside paths and paths split across streams can prevent editing. Pages with more than 1,024 paths, 8,192 path segments, 2,048 streams or 16 MiB of decoded content are outside this workflow. A change that overlaps a link or moves control points beyond the visible page is refused. Check that the edited shape does not obscure important text or other artwork.

The worker checks the input page and stream identity, copies each affected content slot, then compares path counts, paint settings, transformed coordinates and neighbouring paths. The [source tests](../tests/test_vectors.py) compare the saved page with independent PDFium renders and check pypdf structure, recovery, shared streams, clicks, dragging and cancellation. See [test results](TEST_RESULTS.md). Higher zoom, other stacking directions and linked objects still need packaged review.
