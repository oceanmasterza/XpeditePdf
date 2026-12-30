# Only tests.frozen_sticky supplies this generated PDF, private profile and Reader.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$SourceSHA256,
      [switch]$Drawing)
$ErrorActionPreference = 'Stop'
$folder = (Get-Location).ProviderPath
$run = Split-Path -Parent $folder
$base = Join-Path (Split-Path -Parent $PSScriptRoot) 'build\sticky-ui'
$Fixture = 'Report.pdf'
$source = Join-Path $folder $Fixture
$copy = Join-Path $folder 'Noted.pdf'
$journal = Join-Path $folder 'PDFToRuleThemAll\Recovery'
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:TEMP -or
    (Split-Path -Leaf $folder) -cne 'profile' -or (Split-Path -Parent $run) -ne $base -or
    (Split-Path -Leaf $run) -cnotmatch '^run-[a-z0-9_]{8}$' -or
    [IO.Path]::GetFileName($Executable) -cne 'Reader.exe' -or
    -not $env:STICKY_COMMENT -or -not [IO.File]::Exists($source) -or (Test-Path -LiteralPath $copy)) {
    throw 'Unexpected Reader, profile, fixture or destination'
}
$hash = [Security.Cryptography.SHA256]::Create()
try {
    $stream = [IO.File]::OpenRead($source)
    try {
        $actual = [BitConverter]::ToString($hash.ComputeHash($stream)).Replace('-', '')
    } finally { $stream.Dispose() }
} finally { $hash.Dispose() }
if ($actual -ne $SourceSHA256) {
    throw 'Wrong note fixture'
}
. (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')
. (Join-Path $PSScriptRoot 'frozen_pages_helpers.ps1')
$title = "$Fixture $([char]0x2014) XpeditePdf Reader"
$pattern = [System.Windows.Automation.ValuePattern]::Pattern
$invoke = [System.Windows.Automation.InvokePattern]::Pattern

function Get-NoteButton($Dialog, [string]$Name) {
    # Both the main window and modal have Add note and Close controls.
    $named = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::NameProperty, $Name)
    $kind = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::Button)
    $buttons = $Dialog.FindAll($descendants, [System.Windows.Automation.AndCondition]::new($named,$kind))
    if ($target.HasExited -or $buttons.Count -ne 1 -or $buttons[0].Current.ProcessId -ne $TestProcessId) {
        throw "No unique owned $Name button"
    }
    return $buttons[0]
}

function Confirm-NotePosition([int]$Top) {
    $null = Wait-SuiteElement "Left 155.0 pt   $([char]0x00B7)   Top $Top.0 pt" -Seconds 6
}

$null = Wait-SuiteElement $title
$null = Wait-SuiteElement 'Original preserved'
Confirm-SuitePage '1'
Invoke-SuiteButton 'Next page   PgDown'
$null = Wait-SuiteElement 'Previous page   PgUp'
Confirm-SuitePage '2'
Invoke-SuiteButton 'Fit page   Ctrl+0'
if ($Drawing) {
    Invoke-SuiteButton 'Draw freehand   Ctrl+Alt+D'
    $null = Wait-SuiteElement 'Draw on page 2'
    $field = Wait-SuiteElement 'Drawing comment' -Edit
    $dialog = Get-FormDialogWindow $field 'Draw freehand'
    $go = Get-NoteButton $dialog 'Add drawing'
    $value = $field.GetCurrentPattern($pattern)
    if ($go.Current.IsEnabled -or $value.Current.Value -cne '' -or $value.Current.IsReadOnly) {
        throw 'An empty drawing must be disabled'
    }
    $null = Wait-SuiteElement '0 strokes'
    $keys = @(32) + (@(38) * 6) + @(32) + (@(39) * 10) + @(32) + (@(40) * 6) + @(32)
    foreach ($key in $keys) {
        if ($target.HasExited -or $dialog.Current.ProcessId -ne $TestProcessId -or
            -not [ManagementDialog]::MenuKey($dialog.Current.NativeWindowHandle,$TestProcessId,$key)) {
            throw 'Lost the owned drawing window'
        }
        Start-Sleep -Milliseconds 45
    }
    $null = Wait-SuiteElement '2 strokes'
    Invoke-SuiteButton 'Undo stroke'
    $null = Wait-SuiteElement '1 stroke'
    Invoke-SuiteButton 'Redo stroke'
    $null = Wait-SuiteElement '2 strokes'
    $value.SetValue($env:STICKY_COMMENT)
    if ($value.Current.Value -cne $env:STICKY_COMMENT -or -not $go.Current.IsEnabled -or
        $target.HasExited -or $go.Current.ProcessId -ne $TestProcessId) {
        throw 'Drawing content changed or acceptance unavailable'
    }
    $mark = 'Drawing'
} else {
    $mark = 'Note'
    Invoke-SuiteButton 'Add sticky note   Ctrl+Alt+M'
    $null = Wait-SuiteElement 'Sticky note on page 2'
    $field = Wait-SuiteElement 'Comment' -Edit
    $dialog = Get-FormDialogWindow $field 'Add sticky note'
    $go = Get-NoteButton $dialog 'Add note'
    $value = $field.GetCurrentPattern($pattern)
    if ($go.Current.IsEnabled -or $value.Current.Value -cne '' -or $value.Current.IsReadOnly) {
        throw 'Empty comment accepted or unavailable'
    }
    Confirm-NotePosition 381
    # Send Up only to this confirmed modal. No foreground input or clipboard.
    for ($top=380; $top -ge 376; $top--) {
        if ($target.HasExited -or $dialog.Current.ProcessId -ne $TestProcessId -or
            -not [ManagementDialog]::MenuKey($dialog.Current.NativeWindowHandle,$TestProcessId,38)) {
            throw 'Lost the owned note window during placement'
        }
        Confirm-NotePosition $top
    }
    $value.SetValue('   ')
    $null = Wait-SuiteElement 'Enter a comment or clear the field.'
    if ($go.Current.IsEnabled) { throw 'Whitespace enabled Add note' }
    $value.SetValue($env:STICKY_COMMENT)
    $null = Wait-SuiteElement 'Use Save copy to keep your note.'
    if ($value.Current.Value -cne $env:STICKY_COMMENT -or -not $go.Current.IsEnabled -or
        $target.HasExited -or $go.Current.ProcessId -ne $TestProcessId) {
        throw 'Note content changed or acceptance unavailable'
    }
}
$go.GetCurrentPattern($invoke).Invoke()
$null = Wait-SuiteElement "* $title"
$null = Wait-SuiteElement 'Unsaved changes'
$null = Wait-SuiteElement 'Undo   Ctrl+Z'
Confirm-SuitePage '2'
if ([IO.Directory]::GetFiles($journal,'*.dpapi').Length -ne 1 -or (Test-Path -LiteralPath $copy)) {
    throw 'Expected only one protected checkpoint before saving'
}

Invoke-SuiteButton 'Comments'
$null = Wait-SuiteElement 'Comments on page 2'
$null = Wait-SuiteElement '1 mark'
$null = Wait-SuiteElement 'Marks on this page'
$null = Wait-SuiteElement "1. $mark   $([char]0x00B7)   Editable this session"
$field = Wait-SuiteElement 'Comment' -Edit
$dialog = Get-FormDialogWindow $field 'Page comments'
$review = $field.GetCurrentPattern($pattern)
if ($review.Current.Value -cne $env:STICKY_COMMENT -or $review.Current.IsReadOnly) {
    throw 'Note unavailable or changed during review'
}
$close = Get-NoteButton $dialog 'Close'
$close.GetCurrentPattern($invoke).Invoke()
Invoke-SuiteButton 'Save a new PDF   Ctrl+Shift+S'
Confirm-EditPicker $copy
$null = Wait-SuiteElement $title
$null = Wait-SuiteElement 'Original preserved'
Confirm-SuitePage '2'
if (-not [IO.File]::Exists($copy) -or [IO.Directory]::GetFileSystemEntries($journal).Length) {
    throw 'Missing saved copy or recovery residue'
}
$clock = [Diagnostics.Stopwatch]::StartNew()
do {
    if ($target.HasExited -or $clock.Elapsed.TotalSeconds -gt 8) { throw 'Cannot identify clean Reader' }
    if ([ManagementDialog]::CloseClean($TestProcessId,$title)) { break }
    Start-Sleep -Milliseconds 130
} while ($true)
if (-not $target.WaitForExit(12000)) { throw 'Reader did not exit' }
if ($Drawing) {
    Write-Output 'Confirmed drawing with separate strokes, undo, redo, review, Save copy and clean exit'
} else {
    Write-Output 'Confirmed sticky note on page 2, required comment, review, Save copy and clean exit'
}
