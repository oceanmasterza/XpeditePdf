# Dot-source after the caller has validated its private fixture and profile.
# The process handle belongs to the Editor created by the Python test harness.
$target = Get-Process -Id $TestProcessId
$null = $target.Handle
$started = ([DateTimeOffset]$target.StartTime).ToUnixTimeMilliseconds()
if ($target.HasExited -or $target.Path -ne $Executable -or [Math]::Abs($started - $StartMillis) -gt 5) {
    throw 'The expected Editor process is no longer present'
}
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$desktop = [System.Windows.Automation.AutomationElement]::RootElement
$processFilter = [System.Windows.Automation.PropertyCondition]::new(
    [System.Windows.Automation.AutomationElement]::ProcessIdProperty, $TestProcessId)
$children = [System.Windows.Automation.TreeScope]::Children
$descendants = [System.Windows.Automation.TreeScope]::Descendants

function Wait-SuiteElement([string]$Name, [switch]$Edit, [int]$Seconds=20) {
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
    if ($target.HasExited -or $control.Current.ProcessId -ne $TestProcessId) { throw "Lost Editor" }
    $control.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    Write-Output "Invoked $Name"
}
function Confirm-SuitePage([string]$Number) {
    $field = Wait-SuiteElement 'Page number' -Edit
    $value = $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    if ($value.Current.Value -cne $Number) { throw "Expected page $Number" }
    Write-Output "Confirmed page $Number"
}

function Find-SuiteWord([string]$Word, [string]$Count) {
    $field = Wait-SuiteElement 'Search document' -Edit
    $value = [System.Windows.Automation.ValuePattern]::Pattern
    $field.GetCurrentPattern($value).SetValue($Word)
    Invoke-SuiteButton 'Next'
    $null = Wait-SuiteElement "$Count on page 1. Enter moves to the next matching page."
    Write-Output "Found $Count for $Word on page 1."
}

# Native dialog fields may be absent from the UIA tree. Verify the specific
# process, picker, expected filename and unique control before every click.
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class EditPicker {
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
    public static bool Choose(IntPtr dlg, int pid, string stem, string path, bool opening) {
        if (!Owned(dlg,pid,"#32770") || Read(dlg)!=(opening ? "Replacement image" : "Choose a new filename")) return false;
        IntPtr input=IntPtr.Zero, save=IntPtr.Zero;
        int fields=0, buttons=0;
        EnumChildWindows(dlg,delegate(IntPtr h,IntPtr arg) {
            if(Owned(h,pid,"Edit")) {
                string name=Read(h);
                if(opening ? name=="" && GetDlgCtrlID(h)==1148 : name==stem || name==stem+".pdf") { input=h; fields++; }
            }
            if(Owned(h,pid,"Button") && GetDlgCtrlID(h)==1) { save=h; buttons++; }
            return true;
        },IntPtr.Zero);
        if(fields!=1 || buttons!=1) return false;
        SendMessage(input,12,IntPtr.Zero,new StringBuilder(path));
        if(Read(input)!=path || System.IO.File.Exists(path)!=opening || System.IO.Directory.Exists(path))
            throw new Exception("Unsafe or unexpected fixture path");
        if(!Owned(save,pid,"Button") || !PostMessage(save,245,IntPtr.Zero,IntPtr.Zero))
            throw new Exception("Could not activate the tested dialog button");
        return true;
    }
}
"@

function Confirm-EditPicker([string]$Path, [switch]$Open) {
    if ([IO.Path]::GetDirectoryName($Path) -ne $folder -or
        ($Open -and [IO.Path]::GetFileName($Path) -cne 'Replacement.png') -or
        (-not $Open -and [IO.Path]::GetExtension($Path) -ine '.pdf')) {
        throw 'Unexpected fixture path'
    }
    $caption = if ($Open) { 'Replacement image' } else { 'Choose a new filename' }
    $picker = Wait-SuiteElement $caption
    $timer = [Diagnostics.Stopwatch]::StartNew()
    do {
        if ($target.HasExited) { throw 'Editor exited with an active dialog' }
        $accepted = [EditPicker]::Choose($picker.Current.NativeWindowHandle, $TestProcessId,
            ([IO.Path]::GetFileNameWithoutExtension($Fixture) + ' - edited'), $Path, $Open.IsPresent)
        if (-not $accepted) { Start-Sleep -Milliseconds 100 }
    } while (-not $accepted -and $timer.Elapsed.TotalSeconds -lt 10)
    if (-not $accepted) { throw "Cannot identify the exact $caption picker" }
}

function Get-FormDialogWindow($Table, [string]$Caption) {
    # A modal can be a descendant of its owner in the Qt UIA tree.
    $walker = [System.Windows.Automation.TreeWalker]::RawViewWalker
    $dialog = $walker.GetParent($Table)
    while ($null -ne $dialog -and $dialog.Current.ProcessId -eq $TestProcessId) {
        if ($dialog.Current.ControlType -eq [System.Windows.Automation.ControlType]::Window) { break }
        $dialog = $walker.GetParent($dialog)
    }
    if ($target.HasExited -or $null -eq $dialog -or $dialog.Current.ProcessId -ne $TestProcessId -or
        $dialog.Current.Name -cne $Caption -or -not $dialog.Current.IsEnabled -or
        -not $dialog.Current.NativeWindowHandle) { throw "Missing owned form dialog $Caption" }
    return $dialog
}
