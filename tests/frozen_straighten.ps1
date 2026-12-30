# Run only via tests.frozen_straighten on its locked generated scan.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$SourceSHA256)
$ErrorActionPreference = 'Stop'
$folder = (Get-Location).ProviderPath
$run = Split-Path -Parent $folder
$base = Join-Path (Split-Path -Parent $PSScriptRoot) 'build\straighten-ui'
$Fixture = 'Survey.pdf'
$source = Join-Path $folder $Fixture
$copy = Join-Path $folder 'Level.pdf'
$journal = Join-Path $folder 'PDFToRuleThemAll\Recovery'
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:TEMP -or
    (Split-Path -Leaf $folder) -cne 'profile' -or (Split-Path -Parent $run) -ne $base -or
    (Split-Path -Leaf $run) -cnotmatch '^run-[a-z0-9_]{8}$' -or
    [IO.Path]::GetFileName($Executable) -cne 'Editor.exe' -or
    -not [IO.File]::Exists($source) -or (Test-Path -LiteralPath $copy)) {
    throw 'Unexpected straighten profile, Editor, fixture or destination'
}
$hash = [Security.Cryptography.SHA256]::Create()
try {
    $stream = [IO.File]::OpenRead($source)
    try {
        $actual = [BitConverter]::ToString($hash.ComputeHash($stream)).Replace('-', '')
    } finally { $stream.Dispose() }
} finally { $hash.Dispose() }
if ($actual -ne $SourceSHA256) { throw 'Wrong scan fixture' }
. (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')
. (Join-Path $PSScriptRoot 'frozen_pages_helpers.ps1')
$title = "$Fixture $([char]0x2014) XpeditePdf Editor"
$caption = "Straighten scan $([char]0x00B7) Page 1"

function Confirm-ScanPage([switch]$Dirty) {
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
    if ($count -ne [int]$Dirty.IsPresent) { throw 'Unexpected scan checkpoint count' }
}

Confirm-ScanPage
foreach ($choice in @('Keep original','Apply angle')) {
    Invoke-SuiteMenu "Straighten scan$([char]0x2026)"
    $null = Wait-SuiteElement $caption -Seconds 30
    $keep = Wait-SuiteElement 'Keep original'
    $apply = Wait-SuiteElement 'Apply angle'
    $dialog = Get-FormDialogWindow $keep $caption
    $other = Get-FormDialogWindow $apply $caption
    if ($dialog.Current.NativeWindowHandle -ne $other.Current.NativeWindowHandle) {
        throw 'Actions came from different review dialogs'
    }
    $button = if ($choice -eq 'Keep original') { $keep } else { $apply }
    if ($target.HasExited -or $button.Current.ProcessId -ne $TestProcessId -or
        -not $button.Current.IsEnabled -or $button.Current.Name -cne $choice) {
        throw 'Lost the owned scan review'
    }
    $button.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    Write-Output "Invoked $choice"
    if ($choice -eq 'Keep original') { Confirm-ScanPage }
}
Confirm-ScanPage -Dirty
Invoke-SuiteButton 'Undo   Ctrl+Z'
$null = Wait-SuiteElement 'Redo   Ctrl+Y'
Confirm-ScanPage
Invoke-SuiteButton 'Redo   Ctrl+Y'
Confirm-ScanPage -Dirty
if (Test-Path -LiteralPath $copy) { throw 'Unexpected early copy' }
Invoke-SuiteButton 'Save a new PDF   Ctrl+Shift+S'
Confirm-EditPicker $copy
Confirm-ScanPage
if (-not [IO.File]::Exists($copy) -or [IO.Directory]::GetFileSystemEntries($journal).Length) {
    throw 'Missing saved copy or recovery residue'
}
$clock = [Diagnostics.Stopwatch]::StartNew()
do {
    if ($target.HasExited -or $clock.Elapsed.TotalSeconds -gt 8) { throw 'Cannot identify clean Editor' }
    if ([ManagementDialog]::CloseClean($TestProcessId,$title)) { break }
    Start-Sleep -Milliseconds 130
} while ($true)
if (-not $target.WaitForExit(12000)) { throw 'Editor did not exit' }
Write-Output 'Confirmed straighten review, Keep original, Apply angle, Undo, Redo, Save copy and clean exit'
