# Invoked by tests.frozen_form_fields on its own generated, read-only PDF.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable)
$ErrorActionPreference = 'Stop'
$folder = (Get-Location).ProviderPath
$run = Split-Path -Parent $folder
$base = Join-Path (Split-Path -Parent $PSScriptRoot) 'build\form-fields-ui'
$Fixture = 'Equipment.pdf'
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:TEMP -or
    [IO.Path]::GetFileName($folder) -cne 'profile' -or
    (Split-Path -Parent $run) -ne $base -or (Split-Path -Leaf $run) -notmatch '^run-[a-z0-9_]{8}$' -or
    [IO.Path]::GetFileName($Executable) -cne 'Reader.exe' -or
    -not [IO.File]::Exists((Join-Path $folder $Fixture))) {
    throw 'Unexpected field inspection profile, Reader or fixture'
}
. (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')
$title = "$Fixture $([char]0x2014) XpeditePdf Reader"
$valuePattern = [System.Windows.Automation.ValuePattern]::Pattern
$gridPattern = [System.Windows.Automation.GridPattern]::Pattern

function Confirm-PrivateFields {
    # Check only the field dialog. The PDF page itself legitimately shows values.
    $dialog = Get-FormDialogWindow $table 'Form fields'
    $values = 'Sam Rivera|HW-0018|Survey tripod|Field case|Range pole|West landing|Main workshop|\b(Yes|Off)\b'
    foreach ($control in $dialog.FindAll($descendants, [System.Windows.Automation.Condition]::TrueCondition)) {
        if ($control.Current.ProcessId -ne $TestProcessId) { throw 'Foreign dialog control' }
        $texts = @($control.Current.Name, $control.Current.HelpText, $control.Current.ItemStatus)
        $pattern = $null
        if ($control.TryGetCurrentPattern($valuePattern, [ref]$pattern)) {
            $texts += $pattern.Current.Value
        }
        if ($texts -match $values) { throw 'A form value was exposed by the field browser' }
    }
}

function Confirm-FieldRows([string[]]$Expected) {
    $table = Wait-SuiteElement 'Form field locations'
    $grid = $table.GetCurrentPattern($gridPattern)
    if ($grid.Current.RowCount -ne $Expected.Count -or $grid.Current.ColumnCount -ne 3) {
        throw 'Incorrect field location count or columns'
    }
    for ($row = 0; $row -lt $Expected.Count; $row++) {
        $cells = foreach ($column in 0..2) {
            $item = $grid.GetItem($row, $column)
            if ($target.HasExited -or $null -eq $item -or $item.Current.ProcessId -ne $TestProcessId) {
                throw 'Missing field location cell'
            }
            $item.Current.Name
        }
        if (($cells -join '|') -cne $Expected[$row]) { throw "Incorrect location at row $row" }
    }
    Confirm-PrivateFields
    Write-Output "Verified $($Expected.Count) locations and no exposed sample values."
}

$null = Wait-SuiteElement $title
$null = Wait-SuiteElement 'Read only'
Confirm-SuitePage '1'
Invoke-SuiteButton 'Form fields'
$null = Wait-SuiteElement 'This list omits field values. Signatures have not been verified.'
$null = Wait-SuiteElement '8 locations'
$rows = @(
    'Borrower name|Text box|1',
    'Record number|Text box|1',
    'Equipment type|Dropdown|1',
    'Carry case included|Checkbox|1',
    'Spare base plate included|Checkbox|1',
    'Return desk|Radio button|2',
    'Return desk|Radio button|2',
    'Equipment returned to stores|Checkbox|2'
)
Confirm-FieldRows $rows
$filter = Wait-SuiteElement 'Find a form field' -Edit
$inputValue = $filter.GetCurrentPattern($valuePattern)
if ($inputValue.Current.Value -cne '' -or $inputValue.Current.IsReadOnly) {
    throw 'Expected a fresh field filter'
}
$inputValue.SetValue('returned')
$null = Wait-SuiteElement '1 of 8'
if ($inputValue.Current.Value -cne 'returned') { throw 'Field filter changed' }
Confirm-FieldRows @($rows[7])
Invoke-SuiteButton 'Go to field'
$null = Wait-SuiteElement 'Field location on page 2. Press Escape to clear.'
$null = Wait-SuiteElement 'Previous page   PgUp'
$null = Wait-SuiteElement 'Read only'
$null = Wait-SuiteElement $title
Confirm-SuitePage '2'
$recovery = Join-Path $folder 'PDFToRuleThemAll\Recovery'
if ([IO.Directory]::Exists($recovery) -and [IO.Directory]::GetFileSystemEntries($recovery).Length) {
    throw 'Read-only browsing created a journal or lease'
}
$watch = [Diagnostics.Stopwatch]::StartNew()
do {
    if ($target.HasExited) { throw 'Unexpected Reader exit before close' }
    $target.Refresh()
    if ($target.MainWindowTitle -ceq $title -and $target.CloseMainWindow()) { break }
    if ($watch.Elapsed.TotalSeconds -ge 8) { throw 'No clean Reader window' }
    Start-Sleep -Milliseconds 100
} while ($true)
if (-not $target.WaitForExit(12000)) { throw 'Reader did not exit cleanly' }
Write-Output 'Confirmed field navigation'
