# Called only by tests.frozen_compare for its generated editions and private Reader.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$SourceSHA256,
      [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$SelectedSHA256)
$ErrorActionPreference = 'Stop'
$folder = (Get-Location).ProviderPath
$run = Split-Path -Parent $folder
$base = Join-Path (Split-Path -Parent $PSScriptRoot) 'build\compare-ui'
$Fixture = 'Survey.pdf'
$source = Join-Path $folder $Fixture
$selected = Join-Path $folder 'Revised.pdf'
$journal = Join-Path $folder 'PDFToRuleThemAll\Recovery'
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:APPDATA -or
    $folder -ne $env:TEMP -or $folder -ne $env:TMP -or
    (Split-Path -Leaf $folder) -cne 'profile' -or (Split-Path -Parent $run) -ne $base -or
    (Split-Path -Leaf $run) -cnotmatch '^run-[a-z0-9_]{8}$' -or
    [IO.Path]::GetFileName($Executable) -cne 'Reader.exe' -or $SourceSHA256 -eq $SelectedSHA256) {
    throw 'Unexpected comparison profile, Reader or fixture pair'
}
function Confirm-Fixture([string]$Path, [string]$Digest) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $file = [IO.File]::OpenRead($Path)
        try {
            if ([BitConverter]::ToString($sha.ComputeHash($file)).Replace('-','') -ne $Digest) {
                throw 'Unexpected comparison fixture digest'
            }
        } finally { $file.Dispose() }
    } finally { $sha.Dispose() }
}
Confirm-Fixture $source $SourceSHA256
Confirm-Fixture $selected $SelectedSHA256
. (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')
. (Join-Path $PSScriptRoot 'frozen_pages_helpers.ps1')
$title = "$Fixture $([char]0x2014) XpeditePdf Reader"

# The existing Pages file picker treats all unknown captions as Save As.
# Restrict this one to the native open dialog and the already locked second PDF.
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class ComparisonPicker {
    delegate bool Visit(IntPtr h, IntPtr arg);
    [DllImport("user32")] static extern bool EnumChildWindows(IntPtr h, Visit visit, IntPtr arg);
    [DllImport("user32")] static extern uint GetWindowThreadProcessId(IntPtr h, out int pid);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder b, int size);
    [DllImport("user32")] static extern int GetDlgCtrlID(IntPtr h);
    [DllImport("user32")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32")] static extern bool IsWindowEnabled(IntPtr h);
    [DllImport("user32")] static extern bool IsChild(IntPtr parent, IntPtr h);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern IntPtr SendMessage(IntPtr h,uint msg,IntPtr w,StringBuilder b);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern bool PostMessage(IntPtr h,uint msg,IntPtr w,IntPtr l);
    static string Read(IntPtr h) {
        var b=new StringBuilder(4096);
        SendMessage(h,13,(IntPtr)b.Capacity,b);
        return b.ToString();
    }
    static bool Owned(IntPtr h, int pid, string cls) {
        int p; GetWindowThreadProcessId(h,out p);
        var b=new StringBuilder(100);
        GetClassName(h,b,b.Capacity);
        return p==pid && IsWindowVisible(h) && b.ToString()==cls;
    }
    static bool Picker(IntPtr dlg, int pid) {
        return Owned(dlg,pid,"#32770") && IsWindowEnabled(dlg) && Read(dlg)=="Compare with PDF on disk";
    }
    public static bool Choose(IntPtr dlg, int pid, string path) {
        if(!Picker(dlg,pid) || System.IO.Path.GetFileName(path)!="Revised.pdf" ||
           System.IO.Path.GetFullPath(path)!=path || !System.IO.File.Exists(path)) return false;
        IntPtr input=IntPtr.Zero, open=IntPtr.Zero;
        int fields=0, buttons=0;
        EnumChildWindows(dlg,delegate(IntPtr h,IntPtr arg) {
            if(GetDlgCtrlID(h)==1148 && Owned(h,pid,"Edit")) { input=h; fields++; }
            if(GetDlgCtrlID(h)==1 && Owned(h,pid,"Button")) { open=h; buttons++; }
            return true;
        },IntPtr.Zero);
        if(fields!=1 || buttons!=1 || !IsChild(dlg,input) || !Owned(input,pid,"Edit") ||
           !IsWindowEnabled(input) || !Picker(dlg,pid)) return false;
        string value=Read(input);
        if(value!="" && value!=path) throw new Exception("Unexpected picker contents");
        if(value=="") SendMessage(input,12,IntPtr.Zero,new StringBuilder(path));
        if(!IsWindowEnabled(open)) return false;
        if(!Picker(dlg,pid) || !IsChild(dlg,input) || !Owned(input,pid,"Edit") || Read(input)!=path ||
           !IsChild(dlg,open) || !Owned(open,pid,"Button") || GetDlgCtrlID(open)!=1 ||
           !PostMessage(open,245,IntPtr.Zero,IntPtr.Zero))
            throw new Exception("Could not open the verified test PDF");
        return true;
    }
}
"@

function Get-ChildByName($Owner, [string]$Name) {
    $condition = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::NameProperty, $Name)
    $items = $Owner.FindAll($descendants, $condition)
    if ($target.HasExited -or $items.Count -ne 1 -or $items[0].Current.ProcessId -ne $TestProcessId) {
        throw "Missing or ambiguous $Name in the owned Reader"
    }
    return $items[0]
}

function Confirm-CleanPage([string]$Page) {
    $owner = Wait-SuiteElement $title
    $null = Wait-SuiteElement 'Original preserved'
    $null = Wait-SuiteElement 'Continuous scrolling   Ctrl+2'
    if ($Page -eq '2') { $null = Wait-SuiteElement 'Previous page   PgUp' }
    Confirm-SuitePage $Page
    foreach ($name in @('Undo   Ctrl+Z', 'Redo   Ctrl+Y')) {
        $button = Get-ChildByName $owner $name
        if ($button.Current.IsEnabled) { throw "Unexpected history for $name" }
    }
    if ([IO.Directory]::Exists($journal) -and [IO.Directory]::GetFileSystemEntries($journal).Length) {
        throw 'Comparison created recovery data'
    }
}

function Confirm-ComparisonGrid($Table) {
    $grid = $Table.GetCurrentPattern([System.Windows.Automation.GridPattern]::Pattern)
    $rows = @('2|Appearance', '3|Appearance', '4|Appearance', '5|Appearance',
              '7|Appearance', '8|Appearance', '9|Size or rotation', '10|Size or rotation')
    if ($grid.Current.RowCount -ne $rows.Count -or $grid.Current.ColumnCount -ne 2) {
        throw 'Unexpected comparison dimensions'
    }
    for ($r=0; $r -lt $rows.Count; $r++) {
        $names = foreach ($c in 0..1) {
            $cell = $grid.GetItem($r,$c)
            if ($target.HasExited -or $null -eq $cell -or $cell.Current.ProcessId -ne $TestProcessId) {
                throw 'Missing comparison cell in the owned Reader'
            }
            [string]$cell.Current.Name
        }
        if (($names -join '|') -cne $rows[$r]) { throw "Unexpected comparison row $r" }
    }
    Write-Output "Verified rows $($rows -join ', ')"
}

Confirm-CleanPage '1'
Invoke-SuiteButton 'Tabs and windows'
Invoke-SuiteButton "Compare PDFs$([char]0x2026)"
$picker = Wait-SuiteElement 'Compare with PDF on disk'
$watch = [Diagnostics.Stopwatch]::StartNew()
do {
    if ($target.HasExited -or $picker.Current.ProcessId -ne $TestProcessId) { throw 'Lost picker' }
    if ([ComparisonPicker]::Choose($picker.Current.NativeWindowHandle,$TestProcessId,$selected)) { break }
    if ($watch.Elapsed.TotalSeconds -ge 10) { throw 'Native comparison picker unavailable' }
    Start-Sleep -Milliseconds 100
} while ($true)

$table = Wait-SuiteElement 'Page comparison'
$dialog = Get-FormDialogWindow $table 'Compare PDFs'
# Outlines appear only once the first changed pair has been rendered.
$null = Wait-SuiteElement 'Outline changes'
$null = Get-ChildByName $dialog '8 pages differ'
Confirm-ComparisonGrid $table
$jump = Get-ChildByName $dialog 'Go to working page'
if (-not $jump.Current.IsEnabled -or
    $jump.Current.ControlType -ne [System.Windows.Automation.ControlType]::Button) {
    throw 'Cannot navigate to the working sheet'
}
$jump.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
Confirm-CleanPage '2'
$watch = [Diagnostics.Stopwatch]::StartNew()
do {
    if ($target.HasExited) { throw 'Unexpected Reader exit before close' }
    if ([ManagementDialog]::CloseClean($TestProcessId,$title)) { break }
    if ($watch.Elapsed.TotalSeconds -ge 8) { throw 'No clean Reader window' }
    Start-Sleep -Milliseconds 100
} while ($true)
if (-not $target.WaitForExit(12000)) { throw 'Reader did not exit in time' }
Write-Output 'Confirmed comparison of two field reports, 8 pages differ, page 2 jump and clean exit'
