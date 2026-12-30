# Only tests.frozen_speech's own Reader and two-page text-free sample.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidateSet('open','close','exit')][string]$Phase)
$ErrorActionPreference = 'Stop'
$folder = (Get-Location).ProviderPath
$run = Split-Path -Parent $folder
$base = Join-Path (Split-Path -Parent $PSScriptRoot) 'build\speech-ui'
$Fixture = 'Shapes.pdf'
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:TEMP -or
    [IO.Path]::GetFileName($folder) -cne 'profile' -or
    (Split-Path -Parent $run) -ne $base -or (Split-Path -Leaf $run) -notmatch '^run-[a-z0-9_]{8}$' -or
    [IO.Path]::GetFileName($Executable) -cne 'Reader.exe' -or
    -not [IO.File]::Exists((Join-Path $folder $Fixture))) {
    throw 'Unexpected speech inspection profile, Reader or fixture'
}
. (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')
$title = "$Fixture $([char]0x2014) XpeditePdf Reader"
$valuePattern = [System.Windows.Automation.ValuePattern]::Pattern

function Confirm-NoJournal {
    $recovery = Join-Path $folder 'PDFToRuleThemAll\Recovery'
    if ([IO.Directory]::Exists($recovery) -and [IO.Directory]::GetFileSystemEntries($recovery).Length) {
        throw 'Speech inspection created a journal or lease'
    }
}

function Confirm-Original {
    $null = Wait-SuiteElement $title
    $null = Wait-SuiteElement 'Original preserved'
    $null = Wait-SuiteElement 'Read aloud   Ctrl+Shift+L'
    Confirm-SuitePage '1'
}

function Get-SpeechControl([string]$Name, $Kind) {
    # Include disabled controls. Captions have the same names as their combo boxes.
    $nameFilter = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::NameProperty, $Name)
    $kindFilter = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty, $Kind)
    $controls = $dialog.FindAll($descendants,
        [System.Windows.Automation.AndCondition]::new($nameFilter, $kindFilter))
    if ($target.HasExited -or $controls.Count -ne 1 -or
        $controls[0].Current.ProcessId -ne $TestProcessId -or $controls[0].Current.Name -cne $Name) {
        throw "Missing or ambiguous control $Name"
    }
    return $controls[0]
}

function Confirm-Idle {
    if ($target.HasExited -or $pause.Current.IsEnabled -or $stop.Current.IsEnabled -or
        $pause.Current.Name -cne 'Pause' -or -not $close.Current.IsEnabled -or
        -not $passage.Current.IsReadOnly -or $passage.Current.Value -cne '') {
        throw 'Unexpected reading state or nonempty passage'
    }
}

Confirm-NoJournal
if ($Phase -eq 'open') {
    Confirm-Original
    Invoke-SuiteButton 'Read aloud   Ctrl+Shift+L'
}
if ($Phase -ne 'exit') {
    $preview = Wait-SuiteElement 'Current passage'
    $dialog = Get-FormDialogWindow $preview 'Read aloud'
    $passage = $preview.GetCurrentPattern($valuePattern)
    $button = [System.Windows.Automation.ControlType]::Button
    $pause = Get-SpeechControl 'Pause' $button
    $stop = Get-SpeechControl 'Stop' $button
    $close = Get-SpeechControl 'Close' $button
    Confirm-Idle
}
if ($Phase -eq 'open') {
    $null = Wait-SuiteElement "Offline   $([char]0x00B7)   Windows voices"
    $null = Wait-SuiteElement 'Reading status'
    $combo = [System.Windows.Automation.ControlType]::ComboBox
    $scope = Get-SpeechControl 'Read' $combo
    $voice = Get-SpeechControl 'Voice' $combo
    $speed = Get-SpeechControl 'Speed' $combo
    $play = Get-SpeechControl 'Play' $button
    $watch = [Diagnostics.Stopwatch]::StartNew()
    while (-not $play.Current.IsEnabled -and $watch.Elapsed.TotalSeconds -lt 11) {
        Confirm-Idle
        Start-Sleep -Milliseconds 100
    }
    Start-Sleep -Milliseconds 200
    Confirm-Idle
    if ($scope.GetCurrentPattern($valuePattern).Current.Value -cne 'Current page (1)' -or
        $speed.GetCurrentPattern($valuePattern).Current.Value -cne 'Normal') {
        throw 'Unexpected initial reading scope or speed'
    }
    $profileName = 'Unavailable'
    if ($play.Current.IsEnabled) {
        if (-not $scope.Current.IsEnabled -or -not $voice.Current.IsEnabled -or
            -not $speed.Current.IsEnabled) { throw 'Incomplete reading controls' }
        $profileName = 'Unknown'
        $selected = $voice.GetCurrentPattern($valuePattern).Current.Value
        foreach ($member in 'David','Zira') {
            if ($selected -ceq "$member  $([char]0x00B7)  en-US") {
                $profileName = $member
            }
        }
    }
    Write-Output "Voice profile $profileName"
} elseif ($Phase -eq 'close') {
    # Never send keyboard events or use a global lookup for a Close button.
    if ($target.HasExited -or $close.Current.ProcessId -ne $TestProcessId -or
        $close.Current.Name -cne 'Close') { throw 'Lost the owned Close control' }
    $close.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    Confirm-Original
} else {
    Confirm-Original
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
Confirm-NoJournal
Write-Output "Confirmed $Phase"
