# Called only by tests.frozen_night for the Reader and fixture it created.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidateSet('day1','night1','restore1','day2','night2','restore2','close')][string]$Phase)
$ErrorActionPreference = 'Stop'
$folder = (Get-Location).ProviderPath
$run = Split-Path -Parent $folder
$base = Join-Path (Split-Path -Parent $PSScriptRoot) 'build\night-ui'
$Fixture = 'Harbour colours.pdf'
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:TEMP -or
    [IO.Path]::GetFileName($folder) -cne 'profile' -or
    (Split-Path -Parent $run) -ne $base -or (Split-Path -Leaf $run) -notmatch '^run-[a-z0-9_]{8}$' -or
    [IO.Path]::GetFileName($Executable) -cne 'Reader.exe' -or
    -not [IO.File]::Exists((Join-Path $folder $Fixture))) {
    throw 'Unexpected night reading profile, Reader or fixture'
}
. (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')
$title = "$Fixture $([char]0x2014) XpeditePdf Reader"
$button = 'Night reading   Ctrl+Shift+I'
$togglePattern = [System.Windows.Automation.TogglePattern]::Pattern

function Confirm-NightState([string]$Expected) {
    $watch = [Diagnostics.Stopwatch]::StartNew()
    do {
        $control = Wait-SuiteElement $button
        if ($target.HasExited -or $control.Current.ProcessId -ne $TestProcessId) {
            throw 'Lost the test Reader'
        }
        $toggle = $control.GetCurrentPattern($togglePattern)
        if ($toggle.Current.ToggleState.ToString() -ceq $Expected) { return $toggle }
        Start-Sleep -Milliseconds 70
    } while ($watch.Elapsed.TotalSeconds -lt 6)
    throw "Expected Night reading $Expected"
}

function Confirm-CleanPage([string]$Page) {
    $null = Wait-SuiteElement 'Continuous scrolling   Ctrl+2'
    $null = Wait-SuiteElement 'Original preserved'
    Confirm-SuitePage $Page
    $target.Refresh()
    if ($target.HasExited -or $target.MainWindowTitle -cne $title -or
        $target.MainWindowHandle -ne $window -or $target.Path -ne $Executable) {
        throw 'Reader window changed'
    }
}

$null = Wait-SuiteElement $title
$null = Wait-SuiteElement 'Original preserved'
$null = Wait-SuiteElement 'Continuous scrolling   Ctrl+2'
$target.Refresh()
$window = $target.MainWindowHandle
if ($target.HasExited -or $target.MainWindowTitle -cne $title -or $window -eq [IntPtr]::Zero) {
    throw 'Missing owned Reader window'
}
$page = if ($Phase.EndsWith('1')) { '1' } else { '2' }
if ($Phase -eq 'day1') {
    Confirm-CleanPage '1'
    $null = Confirm-NightState 'Off'
    Invoke-SuiteButton 'Find text   Ctrl+F'
    Find-SuiteWord 'Beacon' '1 match'
    Invoke-SuiteButton 'Select match'
    $null = Wait-SuiteElement 'Selected word 1 of 1 on page 1.'
} elseif ($Phase -eq 'day2') {
    Confirm-CleanPage '1'
    $null = Confirm-NightState 'Off'
    Invoke-SuiteButton 'Next page   PgDown'
    $null = Wait-SuiteElement 'Previous page   PgUp'
} elseif ($Phase -ne 'close') {
    Confirm-CleanPage $page
    $from = if ($Phase.StartsWith('night')) { 'Off' } else { 'On' }
    $toggle = Confirm-NightState $from
    $toggle.Toggle()
}
$state = if ($Phase.StartsWith('night')) { 'On' } else { 'Off' }
$null = Confirm-NightState $state
Confirm-CleanPage $page
if ($page -eq '1') {
    # Enabled only while a selection exists. Never activate the edit itself.
    $null = Wait-SuiteElement 'Highlight selected text   Ctrl+H'
    $null = Wait-SuiteElement 'Select match'
    Write-Output 'Confirmed the selected word and search hit on page 1'
}
if ($Phase -eq 'close') {
    if (-not $target.CloseMainWindow() -or -not $target.WaitForExit(12000)) {
        throw 'Reader did not close cleanly'
    }
}
Write-Output "Confirmed $Phase handle=$($window.ToInt64())"
