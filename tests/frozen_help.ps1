param(
    [Parameter(Mandatory)][int]$TestProcessId,
    [Parameter(Mandatory)][long]$StartMillis,
    [Parameter(Mandatory)][string]$Executable,
    [Parameter(Mandatory)][long]$GuideHandle
)
$ErrorActionPreference = 'Stop'
if ($env:ASTRA_CHECK_DESKTOP -notmatch '^AstraCheck[0-9a-f]{32}$') { throw 'Private desktop required' }
. "$PSScriptRoot/frozen_edit_helpers.ps1"
$field = Wait-SuiteElement 'Search offline help' -Edit -Seconds 8
$guide = Get-FormDialogWindow $field 'XpeditePdf offline help'
if ($guide.Current.NativeWindowHandle -ne $GuideHandle) { throw 'Unexpected help window' }
$value = $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
$value.SetValue('no-such-topic-9e57c8')
Invoke-SuiteButton 'Find next'
$null = Wait-SuiteElement 'No match in offline help.' -Seconds 5
$value.SetValue('Press F1')
Invoke-SuiteButton 'Find next'
$missing = [System.Windows.Automation.PropertyCondition]::new(
    [System.Windows.Automation.AutomationElement]::NameProperty, 'No match in offline help.')
for ($attempt = 0; $attempt -lt 50; $attempt++) {
    if ($target.HasExited -or -not $field.Current.IsEnabled) { throw 'Lost guide' }
    if ($null -eq $guide.FindFirst($descendants, $missing)) {
        $field.SetFocus()
        $timer = [Diagnostics.Stopwatch]::StartNew()
        while (-not $field.Current.HasKeyboardFocus) {
            if ($target.HasExited -or $timer.ElapsedMilliseconds -ge 4000) {
                throw 'The guide search field did not receive focus'
            }
            Start-Sleep -Milliseconds 50
        }
        Write-Output 'Verified missing and known help text'
        exit 0
    }
    Start-Sleep -Milliseconds 80
}
throw 'Known help text missing'
