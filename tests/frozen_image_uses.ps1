# Only address our own synthetic Editor sessions through process-filtered UIA.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidateSet('blocked','exif','crop')][string]$Phase)
$ErrorActionPreference = 'Stop'
$blocked = $Phase -eq 'blocked'
$Fixture = if ($blocked) { 'Labelled.pdf' } else { 'Service review.pdf' }
$folder = (Get-Location).ProviderPath
$source = Join-Path $folder $Fixture
$png = Join-Path $folder 'Replacement.png'
$out = if ($Phase -eq 'crop') { 'Cropped.pdf' } else { 'Upright.pdf' }
$CopyPath = Join-Path $folder $out
$journal = Join-Path $folder 'PDFToRuleThemAll\Recovery'
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:TEMP -or
    [IO.Path]::GetFileName($folder) -cne 'profile' -or
    [IO.Path]::GetFileName($Executable) -ne 'Editor.exe' -or
    -not [IO.File]::Exists($source) -or (Test-Path -LiteralPath $CopyPath) -or
    [IO.File]::Exists($png) -eq $blocked) {
    throw 'Unexpected process, fixture, profile or destination'
}
. "$PSScriptRoot\frozen_edit_helpers.ps1"

function Confirm-Disabled([string]$Name) {
    # Wait-SuiteElement deliberately ignores disabled items. Missing controls must fail too.
    if ($target.HasExited) { throw 'Lost Editor' }
    $filter = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::NameProperty, $Name)
    $count = 0
    foreach ($window in $desktop.FindAll($children, $processFilter)) {
        foreach ($element in $window.FindAll($descendants, $filter)) {
            if ($element.Current.ProcessId -ne $TestProcessId -or $element.Current.IsEnabled -or
                $element.Current.IsOffscreen) { throw "Expected visible disabled control: $Name" }
            $count++
        }
    }
    if ($count -ne 1) { throw "Expected one disabled control: $Name, found $count" }
    Write-Output "Disabled: $Name"
}

function Confirm-Journal([int]$Expected) {
    $count = 0
    if ([IO.Directory]::Exists($journal)) {
        $count = [IO.Directory]::GetFiles($journal, '*.dpapi').Length
    }
    if ($count -ne $Expected) { throw "Expected $Expected journal files, found $count" }
    Write-Output "Journal count $count"
}

$title = "$Fixture $([char]0x2014) XpeditePdf Editor"
$single = 'Only this placement'
$every = 'Every use of this image in the PDF'
$choose = "Choose replacement$([char]0x2026)"
$null = Wait-SuiteElement $title
$null = Wait-SuiteElement 'Original preserved'
$null = Wait-SuiteElement 'Edit image'
Confirm-SuitePage '1'
Confirm-Journal 0
Invoke-SuiteButton 'Edit image'
$null = Wait-SuiteElement 'Page preview with numbered image positions'
$list = Wait-SuiteElement 'Image placements on this page'
$grid = $list.GetCurrentPattern([System.Windows.Automation.GridPattern]::Pattern)
if ($blocked) {
    if ($grid.Current.RowCount -ne 1) { throw 'Expected one labelled image' }
    $null = Wait-SuiteElement 'This page may have an accessible label. Replacing an image could leave an incorrect description.'
    Confirm-Disabled $single
    Confirm-Disabled $every
    Confirm-Disabled $choose
    Confirm-Disabled "Crop image$([char]0x2026)"
    Invoke-SuiteButton 'Cancel'
} else {
    if ($grid.Current.RowCount -ne 2) { throw 'Expected two placements' }
    $one = Wait-SuiteElement $single
    $all = Wait-SuiteElement $every
    $item = [System.Windows.Automation.SelectionItemPattern]::Pattern
    if (-not $one.GetCurrentPattern($item).Current.IsSelected -or
        $all.GetCurrentPattern($item).Current.IsSelected) { throw 'Wrong default scope' }
    $null = Wait-SuiteElement 'Other placements of this image will stay unchanged.'
    $crop = "Crop image$([char]0x2026)"
    $null = Wait-SuiteElement $crop
    if ($Phase -eq 'crop') {
        Invoke-SuiteButton $crop
        $left = Wait-SuiteElement 'Left trim (%)' -Edit
        $top = Wait-SuiteElement 'Top trim (%)' -Edit
        $value = [System.Windows.Automation.ValuePattern]::Pattern
        $left.GetCurrentPattern($value).SetValue('25')
        $top.GetCurrentPattern($value).SetValue('20')
        $null = Wait-SuiteElement 'Keep 75.0% of width and 80.0% of height.'
        $null = Wait-SuiteElement 'Clipped pixels remain recoverable. A crop can reveal content underneath and cannot redact it.'
        $type = [System.Windows.Automation.ControlType]
        $prop = [System.Windows.Automation.AutomationElement]
        $kind = [System.Windows.Automation.PropertyCondition]::new($prop::ControlTypeProperty,$type::Button)
        $name = [System.Windows.Automation.PropertyCondition]::new($prop::NameProperty,'Crop image')
        $filter = [System.Windows.Automation.AndCondition]::new($kind, $name)
        $buttons = @()
        foreach ($window in $desktop.FindAll($children, $processFilter)) {
            $control = $window.FindFirst($descendants, $filter)
            if ($control -and $control.Current.IsEnabled -and $control.Current.ProcessId -eq $TestProcessId) {
                $buttons += $control
            }
        }
        if ($target.HasExited -or $buttons.Count -ne 1) { throw 'Could not identify the crop action' }
        $buttons[0].GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    } else {
        Invoke-SuiteButton $choose
        Confirm-EditPicker $png -Open
    }
    $null = Wait-SuiteElement 'Unsaved changes'
    $null = Wait-SuiteElement 'Edit image'
    Confirm-Journal 1
    Invoke-SuiteButton 'Undo   Ctrl+Z'
    $null = Wait-SuiteElement 'Original preserved'
    $null = Wait-SuiteElement 'Redo   Ctrl+Y'
    Confirm-Journal 0
    Invoke-SuiteButton 'Redo   Ctrl+Y'
    $null = Wait-SuiteElement 'Unsaved changes'
    $null = Wait-SuiteElement "* $title"
    Confirm-Journal 1
    Invoke-SuiteButton 'Save a new PDF   Ctrl+Shift+S'
    Confirm-EditPicker $CopyPath
}
$null = Wait-SuiteElement 'Original preserved'
$null = Wait-SuiteElement $title
$null = Wait-SuiteElement 'Edit image'
Confirm-SuitePage '1'
Confirm-Journal 0
if ([IO.File]::Exists($CopyPath) -eq $blocked) { throw 'Unexpected output status' }
# InvokePattern can return before the modal window has actually closed.
# A disabled owner is still visible to UIA and CloseMainWindow returns false.
$timer = [Diagnostics.Stopwatch]::StartNew()
do {
    if ($target.HasExited) { throw 'Unexpected exit after the last action' }
    $target.Refresh()
    $windows = $desktop.FindAll($children, $processFilter)
    $ready = $windows.Count -eq 1 -and $target.MainWindowTitle -eq $title -and
        $windows[0].Current.Name -eq $title -and $windows[0].Current.IsEnabled -and
        $windows[0].Current.NativeWindowHandle -eq $target.MainWindowHandle.ToInt64()
    # Qt can report IsEnabled before Windows has cleared the owner window's
    # disabled flag. CloseMainWindow posts nothing when that flag is set.
    if ($ready -and $target.CloseMainWindow()) { break }
    if ($timer.Elapsed.TotalSeconds -ge 10) {
        throw "Cannot close a clean Editor. Title $($target.MainWindowTitle), windows $($windows.Count)"
    }
    Start-Sleep -Milliseconds 100
} while ($true)
if (-not $target.WaitForExit(12000)) { throw 'Editor failed to exit in time' }
Write-Output "Confirmed $Phase and clean Editor exit"
