# Only tests.frozen_word --reject-hidden or --reject-spot invokes this rejection proof.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$SourceSHA256,
      [switch]$Spot)
$ErrorActionPreference = 'Stop'
# The private test environment omits the optional Get-FileHash module.
function Get-FixtureDigest([string]$Path) {
    $algorithm = [Security.Cryptography.SHA256]::Create()
    try {
        $file = [IO.File]::OpenRead($Path)
        try { return [BitConverter]::ToString($algorithm.ComputeHash($file)).Replace('-','') }
        finally { $file.Dispose() }
    } finally { $algorithm.Dispose() }
}
$folder = (Get-Location).ProviderPath
$run = Split-Path -Parent $folder
$base = Join-Path (Split-Path -Parent $PSScriptRoot) 'build'
$Fixture = 'Packet.pdf'
$source = Join-Path $folder $Fixture
$destination = Join-Path $folder 'Rejected.docx'
$journal = Join-Path $folder 'PDFToRuleThemAll\Recovery'
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:TEMP -or
    (Split-Path -Leaf $folder) -cne 'profile' -or (Split-Path -Parent $run) -ne $base -or
    (Split-Path -Leaf $run) -cnotmatch '^word-hidden-ui-[a-z0-9_]{8}$' -or
    [IO.Path]::GetFileName($Executable) -cne 'Editor.exe' -or
    -not [IO.File]::Exists($source) -or (Test-Path -LiteralPath $destination) -or
    (Get-FixtureDigest $source) -ne $SourceSHA256) {
    throw 'Unexpected Editor, profile, fixture or destination'
}
. (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')
$title = "$Fixture $([char]0x2014) XpeditePdf Editor"

# A Qt non-editable combo exposes a read-only UIA value. Post Down only to
# this owned Export dialog and verify the resulting value after each key.
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class WordFormat {
    [DllImport("user32")] static extern uint GetWindowThreadProcessId(IntPtr h,out int pid);
    [DllImport("user32")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32")] static extern bool IsWindowEnabled(IntPtr h);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr h,StringBuilder b,int n);
    [DllImport("user32")] static extern bool PostMessage(IntPtr h,uint msg,IntPtr w,IntPtr l);
    public static void Next(IntPtr h,int pid) {
        int owner; GetWindowThreadProcessId(h,out owner);
        var caption = new StringBuilder(50);
        if (owner!=pid || !IsWindowVisible(h) || !IsWindowEnabled(h) ||
            GetWindowText(h,caption,caption.Capacity)==0 || caption.ToString()!="Export" ||
            !PostMessage(h,256,(IntPtr)40,(IntPtr)1) || !PostMessage(h,257,(IntPtr)40,(IntPtr)1))
            throw new Exception("Lost the owned Export dialog");
    }
}
"@

$null = Wait-SuiteElement $title
$null = Wait-SuiteElement 'Original preserved'
$null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
Confirm-SuitePage '1'
Invoke-SuiteButton 'Export'
. (Join-Path $PSScriptRoot 'frozen_export_label.ps1')
$label = $exportLabel
$dialog = Get-FormDialogWindow (Wait-SuiteElement $label) 'Export'
$kind = [System.Windows.Automation.PropertyCondition]::new(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::ComboBox)
$combos = $dialog.FindAll($descendants, $kind)
if ($combos.Count -ne 1 -or $combos[0].Current.ProcessId -ne $TestProcessId) {
    throw 'Expected one Export format selector'
}
$combo = $combos[0]
$value = $combo.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
if ($value.Current.Value -cne 'PDF') { throw 'Unexpected initial format' }
$combo.SetFocus()
foreach ($choice in @('PNG','JPEG','TIFF','TXT','JSON','DOCX')) {
    if ($target.HasExited) { throw 'Unexpected exit while selecting DOCX' }
    [WordFormat]::Next($dialog.Current.NativeWindowHandle,$TestProcessId)
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while ($value.Current.Value -cne $choice) {
        if ($target.HasExited -or $clock.Elapsed.TotalSeconds -gt 3) { throw "Cannot select $choice" }
        Start-Sleep -Milliseconds 80
    }
}
Invoke-SuiteButton 'OK'
$null = Wait-SuiteElement 'Export to Word'
$null = Wait-SuiteElement 'Review before sharing.'
$null = Wait-SuiteElement '1 page selected'
Invoke-SuiteButton "Choose file$([char]0x2026)"
$picker = Wait-SuiteElement 'Choose a new filename'
$clock = [Diagnostics.Stopwatch]::StartNew()
do {
    if ($target.HasExited) { throw 'Unexpected exit in the picker' }
    # Explorer can hide the proposed extension. The absolute output path
    # is fixed and the shared helper rechecks the picker PID and vacancy.
    foreach ($proposal in @('Packet - export.docx','Packet - export')) {
        $chosen = [EditPicker]::Choose($picker.Current.NativeWindowHandle,
            $TestProcessId,$proposal,$destination,$false)
        if ($chosen) { break }
    }
    if (-not $chosen) { Start-Sleep -Milliseconds 80 }
} while (-not $chosen -and $clock.Elapsed.TotalSeconds -lt 10)
if (-not $chosen) { throw 'Cannot identify the DOCX destination dialog' }

$null = Wait-SuiteElement 'Document operation failed'
$reason = 'Page 1. A drawing behind the text could hide letters. Only clearly visible text is supported.'
if ($Spot) {
    $reason = 'Page 1. Spot or multichannel ink may hide text. Choose a page with standard colours.'
}
$null = Wait-SuiteElement $reason
Write-Output $reason
Invoke-SuiteButton 'OK'
$null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
$null = Wait-SuiteElement 'Original preserved'
Confirm-SuitePage '1'
if ((Test-Path -LiteralPath $destination) -or
    ([IO.Directory]::Exists($journal) -and [IO.Directory]::GetFileSystemEntries($journal).Length)) {
    throw 'Unexpected output or recovery data'
}
$owner = Wait-SuiteElement $title
if ($target.HasExited -or $owner.Current.ProcessId -ne $TestProcessId -or
    -not $owner.Current.IsEnabled -or $owner.Current.Name -cne $title) {
    throw 'Expected the original clean Editor'
}
$owner.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern).Close()
if (-not $target.WaitForExit(12000)) { throw 'Editor did not close cleanly' }
Write-Output 'Confirmed hidden-digit refusal'
