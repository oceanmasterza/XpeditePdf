# Only called by frozen_tab_ocr.py against its own two generated ledger pages.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidateSet('first','second','undoSecond','undoFirst')][string]$Phase)
$ErrorActionPreference = 'Stop'
$folder = (Get-Location).ProviderPath
$north = 'North ledger.pdf'
$south = 'South ledger.pdf'
if ([IO.Path]::GetFileName($folder) -cne 'profile' -or
    [IO.Path]::GetFileName([IO.Path]::GetDirectoryName($folder)) -cnotmatch '^TabOCR-[a-z0-9_]{8}$' -or
    $env:LOCALAPPDATA -cne $folder -or $env:USERPROFILE -cne $folder -or $env:TEMP -cne $folder -or
    [IO.Path]::GetFileName($Executable) -cne 'Reader.exe' -or
    -not [IO.File]::Exists((Join-Path $folder $north)) -or
    -not [IO.File]::Exists((Join-Path $folder $south))) {
    throw 'Unexpected Reader, profile or generated fixtures'
}
. (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')

$dash = [char]0x2014
function Select-SecondLedger {
    $reader = Wait-SuiteElement "* $north $dash XpeditePdf Editor"
    $name = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::NameProperty, $south)
    $type = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::TabItem)
    $filter = [System.Windows.Automation.AndCondition]::new($name, $type)
    $tabs = $reader.FindAll($descendants, $filter)
    if ($target.HasExited -or $tabs.Count -ne 1 -or
        $tabs[0].Current.ProcessId -ne $TestProcessId -or -not $tabs[0].Current.IsEnabled) {
        throw 'Expected one pending second tab in the owned Reader'
    }
    $pattern = $tabs[0].GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern)
    if ($pattern.Current.IsSelected) { throw 'Second tab already active' }
    $pattern.Select()
    $null = Wait-SuiteElement "$south $dash XpeditePdf Reader"
    Write-Output 'Confirmed deferred second tab activation'
}

function Confirm-Absent([string]$Term) {
    $field = Wait-SuiteElement 'Search document' -Edit
    $value = $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    $value.SetValue($Term)
    if ($target.HasExited -or $value.Current.Value -cne $Term) { throw 'Wrong search term' }
    Invoke-SuiteButton 'Next'
    $null = Wait-SuiteElement 'No matching text. Scans may need OCR.'
    Write-Output "Missing $Term as expected"
}

function Confirm-Ocr([string]$Name) {
    $null = Wait-SuiteElement "* $Name $dash XpeditePdf Editor" -Seconds 45
    $null = Wait-SuiteElement 'Review OCR'
    $null = Wait-SuiteElement 'Unsaved changes'
    $null = Wait-SuiteElement 'Undo   Ctrl+Z'
    Confirm-SuitePage '1'
}

function Start-Recognition([string]$Name, [string]$Invoice, [string]$Other) {
    $null = Wait-SuiteElement "$Name $dash XpeditePdf Reader"
    $null = Wait-SuiteElement 'Original preserved'
    Invoke-SuiteButton 'Edit'
    $null = Wait-SuiteElement "$Name $dash XpeditePdf Editor"
    $null = Wait-SuiteElement 'OCR page'
    Confirm-SuitePage '1'
    Invoke-SuiteButton 'Find text   Ctrl+F'
    Confirm-Absent $Invoice
    Invoke-SuiteButton 'OCR page'
    $null = Wait-SuiteElement 'Recognise page'
    Invoke-SuiteButton 'OK'
    Confirm-Ocr $Name
    Find-SuiteWord $Invoice '1 match'
    Confirm-Absent $Other
    Find-SuiteWord $Invoice '1 match'
    Invoke-SuiteButton 'Close search'
}

function Undo-Recognition([string]$Name, [string]$Invoice) {
    Confirm-Ocr $Name
    Invoke-SuiteButton 'Find text   Ctrl+F'
    # A fresh negative followed by a positive avoids accepting a retained label.
    Confirm-Absent '987654321'
    Find-SuiteWord $Invoice '1 match'
    Invoke-SuiteButton 'Undo   Ctrl+Z'
    $null = Wait-SuiteElement "$Name $dash XpeditePdf Editor"
    $null = Wait-SuiteElement 'Original preserved'
    $null = Wait-SuiteElement 'Redo   Ctrl+Y'
    $null = Wait-SuiteElement 'OCR page'
    Confirm-Absent $Invoice
    Invoke-SuiteButton 'Close search'
}

switch ($Phase) {
    'first' {
        Start-Recognition $north '8201' '8209'
    }
    'second' {
        Select-SecondLedger
        Start-Recognition $south '8209' '8201'
    }
    'undoSecond' {
        Undo-Recognition $south '8209'
        Invoke-SuiteButton 'Tabs and windows'
        Invoke-SuiteButton "Close tab`tCtrl+W"
        Confirm-Ocr $north
    }
    'undoFirst' {
        Undo-Recognition $north '8201'
        $journal = Join-Path $folder 'PDFToRuleThemAll\Recovery'
        if (-not [IO.Directory]::Exists($journal) -or [IO.Directory]::GetFileSystemEntries($journal).Length) {
            throw 'Recovery residue before close'
        }
        $target.Refresh()
        if ($target.HasExited -or $target.MainWindowTitle -cne "$north $dash XpeditePdf Editor" -or
            -not $target.CloseMainWindow()) { throw 'Cannot close clean owned Reader' }
        if (-not $target.WaitForExit(12000)) { throw 'Reader did not exit' }
    }
}
Write-Output "Confirmed $Phase"
