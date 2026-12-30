# Only tests.frozen_password's generated fixture, in its own Reader and profile.
# Exit stages identify missing evidence without printing UI or exception contents.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidatePattern('^[0-9a-f]{64}$')][string]$SourceDigest,
      [Parameter(Mandatory)][ValidateSet('cancel','read')][string]$Phase)
$ErrorActionPreference = 'Stop'
$stage = 10
try {
    $folder = (Get-Location).ProviderPath
    $run = Split-Path -Parent $folder
    $base = Join-Path (Split-Path -Parent $PSScriptRoot) 'build\password-ui'
    $Fixture = 'Protected sample.pdf'
    $source = Join-Path $folder $Fixture
    if (-not [Console]::IsInputRedirected) { throw 'Expected private input' }
    $stage = 11
    if ($folder -ne $env:LOCALAPPDATA -or
        $folder -ne $env:APPDATA -or $folder -ne $env:TEMP -or $folder -ne $env:TMP -or
        [IO.Path]::GetFileName($folder) -cne 'profile') { throw 'Unexpected profile' }
    $stage = 12
    if (
        (Split-Path -Parent $run) -ne $base -or (Split-Path -Leaf $run) -notmatch '^run-[a-z0-9_]{8}$' -or
        [IO.Path]::GetFileName($Executable) -cne 'Reader.exe' -or
        -not [IO.File]::Exists($source)) { throw 'Unexpected file' }
    $stage = 13
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $file = [IO.File]::OpenRead($source)
        try {
            if ([BitConverter]::ToString($sha.ComputeHash($file)).Replace('-','') -ne $SourceDigest) {
                throw 'Unexpected fixture'
            }
        } finally { $file.Dispose() }
    } finally { $sha.Dispose() }
    $stage = 14
    . (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')
    $stage = 15
    $button = [System.Windows.Automation.ControlType]::Button
    $edit = [System.Windows.Automation.ControlType]::Edit
    $invoke = [System.Windows.Automation.InvokePattern]::Pattern
    $value = [System.Windows.Automation.ValuePattern]::Pattern

    function Get-OnlyControl($Owner, [string]$Name, $Kind) {
        $filter = [System.Windows.Automation.PropertyCondition]::new(
            [System.Windows.Automation.AutomationElement]::NameProperty, $Name)
        if ($null -ne $Kind) {
            $type = [System.Windows.Automation.PropertyCondition]::new(
                [System.Windows.Automation.AutomationElement]::ControlTypeProperty, $Kind)
            $filter = [System.Windows.Automation.AndCondition]::new($filter, $type)
        }
        $elements = $Owner.FindAll($descendants, $filter)
        if ($target.HasExited -or $Owner.Current.ProcessId -ne $TestProcessId -or
            $elements.Count -ne 1 -or $elements[0].Current.ProcessId -ne $TestProcessId -or
            $elements[0].Current.Name -cne $Name) { throw 'Missing or ambiguous control' }
        return $elements[0]
    }

    function Confirm-PrivateState {
        $recovery = Join-Path $folder 'PDFToRuleThemAll\Recovery'
        if ([IO.Directory]::Exists($recovery) -and [IO.Directory]::GetFileSystemEntries($recovery).Length) {
            throw 'Unexpected recovery data'
        }
    }

    $stage = 20
    $field = Wait-SuiteElement 'Password' -Edit
    $dialog = Get-FormDialogWindow $field 'Open protected PDF'
    $null = Get-OnlyControl $dialog $Fixture
    $null = Get-OnlyControl $dialog $source
    $field = Get-OnlyControl $dialog 'Password' $edit
    $open = Get-OnlyControl $dialog 'Open' $button
    $cancel = Get-OnlyControl $dialog 'Cancel' $button
    if (-not $field.Current.IsPassword -or -not $field.Current.IsEnabled -or
        $field.Current.IsOffscreen -or $open.Current.IsEnabled -or -not $cancel.Current.IsEnabled) {
        throw 'Expected a fresh protected edit'
    }
    Confirm-PrivateState
    if ($Phase -eq 'cancel') {
        $stage = 30
        if ($target.HasExited -or $cancel.Current.ProcessId -ne $TestProcessId) { throw 'Lost Cancel' }
        $cancel.GetCurrentPattern($invoke).Invoke()
        $null = Wait-SuiteElement 'Opening cancelled.'
        $null = Wait-SuiteElement 'Open or create a PDF'
        $title = 'XpeditePdf Reader'
    } else {
        $stage = 40
        # Never request the value, type into the foreground window or use the clipboard.
        $pattern = $field.GetCurrentPattern($value)
        if ($target.HasExited -or $field.Current.ProcessId -ne $TestProcessId -or
            -not $field.Current.IsPassword -or $pattern.Current.IsReadOnly) { throw 'Lost input' }
        try {
            $entry = [Console]::In.ReadToEnd()
            if (-not [regex]::IsMatch($entry, '\A [a-f0-9]{32} \z')) { throw 'Invalid private input' }
            $pattern.SetValue($entry)
        } finally {
            $entry = $null
        }
        $stage = 50
        $watch = [Diagnostics.Stopwatch]::StartNew()
        while (-not $open.Current.IsEnabled -and $watch.Elapsed.TotalSeconds -lt 5) {
            Start-Sleep -Milliseconds 75
        }
        if ($target.HasExited -or $open.Current.ProcessId -ne $TestProcessId -or
            -not $field.Current.IsPassword -or -not $open.Current.IsEnabled) { throw 'Lost Open' }
        $open.GetCurrentPattern($invoke).Invoke()
        $stage = 60
        $title = "$Fixture $([char]0x2014) XpeditePdf Reader"
        $reader = Wait-SuiteElement $title
        $null = Wait-SuiteElement 'Read only'
        $null = Wait-SuiteElement 'Protected PDF. Only reading is available.'
        $null = Confirm-SuitePage '1'
        foreach ($action in 'Edit','Save a new PDF   Ctrl+Shift+S','Print preview   Ctrl+P') {
            if ((Get-OnlyControl $reader $action $button).Current.IsEnabled) {
                throw 'Restricted action enabled'
            }
        }
        $stage = 70
        $null = Invoke-SuiteButton 'Find text   Ctrl+F'
        $search = Wait-SuiteElement 'Search document' -Edit
        if ($target.HasExited -or $search.Current.IsPassword) { throw 'Unexpected search control' }
        $search.GetCurrentPattern($value).SetValue('Horizon')
        $null = Invoke-SuiteButton 'Next'
        $null = Wait-SuiteElement '1 match on page 2. Enter moves to the next matching page.'
        $null = Confirm-SuitePage '2'
        if ((Get-OnlyControl $reader 'Select match' $button).Current.IsEnabled) {
            throw 'Protected selection enabled'
        }
        $null = Wait-SuiteElement 'Read only'
    }
    $stage = 80
    Confirm-PrivateState
    $watch = [Diagnostics.Stopwatch]::StartNew()
    do {
        if ($target.HasExited) { throw 'Unexpected exit' }
        $target.Refresh()
        if ($target.MainWindowTitle -ceq $title -and $target.CloseMainWindow()) { break }
        if ($watch.Elapsed.TotalSeconds -ge 8) { throw 'No clean Reader window' }
        Start-Sleep -Milliseconds 100
    } while ($true)
    if (-not $target.WaitForExit(12000)) { throw 'Reader remained open' }
    Confirm-PrivateState
    Write-Output 'Verified'
} catch {
    exit $stage
}
