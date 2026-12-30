# Invoke only via tests.frozen_handoff on a generated fixture in its private profile.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidateSet('highlight','edit','rotate','undo','redo','save','reopen')][string]$Phase)
$ErrorActionPreference = 'Stop'
$Fixture = if ($Phase -eq 'reopen') { 'Marked.pdf' } else { 'Report.pdf' }
$folder = (Get-Location).ProviderPath
$copy = Join-Path $folder 'Marked.pdf'
$journal = Join-Path $folder 'PDFToRuleThemAll\Recovery'
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:TEMP -or
    [IO.Path]::GetFileName($folder) -cne 'profile' -or
    [IO.Path]::GetFileName($Executable) -cne 'Reader.exe' -or
    -not [IO.File]::Exists((Join-Path $folder 'Report.pdf')) -or
    [IO.File]::Exists($copy) -ne ($Phase -eq 'reopen')) {
    throw 'Unexpected executable, input, output or profile'
}
. (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')

$readerTitle = "$Fixture $([char]0x2014) XpeditePdf Reader"
$editorTitle = "$Fixture $([char]0x2014) XpeditePdf Editor"

function Confirm-HandoffState([string]$Title) {
    $null = Wait-SuiteElement "* $Title"
    $null = Wait-SuiteElement 'Unsaved changes'
    $null = Wait-SuiteElement 'Undo   Ctrl+Z'
    $null = Wait-SuiteElement '120%'
    Confirm-SuitePage '2'
}

function Get-HandoffScroll {
    # Qt's native accessibility provider can omit ranges. Use the reading
    # area's sole enabled vertical range only when it can be identified.
    $kind = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::ScrollBar)
    $observed = @()
    foreach ($window in $desktop.FindAll($children, $processFilter)) {
        foreach ($bar in $window.FindAll($descendants, $kind)) {
            try {
                $box = $bar.Current.BoundingRectangle
                if ($bar.Current.ProcessId -ne $TestProcessId -or -not $bar.Current.IsEnabled -or
                    $bar.Current.IsOffscreen -or $box.Width -ge $box.Height) { continue }
                $range = $null
                if ($bar.TryGetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern,
                    [ref]$range)) {
                    $observed += $range.Current.Value
                }
            } catch [System.Windows.Automation.ElementNotAvailableException] { continue }
        }
    }
    if ($observed.Count -eq 1) { return $observed[0] }
}

function Start-HandoffPage {
    $null = Wait-SuiteElement $readerTitle
    $null = Wait-SuiteElement 'Original preserved'
    $null = Wait-SuiteElement 'Edit'
    $null = Wait-SuiteElement '100%'
    Confirm-SuitePage '1'
    Invoke-SuiteButton 'Next page   PgDown'
    $null = Wait-SuiteElement 'Previous page   PgUp'
    Confirm-SuitePage '2'
    if ($Phase -eq 'highlight') {
        # Exercise queued renders using only this Reader's accessibility controls.
        $plus = Wait-SuiteElement 'Zoom in   Ctrl++'
        $minus = Wait-SuiteElement 'Zoom out   Ctrl+-'
        $invoke = [System.Windows.Automation.InvokePattern]::Pattern
        $up = $plus.GetCurrentPattern($invoke)
        $down = $minus.GetCurrentPattern($invoke)
        if ($target.HasExited -or $plus.Current.ProcessId -ne $TestProcessId -or
            $minus.Current.ProcessId -ne $TestProcessId) { throw 'Lost Reader zoom controls' }
        $elapsed = [Diagnostics.Stopwatch]::StartNew()
        # Qt can coalesce repeated accessibility presses until the button releases.
        # Wait for the label to change, without waiting for a page render.
        foreach ($level in 120,144,173,207,249) {
            $up.Invoke()
            $null = Wait-SuiteElement "$level%"
        }
        Confirm-SuitePage '2'
        foreach ($level in 207,173,144,120) {
            $down.Invoke()
            $null = Wait-SuiteElement "$level%"
        }
        Confirm-SuitePage '2'
        Write-Output "Confirmed zoom 100 to 249 to 120 on page 2 in $($elapsed.ElapsedMilliseconds) ms"
    }
    Invoke-SuiteButton 'Find text   Ctrl+F'
    $field = Wait-SuiteElement 'Search document' -Edit
    $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue('Orchid')
    Invoke-SuiteButton 'Next'
    $null = Wait-SuiteElement '1 match on page 2. Enter moves to the next matching page.'
    Confirm-SuitePage '2'
    Invoke-SuiteButton 'Select match'
    $null = Wait-SuiteElement 'Selected word 1 of 1 on page 2.'
    $null = Wait-SuiteElement 'Highlight selected text   Ctrl+H'
}

function Close-Handoff([string]$Title) {
    $null = Wait-SuiteElement 'Original preserved'
    $null = Wait-SuiteElement $Title
    if ([IO.Directory]::Exists($journal) -and [IO.Directory]::GetFileSystemEntries($journal).Length) {
        throw 'Recovery folder was not cleared'
    }
    $stopwatch = [Diagnostics.Stopwatch]::StartNew()
    do {
        if ($target.HasExited) { throw 'Unexpected Reader exit before close' }
        $target.Refresh()
        if ($target.MainWindowTitle -ceq $Title -and $target.CloseMainWindow()) { break }
        if ($stopwatch.Elapsed.TotalSeconds -ge 8) { throw 'No clean Reader window for close' }
        Start-Sleep -Milliseconds 120
    } while ($true)
    if (-not $target.WaitForExit(12000)) { throw 'Reader did not exit cleanly' }
}

switch ($Phase) {
    'highlight' {
        Start-HandoffPage
        Invoke-SuiteButton 'Highlight selected text   Ctrl+H'
        $null = Wait-SuiteElement 'Change applied. Use Save copy to keep your edits.'
        Confirm-HandoffState $readerTitle
        $null = Wait-SuiteElement 'Highlight selected text   Ctrl+H'
    }
    'edit' {
        Confirm-HandoffState $readerTitle
        $null = Wait-SuiteElement 'Change applied. Use Save copy to keep your edits.'
        $before = Get-HandoffScroll
        Invoke-SuiteButton 'Edit'
        Confirm-HandoffState $editorTitle
        $null = Wait-SuiteElement 'Read'
        $null = Wait-SuiteElement 'Change applied. Use Save copy to keep your edits.'
        $null = Wait-SuiteElement 'Highlight selected text   Ctrl+H'
        $null = Wait-SuiteElement 'Replace text'
        $after = Get-HandoffScroll
        if ($null -ne $before -and $null -ne $after) {
            Write-Output "Vertical scroll position before Edit $before and after Edit $after"
            if ($before -ne $after) { throw 'Vertical scroll changed across Edit' }
        } else {
            Write-Output 'No unique vertical range exposed by the UIA provider'
        }
        # The active highlight overlays this token. The conservative coverage
        # check must refuse the operation without changing the pending edit.
        Invoke-SuiteButton 'Replace text'
        $null = Wait-SuiteElement 'Document operation failed'
        $null = Wait-SuiteElement 'The selection may be covered by other page content.'
        Invoke-SuiteButton 'OK'
        $null = Wait-SuiteElement 'Replace text'
        Confirm-HandoffState $editorTitle
        Write-Output 'Confirmed covered-selection refusal'
    }
    { $_ -in @('rotate','undo','redo') } {
        $button = @{rotate='Rotate clockwise   Ctrl+R';undo='Undo   Ctrl+Z';redo='Redo   Ctrl+Y'}
        Invoke-SuiteButton $button[$Phase]
        $null = Wait-SuiteElement 'Change applied. Use Save copy to keep your edits.'
        $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
        if ($Phase -eq 'undo') { $null = Wait-SuiteElement 'Redo   Ctrl+Y' }
        Confirm-HandoffState $editorTitle
    }
    'save' {
        Confirm-HandoffState $editorTitle
        Invoke-SuiteButton 'Save a new PDF   Ctrl+Shift+S'
        Confirm-EditPicker $copy
        $null = Wait-SuiteElement 'Original preserved'
        if (-not [IO.File]::Exists($copy)) { throw 'Missing saved copy' }
        Confirm-SuitePage '2'
        Close-Handoff $editorTitle
    }
    'reopen' {
        Start-HandoffPage
        Close-Handoff $readerTitle
    }
}
Write-Output "Confirmed $Phase"
