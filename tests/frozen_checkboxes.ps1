# Called only by tests.frozen_checkboxes on its private generated form and Reader.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [switch]$Radio,
      [switch]$Dropdown,
      [switch]$Text,
      [switch]$Handoff,
      [switch]$Exchange,
      [switch]$Editor)
$ErrorActionPreference = 'Stop'
if ($Dropdown -and -not $Radio) { throw 'Dropdown check requires the radio fixture' }
if ($Text -and -not $Dropdown) { throw 'Text check requires the radio and dropdown fixture' }
if ($Handoff -and -not $Text) { throw 'Handoff needs the full form fixture' }
if ($Exchange -and (!$Handoff -or $env:ASTRA_CHECK_DESKTOP -notmatch '^AstraCheck[0-9a-f]{32}$')) {
    throw 'JSON requires private handoff'
}
if ($Editor -and !$Exchange) { throw 'Editor launch needs JSON review' }
$launcher = if ($Editor) { 'Editor' } else { 'Reader' }
$other = if ($Editor) { 'Reader' } else { 'Editor' }
$folder = (Get-Location).ProviderPath
$run = Split-Path -Parent $folder
$base = Join-Path (Split-Path -Parent $PSScriptRoot) 'build\checkboxes-ui'
$Fixture = 'Equipment.pdf'
$outputName = if ($Radio) { 'Equipment - filled.pdf' } else { 'Equipment - checked.pdf' }
$copy = Join-Path $folder $outputName
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:TEMP -or
    [IO.Path]::GetFileName($folder) -cne 'profile' -or
    (Split-Path -Parent $run) -ne $base -or (Split-Path -Leaf $run) -notmatch '^run-[a-z0-9_]{8}$' -or
    [IO.Path]::GetFileName($Executable) -cne "$launcher.exe" -or
    -not [IO.File]::Exists((Join-Path $folder $Fixture)) -or (Test-Path -LiteralPath $copy)) {
    throw 'Unexpected checkbox profile, Reader or fixture'
}
. (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')
$title = "$Fixture $([char]0x2014) XpeditePdf $launcher"

# Only the two owned dialog handles receive messages. Never send global input.
# Windows may omit the native filename and Save controls from the UIA subtree.
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class CheckboxDialogs {
    delegate bool Visit(IntPtr hwnd, IntPtr value);
    [DllImport("user32")] static extern bool EnumChildWindows(IntPtr parent, Visit visit, IntPtr value);
    [DllImport("user32")] static extern uint GetWindowThreadProcessId(IntPtr h, out int pid);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder buf, int length);
    [DllImport("user32")] static extern int GetDlgCtrlID(IntPtr h);
    [DllImport("user32")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32")] static extern bool IsWindowEnabled(IntPtr h);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern IntPtr SendMessage(IntPtr h,uint msg,IntPtr w,StringBuilder b);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern bool PostMessage(IntPtr h,uint msg,IntPtr w,IntPtr l);
    static string Read(IntPtr h) {
        StringBuilder b=new StringBuilder(4096);
        SendMessage(h,13,(IntPtr)b.Capacity,b);
        return b.ToString();
    }
    static bool Owned(IntPtr h,int pid,string cls) {
        int owner; GetWindowThreadProcessId(h,out owner);
        var b=new StringBuilder(100);
        GetClassName(h,b,b.Capacity);
        return owner==pid && IsWindowVisible(h) && (cls==null || b.ToString()==cls);
    }
    public static void Press(IntPtr dialog, int pid, bool radio, bool down, bool text) {
        string caption=text ? "Review form fields" : radio ? "Review form choices" : "Review checkboxes";
        if(!Owned(dialog,pid,null) || !IsWindowEnabled(dialog) || Read(dialog)!=caption || (down && !radio))
            throw new Exception("Expected the owned form review dialog");
        int key=down ? 40 : 32, scan=down ? 0x1500001 : 0x390001;
        if(!PostMessage(dialog,256,(IntPtr)key,(IntPtr)scan) ||
           !PostMessage(dialog,257,(IntPtr)key,(IntPtr)(scan|unchecked((int)0xc0000000))))
            throw new Exception("Cannot send a key to the review dialog");
    }
    public static void NextControl(IntPtr dialog,int pid,bool text) {
        string caption=text ? "Review form fields" : "Review form choices";
        if(!Owned(dialog,pid,null) || !IsWindowEnabled(dialog) || Read(dialog)!=caption)
            throw new Exception("Expected the owned form review dialog");
        if(!PostMessage(dialog,256,(IntPtr)9,(IntPtr)0xF0001) ||
           !PostMessage(dialog,257,(IntPtr)9,(IntPtr)unchecked((int)0xc00F0001)))
            throw new Exception("Could not move focus to the choice");
    }
    public static bool Data(IntPtr dialog,int pid,string path,bool exporting) {
        string leaf=System.IO.Path.GetFileName(path);
        if(leaf!="Original.json" && leaf!="Changed.json") throw new Exception("Wrong JSON fixture");
        string caption=exporting ? "Export form data" : "Import form data";
        if(!Owned(dialog,pid,"#32770") || Read(dialog)!=caption) return false;
        IntPtr input=IntPtr.Zero,button=IntPtr.Zero;
        int fields=0,buttons=0;
        EnumChildWindows(dialog,delegate(IntPtr h,IntPtr arg) {
            if(Owned(h,pid,"Edit")) {
                string value=Read(h);
                if(exporting ? (value=="Form values" || value=="Form values.json") :
                   (value=="" && GetDlgCtrlID(h)==1148)) { input=h; fields++; }
            }
            if(Owned(h,pid,"Button") && GetDlgCtrlID(h)==1) { button=h; buttons++; }
            return true;
        },IntPtr.Zero);
        if(fields!=1 || buttons!=1) return false;
        SendMessage(input,12,IntPtr.Zero,new StringBuilder(path));
        if(Read(input)!=path || System.IO.File.Exists(path)==exporting || System.IO.Directory.Exists(path)
           || !Owned(button,pid,"Button") || !PostMessage(button,245,IntPtr.Zero,IntPtr.Zero))
            throw new Exception("Cannot confirm private JSON path");
        return true;
    }
    public static bool Save(IntPtr dialog,int pid,string path,bool radio) {
        string caption=radio ? "Save form copy" : "Save checked copy";
        string stem=radio ? "Equipment - filled" : "Equipment - checked";
        if(!Owned(dialog,pid,"#32770") || Read(dialog)!=caption ||
           System.IO.Path.GetFileName(path)!=stem+".pdf") return false;
        IntPtr input=IntPtr.Zero,save=IntPtr.Zero;
        int fields=0, buttons=0;
        EnumChildWindows(dialog,delegate(IntPtr h,IntPtr arg) {
            if(Owned(h,pid,"Edit")) {
                string value=Read(h);
                if(value==stem || value==stem+".pdf" || value==path) {
                    input=h; fields++;
                }
            }
            if(Owned(h,pid,"Button") && GetDlgCtrlID(h)==1) { save=h; buttons++; }
            return true;
        },IntPtr.Zero);
        if(fields!=1 || buttons!=1 || !IsWindowEnabled(save)) return false;
        // Bind the proposed name to the absolute private destination before accepting.
        SendMessage(input,12,IntPtr.Zero,new StringBuilder(path));
        if(Read(input)!=path || System.IO.File.Exists(path) || System.IO.Directory.Exists(path))
            throw new Exception("Unsafe destination for the checked copy");
        if(!Owned(save,pid,"Button") || !PostMessage(save,245,IntPtr.Zero,IntPtr.Zero))
            throw new Exception("Could not confirm the checked-copy dialog");
        return true;
    }
}
"@

function Wait-CheckboxDialog([string]$Caption) {
    # A native picker can be nested below the review in the process UIA tree.
    $byName = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::NameProperty, $Caption)
    $watch = [Diagnostics.Stopwatch]::StartNew()
    do {
        if ($target.HasExited) { throw 'Reader exited before dialog opened' }
        foreach ($window in $desktop.FindAll($children,$processFilter)) {
            try {
                foreach ($dialog in @($window) + @($window.FindAll($descendants,$byName))) {
                    if ($dialog.Current.Name -ceq $Caption -and $dialog.Current.ProcessId -eq $TestProcessId -and
                        $dialog.Current.ClassName -ceq '#32770' -and $dialog.Current.IsEnabled -and
                        $dialog.Current.NativeWindowHandle) { return $dialog }
                }
            } catch [System.Windows.Automation.ElementNotAvailableException] { continue }
        }
        Start-Sleep -Milliseconds 80
    } while ($watch.Elapsed.TotalSeconds -lt 12)
    throw "Missing owned dialog $Caption"
}

function Confirm-CheckboxRows($Table, [string]$First, [string]$Desk = 'West landing',
                              [string]$Equipment = 'Survey tripod', [string]$Borrower = 'Sam Rivera',
                              [switch]$RowsOnly) {
    $grid = $Table.GetCurrentPattern([System.Windows.Automation.GridPattern]::Pattern)
    if ($grid.Current.RowCount -ne $rowCount -or $grid.Current.ColumnCount -ne 4) {
        throw 'Unexpected review columns or box count'
    }
    $expected = @(
        "Carry case included|1|Checked|$First",
        'Spare base plate included|1|Empty|Empty',
        'Equipment returned to stores|2|Empty|Empty'
    )
    if ($Radio) { $expected += "Return desk|2|West landing|$Desk" }
    if ($Dropdown) { $expected += "Equipment type|1|Survey tripod|$Equipment" }
    if ($Text) { $expected += "Borrower name|1|Sam Rivera|$Borrower" }
    for ($row = 0; $row -lt $expected.Count; $row++) {
        $cells = foreach ($column in 0..3) {
            $cell = $grid.GetItem($row, $column)
            if ($target.HasExited -or $null -eq $cell -or $cell.Current.ProcessId -ne $TestProcessId) {
                throw 'Missing review cell'
            }
            $cell.Current.Name
        }
        if (($cells -join '|') -cne $expected[$row]) { throw "Incorrect checkbox row $row" }
    }
    if ($RowsOnly -or $Desk -eq 'Main workshop') { return }  # Selection may be a text or combo row.
    $control = Wait-SuiteElement 'Checked in new copy'
    $state = $control.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern)
    $wanted = if ($First -eq 'Checked') {
        [System.Windows.Automation.ToggleState]::On
    } else {
        [System.Windows.Automation.ToggleState]::Off
    }
    if ($state.Current.ToggleState -ne $wanted) {
        throw 'Selection preview disagrees with the first checkbox'
    }
}

function Set-ReviewTableFocus($Table) {
    if ($target.HasExited -or $Table.Current.ProcessId -ne $TestProcessId) {
        throw 'Lost the owned review table'
    }
    $Table.SetFocus()
    $focused = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::HasKeyboardFocusProperty, $true)
    $timer = [Diagnostics.Stopwatch]::StartNew()
    while (-not $Table.Current.HasKeyboardFocus -and $null -eq $Table.FindFirst($descendants, $focused)) {
        if ($target.HasExited -or $timer.ElapsedMilliseconds -ge 4000) {
            throw 'Review table did not receive keyboard focus'
        }
        Start-Sleep -Milliseconds 50
    }
}

function Select-ReviewChoice($Dialog, $Table, [int]$Steps, [string]$Before, [string]$After, [int]$Changed) {
    # The visible label and the combo share their accessible name.
    $name = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::NameProperty, 'Choice in new copy')
    $kind = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::ComboBox)
    $filter = [System.Windows.Automation.AndCondition]::new($name, $kind)
    Set-ReviewTableFocus $Table
    foreach ($step in 1..$Steps) {
        if ($target.HasExited) { throw 'Reader exited before row selection' }
        [CheckboxDialogs]::Press($Dialog.Current.NativeWindowHandle, $TestProcessId, $true, $true, $Text.IsPresent)
    }
    $timer = [Diagnostics.Stopwatch]::StartNew()
    do {
        if ($target.HasExited) { throw 'Reader exited before combo appeared' }
        $combo = $Dialog.FindFirst($descendants, $filter)
        if ($null -ne $combo -and $combo.Current.ProcessId -eq $TestProcessId -and
            $combo.Current.IsEnabled -and -not $combo.Current.IsOffscreen) {
            # Qt reuses the same combo on the next row. Wait for its new options.
            $choice = $combo.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
            if ($choice.Current.Value -ceq $Before) { break }
        }
        if ($timer.Elapsed.TotalSeconds -ge 10) { throw 'Expected original form choice' }
        Start-Sleep -Milliseconds 80
    } while ($true)
    [CheckboxDialogs]::NextControl($Dialog.Current.NativeWindowHandle, $TestProcessId, $Text.IsPresent)
    $timer.Restart()
    while (-not $combo.Current.HasKeyboardFocus) {
        if ($timer.ElapsedMilliseconds -ge 2500) {
            $focused=[System.Windows.Automation.AutomationElement]::FocusedElement
            if ($focused.Current.ProcessId -eq $TestProcessId) {
                Write-Output "Review focus $($focused.Current.Name) $($focused.Current.ControlType.ProgrammaticName)"
            }
            throw 'Choice did not receive keyboard focus'
        }
        Start-Sleep -Milliseconds 50
    }
    if ($target.HasExited -or $combo.Current.ProcessId -ne $TestProcessId -or
        $choice.Current.Value -cne $Before) { throw 'Lost the original form choice' }
    [CheckboxDialogs]::Press($Dialog.Current.NativeWindowHandle, $TestProcessId, $true, $true, $Text.IsPresent)
    Start-Sleep -Milliseconds 200
    Write-Output "Checked focused combo $($choice.Current.Value)"
    $null = Wait-SuiteElement "$Changed of $rowCount changed" -Seconds 4
    if ($choice.Current.Value -cne $After) { throw 'Incorrect new form choice' }
}

function Set-ReviewBorrower($Dialog, $Table) {
    Set-ReviewTableFocus $Table
    if ($target.HasExited) { throw 'Reader exited before text entry' }
    [CheckboxDialogs]::Press($Dialog.Current.NativeWindowHandle, $TestProcessId, $true, $true, $true)
    $entry = Wait-SuiteElement 'Text in new copy' -Edit
    $owner = Get-FormDialogWindow $entry 'Review form fields'
    if ($target.HasExited -or $entry.Current.ProcessId -ne $TestProcessId -or
        $entry.Current.IsOffscreen -or $owner.Current.NativeWindowHandle -ne $Dialog.Current.NativeWindowHandle) {
        throw 'Missing text entry in the owned form review'
    }
    $value = $entry.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    if ($value.Current.IsReadOnly -or $value.Current.Value -cne 'Sam Rivera') {
        throw 'Unexpected original text or read-only field'
    }
    $value.SetValue('Morgan Lee')
    $null = Wait-SuiteElement "4 of $rowCount changed" -Seconds 4
    if ($value.Current.Value -cne 'Morgan Lee') { throw 'Unexpected new text draft' }
}

. "$PSScriptRoot\frozen_pages_helpers.ps1"
function Invoke-FormData([string]$File, [bool]$Exporting) {
    $path = Join-Path $folder $File
    if ($Exporting) {
        Invoke-SuiteMenu "Export values to JSON$([char]0x2026)" 'Form data'
        $null = Wait-SuiteElement 'Export form data?'
        Invoke-SuiteButton 'Yes'
        $picker = Wait-CheckboxDialog 'Export form data'
    } else {
        Invoke-SuiteMenu "Import values from JSON$([char]0x2026)" 'Form data'
        $picker = Wait-CheckboxDialog 'Import form data'
    }
    $timer = [Diagnostics.Stopwatch]::StartNew()
    while (-not [CheckboxDialogs]::Data($picker.Current.NativeWindowHandle,$TestProcessId,$path,$Exporting)) {
        if ($target.HasExited -or $timer.ElapsedMilliseconds -gt 8000) { throw 'Lost JSON picker' }
        Start-Sleep -Milliseconds 80
    }
    if ($Exporting) {
        $timer.Restart()
        while (![IO.File]::Exists($path)) {
            if ($target.HasExited -or $timer.ElapsedMilliseconds -gt 8000) { throw 'No JSON file' }
            Start-Sleep -Milliseconds 80
        }
        $null = Wait-SuiteElement 'Form data'
        Write-Output "Verified publication of $File"
    } else {
        $null = Wait-SuiteElement 'Replace draft values?'
        Invoke-SuiteButton 'Yes'
        # The caller verifies the new count and all reviewed cells.
    }
}
function Confirm-FormExchange {
    Invoke-FormData 'Original.json' $false
    $null = Wait-SuiteElement '0 of 6 changed'
    Confirm-CheckboxRows $table 'Checked' 'West landing' 'Survey tripod' 'Sam Rivera' -RowsOnly
    Invoke-FormData 'Changed.json' $false
    $null = Wait-SuiteElement '4 of 6 changed'
    Confirm-CheckboxRows $table 'Empty' 'Main workshop' 'Range pole' 'Morgan Lee'
    Write-Output 'Verified JSON round trip'
}
$rowCount = if ($Text) { 6 } elseif ($Dropdown) { 5 } elseif ($Radio) { 4 } else { 3 }
$locations = if ($Radio) { '8 locations' } else { '6 locations' }
$caption = if ($Text) { 'Review form fields' } elseif ($Radio) { 'Review form choices' } else { 'Review checkboxes' }
$tableName = if ($Text) { 'Form fields to review' } elseif ($Radio) { 'Form choices' } else { 'Checkboxes in this form' }
$saveTitle = if ($Radio) { 'Save form copy' } else { 'Save checked copy' }
$message = if ($Text) { 'Saved 4 form changes. The original is still open.' }
elseif ($Dropdown) { 'Saved 3 form changes. The original is still open.' }
elseif ($Radio) { 'Saved 2 form changes. The original is still open.' } else {
    'Saved 1 checkbox change. The original is still open.'
}
$null = Wait-SuiteElement $title
$null = Wait-SuiteElement 'Read only'
Confirm-SuitePage '1'
Invoke-SuiteButton 'Form fields'
$fields = Get-FormDialogWindow (Wait-SuiteElement 'Form field locations') 'Form fields'
$null = Wait-SuiteElement $locations
$optIns = @()
if ($Text) { $optIns += 'Include text fields' }
if ($Dropdown) { $optIns += 'Include dropdowns' }
foreach ($optIn in $optIns) {
    $include = Wait-SuiteElement $optIn
    $owner = Get-FormDialogWindow $include 'Form fields'
    if ($target.HasExited -or $include.Current.ProcessId -ne $TestProcessId -or
        $include.Current.ControlType -ne [System.Windows.Automation.ControlType]::CheckBox -or
        $owner.Current.NativeWindowHandle -ne $fields.Current.NativeWindowHandle) {
        throw "Missing owned opt-in $optIn"
    }
    $toggle = $include.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern)
    if ($toggle.Current.ToggleState -ne [System.Windows.Automation.ToggleState]::Off) {
        throw "$optIn must start unchecked"
    }
    $toggle.Toggle()
    $timer = [Diagnostics.Stopwatch]::StartNew()
    while ($toggle.Current.ToggleState -ne [System.Windows.Automation.ToggleState]::On) {
        if ($target.HasExited -or $timer.Elapsed.TotalSeconds -ge 4) { throw 'Opt-in failed' }
        Start-Sleep -Milliseconds 50
    }
}
Invoke-SuiteButton $caption
$table = Wait-SuiteElement $tableName
$review = Get-FormDialogWindow $table $caption
$null = Wait-SuiteElement "0 of $rowCount changed"
Confirm-CheckboxRows $table 'Checked'
if ($Exchange) { Invoke-FormData 'Original.json' $true }
Set-ReviewTableFocus $table
if ($target.HasExited) { throw 'Reader exited before toggle' }
[CheckboxDialogs]::Press($review.Current.NativeWindowHandle, $TestProcessId, $Radio.IsPresent, $false, $Text.IsPresent)
$null = Wait-SuiteElement "1 of $rowCount changed"
$null = Wait-SuiteElement $saveTitle
Confirm-CheckboxRows $table 'Empty'
if ($Radio) {
    Select-ReviewChoice $review $table 3 'West landing' 'Main workshop' 2
    Confirm-CheckboxRows $table 'Empty' 'Main workshop'
}
if ($Dropdown) {
    Select-ReviewChoice $review $table 1 'Survey tripod' 'Range pole' 3
    Confirm-CheckboxRows $table 'Empty' 'Main workshop' 'Range pole'
}
if ($Text) {
    Set-ReviewBorrower $review $table
    Confirm-CheckboxRows $table 'Empty' 'Main workshop' 'Range pole' 'Morgan Lee'
}
if ($Handoff) {
    if ($Exchange) { Invoke-FormData 'Changed.json' $true; Confirm-FormExchange }
    $otherTitle = "* $Fixture $([char]0x2014) XpeditePdf $other"
    $returnTitle = "* $title"
    if ($Editor) { Invoke-SuiteButton 'Read in Reader' } else { Invoke-SuiteButton 'Edit in Editor' }
    $null = Wait-SuiteElement $otherTitle
    $null = Wait-SuiteElement 'Unsaved form changes'
    $null = Wait-SuiteElement 'Resume form'
    Confirm-SuitePage '1'
    if ($env:ASTRA_TOOLBAR_LAYOUT -eq '1') {
        if (!$env:ASTRA_CHECK_DESKTOP) { throw 'Expected private test desktop' }
        $settings = Join-Path $folder 'PDFToRuleThemAll\toolbars-v1.json'
        if (Test-Path -LiteralPath $settings) { throw 'Unexpected existing toolbar preferences' }
        Invoke-SuiteButton 'Tabs and windows'
        Invoke-SuiteButton "Customise toolbars$([char]0x2026)"
        $tools = Wait-SuiteElement 'Reader and Editor tools'
        $null = Get-FormDialogWindow $tools 'Customise toolbars'
        Invoke-SuiteButton 'Move down'
        $null = Wait-SuiteElement 'Move up'
        Invoke-SuiteButton 'Save layout'
        # UI Automation can still see the owner while the modal click is queued.
        $saveTimer = [Diagnostics.Stopwatch]::StartNew()
        while (-not [IO.File]::Exists($settings) -and $saveTimer.ElapsedMilliseconds -lt 5000) {
            Start-Sleep -Milliseconds 50
        }
        $null = Wait-SuiteElement 'Resume form'
        $null = Wait-SuiteElement $otherTitle
        $null = Wait-SuiteElement 'Unsaved form changes'
        Confirm-SuitePage '1'
        if (-not [IO.File]::Exists($settings)) { throw 'No saved toolbar layout' }
        Write-Output 'Confirmed toolbar move while preserving form draft'
    }
    Invoke-SuiteButton 'Next page   PgDown'
    $null = Wait-SuiteElement 'Previous page   PgUp'
    Confirm-SuitePage '2'
    Invoke-SuiteButton 'Resume form'
    $table = Wait-SuiteElement $tableName
    $null = Get-FormDialogWindow $table $caption
    $null = Wait-SuiteElement "4 of $rowCount changed"
    Confirm-CheckboxRows $table 'Empty' 'Main workshop' 'Range pole' 'Morgan Lee'
    if ($Exchange) { Confirm-FormExchange }
    if ($Editor) { Invoke-SuiteButton 'Edit in Editor' } else { Invoke-SuiteButton 'Read in Reader' }
    $null = Wait-SuiteElement $returnTitle
    $null = Wait-SuiteElement 'Unsaved form changes'
    Confirm-SuitePage '2'
    Invoke-SuiteButton 'Previous page   PgUp'
    $null = Wait-SuiteElement 'Next page   PgDown'
    Confirm-SuitePage '1'
    Invoke-SuiteButton 'Resume form'
    $table = Wait-SuiteElement $tableName
    $null = Get-FormDialogWindow $table $caption
    $null = Wait-SuiteElement "4 of $rowCount changed"
    Confirm-CheckboxRows $table 'Empty' 'Main workshop' 'Range pole' 'Morgan Lee'
    Write-Output 'Confirmed four unsaved choices across both mode changes and pages'
}
Invoke-SuiteButton $saveTitle
$picker = Wait-CheckboxDialog $saveTitle
$watch = [Diagnostics.Stopwatch]::StartNew()
do {
    if ($target.HasExited) { throw 'Unexpected Reader exit before publication' }
    $accepted = [CheckboxDialogs]::Save($picker.Current.NativeWindowHandle, $TestProcessId, $copy, $Radio.IsPresent)
    if (-not $accepted) { Start-Sleep -Milliseconds 100 }
} while (-not $accepted -and $watch.Elapsed.TotalSeconds -lt 10)
if (-not $accepted) { throw "Cannot identify the exact $saveTitle dialog" }
$null = Wait-SuiteElement $message
$null = Wait-SuiteElement 'Read only'
$null = Wait-SuiteElement $title
Confirm-SuitePage '1'
if (-not [IO.File]::Exists($copy)) { throw 'No checked copy was written' }
$recovery = Join-Path $folder 'PDFToRuleThemAll\Recovery'
if ([IO.Directory]::Exists($recovery) -and [IO.Directory]::GetFileSystemEntries($recovery).Length) {
    throw 'Checkbox export created a journal or lease'
}
$watch.Restart()
do {
    if ($target.HasExited) { throw 'Unexpected Reader exit before close' }
    $target.Refresh()
    if ([ManagementDialog]::CloseClean($TestProcessId,$title)) { break }
    if ($watch.Elapsed.TotalSeconds -ge 8) { throw 'No clean Reader window' }
    Start-Sleep -Milliseconds 100
} while ($true)
if (-not $target.WaitForExit(12000)) { throw 'Reader did not exit cleanly' }
if ($Text) { Write-Output 'Confirmed text export' }
elseif ($Dropdown) { Write-Output 'Confirmed dropdown export' }
elseif ($Radio) { Write-Output 'Confirmed radio export' }
else { Write-Output 'Confirmed checkbox export' }
