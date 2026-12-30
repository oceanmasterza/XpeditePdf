# Called only by tests.frozen_review on its own generated PDF and packaged Editor.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$SourceSHA256,
      [switch]$Million)
$ErrorActionPreference = 'Stop'
$folder = (Get-Location).ProviderPath
$run = Split-Path -Parent $folder
$base = Join-Path (Split-Path -Parent $PSScriptRoot) 'build\review-ui'
$Fixture = 'Inspection.pdf'
$source = Join-Path $folder $Fixture
$journal = Join-Path $folder 'PDFToRuleThemAll\Recovery'
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:TEMP -or
    (Split-Path -Leaf $folder) -cne 'profile' -or (Split-Path -Parent $run) -ne $base -or
    (Split-Path -Leaf $run) -cnotmatch '^run-[a-z0-9_]{8}$' -or
    [IO.Path]::GetFileName($Executable) -cne 'Editor.exe' -or -not [IO.File]::Exists($source)) {
    throw 'Unexpected page review profile, Editor or fixture'
}
# Some isolated test profiles omit the optional Get-FileHash module.
$sha = [Security.Cryptography.SHA256]::Create()
try {
    $inputFile = [IO.File]::OpenRead($source)
    try {
        if ([BitConverter]::ToString($sha.ComputeHash($inputFile)).Replace('-','') -ne $SourceSHA256) {
            throw 'Unexpected page review fixture digest'
        }
    } finally { $inputFile.Dispose() }
} finally { $sha.Dispose() }
. (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')
. (Join-Path $PSScriptRoot 'frozen_pages_helpers.ps1')
$title = "$Fixture $([char]0x2014) XpeditePdf Editor"
$caption = 'Review pages'
$earlier = 'Go to earlier page'

function Confirm-CleanPage([string]$Number) {
    $owner = Wait-SuiteElement $title
    $null = Wait-SuiteElement 'Original preserved'
    $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
    Confirm-SuitePage $Number
    foreach ($name in @('Undo   Ctrl+Z', 'Redo   Ctrl+Y')) {
        $byName = [System.Windows.Automation.PropertyCondition]::new(
            [System.Windows.Automation.AutomationElement]::NameProperty, $name)
        $button = $owner.FindFirst($descendants, $byName)
        if ($target.HasExited -or $null -eq $button -or $button.Current.ProcessId -ne $TestProcessId -or
            $button.Current.IsEnabled) { throw "Unexpected history state for $name" }
    }
    if ([IO.Directory]::Exists($journal) -and [IO.Directory]::GetFileSystemEntries($journal).Length) {
        throw 'Page review created a recovery checkpoint or lease'
    }
}

function Confirm-ReviewGrid($Table) {
    $grid = $Table.GetCurrentPattern([System.Windows.Automation.GridPattern]::Pattern)
    $dash = [char]0x2014
    $rows = @("2|No page content|$dash", "4|White scan|$dash", '5|Possible repeat|3')
    if ($grid.Current.RowCount -ne 3 -or $grid.Current.ColumnCount -ne 3) {
        throw 'Unexpected page review dimensions'
    }
    for ($r=0; $r -lt $rows.Count; $r++) {
        $names = foreach ($c in 0..2) {
            $cell = $grid.GetItem($r,$c)
            if ($target.HasExited -or $null -eq $cell -or $cell.Current.ProcessId -ne $TestProcessId) {
                throw 'Missing page review cell in the owned Editor'
            }
            [string]$cell.Current.Name
        }
        if (($names -join '|') -cne $rows[$r]) { throw "Unexpected review row $r" }
    }
    Write-Output 'Verified empty page 2, white scan 4 and possible repeat 5 of 3'
}

function Confirm-ReviewButton($Dialog, [string]$Name, [switch]$Disabled, [switch]$Focused) {
    $byName = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::NameProperty, $Name)
    $watch = [Diagnostics.Stopwatch]::StartNew()
    do {
        if ($target.HasExited) { throw 'Editor stopped before checking review button' }
        foreach ($control in $Dialog.FindAll($descendants, $byName)) {
            if ($control.Current.ProcessId -eq $TestProcessId -and
                $control.Current.ControlType -eq [System.Windows.Automation.ControlType]::Button -and
                $control.Current.IsEnabled -ne $Disabled.IsPresent -and
                (-not $Focused -or $control.Current.HasKeyboardFocus)) { return }
        }
        Start-Sleep -Milliseconds 60
    } while ($watch.Elapsed.TotalSeconds -lt 4)
    throw "Incorrect review button state or focus for $Name"
}

function Send-ReviewKey($Dialog, [int]$Key) {
    # Reuse the process-checked PostMessage helper. Never send global input or modifiers.
    if ($target.HasExited -or $Dialog.Current.ProcessId -ne $TestProcessId -or
        $Dialog.Current.Name -cne $caption -or -not $Dialog.Current.IsEnabled -or
        -not [ManagementDialog]::MenuKey($Dialog.Current.NativeWindowHandle,$TestProcessId,$Key)) {
        throw 'Lost the owned page review dialog'
    }
}

function Invoke-ReviewNavigation([ValidateSet('Later','Earlier','Close')][string]$Action) {
    Invoke-SuiteMenu "Find blank and repeated pages$([char]0x2026)"
    $table = Wait-SuiteElement 'Pages to review'
    $dialog = Get-FormDialogWindow $table $caption
    Confirm-ReviewGrid $table
    Confirm-ReviewButton $dialog 'Go to page'
    $table.SetFocus()
    if ($Action -eq 'Later') {
        $null = Wait-SuiteElement 'Result 1 of 3'
        Confirm-ReviewButton $dialog $earlier -Disabled
        Send-ReviewKey $dialog 40  # Down to the white scan
        $null = Wait-SuiteElement 'Result 2 of 3'
        Confirm-ReviewButton $dialog $earlier -Disabled
        Send-ReviewKey $dialog 40  # Down to the repeated report
    }
    # Each reopen should remember the selected repeat. Only that row enables comparison.
    $null = Wait-SuiteElement 'Result 3 of 3'
    $null = Wait-SuiteElement 'Page 5 preview'
    $null = Wait-SuiteElement 'Earlier page 3 preview'
    Confirm-ReviewButton $dialog $earlier
    if ($Action -eq 'Later') {
        Send-ReviewKey $dialog 13  # Enter on the selected row
        return
    }
    foreach ($name in @('Go to page', $earlier, 'Close')) {
        Send-ReviewKey $dialog 9   # Tab through the actual dialog controls
        Confirm-ReviewButton $dialog $name -Focused
        if ($name -eq $earlier -and $Action -eq 'Earlier') { break }
    }
    Send-ReviewKey $dialog 32      # Space on the verified focused button
}

function Confirm-LargeReview {
    $watch = [Diagnostics.Stopwatch]::StartNew()
    Invoke-SuiteMenu "Find blank and repeated pages$([char]0x2026)"
    $table = Wait-SuiteElement 'Pages to review' -Seconds 360
    $dialog = Get-FormDialogWindow $table $caption
    $grid = $table.GetCurrentPattern([System.Windows.Automation.GridPattern]::Pattern)
    if ($grid.Current.RowCount -ne 1000000 -or $grid.Current.ColumnCount -ne 3) {
        throw 'Unexpected page review limit'
    }
    # Restrict lookup to direct children. Traversing millions of cells is unnecessary.
    $hint = 'Review before removing anything. Hidden text and fine details can differ. Showing the first 1,000,000 results. 1 omitted.'
    $summary = "1,000,001 pages to review    $([char]0xb7)    1,000,001 checked    $([char]0xb7)    0 skipped"
    foreach ($name in @($hint, $summary)) {
        $byName = [System.Windows.Automation.PropertyCondition]::new(
            [System.Windows.Automation.AutomationElement]::NameProperty, $name)
        $label = $dialog.FindFirst($children, $byName)
        if ($null -eq $label -or $label.Current.ProcessId -ne $TestProcessId) {
            throw "Missing page review text $name"
        }
    }
    Write-Output "Review visible after $($watch.ElapsedMilliseconds) ms"
    $table.SetFocus()
    Send-ReviewKey $dialog 35
    $last = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::NameProperty, 'Result 1,000,000 of 1,000,000')
    $watch.Restart()
    while ($null -eq $dialog.FindFirst($children, $last)) {
        if ($target.HasExited -or $watch.Elapsed.TotalSeconds -gt 10) { throw 'End key failed' }
        Start-Sleep -Milliseconds 50
    }
    foreach ($r in 0,500000,999999) {
        $number = ($r + 1).ToString('N0', [Globalization.CultureInfo]::InvariantCulture)
        $expected = @($number, 'No page content', [string][char]0x2014)
        foreach ($c in 0..2) {
            $cell = $grid.GetItem($r,$c)
            if ($target.HasExited -or $null -eq $cell -or $cell.Current.ProcessId -ne $TestProcessId -or
                $cell.Current.Name -cne $expected[$c]) { throw "Wrong row $r column $c" }
        }
    }
    Send-ReviewKey $dialog 13
    Confirm-CleanPage '1000000'
    Write-Output 'Verified 1000000 rows and one omission'
}

Confirm-CleanPage '1'
if ($Million) {
    Confirm-LargeReview
} else {
    Invoke-ReviewNavigation 'Later'
    Confirm-CleanPage '5'
    Invoke-ReviewNavigation 'Earlier'
    Confirm-CleanPage '3'
    Invoke-ReviewNavigation 'Close'
    Confirm-CleanPage '3'
}
$watch = [Diagnostics.Stopwatch]::StartNew()
do {
    if ($target.HasExited) { throw 'Unexpected Editor exit before close' }
    if ([ManagementDialog]::CloseClean($TestProcessId,$title)) { break }
    if ($watch.Elapsed.TotalSeconds -ge 8) { throw 'No clean Editor window' }
    Start-Sleep -Milliseconds 100
} while ($true)
if (-not $target.WaitForExit(12000)) { throw 'Editor did not exit in time' }
if ($Million) {
    Write-Output 'Confirmed page review limit, navigation to 1000000 and clean exit'
} else {
    Write-Output 'Confirmed page review, keyboard navigation to 5 and 3, Close and clean exit'
}
