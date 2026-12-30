# Invoked only by tests.frozen_workspace in its own generated profile.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$SourceDigest,
      [Parameter(Mandatory)][ValidateSet('save','restore','forget')][string]$Phase,
      [long]$PrimaryHandle=0, [long]$RestoredHandle=0)
$ErrorActionPreference = 'Stop'
$folder = (Get-Location).ProviderPath
$run = Split-Path -Parent $folder
$base = Join-Path (Split-Path -Parent $PSScriptRoot) 'build\workspace-ui'
$Fixture = 'Coastal survey.pdf'
$source = Join-Path $folder $Fixture
$workspace = Join-Path $folder 'PDFToRuleThemAll\Workspace'
$journal = Join-Path $folder 'PDFToRuleThemAll\Recovery'
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:APPDATA -or
    $folder -ne $env:TEMP -or $folder -ne $env:TMP -or
    (Split-Path -Leaf $folder) -cne 'profile' -or (Split-Path -Parent $run) -ne $base -or
    (Split-Path -Leaf $run) -cnotmatch '^run-[a-z0-9_]{8}$' -or
    [IO.Path]::GetFileName($Executable) -cne 'Reader.exe' -or -not [IO.File]::Exists($source)) {
    throw 'Unexpected workspace test profile, Reader or fixture'
}
$sha = [Security.Cryptography.SHA256]::Create()
try {
    $inputFile = [IO.File]::OpenRead($source)
    try {
        if ([BitConverter]::ToString($sha.ComputeHash($inputFile)).Replace('-','') -ne $SourceDigest) {
            throw 'Wrong workspace fixture'
        }
    } finally { $inputFile.Dispose() }
} finally { $sha.Dispose() }
. (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')
$title = "$Fixture $([char]0x2014) XpeditePdf Reader"
$button = [System.Windows.Automation.ControlType]::Button
$edit = [System.Windows.Automation.ControlType]::Edit
$invoke = [System.Windows.Automation.InvokePattern]::Pattern
$value = [System.Windows.Automation.ValuePattern]::Pattern
$questions = @{
    Save = 'Save 1 view in 1 window from this app?'
    Restore = 'Restore 1 view in 1 window?'
    Forget = 'Remove the saved workspace from this PC?'
}

# A caption alone cannot distinguish two views of the same document. Enumerate
# only top-level handles of this process and check owner, PID and caption again
# before closing a Reader. Never close a modal or target the foreground window.
Add-Type -TypeDefinition @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
public static class WorkspaceWindows {
    delegate bool Visit(IntPtr h, IntPtr arg);
    [DllImport("user32")] static extern bool EnumWindows(Visit fn,IntPtr arg);
    [DllImport("user32")] static extern uint GetWindowThreadProcessId(IntPtr h,out int pid);
    [DllImport("user32")] static extern IntPtr GetAncestor(IntPtr h,uint flags);
    [DllImport("user32")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32")] static extern bool IsWindowEnabled(IntPtr h);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr h,StringBuilder b,int n);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern bool PostMessage(IntPtr h,uint msg,IntPtr w,IntPtr l);
    public static bool Matches(IntPtr h,int pid,string title,IntPtr owner) {
        int p;
        if(GetWindowThreadProcessId(h,out p)==0 || p!=pid || !IsWindowVisible(h) ||
           !IsWindowEnabled(h) || GetAncestor(h,3)!=(owner==IntPtr.Zero ? h : owner)) return false;
        var text = new StringBuilder(512);
        return GetWindowText(h,text,text.Capacity)>0 && text.ToString()==title;
    }
    public static IntPtr[] Find(int pid,string title,IntPtr owner) {
        var found=new List<IntPtr>();
        EnumWindows(delegate(IntPtr h,IntPtr arg) {
            if(Matches(h,pid,title,owner)) found.Add(h);
            return true;
        },IntPtr.Zero);
        return found.ToArray();
    }
    public static bool CloseReader(IntPtr h,int pid,string title) {
        return Matches(h,pid,title,IntPtr.Zero) && PostMessage(h,16,IntPtr.Zero,IntPtr.Zero);
    }
}
"@

function Wait-OwnedWindow([string]$Caption, [IntPtr]$Owner, [IntPtr]$Exclude) {
    $watch = [Diagnostics.Stopwatch]::StartNew()
    do {
        if ($target.HasExited) { throw 'Reader exited before expected window' }
        $found = [WorkspaceWindows]::Find($TestProcessId,$Caption,$Owner)
        $available = @($found | Where-Object { $_ -ne $Exclude })
        if ($available.Count -gt 1) { throw "Ambiguous owned window $Caption" }
        if ($available.Count -eq 1) { return $available[0] }
        Start-Sleep -Milliseconds 80
    } while ($watch.Elapsed.TotalSeconds -lt 15)
    throw "Missing owned window $Caption"
}

function Wait-OwnedControl([IntPtr]$Window, [string]$Name, $Kind=$null) {
    $filter = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::NameProperty, $Name)
    if ($null -ne $Kind) {
        $type = [System.Windows.Automation.PropertyCondition]::new(
            [System.Windows.Automation.AutomationElement]::ControlTypeProperty, $Kind)
        $filter = [System.Windows.Automation.AndCondition]::new($filter, $type)
    }
    $watch = [Diagnostics.Stopwatch]::StartNew()
    do {
        if ($target.HasExited) { throw "Reader exited before $Name" }
        $root = [System.Windows.Automation.AutomationElement]::FromHandle($Window)
        if ($root.Current.ProcessId -ne $TestProcessId -or $root.Current.NativeWindowHandle -ne $Window.ToInt64()) {
            throw 'Lost the owned UI Automation window'
        }
        $items = $root.FindAll($descendants,$filter)
        if ($items.Count -gt 1) { throw "Ambiguous control $Name in one Reader window" }
        if ($items.Count -eq 1 -and $items[0].Current.ProcessId -eq $TestProcessId -and
            $items[0].Current.IsEnabled) { return $items[0] }
        Start-Sleep -Milliseconds 80
    } while ($watch.Elapsed.TotalSeconds -lt 12)
    throw "Missing control $Name in the owned window"
}

function Confirm-ReaderPage([IntPtr]$Window, [string]$Number) {
    $null = Wait-OwnedControl $Window 'Original preserved'
    $null = Wait-OwnedControl $Window 'Continuous scrolling   Ctrl+2'
    $field = Wait-OwnedControl $Window 'Page number' $edit
    if ($target.HasExited -or -not [WorkspaceWindows]::Matches($Window,$TestProcessId,$title,0) -or
        $field.GetCurrentPattern($value).Current.Value -cne $Number) {
        throw "Expected page $Number in the specified Reader"
    }
    if ([IO.Directory]::Exists($journal) -and [IO.Directory]::GetFileSystemEntries($journal).Length) {
        throw 'Workspace browsing created recovery state'
    }
    Write-Output "Verified Reader window $Window page $Number"
}

function Confirm-WorkspacePrompt([IntPtr]$Reader, [string]$Caption, [string]$Question, [string]$Action) {
    $dialog = Wait-OwnedWindow $Caption $Reader 0
    $null = Wait-OwnedControl $dialog $Question
    $null = Wait-OwnedControl $dialog 'Cancel' $button
    $accept = Wait-OwnedControl $dialog $Action $button
    if ($target.HasExited -or -not [WorkspaceWindows]::Matches($dialog,$TestProcessId,$Caption,$Reader)) {
        throw "Lost the owned confirmation $Caption"
    }
    $accept.GetCurrentPattern($invoke).Invoke()
    Write-Output "Confirmed $Caption for Reader $Reader"
}

function Invoke-WorkspaceCommand([IntPtr]$Reader, [ValidateSet('Save','Restore','Forget')][string]$Action) {
    $tabs = Wait-OwnedControl $Reader 'Tabs and windows' $button
    if ($target.HasExited -or -not [WorkspaceWindows]::Matches($Reader,$TestProcessId,$title,0)) {
        throw 'Unverified Reader menu owner'
    }
    $tabs.GetCurrentPattern($invoke).Invoke()
    # The Qt popup can be a separate top-level UIA subtree. Confirming its
    # resulting modal requires the exact originating Reader HWND.
    $item = Wait-SuiteElement "$Action workspace$([char]0x2026)"
    if ($target.HasExited -or $item.Current.ProcessId -ne $TestProcessId -or
        $item.Current.ControlType -ne [System.Windows.Automation.ControlType]::MenuItem) {
        throw 'Unexpected workspace menu'
    }
    $item.GetCurrentPattern($invoke).Invoke()
    Confirm-WorkspacePrompt $Reader "$Action workspace" $questions[$Action] $Action
}

function Close-Reader([IntPtr]$Window) {
    if ($target.HasExited -or -not [WorkspaceWindows]::CloseReader($Window,$TestProcessId,$title)) {
        throw 'Cannot close the exact clean Reader window'
    }
}

if ($Phase -eq 'forget') {
    if ($PrimaryHandle -le 0 -or $RestoredHandle -le 0 -or $PrimaryHandle -eq $RestoredHandle) {
        throw 'Expected distinct Reader windows'
    }
    $first = [IntPtr]$PrimaryHandle
    $second = [IntPtr]$RestoredHandle
    Confirm-ReaderPage $first '1'
    Confirm-ReaderPage $second '2'
    Invoke-WorkspaceCommand $second 'Forget'
    $null = Wait-OwnedControl $second 'Forgot the saved workspace.'
    Confirm-ReaderPage $first '1'
    Confirm-ReaderPage $second '2'
    if ([IO.Directory]::Exists($workspace) -and [IO.Directory]::GetFileSystemEntries($workspace).Length) {
        throw 'Forget left saved data or a lease'
    }
    Close-Reader $second
    $watch = [Diagnostics.Stopwatch]::StartNew()
    while ([WorkspaceWindows]::Find($TestProcessId,$title,0).Length -ne 1) {
        if ($target.HasExited -or $watch.Elapsed.TotalSeconds -ge 10) { throw 'Second Reader did not close' }
        Start-Sleep -Milliseconds 100
    }
    Confirm-ReaderPage $first '1'
    Close-Reader $first
} else {
    if ($PrimaryHandle -or $RestoredHandle) { throw 'Unexpected pre-existing handles' }
    $first = Wait-OwnedWindow $title 0 0
    $second = [IntPtr]::Zero
    Confirm-ReaderPage $first '1'
    if ($Phase -eq 'save') {
        if (Test-Path -LiteralPath $workspace) { throw 'Unexpected workspace state before consent' }
        $next = Wait-OwnedControl $first 'Next page   PgDown' $button
        $next.GetCurrentPattern($invoke).Invoke()
        $null = Wait-OwnedControl $first 'Previous page   PgUp'
        Confirm-ReaderPage $first '2'
        Invoke-WorkspaceCommand $first 'Save'
        $null = Wait-OwnedControl $first 'Saved 1 view in 1 window on this PC.'
        Confirm-ReaderPage $first '2'
        Close-Reader $first
    } else {
        Invoke-WorkspaceCommand $first 'Restore'
        $second = Wait-OwnedWindow $title 0 $first
        $null = Wait-OwnedControl $second 'Restored the saved reading position.'
        Confirm-ReaderPage $first '1'
        Confirm-ReaderPage $second '2'
    }
}
if ($Phase -ne 'restore' -and -not $target.WaitForExit(12000)) { throw 'Reader did not exit' }
Write-Output "Confirmed $Phase windows=$($first.ToInt64()),$($second.ToInt64())"
