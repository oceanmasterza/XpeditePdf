# Run only via tests.frozen_reverse on its generated, locked four-page fixture.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$SourceSHA256)
$ErrorActionPreference = 'Stop'
$folder = (Get-Location).ProviderPath
$run = Split-Path -Parent $folder
$base = Join-Path (Split-Path -Parent $PSScriptRoot) 'build\reverse-ui'
$Fixture = 'Stations.pdf'
$source = Join-Path $folder $Fixture
$copy = Join-Path $folder 'Reversed.pdf'
$journal = Join-Path $folder 'PDFToRuleThemAll\Recovery'
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:TEMP -or
    (Split-Path -Leaf $folder) -cne 'profile' -or (Split-Path -Parent $run) -ne $base -or
    (Split-Path -Leaf $run) -cnotmatch '^run-[a-z0-9_]{8}$' -or
    [IO.Path]::GetFileName($Executable) -cne 'Editor.exe' -or
    -not [IO.File]::Exists($source) -or (Test-Path -LiteralPath $copy)) {
    throw 'Unexpected reversal profile, Editor, fixture or destination'
}
$sha = [Security.Cryptography.SHA256]::Create()
try {
    $hash = [BitConverter]::ToString($sha.ComputeHash([IO.File]::ReadAllBytes($source)))
    if ($hash.Replace('-','') -ne $SourceSHA256) { throw 'Wrong test document' }
} finally { $sha.Dispose() }
. (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')
. (Join-Path $PSScriptRoot 'frozen_pages_helpers.ps1')
$title = "$Fixture $([char]0x2014) XpeditePdf Editor"

function Confirm-StationPage([switch]$Dirty) {
    if ($Dirty) {
        $null = Wait-SuiteElement "* $title"
        $null = Wait-SuiteElement 'Unsaved changes'
        $null = Wait-SuiteElement 'Undo   Ctrl+Z'
    } else {
        $null = Wait-SuiteElement $title
        $null = Wait-SuiteElement 'Original preserved'
    }
    $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
    Confirm-SuitePage '1'
    $count = if ([IO.Directory]::Exists($journal)) { [IO.Directory]::GetFiles($journal,'*.dpapi').Length } else { 0 }
    if ($count -ne [int]$Dirty.IsPresent) { throw 'Unexpected recovery checkpoint count' }
}

Confirm-StationPage
Invoke-SuiteMenu "Reverse pages$([char]0x2026)"
$first = Wait-SuiteElement 'First page' -Edit
$last = Wait-SuiteElement 'Last page' -Edit
$dialog = Get-FormDialogWindow $first 'Reverse pages'
$owner = Get-FormDialogWindow $last 'Reverse pages'
if ($dialog.Current.NativeWindowHandle -ne $owner.Current.NativeWindowHandle) { throw 'Different range dialogs' }
$pattern = [System.Windows.Automation.ValuePattern]::Pattern
$start = $first.GetCurrentPattern($pattern)
$end = $last.GetCurrentPattern($pattern)
if ($start.Current.Value -cne '1' -or $end.Current.Value -cne '4') { throw 'Unexpected default range' }
# The title, heading and button all carry the same text.
$byName = [System.Windows.Automation.PropertyCondition]::new(
    [System.Windows.Automation.AutomationElement]::NameProperty, 'Reverse pages')
$byType = [System.Windows.Automation.PropertyCondition]::new(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Button)
$buttons = $dialog.FindAll($descendants, [System.Windows.Automation.AndCondition]::new($byName,$byType))
if ($buttons.Count -ne 1 -or $buttons[0].Current.ProcessId -ne $TestProcessId) { throw 'Expected one Reverse button' }
$start.SetValue('4')
$null = Wait-SuiteElement 'Select at least two pages.'
if ($buttons[0].Current.IsEnabled) { throw 'Single-page reversal was enabled' }
$start.SetValue('2')
$end.SetValue('3')
$null = Wait-SuiteElement '2 pages selected'
$null = Wait-SuiteElement 'Page 3 moves to 2 and page 2 to 3.'
if ($target.HasExited -or $start.Current.Value -cne '2' -or $end.Current.Value -cne '3' -or
    -not $buttons[0].Current.IsEnabled -or $buttons[0].Current.ProcessId -ne $TestProcessId) {
    throw 'Lost the selected range'
}
$buttons[0].GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
Confirm-StationPage -Dirty
Invoke-SuiteButton 'Undo   Ctrl+Z'
$null = Wait-SuiteElement 'Redo   Ctrl+Y'
Confirm-StationPage
Invoke-SuiteButton 'Redo   Ctrl+Y'
Confirm-StationPage -Dirty
if (Test-Path -LiteralPath $copy) { throw 'Destination already occupied' }
Invoke-SuiteButton 'Save a new PDF   Ctrl+Shift+S'
Confirm-EditPicker $copy
Confirm-StationPage
if (-not [IO.File]::Exists($copy) -or [IO.Directory]::GetFileSystemEntries($journal).Length) {
    throw 'Missing saved copy or recovery residue'
}
$clock = [Diagnostics.Stopwatch]::StartNew()
do {
    if ($target.HasExited -or $clock.Elapsed.TotalSeconds -gt 8) { throw 'Cannot identify the clean Editor' }
    if ([ManagementDialog]::CloseClean($TestProcessId,$title)) { break }
    Start-Sleep -Milliseconds 130
} while ($true)
if (-not $target.WaitForExit(12000)) { throw 'Editor did not exit' }
Write-Output 'Confirmed reverse pages 2 and 3, Undo, Redo, Save copy and clean exit'
