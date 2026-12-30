# Called only by tests.frozen_slides for a generated, private three-page deck.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$SourceSHA256)
$ErrorActionPreference = 'Stop'

function Get-DeckDigest([string]$Path) {
    $hash = [Security.Cryptography.SHA256]::Create()
    try {
        $file = [IO.File]::OpenRead($Path)
        try { return [BitConverter]::ToString($hash.ComputeHash($file)).Replace('-','') }
        finally { $file.Dispose() }
    } finally { $hash.Dispose() }
}

$folder = (Get-Location).ProviderPath
$run = Split-Path -Parent $folder
$base = Join-Path (Split-Path -Parent $PSScriptRoot) 'build\slides-ui'
$Fixture = 'Harbour slides.pdf'
$source = Join-Path $folder $Fixture
$journal = Join-Path $folder 'PDFToRuleThemAll\Recovery'
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:TEMP -or
    (Split-Path -Leaf $folder) -cne 'profile' -or (Split-Path -Parent $run) -ne $base -or
    (Split-Path -Leaf $run) -cnotmatch '^run-[a-z0-9_]{8}$' -or
    [IO.Path]::GetFileName($Executable) -cne 'Reader.exe' -or
    -not [IO.File]::Exists($source) -or (Get-DeckDigest $source) -ne $SourceSHA256) {
    throw 'Unexpected Reader, private profile or presentation fixture'
}
. (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')

# No display changes, focus manipulation, global input or desktop capture.
# The only key we allow is F6, posted directly to the confirmed dialog HWND.
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class DeckWindow {
    [StructLayout(LayoutKind.Sequential)] struct Rect { public int left,top,right,bottom; }
    [StructLayout(LayoutKind.Sequential)] struct Info {
        public int size; public Rect monitor, work; public uint flags;
    }
    [DllImport("user32")] static extern uint GetWindowThreadProcessId(IntPtr h,out int pid);
    [DllImport("user32")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32")] static extern bool IsWindowEnabled(IntPtr h);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr h,StringBuilder b,int n);
    [DllImport("user32")] static extern bool GetWindowRect(IntPtr h,out Rect r);
    [DllImport("user32")] static extern IntPtr MonitorFromWindow(IntPtr h,uint flags);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern bool GetMonitorInfo(IntPtr display,ref Info info);
    [DllImport("user32")] static extern bool PostMessage(IntPtr h,uint msg,IntPtr w,IntPtr l);
    static bool Owned(IntPtr h,int pid) {
        int p; return h!=IntPtr.Zero && GetWindowThreadProcessId(h,out p)!=0 && p==pid;
    }
    public static bool Visible(IntPtr dialog,int pid) {
        var title = new StringBuilder(80);
        return Owned(dialog,pid) && IsWindowVisible(dialog) &&
            GetWindowText(dialog,title,title.Capacity)>0 && title.ToString()=="Presentation";
    }
    public static bool Full(IntPtr reader,IntPtr dialog,int pid) {
        if(reader==dialog || !Owned(reader,pid) || !Visible(dialog,pid) || !IsWindowEnabled(dialog))
            return false;
        var display=MonitorFromWindow(reader,0);
        var info=new Info(); info.size=Marshal.SizeOf(typeof(Info));
        Rect r;
        if(display==IntPtr.Zero || display!=MonitorFromWindow(dialog,0) ||
            !GetMonitorInfo(display,ref info) || !GetWindowRect(dialog,out r)) return false;
        var m=info.monitor;
        return Math.Abs(m.left-r.left)<=2 && Math.Abs(m.right-r.right)<=2 &&
            Math.Abs(m.top-r.top)<=2 && Math.Abs(m.bottom-r.bottom)<=2;
    }
    public static void Reveal(IntPtr reader,IntPtr dialog,int pid) {
        if(!Full(reader,dialog,pid) || !PostMessage(dialog,0x100,(IntPtr)0x75,(IntPtr)0x00400001) ||
            !Full(reader,dialog,pid) ||
            !PostMessage(dialog,0x101,(IntPtr)0x75,new IntPtr(unchecked((int)0xc0400001))))
            throw new Exception("Could not reveal the owned presentation toolbar");
    }
}
"@

$title = "$Fixture $([char]0x2014) XpeditePdf Reader"
$reader = Wait-SuiteElement $title
$main = $reader.Current.NativeWindowHandle
$null = Wait-SuiteElement 'Original preserved'
Confirm-SuitePage '1'
if (-not $main -or $reader.Current.ProcessId -ne $TestProcessId -or
    $reader.Current.Name -cne $title -or -not $reader.Current.IsEnabled) {
    throw 'Expected the original Reader window'
}
Invoke-SuiteButton 'Present slides   F5'
$dialog = Wait-SuiteElement 'Presentation'
$handle = $dialog.Current.NativeWindowHandle
if (-not $handle -or $dialog.Current.ProcessId -ne $TestProcessId -or
    $dialog.Current.ControlType -ne [System.Windows.Automation.ControlType]::Window -or
    $dialog.Current.Name -cne 'Presentation') { throw 'Missing owned presentation dialog' }

function Get-SlideControl([string]$Name) {
    $filter = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::NameProperty, $Name)
    $item = $dialog.FindFirst($descendants,$filter)
    if ($null -ne $item -and $item.Current.ProcessId -eq $TestProcessId -and
        $item.Current.Name -ceq $Name -and -not $item.Current.IsOffscreen -and
        $item.Current.BoundingRectangle.Width -gt 0 -and $item.Current.BoundingRectangle.Height -gt 0) {
        return $item
    }
}

function Invoke-SlideStep([int]$Number, [string]$Action) {
    $watch = [Diagnostics.Stopwatch]::StartNew()
    $revealAfter = 800
    $marker = "Slide $Number of 3"
    do {
        if ($target.HasExited) { throw 'Reader exited during the presentation' }
        if ([DeckWindow]::Full($main,$handle,$TestProcessId)) {
            $field = Get-SlideControl 'Slide number'
            if ($null -eq $field) {
                if ($watch.ElapsedMilliseconds -ge $revealAfter) {
                    [DeckWindow]::Reveal($main,$handle,$TestProcessId)
                    $revealAfter = $watch.ElapsedMilliseconds + 4000
                    Write-Output 'Revealed presentation controls'
                }
            } elseif ($field.Current.ControlType -eq [System.Windows.Automation.ControlType]::Edit) {
                $value = $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
                # The page number alone can change before the new pixels arrive.
                if ($value.Current.Value -ceq "$Number" -and (Get-SlideControl $marker)) {
                    $button = Get-SlideControl $Action
                    if ($null -ne $button -and $button.Current.IsEnabled -and
                        $button.Current.ControlType -eq [System.Windows.Automation.ControlType]::Button) {
                        $invoke = $button.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
                        if ($target.HasExited -or $button.Current.ProcessId -ne $TestProcessId -or
                            -not [DeckWindow]::Full($main,$handle,$TestProcessId)) {
                            throw 'Lost ownership of the active presentation'
                        }
                        Write-Output "Rendered slide $Number of 3"
                        $invoke.Invoke()
                        Write-Output "Invoked $Action"
                        return
                    }
                }
            }
        }
        Start-Sleep -Milliseconds 80
    } while ($watch.Elapsed.TotalSeconds -lt 15)
    throw "Timed out waiting for full-screen $marker and $Action"
}

Invoke-SlideStep 1 'Next slide'
Invoke-SlideStep 2 'Previous slide'
Invoke-SlideStep 1 'Next slide'
Invoke-SlideStep 2 'End presentation'
# Invoke returns before Qt's queued button release. The Reader UIA tree
# remains discoverable even while the presentation is visible.
$untilClosed = [Diagnostics.Stopwatch]::StartNew()
while ([DeckWindow]::Visible($handle,$TestProcessId)) {
    if ($target.HasExited -or $untilClosed.Elapsed.TotalSeconds -ge 5) {
        throw 'Presentation did not close'
    }
    Start-Sleep -Milliseconds 50
}
Write-Output "Closed presentation within $($untilClosed.ElapsedMilliseconds) ms of Invoke"
$null = Wait-SuiteElement 'Present slides   F5'
$reader = Wait-SuiteElement $title
$null = Wait-SuiteElement 'Original preserved'
Confirm-SuitePage '1'
if ($target.HasExited -or [DeckWindow]::Visible($handle,$TestProcessId) -or
    $reader.Current.NativeWindowHandle -ne $main -or $reader.Current.ProcessId -ne $TestProcessId -or
    $reader.Current.Name -cne $title -or -not $reader.Current.IsEnabled -or
    (Get-DeckDigest $source) -ne $SourceSHA256 -or
    ([IO.Directory]::Exists($journal) -and [IO.Directory]::GetFileSystemEntries($journal).Length)) {
    Write-Output "Window $main returned $($reader.Current.NativeWindowHandle) enabled $($reader.Current.IsEnabled), process $($reader.Current.ProcessId), title matched $($reader.Current.Name -ceq $title)"
    Write-Output "Reader exited $($target.HasExited), presentation visible $([DeckWindow]::Visible($handle,$TestProcessId)), source matched $((Get-DeckDigest $source) -eq $SourceSHA256), recovery directory $([IO.Directory]::Exists($journal))"
    throw 'Expected the original, unchanged Reader after ending presentation'
}
$reader.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern).Close()
if (-not $target.WaitForExit(12000)) { throw 'Reader did not exit normally' }
Write-Output 'Confirmed presentation and Reader exit'
