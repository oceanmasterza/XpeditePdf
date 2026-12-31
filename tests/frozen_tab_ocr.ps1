# Only called by frozen_tab_ocr.py against its own generated ledger pages.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidateSet('first','second','undoSecond','undoFirst','northZoom','southOpen','southZoom','northReturn','northResume','portfolioOpen','portfolioSwitch','finish')][string]$Phase)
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
function Select-Ledger([string]$Title, [string]$Name) {
    $reader = Wait-SuiteElement $Title
    $byName = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::NameProperty, $Name)
    $type = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::TabItem)
    $filter = [System.Windows.Automation.AndCondition]::new($byName, $type)
    $tabs = $reader.FindAll($descendants, $filter)
    if ($target.HasExited -or $tabs.Count -ne 1 -or
        $tabs[0].Current.ProcessId -ne $TestProcessId -or -not $tabs[0].Current.IsEnabled) {
        throw 'Expected one requested tab in the owned Reader'
    }
    $pattern = $tabs[0].GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern)
    if ($pattern.Current.IsSelected) { throw 'Requested tab already active' }
    $pattern.Select()
    $null = Wait-SuiteElement "$Name $dash XpeditePdf Reader"
    Write-Output "Confirmed activation of $Name"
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
    { $_ -in @('northZoom','southZoom') } {
        $name = if ($Phase -eq 'northZoom') { $north } else { $south }
        $null = Wait-SuiteElement "$name $dash XpeditePdf Reader"
        $null = Wait-SuiteElement '100%'
        $levels = if ($Phase -eq 'northZoom') { 120,144,173,207 } else { 120,144,173 }
        foreach ($level in $levels) {
            Invoke-SuiteButton 'Zoom in   Ctrl++'
            $null = Wait-SuiteElement "$level%"
            $null = Wait-SuiteElement 'Edit'
            Start-Sleep -Milliseconds 450
        }
        Confirm-SuitePage '1'
    }
    'southOpen' {
        Select-Ledger "$north $dash XpeditePdf Reader" $south
        $null = Wait-SuiteElement '100%'
        $null = Wait-SuiteElement 'Edit'
        Confirm-SuitePage '1'
    }
    'northReturn' {
        Select-Ledger "$south $dash XpeditePdf Reader" $north
        $null = Wait-SuiteElement '207%'
        $null = Wait-SuiteElement 'Edit'
        Confirm-SuitePage '1'
    }
    'portfolioOpen' {
        $current = $south
        foreach ($name in @('Book 2.pdf','Book 3.pdf','Book 4.pdf','Book 5.pdf',$north)) {
            Select-Ledger "$current $dash XpeditePdf Reader" $name
            $current = $name
        }
        $null = Wait-SuiteElement '207%'
    }
    'portfolioSwitch' {
        $current = $north
        foreach ($round in 1..4) {
            foreach ($name in @($south,'Book 2.pdf','Book 3.pdf','Book 4.pdf','Book 5.pdf',$north)) {
                $timer = [Diagnostics.Stopwatch]::StartNew()
                Select-Ledger "$current $dash XpeditePdf Reader" $name
                $zoom = if ($name -eq $north) { '207%' } else { '100%' }
                $null = Wait-SuiteElement $zoom
                $null = Wait-SuiteElement 'Continuous scrolling   Ctrl+2'
                $timer.Stop()
                Write-Output "SwitchMs $($timer.ElapsedMilliseconds)"
                $current = $name
            }
        }
        Confirm-SuitePage '1'
    }
    'northResume' {
        $null = Wait-SuiteElement "$north $dash XpeditePdf Reader"
        $level = Wait-SuiteElement '207%'
        $ready = Wait-SuiteElement 'Continuous scrolling   Ctrl+2'
        $plus = Wait-SuiteElement 'Zoom in   Ctrl++'
        $action = $plus.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
        $timer = [Diagnostics.Stopwatch]::StartNew()
        $action.Invoke()
        $invoked = $timer.ElapsedMilliseconds
        while ($level.Current.Name -cne '249%' -or !$ready.Current.IsEnabled) {
            if ($target.HasExited -or $timer.Elapsed.TotalSeconds -gt 12) { throw 'Zoom did not complete' }
            Start-Sleep -Milliseconds 5
        }
        $timer.Stop()
        if ($level.Current.ProcessId -ne $TestProcessId -or $ready.Current.ProcessId -ne $TestProcessId) {
            throw 'Lost owned Reader controls'
        }
        Confirm-SuitePage '1'
        Write-Output "ZoomReadyMs $($timer.ElapsedMilliseconds)"
        Write-Output "ZoomInvokeMs $invoked"
    }
    'finish' {
        $reader = Wait-SuiteElement "$north $dash XpeditePdf Reader"
        $null = Wait-SuiteElement 'Original preserved'
        if ($target.HasExited -or $reader.Current.ProcessId -ne $TestProcessId) { throw 'Lost Reader' }
        $reader.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern).Close()
        if (-not $target.WaitForExit(12000)) { throw 'Reader did not exit' }
    }
    'first' {
        Start-Recognition $north '8201' '8209'
    }
    'second' {
        Select-Ledger "* $north $dash XpeditePdf Editor" $south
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
        # MainWindowTitle can refer to an untitled helper on a private desktop.
        $owner = Wait-SuiteElement "$north $dash XpeditePdf Editor"
        if ($target.HasExited -or $owner.Current.ProcessId -ne $TestProcessId -or
            !$owner.Current.NativeWindowHandle -or !$owner.Current.IsEnabled) {
            throw 'Cannot close clean owned Reader'
        }
        $owner.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern).Close()
        if (-not $target.WaitForExit(12000)) { throw 'Reader did not exit' }
    }
}
Write-Output "Confirmed $Phase"
