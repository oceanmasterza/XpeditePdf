# Run only via tests.frozen_number_pages on its generated, locked five-page fixture.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$SourceSHA256)
$ErrorActionPreference = 'Stop'
$folder = (Get-Location).ProviderPath
$run = Split-Path -Parent $folder
$base = Join-Path (Split-Path -Parent $PSScriptRoot) 'build\numbering-ui'
$Fixture = 'Harbour.pdf'
$source = Join-Path $folder $Fixture
$copy = Join-Path $folder 'Numbered.pdf'
$journal = Join-Path $folder 'PDFToRuleThemAll\Recovery'
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:TEMP -or
    (Split-Path -Leaf $folder) -cne 'profile' -or (Split-Path -Parent $run) -ne $base -or
    (Split-Path -Leaf $run) -cnotmatch '^run-[a-z0-9_]{8}$' -or
    [IO.Path]::GetFileName($Executable) -cne 'Editor.exe' -or
    -not [IO.File]::Exists($source) -or (Test-Path -LiteralPath $copy)) {
    throw 'Unexpected numbering profile, Editor, fixture or destination'
}
$sha = [Security.Cryptography.SHA256]::Create()
try {
    $hash = [BitConverter]::ToString($sha.ComputeHash([IO.File]::ReadAllBytes($source)))
    if ($hash.Replace('-','') -ne $SourceSHA256) { throw 'Wrong test document' }
} finally { $sha.Dispose() }
. (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')
. (Join-Path $PSScriptRoot 'frozen_pages_helpers.ps1')
$title = "$Fixture $([char]0x2014) XpeditePdf Editor"

function Confirm-NumberingPage([switch]$Dirty, [switch]$Fixed) {
    if ($Dirty) {
        $null = Wait-SuiteElement "* $title"
        $null = Wait-SuiteElement 'Unsaved changes'
        $null = Wait-SuiteElement 'Undo   Ctrl+Z'
    } else {
        $null = Wait-SuiteElement $title
        $null = Wait-SuiteElement 'Original preserved'
    }
    if (-not $Fixed) { $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R' }
    $null = Wait-SuiteElement 'Pages'
    Confirm-SuitePage '1'
    $count = if ([IO.Directory]::Exists($journal)) { [IO.Directory]::GetFiles($journal,'*.dpapi').Length } else { 0 }
    if ($count -ne [int]$Dirty.IsPresent) { throw 'Unexpected recovery checkpoint count' }
}

function Set-NumberingField([string]$Name, [string]$Initial, [string]$Value) {
    $field = Wait-SuiteElement $Name -Edit
    $owner = Get-FormDialogWindow $field $toolTitle
    if ($owner.Current.NativeWindowHandle -ne $dialog.Current.NativeWindowHandle) { throw 'Wrong field owner' }
    $pattern = $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    if ($target.HasExited -or $pattern.Current.Value -cne $Initial) { throw "Unexpected default for $Name" }
    $pattern.SetValue($Value)
    if ($pattern.Current.Value -cne $Value) { throw "Cannot set $Name" }
}

Confirm-NumberingPage
if ($env:ASTRA_RUNNING_TEXT -eq '1') {
    if (!$env:ASTRA_CHECK_DESKTOP) { throw 'This check requires an isolated desktop' }
    Invoke-SuiteMenu "Watermark$([char]0x2026)"
    $null = Wait-SuiteElement 'Watermark text' -Edit
    Invoke-SuiteButton 'Add watermark'
    Confirm-NumberingPage -Dirty -Fixed
    $toolTitle = 'Remove running text'
    Invoke-SuiteMenu "$toolTitle$([char]0x2026)"
    $last = Wait-SuiteElement 'Last page' -Edit
    $dialog = Get-FormDialogWindow $last $toolTitle
    Set-NumberingField 'Last page' '5' '1'
    $null = Wait-SuiteElement '1 page selected'
    Invoke-SuiteButton 'Remove watermark'
    Confirm-NumberingPage -Dirty -Fixed
    $toolTitle = 'Headers and footers'
    Invoke-SuiteMenu "$toolTitle$([char]0x2026)"
    $first = Wait-SuiteElement 'First page' -Edit
    $dialog = Get-FormDialogWindow $first $toolTitle
    Set-NumberingField 'First page' '1' '2'
    $null = Wait-SuiteElement '4 pages selected'
    Invoke-SuiteButton 'Add text'
} else {
    $toolTitle = 'Page numbers'
    Invoke-SuiteMenu "Page numbers$([char]0x2026)"
    $first = Wait-SuiteElement 'First page' -Edit
    $dialog = Get-FormDialogWindow $first 'Page numbers'
    Set-NumberingField 'First page' '1' '2'
    Set-NumberingField 'Last page' '5' '4'
    Set-NumberingField 'Start at' '1' '99'
    Set-NumberingField 'Minimum digits' '1' '4'
    Set-NumberingField 'Prefix' '' 'REV-'
    Set-NumberingField 'Suffix' '' '/A'
    $null = Wait-SuiteElement '3 pages selected'
    foreach ($pair in @(@('First label','REV-0099/A'),@('Last label','REV-0101/A'))) {
        $field = Wait-SuiteElement $pair[0] -Edit
        $pattern = $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
        if ($pattern.Current.Value -cne $pair[1]) { throw 'Incorrect preview' }
    }
    Invoke-SuiteButton 'Add numbers'
}
Confirm-NumberingPage -Dirty -Fixed
Invoke-SuiteButton 'Undo   Ctrl+Z'
$null = Wait-SuiteElement 'Redo   Ctrl+Y'
if ($env:ASTRA_RUNNING_TEXT -eq '1') { Confirm-NumberingPage -Dirty -Fixed }
else { Confirm-NumberingPage }
Invoke-SuiteButton 'Redo   Ctrl+Y'
Confirm-NumberingPage -Dirty -Fixed
if ($env:ASTRA_RUNNING_TEXT -eq '1' -and $env:ASTRA_EDIT_HISTORY -eq '1') {
    Invoke-SuiteMenu "Edit history$([char]0x2026)"
    $null = Wait-SuiteElement 'Current state'
    Invoke-SuiteButton 'Original'
    $null = Wait-SuiteElement 'Undo 3 changes'
    Invoke-SuiteButton 'Restore step'
    Confirm-NumberingPage
    $null = Wait-SuiteElement 'Redo   Ctrl+Y'
    Invoke-SuiteMenu "Edit history$([char]0x2026)"
    $null = Wait-SuiteElement 'Current state'
    Invoke-SuiteButton 'Latest'
    $null = Wait-SuiteElement 'Redo 3 changes'
    Invoke-SuiteButton 'Restore step'
    Confirm-NumberingPage -Dirty -Fixed
    Write-Output 'Confirmed history jumps to Original and Latest'
}
if ($env:ASTRA_RUNNING_TEXT -eq '1' -and $env:ASTRA_SAVED_VERSIONS -eq '1') {
    Invoke-SuiteMenu "Saved versions$([char]0x2026)"
    $field = Wait-SuiteElement 'Version name' -Edit
    $pattern = $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    if ($pattern.Current.Value) { throw 'Expected an empty name' }
    $pattern.SetValue('Harbour issue')
    Invoke-SuiteButton 'Keep version'
    $null = Wait-SuiteElement 'Version kept on this PC.'
    Confirm-NumberingPage -Dirty -Fixed
    Write-Output 'Confirmed named version before saving'
}
if (Test-Path -LiteralPath $copy) { throw 'Destination already occupied' }
Invoke-SuiteButton 'Save a new PDF   Ctrl+Shift+S'
Confirm-EditPicker $copy
Confirm-NumberingPage -Fixed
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
Write-Output 'Confirmed numbering workflow, Undo, Redo, Save copy and clean exit'
