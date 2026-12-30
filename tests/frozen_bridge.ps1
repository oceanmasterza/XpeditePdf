# Only tests.frozen_bridge may launch this script for its locked generated reports.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$SourceSHA256,
      [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$SelectedSHA256,
      [switch]$Editor,
      [switch]$CommentsJson,
      [switch]$AlignPointer,
      [switch]$DoubleClick)
$ErrorActionPreference = 'Stop'
function Get-BridgeDigest([string]$Path) {
    # The isolated automation profile has no PowerShell module search path.
    $digest = [System.Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [System.IO.File]::ReadAllBytes($Path)
        return [System.BitConverter]::ToString($digest.ComputeHash($bytes)).Replace('-', '')
    } finally {
        $digest.Dispose()
    }
}
$folder = (Get-Location).ProviderPath
$run = Split-Path -Parent $folder
$base = Join-Path (Split-Path -Parent $PSScriptRoot) 'build\bridge-ui'
$Fixture = 'Bridge notes.pdf'
$source = Join-Path $folder $Fixture
$selected = Join-Path $folder 'Bridge notes - revised.pdf'
$csv = Join-Path $folder 'Bridge comparison.csv'
$commentsFile = Join-Path $folder 'Filtered marks.json'
$application = if ($Editor) { 'Editor' } else { 'Reader' }
$title = "$Fixture $([char]0x2014) XpeditePdf $application"
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:APPDATA -or
    $folder -ne $env:TEMP -or $folder -ne $env:TMP -or
    (Split-Path -Leaf $folder) -cne 'profile' -or (Split-Path -Parent $run) -ne $base -or
    (Split-Path -Leaf $run) -cnotmatch '^run-[a-z0-9_]{8}$' -or
    [IO.Path]::GetFileName($Executable) -cne "$application.exe" -or $SourceSHA256 -eq $SelectedSHA256 -or
    (Get-BridgeDigest $source) -ne $SourceSHA256 -or
    (Get-BridgeDigest $selected) -ne $SelectedSHA256 -or
    (Test-Path -LiteralPath $csv)) {
    throw "Unexpected bridge test profile, $application, input or CSV destination"
}
. (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')
. (Join-Path $PSScriptRoot 'frozen_pages_helpers.ps1')

# The shared picker helper treats unknown captions as Save As. As in frozen_compare,
# open only the named second PDF in the verified application's native Open dialog.
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class BridgePicker {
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
    [StructLayout(LayoutKind.Sequential)] struct Point { public int x, y; }
    [StructLayout(LayoutKind.Sequential)] struct Rect { public int left, top, right, bottom; }
    [DllImport("user32")] static extern IntPtr WindowFromPoint(Point pt);
    [DllImport("user32")] static extern bool GetCursorPos(out Point pt);
    [DllImport("user32")] static extern bool SetCursorPos(int x, int y);
    [DllImport("user32")] static extern bool ScreenToClient(IntPtr h, ref Point pt);
    [DllImport("user32")] static extern bool GetClientRect(IntPtr h, out Rect rect);
    [DllImport("user32")] static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);
    static bool PageWindow(IntPtr h, int pid, Point screen) {
        int owner;
        GetWindowThreadProcessId(h, out owner);
        return owner==pid && IsWindowVisible(h) && IsWindowEnabled(h) &&
            WindowFromPoint(screen)==h;
    }
    public static void DoubleClickNote(IntPtr h, int pid, string title, int x, int y, bool align) {
        // UI Automation bounds are physical screen pixels. Only the calling
        // thread changes DPI context, and all messages go to this HWND.
        IntPtr previous = SetThreadDpiAwarenessContext(new IntPtr(-3));
        if(previous==IntPtr.Zero) throw new Exception("Cannot map the note in physical pixels");
        Point original = new Point(), current;
        bool moved = false;
        try {
            Point screen = new Point {x=x,y=y}, client = screen;
            Rect area;
            if(!PageWindow(h,pid,screen) || Read(h)!=title || !ScreenToClient(h,ref client) ||
               !GetClientRect(h,out area) || client.x<0 || client.y<0 ||
               client.x>=area.right || client.y>=area.bottom || client.x>32767 || client.y>32767)
                throw new Exception("Note is obscured or outside the verified document window");
            IntPtr pos = new IntPtr(client.x | (client.y<<16));
            // Some Qt paths consult the physical pointer as well as the message.
            // Keep button presses local. Stop if another user moves the pointer.
            if(align) {
                if(!GetCursorPos(out original) || !SetCursorPos(x,y))
                    throw new Exception("Unable to position pointer on test page");
                moved=true;
            }
            // Qt synthesizes a double-click from successive mouse presses.
            uint[] sequence = {0x200,0x201,0x202,0x201,0x202};
            int[] delays = {80,40,80,0,0};
            for(int i=0;i<sequence.Length;i++) {
                uint message=sequence[i];
                if((moved && (!GetCursorPos(out current) || current.x!=x || current.y!=y)) ||
                   !PageWindow(h,pid,screen) ||
                   !PostMessage(h,message,message==0x201 ? (IntPtr)1 : IntPtr.Zero,pos))
                    throw new Exception("Lost the generated bridge window during note activation");
                if(delays[i]>0) System.Threading.Thread.Sleep(delays[i]);
            }
        } finally {
            if(moved && GetCursorPos(out current) && current.x==x && current.y==y)
                SetCursorPos(original.x,original.y);
            SetThreadDpiAwarenessContext(previous);
        }
    }
    public static bool Choose(IntPtr dlg, int pid, string path) {
        if(!Picker(dlg,pid) || System.IO.Path.GetFileName(path)!="Bridge notes - revised.pdf" ||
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

function Get-BridgeControl($Owner, [string]$Name) {
    $condition = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::NameProperty, $Name)
    $items = $Owner.FindAll($descendants, $condition)
    if ($target.HasExited -or $Owner.Current.ProcessId -ne $TestProcessId -or
        $items.Count -ne 1 -or $items[0].Current.ProcessId -ne $TestProcessId) {
        throw "Missing or ambiguous control $Name"
    }
    return $items[0]
}

function Invoke-BridgeButton($Owner, [string]$Name) {
    $button = Get-BridgeControl $Owner $Name
    if ($target.HasExited -or -not $button.Current.IsEnabled -or
        $button.Current.ControlType -ne [System.Windows.Automation.ControlType]::Button) {
        throw "Cannot activate $Name"
    }
    $button.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    Write-Output "Invoked $Name"
}

function Confirm-BridgeRows($Table, [string[]]$Rows, [switch]$FirstOnly) {
    $grid = $Table.GetCurrentPattern([System.Windows.Automation.GridPattern]::Pattern)
    if ($grid.Current.ColumnCount -ne 3 -or $grid.Current.RowCount -lt $Rows.Count -or
        (-not $FirstOnly -and $grid.Current.RowCount -ne $Rows.Count)) {
        throw "Unexpected dimensions for $($Table.Current.Name)"
    }
    for ($r=0; $r -lt $Rows.Count; $r++) {
        $names = foreach ($c in 0..2) {
            $item = $grid.GetItem($r,$c)
            if ($target.HasExited -or $null -eq $item -or $item.Current.ProcessId -ne $TestProcessId) {
                throw "Lost a table cell in the owned $application"
            }
            [string]$item.Current.Name
        }
        if (($names -join '|') -cne $Rows[$r]) { throw "Unexpected row $r in $($Table.Current.Name)" }
    }
    Write-Output "Verified $($Table.Current.Name) rows $($Rows -join ', ')"
}

function Set-BridgeQuery($Field, [string]$Query) {
    $pattern = $Field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    if ($target.HasExited -or $Field.Current.ProcessId -ne $TestProcessId -or
        $pattern.Current.IsReadOnly -or $pattern.Current.Value -cne '') {
        throw 'Expected a fresh search field'
    }
    $pattern.SetValue($Query)
    if ($pattern.Current.Value -cne $Query) { throw 'Query changed' }
}

function Confirm-BridgePage([string]$Number) {
    $null = Wait-SuiteElement $title
    $null = Wait-SuiteElement 'Original preserved'
    $null = Wait-SuiteElement 'Continuous scrolling   Ctrl+2'
    if ($Editor) { $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R' }
    Confirm-SuitePage $Number
}

# Verify the actual palette command and its shortcut. Never send global keys.
Confirm-BridgePage '1'
$openBridgeComments = {
    Invoke-SuiteButton 'Tabs and windows'
    Invoke-SuiteButton "Find command$([char]0x2026)$([char]9)Ctrl+K"
    $field = Wait-SuiteElement 'Find a command' -Edit
    $palette = Get-FormDialogWindow $field 'Command palette'
    Set-BridgeQuery $field 'All comments'
    $commands = Get-BridgeControl $palette 'Commands'
    Confirm-BridgeRows $commands @("Review|All comments$([char]0x2026)|Ctrl+Alt+C") -FirstOnly
    Invoke-BridgeButton $palette 'Run command'

    $field = Wait-SuiteElement 'Filter comment text' -Edit
    $list = Get-FormDialogWindow $field 'Comments and marks'
    $marks = Get-BridgeControl $list 'Document marks'
    $note = 'Check the east drainage outlet after the next rain.'
    Confirm-BridgeRows $marks @('1|Note|Add the upstream view to the site record.',
                                '3|Note|Match the west marker to photograph 04.', "3|Note|$note")
    $author = Get-BridgeControl $list 'Filter by unverified author'
    Set-BridgeQuery $author 'SITE'
    $null = Wait-SuiteElement '2 of 3'
    Confirm-BridgeRows $marks @('1|Note|Add the upstream view to the site record.', "3|Note|$note")
    Set-BridgeQuery $field 'drainage'
    $null = Wait-SuiteElement '1 of 3'
    Confirm-BridgeRows $marks @("3|Note|$note")
}

. $openBridgeComments
if ($CommentsJson) {
    if (Test-Path -LiteralPath $commentsFile) { throw 'Occupied comments destination' }
    Invoke-BridgeButton $list 'Save filtered comments as JSON'
    $caption = 'Save 1 matching mark with full comments'
    $picker = Wait-SuiteElement $caption
    $watch = [Diagnostics.Stopwatch]::StartNew()
    do {
        if ($target.HasExited -or $picker.Current.ProcessId -ne $TestProcessId -or
            (Test-Path -LiteralPath $commentsFile)) { throw 'Lost comments picker' }
        if ([ManagementDialog]::Choose($picker.Current.NativeWindowHandle,$TestProcessId,
                $caption,'Bridge notes - comments.json',$commentsFile)) { break }
        if ($watch.Elapsed.TotalSeconds -gt 10) { throw 'Cannot identify the comments picker' }
        Start-Sleep -Milliseconds 100
    } while ($true)
    while (-not [IO.File]::Exists($commentsFile)) {
        if ($target.HasExited -or $watch.Elapsed.TotalSeconds -gt 20) { throw 'Missing comments file' }
        Start-Sleep -Milliseconds 100
    }
    Confirm-BridgePage '1'
    . $openBridgeComments
}
Invoke-BridgeButton $list 'Open mark'
$null = Wait-SuiteElement 'Comments on page 3'
$null = Wait-SuiteElement "2. Note   $([char]0x00B7)   Read only"
$comment = Wait-SuiteElement 'Comment' -Edit
$review = Get-FormDialogWindow $comment 'Page comments'
$value = $comment.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
if (-not $value.Current.IsReadOnly -or $value.Current.Value -cne $note) {
    throw 'Wrong note selected or read-only state lost'
}
# Skip the unmarked middle page in both directions, checking the selected note each time.
foreach ($jump in @(
    @('Previous', '1', 'Add the upstream view to the site record.'),
    @('Next', '3', 'Match the west marker to photograph 04.')
)) {
    Invoke-BridgeButton $review "$($jump[0]) page with comments"
    $null = Wait-SuiteElement "Comments on page $($jump[1])"
    $comment = Wait-SuiteElement 'Comment' -Edit
    $review = Get-FormDialogWindow $comment 'Page comments'
    $value = $comment.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    if (-not $value.Current.IsReadOnly -or $value.Current.Value -cne $jump[2]) {
        throw "Wrong note after navigating to page $($jump[1])"
    }
}
Invoke-BridgeButton $review 'Close'
Confirm-BridgePage '3'

if ($DoubleClick) {
    # The previous jump selected the first mark. The icon must reopen the
    # second one, even though both belong to page three.
    Invoke-SuiteButton 'Fit page   Ctrl+0'
    Confirm-BridgePage '3'
    Start-Sleep -Milliseconds 400
    $null = Wait-SuiteElement 'Document page'
    $owner = Wait-SuiteElement $title
    $page = Get-BridgeControl $owner 'Document page'
    $bounds = $page.Current.BoundingRectangle
    Start-Sleep -Milliseconds 150
    $target.Refresh()
    $hwnd = $target.MainWindowHandle
    if ($target.HasExited -or $hwnd -eq [IntPtr]::Zero -or
        $owner.Current.NativeWindowHandle -ne $hwnd.ToInt64() -or
        $target.MainWindowTitle -cne $title -or $target.Path -ne $Executable -or
        $page.Current.ProcessId -ne $TestProcessId -or $page.Current.IsOffscreen -or
        -not $page.Current.IsEnabled -or -not $bounds.Equals($page.Current.BoundingRectangle) -or
        $bounds.Width -lt 150 -or $bounds.Height -lt 190 -or
        [Math]::Abs($bounds.Width / $bounds.Height - 612 / 792) -gt 0.01) {
        Write-Output "Bounds $bounds -> $($page.Current.BoundingRectangle), offscreen=$($page.Current.IsOffscreen), enabled=$($page.Current.IsEnabled), hwnd=$hwnd / $($owner.Current.NativeWindowHandle), title=$($target.MainWindowTitle -ceq $title), path=$($target.Path -eq $Executable)"
        throw 'No stable visible Letter page in the owned window'
    }
    $x = [int][Math]::Round($bounds.Left + $bounds.Width * 543 / 612)
    $y = [int][Math]::Round($bounds.Top + $bounds.Height * 653 / 792)
    Write-Output "Targeting the fitted drainage note in $application at $x,$y within $bounds"
    [BridgePicker]::DoubleClickNote($hwnd,$TestProcessId,$title,$x,$y,[bool]$AlignPointer)
    $null = Wait-SuiteElement 'Comments on page 3'
    $null = Wait-SuiteElement "2. Note   $([char]0x00B7)   Read only"
    $comment = Wait-SuiteElement 'Comment' -Edit
    $review = Get-FormDialogWindow $comment 'Page comments'
    $value = $comment.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    if (-not $value.Current.IsReadOnly -or $value.Current.Value -cne $note) {
        throw 'Double-click did not select the correct read-only note'
    }
    Invoke-BridgeButton $review 'Close'
    Confirm-BridgePage '3'
    Write-Output 'Confirmed double-click on drainage note'
}

Invoke-SuiteButton 'Tabs and windows'
Invoke-SuiteButton "Compare PDFs with shifted pages$([char]0x2026)"
$picker = Wait-SuiteElement 'Compare with PDF on disk'
$watch = [Diagnostics.Stopwatch]::StartNew()
do {
    if ($target.HasExited -or $picker.Current.ProcessId -ne $TestProcessId) { throw 'Lost picker' }
    if ([BridgePicker]::Choose($picker.Current.NativeWindowHandle,$TestProcessId,$selected)) { break }
    if ($watch.Elapsed.TotalSeconds -ge 10) { throw 'Native comparison picker unavailable' }
    Start-Sleep -Milliseconds 100
} while ($true)
$table = Wait-SuiteElement 'Page comparison'
$dialog = Get-FormDialogWindow $table 'Compare PDFs with shifted pages'
$null = Get-BridgeControl $dialog '2 findings'
Confirm-BridgeRows $table @("$([char]0x2014)|1|Unpaired disk", '2|3|Appearance')
if ((Get-BridgeControl $dialog 'Go to working page').Current.IsEnabled) {
    throw 'Unpaired cover offered an invalid jump'
}

# Override the automatic 1-to-2 match so a filter change alone cannot pass.
Invoke-BridgeButton $dialog 'Pair pages'
$disk = Wait-SuiteElement 'File on disk page'
$pairDialog = Get-FormDialogWindow $disk 'Pair pages'
$reset = Get-BridgeControl $pairDialog 'Use automatic pairing'
if ($reset.Current.IsEnabled) { throw 'Reset enabled without a pair' }
$range = $disk.GetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern)
$range.SetValue(3)
if ($range.Current.Value -ne 3) { throw 'Cannot select third page on disk' }
function Submit-BridgePair($pairDialog) {
    # The heading and the submit button have the same accessible name.
    $buttons = $pairDialog.FindAll($descendants, [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::Button))
    $submit = @($buttons | Where-Object { $_.Current.Name -ceq 'Pair pages' })
    if ($submit.Count -ne 1 -or $submit[0].Current.ProcessId -ne $TestProcessId -or
        $target.HasExited) { throw 'Missing owned pair submit button' }
    $submit[0].GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
}
Submit-BridgePair $pairDialog
$null = Wait-SuiteElement 'One manual pair. Check other suggestions and page numbers. Hidden changes may be missed.'
$table = Wait-SuiteElement 'Page comparison'
$dialog = Get-FormDialogWindow $table 'Compare PDFs with shifted pages'
Confirm-BridgeRows $table @("$([char]0x2014)|1|Unpaired disk", "$([char]0x2014)|2|Unpaired disk",
    '1|3|Appearance', "2|$([char]0x2014)|Unpaired working", '3|4|Looks alike')
# Choose the unpaired second working sheet, then pair it with the last disk page.
$grid = $table.GetCurrentPattern([System.Windows.Automation.GridPattern]::Pattern)
$cell = $grid.GetItem(3,0)
if ($cell.Current.ProcessId -ne $TestProcessId -or $cell.Current.Name -cne '2') {
    throw 'Missing second working sheet'
}
$selection = $cell.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern)
$selection.Select()
if (!$selection.Current.IsSelected) { throw 'Unpaired page not selected by UI Automation' }
Write-Output "Selected working page 2"
Invoke-BridgeButton $dialog 'Pair pages'
$disk = Wait-SuiteElement 'File on disk page'
$pairDialog = Get-FormDialogWindow $disk 'Pair pages'
$working = Get-BridgeControl $pairDialog 'Working page'
if ($working.GetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern).Current.Value -ne 2) {
    throw "Second pair started on working page $($working.GetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern).Current.Value)"
}
$disk.GetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern).SetValue(4)
Submit-BridgePair $pairDialog
$null = Wait-SuiteElement '2 manual pairs. Check other suggestions and page numbers. Hidden changes may be missed.'
$table = Wait-SuiteElement 'Page comparison'
$dialog = Get-FormDialogWindow $table 'Compare PDFs with shifted pages'
Confirm-BridgeRows $table @("$([char]0x2014)|1|Unpaired disk", "$([char]0x2014)|2|Unpaired disk",
    '1|3|Appearance', '2|4|Appearance', "3|$([char]0x2014)|Unpaired working")
Write-Output 'Verified two manual pairs and unpaired final sheet'
Invoke-BridgeButton $dialog 'Pair pages'
$reset = Wait-SuiteElement 'Use automatic pairing'
$pairDialog = Get-FormDialogWindow $reset 'Pair pages'
Invoke-BridgeButton $pairDialog 'Use automatic pairing'
$null = Wait-SuiteElement 'Suggested pairs by appearance. Check page numbers. Fine details and hidden changes may be missed.'
$table = Wait-SuiteElement 'Page comparison'
$dialog = Get-FormDialogWindow $table 'Compare PDFs with shifted pages'
Confirm-BridgeRows $table @("$([char]0x2014)|1|Unpaired disk", '2|3|Appearance')
Write-Output "Verified manual pair and restored suggestions"

# Export while filtered. The Python verifier reopens all four rows.
Invoke-BridgeButton $dialog 'Save comparison list as CSV'
$caption = 'Save all comparison rows'
$picker = Wait-SuiteElement $caption
$watch = [Diagnostics.Stopwatch]::StartNew()
do {
    if ($target.HasExited -or $picker.Current.ProcessId -ne $TestProcessId -or
        (Test-Path -LiteralPath $csv)) { throw 'Lost CSV picker or occupied destination' }
    if ([ManagementDialog]::Choose($picker.Current.NativeWindowHandle,$TestProcessId,
            $caption,'Bridge notes - comparison.csv',$csv)) { break }
    if ($watch.Elapsed.TotalSeconds -gt 10) { throw 'Cannot identify the CSV picker' }
    Start-Sleep -Milliseconds 100
} while ($true)

$watch = [Diagnostics.Stopwatch]::StartNew()
while (-not [IO.File]::Exists($csv)) {
    if ($target.HasExited -or $watch.Elapsed.TotalSeconds -gt 20) { throw 'CSV was not written' }
    Start-Sleep -Milliseconds 100
}
Confirm-BridgePage '3'
$watch = [Diagnostics.Stopwatch]::StartNew()
do {
    if ($target.HasExited -or $watch.Elapsed.TotalSeconds -gt 8) { throw "No clean $application window" }
    if ([ManagementDialog]::CloseClean($TestProcessId,$title)) { break }
    Start-Sleep -Milliseconds 100
} while ($true)
if (-not $target.WaitForExit(12000)) { throw "$application did not exit in time" }
Write-Output "Confirmed bridge review in $application, page 3 note, shifted findings, CSV creation and clean exit"
