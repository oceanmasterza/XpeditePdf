# The Python harness owns exactly one Editor handle and generates the only input.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidateSet('ocr','restore','save')][string]$Phase,
      [ValidatePattern('^[0-9a-f]{8}$')][string]$Token)
$ErrorActionPreference = 'Stop'
$Fixture = 'Recovery ledger.pdf'
$folder = (Get-Location).ProviderPath
$CopyPath = Join-Path $folder 'Searchable.pdf'
$journal = Join-Path $folder 'PDFToRuleThemAll\Recovery'
$source = Join-Path $folder $Fixture
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:TEMP -or
    [IO.Path]::GetFileName($folder) -cne 'profile' -or
    [IO.Path]::GetFileName($Executable) -ne 'Editor.exe' -or
    -not [IO.File]::Exists($source) -or (Test-Path -LiteralPath $CopyPath)) {
    throw 'Unexpected process, fixture, profile or destination'
}
. "$PSScriptRoot\frozen_edit_helpers.ps1"

$title = "$Fixture $([char]0x2014) XpeditePdf Editor"
if ($Phase -eq 'ocr') {
    $null = Wait-SuiteElement $title
    $null = Wait-SuiteElement 'Original preserved'
    Invoke-SuiteButton 'Recognise scans across a page range'
    $null = Wait-SuiteElement "9 pages  $([char]0x00B7)  Offline recognition  $([char]0x00B7)  One undo step"
    Invoke-SuiteButton 'Run OCR'
    $null = Wait-SuiteElement 'OCR results' -Seconds 60
    $null = Wait-SuiteElement "OCR added to 4 pages  $([char]0x00B7)  5 skipped"
    Invoke-SuiteButton 'View page'
} elseif ($Phase -eq 'restore') {
    if (-not $Token) { throw 'Missing recovery token' }
    $prompt = Wait-SuiteElement 'Recover interrupted edits'
    $comboType = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::ComboBox)
    $combo = $prompt.FindFirst($descendants, $comboType)
    if (-not $combo -or $combo.Current.ProcessId -ne $TestProcessId) { throw 'No recovery choice' }
    $selection = $combo.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    if (-not $selection.Current.Value.EndsWith("  $([char]0x00B7)  $Token")) {
        throw 'The selected recovery file does not match this run'
    }
    Write-Output "Verified recovery token $Token"
    Invoke-SuiteButton 'OK'
    $null = Wait-SuiteElement 'Recovered unsaved edits. Review the result and save a copy.'
}
$null = Wait-SuiteElement "* $title"
$null = Wait-SuiteElement 'Unsaved changes'
$null = Wait-SuiteElement 'Undo   Ctrl+Z'
$null = Wait-SuiteElement 'Review OCR'
Confirm-SuitePage '1'
if ($Phase -eq 'restore') {
    Invoke-SuiteButton 'Find text   Ctrl+F'
    $field = Wait-SuiteElement 'Search document' -Edit
    $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue('8201')
    Invoke-SuiteButton 'Next'
    $null = Wait-SuiteElement '1 match on page 1. Enter moves to the next matching page.'
    $null = Wait-SuiteElement 'Review OCR'
    Write-Output 'Search recovered invoice 8201 on page 1'
}
if ($Phase -ne 'save') {
    Write-Output "Confirmed $Phase dirty, OCR reviewable"
    exit 0
}

# The delete-on-close OCR store remains open for Undo after Save Copy.
$working = [IO.Directory]::GetFiles($journal,'.history-*')
if ($working.Length -gt 1) { throw 'Unexpected working files' }
Invoke-SuiteButton 'Save a new PDF   Ctrl+Shift+S'
Confirm-EditPicker $CopyPath
$null = Wait-SuiteElement 'Original preserved'
$null = Wait-SuiteElement $title
$null = Wait-SuiteElement 'Review OCR'
Confirm-SuitePage '1'
$remaining = [IO.Directory]::GetFileSystemEntries($journal)
if (-not [IO.File]::Exists($CopyPath) -or $remaining.Length -ne $working.Length -or
    ($working.Length -eq 1 -and $remaining[0] -cne $working[0])) {
    throw 'Saved copy or recovery cleanup failed before closing'
}
Write-Output 'Confirmed saved copy and checkpoint removal before normal close'
. "$PSScriptRoot\frozen_pages_helpers.ps1"
$clock = [Diagnostics.Stopwatch]::StartNew()
do {
    if ($target.HasExited -or $clock.Elapsed.TotalSeconds -gt 8) { throw 'Cannot identify the clean Editor' }
    if ([ManagementDialog]::CloseClean($TestProcessId,$title)) { break }
    Start-Sleep -Milliseconds 130
} while ($true)
if (-not $target.WaitForExit(12000)) { throw 'Editor failed to exit in time' }
Write-Output 'Confirmed save and clean close'
