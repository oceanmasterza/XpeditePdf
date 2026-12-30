# Only tests.frozen_marks may supply the privately generated fixture and Reader.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidateSet('add','update','save','reopen')][string]$Phase)
$ErrorActionPreference = 'Stop'
$folder = (Get-Location).ProviderPath
$Fixture = if ($Phase -eq 'reopen') { 'Marked.pdf' } else { 'Report.pdf' }
$copy = Join-Path $folder 'Marked.pdf'
$run = Split-Path -Parent $folder
$base = Join-Path (Split-Path -Parent $PSScriptRoot) 'build\marks-ui'
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:TEMP -or
    [IO.Path]::GetFileName($folder) -cne 'profile' -or
    (Split-Path -Parent $run) -ne $base -or (Split-Path -Leaf $run) -notlike 'run-*' -or
    [IO.Path]::GetFileName($Executable) -cne 'Reader.exe' -or
    -not [IO.File]::Exists((Join-Path $folder 'Report.pdf')) -or
    [IO.File]::Exists($copy) -ne ($Phase -eq 'reopen') -or
    -not $env:MARK_INITIAL -or -not $env:MARK_UPDATED -or $env:MARK_INITIAL -ceq $env:MARK_UPDATED) {
    throw 'Unexpected Reader, profile or annotation fixture'
}
. (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')
$title = "$Fixture $([char]0x2014) XpeditePdf Reader"

function Open-SecondSheet {
    $null = Wait-SuiteElement $title
    $null = Wait-SuiteElement 'Original preserved'
    Confirm-SuitePage '1'
    Invoke-SuiteButton 'Next page   PgDown'
    $null = Wait-SuiteElement 'Previous page   PgUp'
    Confirm-SuitePage '2'
}

function Confirm-Comment([string]$Old, [string]$New) {
    $field = Wait-SuiteElement 'Comment' -Edit
    $value = $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    if ($value.Current.Value -cne $Old) { throw 'Unexpected comment in the Reader' }
    if ($New) {
        if ($value.Current.IsReadOnly) { throw 'New mark cannot be edited' }
        $value.SetValue($New)
        if ($value.Current.Value -cne $New) { throw 'Reader changed the entered comment' }
    }
}

function Confirm-Review([switch]$Reopened) {
    Invoke-SuiteButton 'Comments'
    $dialog = Wait-SuiteElement 'Page comments'
    $null = Wait-SuiteElement 'Comments on page 2'
    $null = Wait-SuiteElement '1 mark'
    $null = Wait-SuiteElement 'Marks on this page'
    $mode = if ($Reopened) { 'Read only' } else { 'Editable this session' }
    $null = Wait-SuiteElement "1. Underline   $([char]0x00B7)   $mode"
    if ($Reopened) {
        Confirm-Comment $env:MARK_UPDATED
        # Scope Close to the review dialog, never to a tab or the main window.
        $name = [System.Windows.Automation.PropertyCondition]::new(
            [System.Windows.Automation.AutomationElement]::NameProperty, 'Close')
        $kind = [System.Windows.Automation.PropertyCondition]::new(
            [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
            [System.Windows.Automation.ControlType]::Button)
        $button = $dialog.FindFirst($descendants, [System.Windows.Automation.AndCondition]::new($name, $kind))
        if ($target.HasExited -or $null -eq $button -or $button.Current.ProcessId -ne $TestProcessId) {
            throw 'No close button for the owned review dialog'
        }
        $button.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
        $null = Wait-SuiteElement 'Comments'
    } else {
        Confirm-Comment $env:MARK_INITIAL $env:MARK_UPDATED
        Invoke-SuiteButton 'Apply comment'
    }
}

function Close-CleanReader {
    $null = Wait-SuiteElement 'Original preserved'
    $null = Wait-SuiteElement $title
    Confirm-SuitePage '2'
    $watch = [Diagnostics.Stopwatch]::StartNew()
    do {
        if ($target.HasExited) { throw 'Unexpected Reader exit before close' }
        $target.Refresh()
        if ($target.MainWindowTitle -ceq $title -and $target.CloseMainWindow()) { break }
        if ($watch.Elapsed.TotalSeconds -ge 8) { throw 'No clean Reader window' }
        Start-Sleep -Milliseconds 100
    } while ($true)
    if (-not $target.WaitForExit(12000)) { throw 'Reader did not exit cleanly' }
}

if ($Phase -in @('add','reopen')) {
    Open-SecondSheet
} else {
    $null = Wait-SuiteElement "* $title"
    $null = Wait-SuiteElement 'Unsaved changes'
    Confirm-SuitePage '2'
}
switch ($Phase) {
    'add' {
        Invoke-SuiteButton 'Find text   Ctrl+F'
        $field = Wait-SuiteElement 'Search document' -Edit
        $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue('Orchid')
        Invoke-SuiteButton 'Next'
        $null = Wait-SuiteElement '1 match on page 2. Enter moves to the next matching page.'
        Invoke-SuiteButton 'Select match'
        $null = Wait-SuiteElement 'Selected word 1 of 1 on page 2.'
        Invoke-SuiteButton 'Mark selected text and add a comment   Ctrl+Shift+M'
        $null = Wait-SuiteElement 'Mark text'
        $null = Wait-SuiteElement 'Mark text on page 2'
        Confirm-Comment '' $env:MARK_INITIAL
        Invoke-SuiteButton 'Apply'
    }
    'update' { Confirm-Review }
    'save' {
        Invoke-SuiteButton 'Save a new PDF   Ctrl+Shift+S'
        Confirm-EditPicker $copy
        Close-CleanReader
        if (-not [IO.File]::Exists($copy)) { throw 'No saved copy' }
    }
    'reopen' {
        Confirm-Review -Reopened
        Close-CleanReader
    }
}
if ($Phase -in @('add','update')) {
    $null = Wait-SuiteElement 'Change applied. Use Save copy to keep your edits.'
    $null = Wait-SuiteElement 'Undo   Ctrl+Z'
    $null = Wait-SuiteElement 'Unsaved changes'
    Confirm-SuitePage '2'
}
Write-Output "Confirmed $Phase"
