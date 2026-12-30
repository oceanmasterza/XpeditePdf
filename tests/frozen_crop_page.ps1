# Invoke only from frozen_crop_page.py in the generated private profile.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable)
$ErrorActionPreference = 'Stop'
$Fixture = 'Survey.pdf'
$folder = (Get-Location).ProviderPath
$source = Join-Path $folder $Fixture
$copy = Join-Path $folder 'Cropped.pdf'
$journal = Join-Path $folder 'PDFToRuleThemAll\Recovery'
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:TEMP -or
    [IO.Path]::GetFileName($folder) -cne 'profile' -or
    [IO.Directory]::GetParent($folder).Parent.Name -cne 'crop-page-ui' -or
    [IO.Path]::GetFileName($Executable) -ne 'Editor.exe' -or
    -not [IO.File]::Exists($source) -or (Test-Path -LiteralPath $copy)) {
    throw 'Unexpected process, fixture, profile or destination'
}
. (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')
. (Join-Path $PSScriptRoot 'frozen_pages_helpers.ps1')
$title = "$Fixture $([char]0x2014) XpeditePdf Editor"
$preset = 'Trim 5% on each side'

function Confirm-CropMargins([string]$Expected) {
    foreach ($side in @('Left', 'Top', 'Right', 'Bottom')) {
        $field = Wait-SuiteElement "$side margin" -Edit
        $value = $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
        if ($value.Current.Value -cne $Expected) { throw "Unexpected $side margin" }
    }
    Write-Output "Confirmed four $Expected percent margins"
}

function Open-CropDialog([switch]$Cancel) {
    Invoke-SuiteMenu "Crop page$([char]0x2026)"
    $button = Wait-SuiteElement $preset
    $dialog = Get-FormDialogWindow $button 'Crop page'
    $null = Wait-SuiteElement 'Crop page 1'
    $null = Wait-SuiteElement 'Anyone can restore the hidden margins. Cropping does not redact the PDF.'
    $null = Wait-SuiteElement "Page size   300.0 $([char]0x00D7) 400.0 pt"
    Confirm-CropMargins '0'
    if ($Cancel) {
        # Cancel on the crop dialog only, never the Editor's job cancellation control.
        $filter = [System.Windows.Automation.PropertyCondition]::new(
            [System.Windows.Automation.AutomationElement]::NameProperty, 'Cancel')
        $action = $dialog.FindFirst($descendants, $filter)
        if ($target.HasExited -or $null -eq $action -or -not $action.Current.IsEnabled -or
            $action.Current.ProcessId -ne $TestProcessId) { throw 'Missing crop Cancel button' }
        $action.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
        Write-Output 'Confirmed original size after Undo and dismissed the dialog'
        return
    }
    Invoke-SuiteButton $preset
    $null = Wait-SuiteElement "Page size   270.0 $([char]0x00D7) 360.0 pt"
    Confirm-CropMargins '5'
    Invoke-SuiteButton 'Apply crop'
}

function Confirm-CroppedPage {
    $null = Wait-SuiteElement "* $title"
    $null = Wait-SuiteElement 'Unsaved changes'
    $null = Wait-SuiteElement 'Undo   Ctrl+Z'
    $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
    Confirm-SuitePage '1'
    if ([IO.Directory]::GetFiles($journal,'*.dpapi').Length -ne 1) {
        throw 'Expected exactly one crop checkpoint'
    }
}

$null = Wait-SuiteElement $title
$null = Wait-SuiteElement 'Original preserved'
$null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
Confirm-SuitePage '1'
Open-CropDialog
Confirm-CroppedPage
Invoke-SuiteButton 'Undo   Ctrl+Z'
$null = Wait-SuiteElement 'Original preserved'
$null = Wait-SuiteElement 'Redo   Ctrl+Y'
$null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
Confirm-SuitePage '1'
Open-CropDialog -Cancel
$null = Wait-SuiteElement 'Original preserved'
if ([IO.Directory]::GetFiles($journal,'*.dpapi').Length) { throw 'Checkpoint survived Undo' }
Invoke-SuiteButton 'Redo   Ctrl+Y'
Confirm-CroppedPage
if (Test-Path -LiteralPath $copy) { throw 'Destination already exists' }
Invoke-SuiteButton 'Save a new PDF   Ctrl+Shift+S'
Confirm-EditPicker $copy
$null = Wait-SuiteElement 'Original preserved'
$null = Wait-SuiteElement $title
Confirm-SuitePage '1'
if (-not [IO.File]::Exists($copy) -or [IO.Directory]::GetFileSystemEntries($journal).Length) {
    throw 'Missing saved copy or recovery residue'
}
$clock = [Diagnostics.Stopwatch]::StartNew()
do {
    if ($target.HasExited) { throw 'Unexpected Editor exit' }
    if ([ManagementDialog]::CloseClean($TestProcessId,$title)) { break }
    if ($clock.Elapsed.TotalSeconds -gt 8) { throw 'Cannot identify clean Editor' }
    Start-Sleep -Milliseconds 130
} while ($true)
if (-not $target.WaitForExit(12000)) { throw 'Editor failed to exit in time' }
Write-Output 'Confirmed crop preset, Undo, restored dimensions, Redo, Save copy and clean exit'
