# Process-scoped subset of tests/frozen_ocr.ps1. Invoke only from frozen_dense_save.py.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][string]$Fixture,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][string]$CopyPath)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$target = Get-Process -Id $TestProcessId
if ($target.Path -ne $Executable) { throw "Unexpected test process" }
$desktop = [System.Windows.Automation.AutomationElement]::RootElement
$processFilter = [System.Windows.Automation.PropertyCondition]::new(
    [System.Windows.Automation.AutomationElement]::ProcessIdProperty, $TestProcessId)
$children = [System.Windows.Automation.TreeScope]::Children
$descendants = [System.Windows.Automation.TreeScope]::Descendants


if ([IO.Path]::GetFileName($Executable) -ne 'Editor.exe' -or
    [IO.Path]::GetFileName($Fixture) -ne $Fixture -or
    [IO.Path]::GetFileName($CopyPath) -cne 'Rotated.pdf' -or
    [IO.Path]::GetDirectoryName($CopyPath) -ne (Get-Location).ProviderPath -or
    (Test-Path -LiteralPath $CopyPath)) { throw 'Unexpected test fixture or destination' }

function Wait-SuiteElement([string]$Name, [switch]$Edit, [int]$Seconds=40) {
    $timer = [Diagnostics.Stopwatch]::StartNew()
    $filter = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::NameProperty, $Name)
    if ($Edit) {
        $kind = [System.Windows.Automation.PropertyCondition]::new(
            [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
            [System.Windows.Automation.ControlType]::Edit)
        $filter = [System.Windows.Automation.AndCondition]::new($filter, $kind)
    }
    do {
        if ($target.HasExited) { throw 'Unexpected Editor exit' }
        foreach ($window in $desktop.FindAll($children, $processFilter)) {
            try {
                if (-not $Edit -and $window.Current.Name -eq $Name) { return $window }
                $control = $window.FindFirst($descendants, $filter)
                if ($null -ne $control -and $control.Current.IsEnabled -and
                    $control.Current.ProcessId -eq $TestProcessId) { return $control }
            } catch [System.Windows.Automation.ElementNotAvailableException] { continue }
        }
        Start-Sleep -Milliseconds 80
    } while ($timer.Elapsed.TotalSeconds -lt $Seconds)
    throw "Timed out waiting for $Name"
}

function Invoke-SuiteButton([string]$Name) {
    $control = Wait-SuiteElement $Name
    $control.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    Write-Output "Invoked $Name"
}
function Confirm-SuitePage([string]$Number) {
    $field = Wait-SuiteElement 'Page number' -Edit
    $value = $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    if ($value.Current.Value -cne $Number) { throw "Expected page $Number" }
    Write-Output "Confirmed page $Number"
}

# The native file picker's filename field is missing from its UIA tree on this
# host. Require exactly the tested process, dialog class, title and proposal.
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class DenseSaveDialog {
    delegate bool Visit(IntPtr hwnd, IntPtr value);
    [DllImport("user32")] static extern bool EnumChildWindows(IntPtr parent, Visit visit, IntPtr value);
    [DllImport("user32")] static extern uint GetWindowThreadProcessId(IntPtr hwnd, out int proc);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr hwnd, StringBuilder name, int length);
    [DllImport("user32")] static extern int GetDlgCtrlID(IntPtr hwnd);
    [DllImport("user32")] static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern IntPtr SendMessage(IntPtr hwnd,uint msg,IntPtr w,StringBuilder b);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern bool PostMessage(IntPtr hwnd,uint msg,IntPtr w,IntPtr l);
    static string Read(IntPtr h) {
        StringBuilder b=new StringBuilder(4096);
        SendMessage(h,13,(IntPtr)b.Capacity,b);
        return b.ToString();
    }
    static bool Owned(IntPtr h,int pid,string cls) {
        int p; GetWindowThreadProcessId(h,out p);
        var b=new StringBuilder(100);
        GetClassName(h,b,b.Capacity);
        return p==pid && IsWindowVisible(h) && b.ToString()==cls;
    }
    public static bool Choose(IntPtr dlg, int pid, string stem, string path) {
        if (!Owned(dlg,pid,"#32770") || Read(dlg)!="Choose a new filename") return false;
        IntPtr input=IntPtr.Zero, save=IntPtr.Zero;
        int fields=0, buttons=0;
        EnumChildWindows(dlg,delegate(IntPtr h,IntPtr arg) {
            if(Owned(h,pid,"Edit")) {
                string name=Read(h);
                if(name==stem || name==stem+".pdf") { input=h; fields++; }
            }
            if(Owned(h,pid,"Button") && GetDlgCtrlID(h)==1) { save=h; buttons++; }
            return true;
        },IntPtr.Zero);
        if(fields!=1 || buttons!=1) return false;
        SendMessage(input,12,IntPtr.Zero,new StringBuilder(path));
        if(Read(input)!=path || System.IO.File.Exists(path) || System.IO.Directory.Exists(path))
            throw new Exception("Unsafe or unexpected Save Copy destination");
        if(!Owned(save,pid,"Button") || !PostMessage(save,245,IntPtr.Zero,IntPtr.Zero))
            throw new Exception("Could not activate the tested Save button");
        return true;
    }
}
"@

$title = "$Fixture $([char]0x2014) XpeditePdf Editor"
$null = Wait-SuiteElement $title
$null = Wait-SuiteElement 'Original preserved'
$null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
Confirm-SuitePage '1'
Invoke-SuiteButton 'Find text   Ctrl+F'
$field = Wait-SuiteElement 'Search document' -Edit
$field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue('ID001280')
Invoke-SuiteButton 'Next'
$null = Wait-SuiteElement '1 match on page 1280. Enter moves to the next matching page.' -Seconds 120
$null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
Confirm-SuitePage '1280'
Invoke-SuiteButton 'Rotate clockwise   Ctrl+R'
$null = Wait-SuiteElement 'Unsaved changes'
$null = Wait-SuiteElement "* $title"
$null = Wait-SuiteElement 'Undo   Ctrl+Z'
Confirm-SuitePage '1280'
Invoke-SuiteButton 'Save a new PDF   Ctrl+Shift+S'
$picker = Wait-SuiteElement 'Choose a new filename'
$stem = [IO.Path]::GetFileNameWithoutExtension($Fixture) + ' - edited'
$timer = [Diagnostics.Stopwatch]::StartNew()
do {
    $accepted = [DenseSaveDialog]::Choose($picker.Current.NativeWindowHandle, $TestProcessId, $stem, $CopyPath)
    if (-not $accepted) { Start-Sleep -Milliseconds 100 }
} while (-not $accepted -and $timer.Elapsed.TotalSeconds -lt 10)
if (-not $accepted) { throw 'Cannot identify the exact Editor Save Copy picker.' }

# The protected path uses NamedTemporaryFile, while fallback uses copy.pdf.
# Inspect only directory entries. Do not open any delete-on-close file.
$folder = [IO.Path]::GetDirectoryName($CopyPath)
$seen = $false
$timer.Restart()
while (-not [IO.File]::Exists($CopyPath)) {
    if ($target.HasExited -or $timer.Elapsed.TotalSeconds -gt 540) { throw 'Save Copy failed or timed out.' }
    foreach ($dir in [IO.Directory]::GetDirectories($folder, '.pdf-work-*')) {
        try {
            foreach ($file in [IO.Directory]::GetFiles($dir, '*.pdf')) {
                $name = [IO.Path]::GetFileName($file)
                if ($name -notmatch '^tmp[a-z0-9_]+\.pdf$') { throw "Unexpected staging file: $name" }
                if (-not $seen) { Write-Output "Observed protected staging: $name" }
                $seen = $true
            }
        } catch [IO.DirectoryNotFoundException] { continue }
    }
    Start-Sleep -Milliseconds 70
}
if (-not $seen) { throw 'No positive evidence of protected staging.' }
$null = Wait-SuiteElement 'Original preserved'
$null = Wait-SuiteElement $title
$null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
Confirm-SuitePage '1280'
$target.Refresh()
if ($target.MainWindowTitle -ne $title -or -not $target.CloseMainWindow()) {
    throw 'Editor did not return to a clean state.'
}
# The Python parent owns the original creation handle and checks the exit code.
# Get-Process does not necessarily retain that information after the GUI exits.
if (-not $target.WaitForExit(12000)) { throw 'Editor failed to exit in time.' }
Write-Output "UI Automation observed exit. Reported code [$($target.ExitCode)]"
Write-Output 'Published a new copy and closed normally without a discard action.'
