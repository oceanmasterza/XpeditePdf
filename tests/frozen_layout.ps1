# Loaded only after the management driver has checked the private profile and Editor PID.
if ($Phase -eq 'retarget') {
    $caption = 'Edit page links'
    Invoke-SuiteMenu "$caption$([char]0x2026)"
    $combo = Wait-SuiteElement 'Link to edit'
    $dlg = Get-FormDialogWindow $combo $caption
    Set-StyleFocus $combo $caption
    if ($target.HasExited -or !$combo.Current.HasKeyboardFocus -or
        ![ManagementDialog]::MenuKey($dlg.Current.NativeWindowHandle,$TestProcessId,40)) {
        throw 'Lost page link selection'
    }
    $null = Wait-SuiteElement 'Blue area opens page 2.'
    $filter = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::Spinner)
    $spins = $dlg.FindAll($descendants,$filter)
    if ($spins.Count -ne 5) { throw 'Unexpected link field count' }
    $expected = @(2,30,124,122,160)
    for ($i=0; $i -lt 5; $i++) {
        $field = $spins[$i]
        if ($field.Current.ProcessId -ne $TestProcessId) { throw 'Unowned field' }
        $range = $field.GetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern)
        if ($range.Current.Value -ne $expected[$i]) { throw "Unexpected link field $i" }
        if ($i -eq 0) { $range.SetValue(3) }
        if ($i -eq 1) { $range.SetValue(40) }
    }
    $null = Wait-SuiteElement 'Blue area opens page 3.'
} elseif ($Phase -in @('rowlines','rowblank','rowresize')) {
    $caption = 'Edit table row'
    Invoke-SuiteMenu "$caption$([char]0x2026)"
    $table = Wait-SuiteElement 'Row values'
    $dlg = Get-FormDialogWindow $table $caption
    $grid = $table.GetCurrentPattern([System.Windows.Automation.GridPattern]::Pattern)
    if ($Phase -eq 'rowresize') {
        function Confirm-GridSize([int]$Count) {
            $timer = [Diagnostics.Stopwatch]::StartNew()
            do {
                if ($target.HasExited -or $table.Current.ProcessId -ne $TestProcessId) {
                    throw 'Lost table dialog'
                }
                if ($grid.Current.RowCount -eq $Count) { return }
                Start-Sleep -Milliseconds 60
            } while ($timer.Elapsed.TotalSeconds -lt 5)
            throw "Expected $Count table lines"
        }
        Confirm-GridSize 4
        $valuePattern = [System.Windows.Automation.ValuePattern]::Pattern
        $first = $grid.GetItem(0,1)
        if ($first.Current.ProcessId -ne $TestProcessId -or $first.Current.Name -cne '') {
            throw 'Expected an empty first cell'
        }
        $first.GetCurrentPattern($valuePattern).SetValue('Pier')
        foreach ($pass in 1,2) {
            Invoke-SuiteButton 'Add line'
            Confirm-GridSize 5
            Set-StyleFocus (Wait-SuiteElement 'Remove last line') $caption
            $added = $grid.GetItem(1,1)
            if ($added.Current.ProcessId -ne $TestProcessId -or $added.Current.Name -cne '') {
                throw 'Expected a blank added line'
            }
            if ($pass -eq 1) {
                $added.GetCurrentPattern($valuePattern).SetValue('Discard')
                Invoke-SuiteButton 'Remove last line'
                Confirm-GridSize 4
            } else {
                $added.GetCurrentPattern($valuePattern).SetValue('East')
            }
        }
        $row,$old,$new = 4,'','39.75'
    } elseif ($Phase -eq 'rowlines') {
        $row,$old,$new = 1,'West','East'
    } else {
        $row,$old,$new = 2,'','39.75'
    }
    $cell = $grid.GetItem($row,1)
    if ($cell.Current.ProcessId -ne $TestProcessId -or $cell.Current.Name -cne $old) {
        throw "Unexpected table cell $row"
    }
    $cell.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue($new)
    $null = Wait-SuiteElement 'Preview this row before applying.'
    Invoke-SuiteButton 'Preview'
    $null = Wait-SuiteElement 'Preview of row 1. Check the alignment and values before applying.'
} elseif ($Phase -eq 'tint') {
    $caption = 'Page background'
    Invoke-SuiteMenu "$caption$([char]0x2026)"
    $dlg = Get-FormDialogWindow (Wait-SuiteElement 'Remove background') $caption
    $filter = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::Spinner)
    $spins = $dlg.FindAll($descendants,$filter)
    if ($spins.Count -ne 3 -or $spins[2].Current.ProcessId -ne $TestProcessId) { throw 'Unexpected page range' }
    $spins[2].GetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern).SetValue(2)
    Invoke-SuiteButton 'Preview'
    $null = Wait-SuiteElement "Preview of page 1. Apply affects pages 1$([char]0x2013)2."
} elseif ($Phase -in @('artpaint','imagepaint')) {
    if ($Phase -eq 'artpaint') {
        $caption = 'Edit vector path'
        Invoke-SuiteMenu "$caption$([char]0x2026)"
        $item = Wait-SuiteElement "2   $([char]0xb7)   Filled shape"
        $item.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select()
        $opacity = Wait-SuiteElement 'Path opacity'
        $combo = Wait-SuiteElement 'Blend mode'
        $dlg = Get-FormDialogWindow $combo $caption
        $value = 50
        $message = 'Preview of the edited page.'
    } else {
        $caption = 'Image opacity and blending'
        Invoke-SuiteButton 'Edit image'
        Invoke-SuiteButton "Opacity and blend$([char]0x2026)"
        $dlg = Get-FormDialogWindow (Wait-SuiteElement 'Choose opacity or a blend mode, then preview.') $caption
        $controls = foreach ($kind in @('Spinner','ComboBox')) {
            $filter = [System.Windows.Automation.PropertyCondition]::new(
                [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
                [System.Windows.Automation.ControlType]::$kind)
            $found = $dlg.FindAll($descendants,$filter)
            if ($found.Count -ne 1 -or $found[0].Current.ProcessId -ne $TestProcessId) { throw "Expected one $kind" }
            $found[0]
        }
        $opacity,$combo = $controls
        $value = 43
        $message = 'Preview of page 1. Check the image and the content behind it before applying.'
    }
    $opacity.GetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern).SetValue($value)
    Set-StyleFocus $combo $caption
    foreach ($key in @(40,40)) {
        if ($target.HasExited -or !$combo.Current.HasKeyboardFocus -or
            ![ManagementDialog]::MenuKey($dlg.Current.NativeWindowHandle,$TestProcessId,$key)) {
            throw 'Lost blend control focus'
        }
        Start-Sleep -Milliseconds 150
    }
    Invoke-SuiteButton 'Preview'
    $null = Wait-SuiteElement $message
} elseif ($Phase -eq 'showlayers') {
    Invoke-SuiteMenu "Layer visibility$([char]0x2026)"
    $roads = Wait-SuiteElement 'Roads'
    $rivers = Wait-SuiteElement 'Rivers'
    $toggle = [System.Windows.Automation.TogglePattern]::Pattern
    if ($roads.GetCurrentPattern($toggle).Current.ToggleState -ne 'On' -or
        $rivers.GetCurrentPattern($toggle).Current.ToggleState -ne 'Off') { throw 'Unexpected layer defaults' }
    if ($roads.Current.ControlType -eq [System.Windows.Automation.ControlType]::CheckBox) {
        if ($rivers.Current.ControlType -ne [System.Windows.Automation.ControlType]::CheckBox) {
            throw 'Inconsistent layer controls'
        }
        foreach ($control in @($roads,$rivers)) {
            $null = Get-FormDialogWindow $control 'Layer visibility'
            $control.GetCurrentPattern($toggle).Toggle()
        }
        Write-Output 'Toggled individual layer checkboxes through accessibility'
    } else {
        # Older Windows checkpoints expose checkable list items. Their Qt
        # Toggle action selects the item without changing its check state.
        $list = Wait-SuiteElement 'Visible layers'
        $dlg = Get-FormDialogWindow $list 'Layer visibility'
        $list.SetFocus()
        Start-Sleep -Milliseconds 200
        foreach ($key in @(36,32,40,32)) {
            if ($target.HasExited -or !($list.Current.HasKeyboardFocus -or $roads.Current.HasKeyboardFocus -or $rivers.Current.HasKeyboardFocus) -or
                ![ManagementDialog]::MenuKey($dlg.Current.NativeWindowHandle,$TestProcessId,$key)) {
                throw 'Lost focus on the layer list'
            }
            Start-Sleep -Milliseconds 180
        }
        Write-Output 'Changed legacy layer list via dialog keyboard'
    }
    if ($roads.GetCurrentPattern($toggle).Current.ToggleState -ne 'Off' -or
        $rivers.GetCurrentPattern($toggle).Current.ToggleState -ne 'On') { throw 'Unexpected layer change' }
    Invoke-SuiteButton 'Preview'
    $null = Wait-SuiteElement 'Preview of the new default view. Print settings are unchanged.'
    Invoke-SuiteButton 'Apply to document'
    return
} else { throw 'Unknown layout check' }
Invoke-SuiteButton 'Apply'
