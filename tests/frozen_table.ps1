# Called only by tests.frozen_table for its disposable private ledger and Editor.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$SourceSHA256,
      [switch]$Csv)
$ErrorActionPreference = 'Stop'

function Get-LedgerDigest([string]$Path) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $inputFile = [IO.File]::OpenRead($Path)
        try { return [BitConverter]::ToString($sha.ComputeHash($inputFile)).Replace('-','') }
        finally { $inputFile.Dispose() }
    } finally { $sha.Dispose() }
}

$folder = (Get-Location).ProviderPath
$run = Split-Path -Parent $folder
$base = Join-Path (Split-Path -Parent $PSScriptRoot) 'build\table-ui'
$Fixture = 'Ledger.pdf'
$source = Join-Path $folder $Fixture
$filename = if ($Csv) { 'Ledger - page 1 table 1.csv' } else { 'Ledger - page 1 table 2.xlsx' }
$output = Join-Path $folder $filename
$journal = Join-Path $folder 'PDFToRuleThemAll\Recovery'
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:TEMP -or
    (Split-Path -Leaf $folder) -cne 'profile' -or (Split-Path -Parent $run) -ne $base -or
    (Split-Path -Leaf $run) -cnotmatch '^run-[a-z0-9_]{8}$' -or
    [IO.Path]::GetFileName($Executable) -cne 'Editor.exe' -or
    -not [IO.File]::Exists($source) -or (Test-Path -LiteralPath $output) -or
    (Get-LedgerDigest $source) -ne $SourceSHA256) {
    throw 'Unexpected Editor, private profile, ledger or output path'
}
. (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')
$title = "$Fixture $([char]0x2014) XpeditePdf Editor"
$caption = if ($Csv) { 'Export table to CSV' } else { 'Export table to Excel' }
$preview = if ($Csv) { 'CSV preview' } else { 'Worksheet preview' }

# Non-editable Qt combo boxes expose a read-only value. Address arrows only
# to the matching modal HWND. The Save picker has its own native title.
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class TableDialogs {
    delegate bool Visit(IntPtr h,IntPtr arg);
    [DllImport("user32")] static extern bool EnumWindows(Visit fn,IntPtr arg);
    [DllImport("user32")] static extern bool EnumChildWindows(IntPtr parent,Visit fn,IntPtr arg);
    [DllImport("user32")] static extern uint GetWindowThreadProcessId(IntPtr h,out int pid);
    [DllImport("user32")] static extern int GetDlgCtrlID(IntPtr h);
    [DllImport("user32")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32")] static extern bool IsWindowEnabled(IntPtr h);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr h,StringBuilder b,int n);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern IntPtr SendMessage(IntPtr h,uint msg,IntPtr w,StringBuilder b);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern bool PostMessage(IntPtr h,uint msg,IntPtr w,IntPtr l);
    static bool Owned(IntPtr h,int pid,string kind) {
        int owner; GetWindowThreadProcessId(h,out owner);
        if(owner!=pid || !IsWindowVisible(h) || !IsWindowEnabled(h)) return false;
        if(kind==null) return true;
        var b=new StringBuilder(100);
        GetClassName(h,b,b.Capacity);
        return b.ToString()==kind;
    }
    static string Read(IntPtr h) {
        var b=new StringBuilder(4096);
        SendMessage(h,13,(IntPtr)b.Capacity,b);
        return b.ToString();
    }
    public static void Step(IntPtr h,int pid,string caption,bool previous) {
        IntPtr key=(IntPtr)(previous ? 38 : 40);
        if((caption!="Export" && caption!="Export table to Excel" && caption!="Export table to CSV") ||
           (previous && caption!="Export table to CSV") ||
           !Owned(h,pid,null) || Read(h)!=caption ||
           !PostMessage(h,256,key,(IntPtr)1) ||
           !PostMessage(h,257,key,(IntPtr)1))
            throw new Exception("Lost the owned table selector");
    }
    public static bool Save(int pid,string path,bool csv) {
        string stem=csv ? "Ledger - page 1 table 1" : "Ledger - page 1 table 2";
        string proposal=stem+(csv ? ".csv" : ".xlsx");
        string caption=csv ? "Save CSV" : "Save XLSX";
        if(System.IO.Path.GetFileName(path)!=proposal || System.IO.Path.GetFullPath(path)!=path)
            throw new Exception("Wrong private output filename");
        IntPtr picker=IntPtr.Zero, input=IntPtr.Zero, save=IntPtr.Zero;
        int dialogs=0, fields=0, buttons=0;
        EnumWindows(delegate(IntPtr h,IntPtr arg) {
            if(Owned(h,pid,"#32770") && Read(h)==caption) { picker=h; dialogs++; }
            return true;
        },IntPtr.Zero);
        if(dialogs!=1) return false;
        EnumChildWindows(picker,delegate(IntPtr h,IntPtr arg) {
            if(Owned(h,pid,"Edit")) {
                string value=Read(h);
                if(value==stem || value==proposal || value==path) { input=h; fields++; }
            }
            if(Owned(h,pid,"Button") && GetDlgCtrlID(h)==1) { save=h; buttons++; }
            return true;
        },IntPtr.Zero);
        if(fields!=1 || buttons!=1 || !Owned(input,pid,"Edit")) return false;
        SendMessage(input,12,IntPtr.Zero,new StringBuilder(path));
        if(Read(input)!=path || !Owned(picker,pid,"#32770") || Read(picker)!=caption ||
           !Owned(save,pid,"Button") || GetDlgCtrlID(save)!=1 ||
           System.IO.File.Exists(path) || System.IO.Directory.Exists(path) ||
           !PostMessage(save,245,IntPtr.Zero,IntPtr.Zero))
            throw new Exception("Cannot confirm the private table destination");
        return true;
    }
}
"@

function Select-LedgerOption($Dialog, [string]$Name, [string]$First, [string[]]$Next, [switch]$Previous) {
    $kind = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::ComboBox)
    $combos = $Dialog.FindAll($descendants,$kind)
    if ($target.HasExited -or $combos.Count -ne 1 -or $combos[0].Current.ProcessId -ne $TestProcessId) {
        throw 'Expected exactly one selector in the owned dialog'
    }
    $combo = $combos[0]
    $value = $combo.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    if (($value.Current.Value -replace '\s+',' ') -cne $First) { throw "Wrong initial choice for $Name" }
    $combo.SetFocus()
    foreach ($choice in $Next) {
        if ($target.HasExited -or $combo.Current.ProcessId -ne $TestProcessId) { throw 'Lost selector' }
        [TableDialogs]::Step($Dialog.Current.NativeWindowHandle,$TestProcessId,$Name,$Previous.IsPresent)
        $watch = [Diagnostics.Stopwatch]::StartNew()
        while (($value.Current.Value -replace '\s+',' ') -cne $choice) {
            if ($target.HasExited -or $watch.Elapsed.TotalSeconds -ge 4) { throw "Cannot select $choice" }
            Start-Sleep -Milliseconds 60
        }
    }
}

function Confirm-LedgerGrid($Dialog, [string[]]$Rows, [int]$Columns) {
    $table = Wait-SuiteElement $preview
    $owner = Get-FormDialogWindow $table $caption
    if ($owner.Current.NativeWindowHandle -ne $Dialog.Current.NativeWindowHandle) {
        throw 'Wrong worksheet preview dialog'
    }
    $grid = $table.GetCurrentPattern([System.Windows.Automation.GridPattern]::Pattern)
    if ($grid.Current.RowCount -ne $Rows.Count -or $grid.Current.ColumnCount -ne $Columns) {
        throw 'Unexpected preview dimensions'
    }
    for ($r=0; $r -lt $Rows.Count; $r++) {
        $cells = for ($c=0; $c -lt $Columns; $c++) {
            $cell = $grid.GetItem($r,$c)
            if ($target.HasExited -or $null -eq $cell -or $cell.Current.ProcessId -ne $TestProcessId) {
                throw 'Missing preview cell in owned process'
            }
            [string]$cell.Current.Name
        }
        if (($cells -join '|') -cne $Rows[$r]) { throw "Unexpected worksheet preview row $r" }
    }
}

function Confirm-BlockedCsv($Dialog) {
    # Wait-SuiteElement accepts only enabled controls. Inspect the owned button directly.
    $byName = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::NameProperty, 'Save CSV')
    $buttons = $Dialog.FindAll($descendants,$byName)
    if ($target.HasExited -or $buttons.Count -ne 1 -or $buttons[0].Current.ProcessId -ne $TestProcessId -or
        $buttons[0].Current.ControlType -ne [System.Windows.Automation.ControlType]::Button -or
        $buttons[0].Current.IsEnabled) { throw 'Save CSV should be disabled for table 2' }
    $notice = Wait-SuiteElement 'CSV import guidance'
    $owner = Get-FormDialogWindow $notice $caption
    $address = Get-FormDialogWindow (Wait-SuiteElement 'C2') $caption
    if ($owner.Current.NativeWindowHandle -ne $Dialog.Current.NativeWindowHandle -or
        $address.Current.NativeWindowHandle -ne $Dialog.Current.NativeWindowHandle) {
        throw 'Wrong CSV guidance or address dialog'
    }
    $pattern = $null
    $warning = ''
    if ($notice.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern,[ref]$pattern)) {
        $warning = $pattern.Current.Value
    }
    if (-not $warning -and $notice.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern,[ref]$pattern)) {
        $warning = $pattern.DocumentRange.GetText(512)
    }
    if ($warning -cnotlike 'CSV blocked. C2 could be read as a formula.*' -or
        [IO.Directory]::GetFiles($folder,'*.csv').Length) { throw 'Missing C2 explanation or unexpected CSV' }
    Write-Output 'Table 2 blocked at C2 with Save CSV disabled'
}

$null = Wait-SuiteElement $title
$null = Wait-SuiteElement 'Original preserved'
$null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
Confirm-SuitePage '1'
Invoke-SuiteButton 'Export'
. (Join-Path $PSScriptRoot 'frozen_export_label.ps1')
$label = $exportLabel
$format = Get-FormDialogWindow (Wait-SuiteElement $label) 'Export'
$options = @('PNG','JPEG','TIFF','TXT','JSON','DOCX','XLSX')
if ($Csv) { $options += 'CSV' }
Select-LedgerOption $format 'Export' 'PDF' $options
Invoke-SuiteButton 'OK'
$dialog = Get-FormDialogWindow (Wait-SuiteElement 'Table to export') $caption
$crews = @('Crew|Station|Shift','North|West pier|05:00','South|Dock 4|06:30')
Confirm-LedgerGrid $dialog $crews 3
$first = "Table 1 of 2 $([char]0x00B7) 3 rows, 3 columns"
$second = "Table 2 of 2 $([char]0x00B7) 5 rows, 4 columns"
Select-LedgerOption $dialog $caption $first @($second)
Confirm-LedgerGrid $dialog @(
    'Ticket|Equipment|Reference|Quantity',
    '00123|Survey tripod|=1+2|+037.00',
    '00901|Range pole|01/08/26|14',
    "01210|Caf$([char]0x00E9), west|O'Neil & Sons|",
    '01244|Protective case|@desk|001'
) 4
if ($Csv) {
    Confirm-BlockedCsv $dialog
    Select-LedgerOption $dialog $caption $second @($first) -Previous
    Confirm-LedgerGrid $dialog $crews 3
    Invoke-SuiteButton 'Save CSV'
} else {
    Invoke-SuiteButton 'Save XLSX'
}
$watch = [Diagnostics.Stopwatch]::StartNew()
do {
    if ($target.HasExited) { throw 'Editor exited before saving the table' }
    $chosen = [TableDialogs]::Save($TestProcessId,$output,$Csv.IsPresent)
    if (-not $chosen) { Start-Sleep -Milliseconds 100 }
} while (-not $chosen -and $watch.Elapsed.TotalSeconds -lt 10)
if (-not $chosen) { throw 'Could not confirm the exact table picker and proposal' }
$result = if ($Csv) { 'Exported 3 rows and 3 columns to CSV.' } else { 'Exported 5 rows and 4 columns to Excel.' }
$null = Wait-SuiteElement $result
$null = Wait-SuiteElement 'Original preserved'
Confirm-SuitePage '1'
if (-not [IO.File]::Exists($output) -or (Get-LedgerDigest $source) -ne $SourceSHA256 -or
    ([IO.Directory]::Exists($journal) -and [IO.Directory]::GetFileSystemEntries($journal).Length)) {
    throw 'Unexpected table export, original or recovery state'
}
$owner = Wait-SuiteElement $title
if ($target.HasExited -or $owner.Current.ProcessId -ne $TestProcessId -or
    -not $owner.Current.IsEnabled -or $owner.Current.Name -cne $title) {
    throw 'Expected the original clean Editor'
}
$owner.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern).Close()
if (-not $target.WaitForExit(12000)) { throw 'Editor did not exit normally' }
if ($Csv) { Write-Output 'Confirmed C2 blocked and first table CSV' }
else { Write-Output 'Confirmed second table export' }
