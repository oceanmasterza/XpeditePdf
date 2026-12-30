# Run only via tests.frozen_number_pages on its generated, locked five-page fixture after saving a named version.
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
$copy = Join-Path $folder 'Restored.pdf'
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

if (!$env:ASTRA_CHECK_DESKTOP -or $env:ASTRA_SAVED_VERSIONS -ne '1') { throw 'Expected isolated version workflow' }
$versions = Join-Path $folder 'PDFToRuleThemAll\Versions'
$records = [IO.Directory]::GetFiles($versions,'*.dpapi')
if ($records.Length -ne 1) { throw 'Expected one private saved version' }
$token = [IO.Path]::GetFileNameWithoutExtension($records[0]).Split('-')[-1].Substring(0,8)
function Select-HarbourVersion {
    Invoke-SuiteMenu "Saved versions$([char]0x2026)"
    $list = Wait-SuiteElement 'Saved versions of this original'
    $kind = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::ListItem)
    $rows = $list.FindAll($descendants,$kind)
    if ($rows.Count -ne 1 -or $rows[0].Current.Name -cnotlike "Harbour issue*$token" -or
        $rows[0].Current.ProcessId -ne $TestProcessId) { throw 'Wrong version in generated profile' }
    $list.SetFocus()
    $item = $rows[0].GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern)
    $item.Select()
    $watch = [Diagnostics.Stopwatch]::StartNew()
    while (-not $item.Current.IsSelected) {
        if ($target.HasExited -or $watch.Elapsed.TotalSeconds -gt 4) { throw 'Saved version selection did not settle' }
        Start-Sleep -Milliseconds 80
    }
    Write-Output 'Selected the only verified version in the focused list'
    $dialog = Get-FormDialogWindow $list 'Saved versions'
    $buttons = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::Button)
    foreach ($button in $dialog.FindAll($descendants,$buttons)) {
        Write-Output "$($button.Current.Name) enabled $($button.Current.IsEnabled)"
    }
}
Confirm-NumberingPage
Select-HarbourVersion
if ($env:ASTRA_COMPARE_VERSION -eq '1') {
    Invoke-SuiteButton 'Compare'
    $table = Wait-SuiteElement 'Page comparison'
    $dialog = Get-FormDialogWindow $table 'Compare PDFs'
    $null = Wait-SuiteElement 'Outline changes'
    foreach ($expected in @('4 pages differ',"Saved version on disk   Harbour issue  ($token)",'Close')) {
        $name = [System.Windows.Automation.PropertyCondition]::new(
            [System.Windows.Automation.AutomationElement]::NameProperty,$expected)
        $found = $dialog.FindAll($descendants,$name)
        if ($found.Count -ne 1 -or $found[0].Current.ProcessId -ne $TestProcessId) {
            throw "Missing or ambiguous $expected in version comparison"
        }
    }
    $found[0].GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    Confirm-NumberingPage
    Write-Output 'Confirmed comparison with four visible differences before restore'
    Select-HarbourVersion
}
Invoke-SuiteButton 'Restore version'
Confirm-NumberingPage -Dirty -Fixed
Select-HarbourVersion
Invoke-SuiteButton "Remove version$([char]0x2026)"
$null = Wait-SuiteElement "Remove Harbour issue ($token) permanently from this PC?"
Invoke-SuiteButton 'Yes'
$null = Wait-SuiteElement 'Saved version removed.'
Confirm-NumberingPage -Dirty -Fixed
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
Write-Output 'Confirmed versions restore, removal, Save copy and clean exit'
