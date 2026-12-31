# Measure a drawing

In Reader or Editor, open an unrestricted PDF and choose **Tabs and windows → Measure drawing**. The dialog uses a snapshot of the displayed sheet. Zoom magnifies the snapshot. It cannot recover missing detail.

For keyboard placement, Tab to the drawing and move the crosshair with the arrow keys. Hold Shift for ten-pixel steps. Space places a point and Backspace removes the last point.

1. Choose a calibration method for one uniformly scaled drawing region.
   * With **Known length**, click both ends of a long, clearly marked segment. Enter its real length and unit and choose **Calibrate**. The reference appears in orange.
   * With **Drawing ratio**, enter the paper length and actual length in the same units. For a 1:50 plan enter 1 and 50. For an enlarged detail at 2:1 enter 2 and 1. For a quarter inch representing one foot, enter 0.25 and 12. Choose **Calibrate**. This uses the PDF page dimensions including custom page units. Use a known segment if the page may have been resized or scanned.
2. Click the endpoints of a different known segment. Check the distance against its label. If they disagree, check the drawing scale and use **Reset scale** to start again.
3. Choose **Clear points** to retain the reference. Click two points for distance. Add a third or more to see perimeter and area. Follow a simple outline in order. The final edge closes automatically. Use **Undo point** to correct a misplaced vertex.
4. Change **Results in** to convert the readings. The reference keeps its original unit. Area uses squared units.

These are estimates. Point placement, rendering resolution, image distortion and drawing accuracy affect the results. Confirm dimensions against the original drawing. Reset the reference before measuring another region or inset. The dialog does not detect viewports, read embedded drawing scales, snap to vectors, handle holes or retain a calibration for another page. Closing discards the scale and points.

## Add a dimension

Choose two measurement points and select **Preview dimension**. Review the blue line, end ticks, number and unit. Choose **Flip label** to place the value on the other side. Check that the mark does not obscure content. Clear Preview dimension to change the points. If the line or label crosses a page edge, move it inward or change the unit.

Choose **Add dimension** to create one PDF Ink annotation. Use **Undo** to remove it or **Save copy** to keep it. The label is drawn in strokes. The comment contains the measured value and an equivalent drawing ratio. Both are static estimates. They do not update if the page changes. This is ordinary printable markup, without an embedded PDF measurement dictionary. Polygon measurements are readouts only.
