param([int]$TestProcessId,[long]$StartMillis,[string]$Executable,[string]$Phase)
$ErrorActionPreference = 'Stop'
if ($env:ASTRA_CHECK_DESKTOP -notmatch '^AstraCheck[0-9a-f]{32}$') { throw 'Private desktop required' }
. "$PSScriptRoot/frozen_edit_helpers.ps1"
$folder = (Get-Location).ProviderPath
$Fixture = 'Survey.pdf'
$app = [IO.Path]::GetFileNameWithoutExtension($Executable)
$title = "$Fixture $([char]0x2014) XpeditePdf $app"
$run = Split-Path -Parent (Split-Path -Parent $folder)
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:TEMP -or
    (Split-Path -Leaf $folder) -cne $app -or $app -notin @('Reader','Editor') -or
    (Split-Path -Leaf $run) -cnotmatch '^measure-ui-[a-z0-9_]{8}$' -or
    (Split-Path -Parent $run) -ne (Join-Path (Split-Path -Parent $PSScriptRoot) 'build') -or
    -not [IO.File]::Exists((Join-Path $folder $Fixture))) { throw 'Unexpected measurement profile' }
if ($Phase -eq 'open') {
    $null = Wait-SuiteElement $title
    Confirm-SuitePage '1'
    Invoke-SuiteButton 'Tabs and windows'
    Invoke-SuiteButton "Measure drawing$([char]0x2026)"
    $null = Wait-SuiteElement 'Drawing measurement points'
    exit 0
}
if ($Phase -eq 'save') {
    $copy = Join-Path $folder 'Dimension.pdf'
    if (Test-Path -LiteralPath $copy) { throw 'Destination occupied' }
    Invoke-SuiteButton 'Add dimension'
    $null = Wait-SuiteElement "* $title"
    Invoke-SuiteButton 'Undo   Ctrl+Z'
    $null = Wait-SuiteElement $title
    Invoke-SuiteButton 'Redo   Ctrl+Y'
    $null = Wait-SuiteElement "* $title"
    Invoke-SuiteButton 'Save a new PDF   Ctrl+Shift+S'
    Confirm-EditPicker $copy
    $null = Wait-SuiteElement $title
    $null = Wait-SuiteElement 'Original preserved'
    if (![IO.File]::Exists($copy)) { throw 'Missing saved dimension' }
    exit 0
}
$sheet = Wait-SuiteElement 'Drawing measurement points'
$caption = "Measure drawing $([char]0xb7) Page 1"
$guide = Get-FormDialogWindow $sheet $caption
function Get-LengthField([string]$Name) {
    $spin = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::Spinner)
    foreach ($field in $guide.FindAll($descendants, $spin)) {
        if ($field.Current.Name -ceq $Name -and $field.Current.ProcessId -eq $TestProcessId -and
            $field.Current.IsEnabled -and !$field.Current.IsOffscreen) {
            return $field.GetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern)
        }
    }
    throw "Missing calibration spinner $Name"
}
if ($Phase -eq 'scale') {
    $null = Wait-SuiteElement 'Reference points   2 of 2' -Seconds 5
    (Get-LengthField 'Known length').SetValue(10)
    Invoke-SuiteButton 'Calibrate'
    $null = Wait-SuiteElement 'Choose a starting point.'
    exit 0
}
if ($Phase -eq 'ratio') {
    . "$PSScriptRoot/frozen_pages_helpers.ps1"
    Invoke-SuiteButton 'Reset scale'
    $combo = Wait-SuiteElement 'Calibration method'
    $control = Get-FormDialogWindow $combo $caption
    $handle = $control.Current.NativeWindowHandle
    $value = $combo.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    if ($value.Current.Value -ne 'Known length') { throw 'Unexpected initial method' }
    $combo.SetFocus()
    Start-Sleep -Milliseconds 200
    for ($i=0; $i -lt 24 -and !$combo.Current.HasKeyboardFocus; $i++) {
        if ($target.HasExited -or ![ManagementDialog]::MenuKey($handle,$TestProcessId,9)) {
            throw 'Lost calibration dialog'
        }
        Start-Sleep -Milliseconds 120
    }
    if (!$combo.Current.HasKeyboardFocus) { throw 'Missing ratio focus' }
    [ManagementDialog]::NextChoice($TestProcessId,$caption)
    $null = Wait-SuiteElement 'Actual length'
    if ((Get-LengthField 'Drawing length').Current.Value -ne 1) { throw 'Wrong paper length' }
    (Get-LengthField 'Actual length').SetValue(50)
    Invoke-SuiteButton 'Calibrate'
    $null = Wait-SuiteElement 'Choose a starting point.'
    exit 0
}
if ($Phase -eq 'preview') {
    $check = Wait-SuiteElement 'Preview dimension'
    $toggle = $check.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern)
    if ($toggle.Current.ToggleState -ne [System.Windows.Automation.ToggleState]::Off) { throw 'Unexpected preview' }
    $toggle.Toggle()
    $null = Wait-SuiteElement 'Add dimension'
    exit 0
}
foreach ($element in $guide.FindAll($descendants, [System.Windows.Automation.Condition]::TrueCondition)) {
    if ($element.Current.ProcessId -ne $TestProcessId) { continue }
    $label = $element.Current.Name
    if ($Phase -eq 'distance' -and $label -match '^Distance\s+([0-9.]+) m$') {
        if ([math]::Abs([double]$Matches[1]-10) -gt 0.2) { throw $label }
        Write-Output $label
        exit 0
    }
    if ($Phase -eq 'area' -and $label -match '^Perimeter\s+([0-9.]+) m\s+Area\s+([0-9.]+) m\u00b2\s+4 points$') {
        if ([math]::Abs([double]$Matches[1]-40) -gt 0.8 -or [math]::Abs([double]$Matches[2]-100) -gt 3) { throw $label }
        Write-Output $label
        exit 0
    }
}
throw "Missing $Phase result"
