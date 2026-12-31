# Run only through tests.frozen_commands in its generated, isolated Reader profile.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$SourceDigest,
      [Parameter(Mandatory)][ValidateSet('rotate','undo','follow')][string]$Phase,
      [long]$PreviousWindow=0,
      [switch]$PageLinks)
$ErrorActionPreference = 'Stop'
$folder = (Get-Location).ProviderPath
$run = Split-Path -Parent $folder
$base = Join-Path (Split-Path -Parent $PSScriptRoot) 'build\commands-ui'
$Fixture = 'Station register.pdf'
$source = Join-Path $folder $Fixture
$journal = Join-Path $folder 'PDFToRuleThemAll\Recovery'
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:APPDATA -or
    $folder -ne $env:TEMP -or $folder -ne $env:TMP -or
    (Split-Path -Leaf $folder) -cne 'profile' -or (Split-Path -Parent $run) -ne $base -or
    (Split-Path -Leaf $run) -cnotmatch '^run-[a-z0-9_]{8}$' -or
    [IO.Path]::GetFileName($Executable) -cne 'Reader.exe' -or -not [IO.File]::Exists($source) -or
    ($Phase -eq 'undo') -ne ($PreviousWindow -gt 0)) {
    throw 'Unexpected palette test profile, Reader or fixture'
}
$sha = [Security.Cryptography.SHA256]::Create()
try {
    $inputFile = [IO.File]::OpenRead($source)
    try {
        if ([BitConverter]::ToString($sha.ComputeHash($inputFile)).Replace('-','') -ne $SourceDigest) {
            throw 'Wrong command fixture'
        }
    } finally { $inputFile.Dispose() }
} finally { $sha.Dispose() }
. (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')
$readerTitle = "$Fixture $([char]0x2014) XpeditePdf Reader"
$editorTitle = "$Fixture $([char]0x2014) XpeditePdf Editor"
$caption = 'Command palette'
$invoke = [System.Windows.Automation.InvokePattern]::Pattern

function Get-CommandWindow([string]$Title) {
    # Process.MainWindowHandle can identify an untitled helper on the isolated desktop.
    $owner = Wait-SuiteElement $Title
    $target.Refresh()
    if ($target.HasExited -or $target.Path -ne $Executable -or
        $owner.Current.ProcessId -ne $TestProcessId -or $owner.Current.Name -cne $Title -or
        $owner.Current.ControlType -ne [System.Windows.Automation.ControlType]::Window -or
        -not $owner.Current.NativeWindowHandle) { throw 'Wrong Reader window' }
    return $owner
}

function Confirm-CommandState([string]$Title, [string]$Page, [switch]$Dirty) {
    $null = Wait-SuiteElement $Title
    $state = if ($Dirty) { 'Unsaved changes' } else { 'Original preserved' }
    $null = Wait-SuiteElement $state
    $null = Wait-SuiteElement 'Continuous scrolling   Ctrl+2'
    Confirm-SuitePage $Page
    if ((Get-CommandWindow $Title).Current.NativeWindowHandle -ne $window.ToInt64()) {
        throw 'Lost the original Reader window'
    }
    if (-not $Dirty -and [IO.Directory]::Exists($journal) -and
        [IO.Directory]::GetFileSystemEntries($journal).Length) { throw 'Unexpected journal data' }
}

function Get-PaletteButton($Dialog, [string]$Name) {
    # Both the modal and the main window can expose a Cancel control.
    $byName = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::NameProperty, $Name)
    $buttons = $Dialog.FindAll($descendants, $byName)
    if ($target.HasExited -or $buttons.Count -ne 1 -or
        $buttons[0].Current.ProcessId -ne $TestProcessId -or
        $buttons[0].Current.ControlType -ne [System.Windows.Automation.ControlType]::Button) {
        throw "Missing or ambiguous $Name in the owned palette"
    }
    return $buttons[0]
}

function Invoke-Palette([string]$Area, [string]$Name, [string]$Detail, [switch]$Unavailable) {
    # Invoke the actual palette entry without sending global keyboard input.
    Invoke-SuiteButton 'Tabs and windows'
    Invoke-SuiteButton "Find command$([char]0x2026)$( [char]9 )Ctrl+K"
    $field = Wait-SuiteElement 'Find a command' -Edit
    $dialog = Get-FormDialogWindow $field $caption
    $table = Wait-SuiteElement 'Commands'
    $owner = Get-FormDialogWindow $table $caption
    if ($target.HasExited -or $dialog.Current.NativeWindowHandle -ne $owner.Current.NativeWindowHandle) {
        throw 'Query field and result table do not belong to the same palette'
    }
    $query = $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    $grid = $table.GetCurrentPattern([System.Windows.Automation.GridPattern]::Pattern)
    if ($query.Current.IsReadOnly -or $query.Current.Value -cne '' -or
        $grid.Current.ColumnCount -ne 3 -or $grid.Current.RowCount -lt 4) {
        throw 'Expected a fresh, searchable command list'
    }
    $query.SetValue($Name)
    # "Rotate clockwise" can also match "Rotate anticlockwise". Require the
    # exact command at the top, then verify its dispatch independently.
    $watch = [Diagnostics.Stopwatch]::StartNew()
    do {
        if ($target.HasExited) { throw 'Reader exited during command search' }
        if ($query.Current.Value -ceq $Name -and $grid.Current.RowCount -gt 0) {
            $cells = foreach ($column in 0..2) {
                $cell = $grid.GetItem(0,$column)
                if ($null -eq $cell -or $cell.Current.ProcessId -ne $TestProcessId) {
                    throw 'Lost a result cell in the owned palette'
                }
                [string]$cell.Current.Name
            }
            $execute = Get-PaletteButton $dialog 'Run command'
            if ($cells[0] -ceq $Area -and $cells[1] -ceq $Name -and
                (!$Detail -or $cells[2] -ceq $Detail) -and
                $execute.Current.IsEnabled -ne $Unavailable.IsPresent) { break }
        }
        if ($watch.Elapsed.TotalSeconds -ge 5) { throw "Incorrect first row or availability for $Name" }
        Start-Sleep -Milliseconds 60
    } while ($true)
    $action = if ($Unavailable) { Get-PaletteButton $dialog 'Cancel' } else { $execute }
    if ($target.HasExited -or $action.Current.ProcessId -ne $TestProcessId -or
        -not $action.Current.IsEnabled -or $dialog.Current.Name -cne $caption) {
        throw 'Lost the active command palette'
    }
    $action.GetCurrentPattern($invoke).Invoke()
    Write-Output "Verified $Area / $Name / $Detail, disabled=$($Unavailable.IsPresent)"
}

function Test-PageNavigation([string]$Title, [string]$Destination='2') {
    Invoke-Palette 'Tabs' "Links on this page$([char]0x2026)" 'Ctrl+Shift+K'
    $list = Wait-SuiteElement 'Internal links in page order'
    $picker = Get-FormDialogWindow $list 'Links on page 1'
    $go = Get-PaletteButton $picker 'Go to page'
    $go.GetCurrentPattern($invoke).Invoke()
    $null = Wait-SuiteElement 'Previous page   PgUp'
    Confirm-CommandState $Title $Destination
    Invoke-Palette 'Tabs' 'Back to previous view' 'Alt+Left'
    $null = Wait-SuiteElement 'Restored the saved reading position.'
    Confirm-CommandState $Title '1'
    Invoke-Palette 'Tabs' 'Forward to next view' 'Alt+Right'
    $null = Wait-SuiteElement 'Previous page   PgUp'
    Confirm-CommandState $Title $Destination
}

$entry = if ($Phase -eq 'undo') { "* $editorTitle" } else { $readerTitle }
$rootWindow = Get-CommandWindow $entry
$window = [IntPtr]$rootWindow.Current.NativeWindowHandle
if ($PreviousWindow -and $PreviousWindow -ne $window.ToInt64()) { throw 'Wrong Reader window' }

if ($Phase -eq 'rotate') {
    Confirm-CommandState $readerTitle '1'
    Invoke-Palette 'Editor' 'Rotate clockwise' 'Switch to Editor' -Unavailable
    Confirm-CommandState $readerTitle '1'
    if ($PageLinks) {
        Test-PageNavigation $readerTitle
    } else {
        Invoke-Palette 'Reader' 'Next page' 'PgDown'
    }
    $null = Wait-SuiteElement 'Previous page   PgUp'
    Confirm-CommandState $readerTitle '2'
    Invoke-Palette 'File' 'Switch to Editor' ''
    $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
    Confirm-CommandState $editorTitle '2'
    if ($PageLinks) {
        Invoke-SuiteButton 'Previous page   PgUp'
        $timer = [Diagnostics.Stopwatch]::StartNew()
        do {
            $field = Wait-SuiteElement 'Page number' -Edit
            if ($field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value -eq '1') { break }
            Start-Sleep -Milliseconds 60
        } while ($timer.Elapsed.TotalSeconds -lt 5)
        Confirm-CommandState $editorTitle '1'
        Test-PageNavigation $editorTitle
    }
    Invoke-Palette 'Editor' 'Rotate clockwise' 'Ctrl+R'
    $null = Wait-SuiteElement 'Undo   Ctrl+Z'
    Confirm-CommandState "* $editorTitle" '2' -Dirty
    if ([IO.Directory]::GetFiles($journal,'*.dpapi').Length -ne 1) {
        throw 'Expected one protected checkpoint'
    }
} elseif ($Phase -eq 'follow') {
    Confirm-CommandState $readerTitle '1'
    Test-PageNavigation $readerTitle '3'
} else {
    Confirm-CommandState "* $editorTitle" '2' -Dirty
    Invoke-Palette 'Reader' 'Undo' 'Ctrl+Z'
    $null = Wait-SuiteElement 'Redo   Ctrl+Y'
    Confirm-CommandState $editorTitle '2'
    Invoke-Palette 'Reader' 'Undo' 'Nothing to undo' -Unavailable
    Confirm-CommandState $editorTitle '2'
}
if ($Phase -ne 'rotate') {
    $closeTitle = if ($Phase -eq 'follow') { $readerTitle } else { $editorTitle }
    # Invoking Cancel through UIA can return while Qt still has the owner
    # disabled. Child controls can already report their own enabled state.
    $watch = [Diagnostics.Stopwatch]::StartNew()
    $blocked = 0
    do {
        $owner = Get-CommandWindow $closeTitle
        if ($owner.Current.NativeWindowHandle -ne $window.ToInt64()) {
            throw 'Lost the Reader window after cancelling the palette'
        }
        if ($owner.Current.IsEnabled) {
            $owner.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern).Close()
            break
        }
        $blocked++
        if ($watch.Elapsed.TotalSeconds -gt 4) { throw 'Reader still disabled after Cancel' }
        Start-Sleep -Milliseconds 40
    } while ($true)
    Write-Output "Close accepted after $blocked declined attempts"
    if (-not $target.WaitForExit(12000)) { throw 'Reader did not exit after close' }
}
Write-Output "Confirmed $Phase palette handle=$($window.ToInt64())"
