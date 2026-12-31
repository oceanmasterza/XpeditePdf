# Invoked only by frozen_ocr.py against its own Windows test process.
param([int]$TestProcessId, [string]$Fixture, [string]$Executable, [string]$BatchPath,
      [switch]$Preview, [switch]$Bookmarks, [switch]$Images, [switch]$Text, [string]$CreatePath, [switch]$Postcards, [switch]$Transcript, [switch]$CsvImport, [switch]$XmlWords, [switch]$PlainImport,
      [switch]$Scans, [switch]$TiledScans, [switch]$FindPages, [switch]$Dense, [string]$Second,
      [string]$TranslationPath, [switch]$Illustrated, [switch]$Glossary, [switch]$RotatedScan,
      [switch]$Direction, [switch]$Quantities, [switch]$Pending, [switch]$Mixed, [switch]$CancelOcr,
      [switch]$Markdown, [switch]$Svg, [switch]$Pptx, [switch]$Odp, [switch]$Odt, [switch]$Ods,
      [switch]$Epub, [switch]$Html)

$ErrorActionPreference = 'Stop'
$bookTest = $Epub -or $Html
$documentTest = $Odt -or $Ods -or $bookTest
if ($documentTest -and (!$env:ASTRA_CHECK_DESKTOP -or !$CreatePath -or
    [IO.Path]::GetDirectoryName($CreatePath) -ne $env:LOCALAPPDATA -or
    [IO.Path]::GetFileName($CreatePath) -cne 'Document.pdf' -or
    [IO.Path]::GetFileName($Executable) -ine 'Editor.exe')) {
    throw 'Use the isolated document fixture with packaged Editor.'
}
$slideTest = $Pptx -or $Odp
if ($slideTest -and (!$env:ASTRA_CHECK_DESKTOP -or !$CreatePath -or
    [IO.Path]::GetDirectoryName($CreatePath) -ne $env:LOCALAPPDATA -or
    [IO.Path]::GetFileName($CreatePath) -cne 'Slides.pdf' -or
    [IO.Path]::GetFileName($Executable) -ine 'Editor.exe')) {
    throw 'Use the isolated slides fixture with packaged Editor.'
}
if ($Svg -and (!$env:ASTRA_CHECK_DESKTOP -or !$CreatePath -or
    [IO.Path]::GetDirectoryName($CreatePath) -ne $env:LOCALAPPDATA -or
    [IO.Path]::GetFileName($CreatePath) -cne 'Drawing.pdf' -or
    [IO.Path]::GetFileName($Executable) -ine 'Editor.exe')) {
    throw 'Use the isolated SVG fixture with packaged Editor.'
}
if ($Markdown -and (!$env:ASTRA_CHECK_DESKTOP -or !$CreatePath -or
    [IO.Path]::GetDirectoryName($CreatePath) -ne $env:LOCALAPPDATA -or
    [IO.Path]::GetFileName($CreatePath) -cne 'Harbor.pdf' -or
    [IO.Path]::GetFileName($Executable) -ine 'Editor.exe')) {
    throw 'Use the isolated Markdown fixture with packaged Editor.'
}
if ($TiledScans -and (-not $Scans -or -not $CreatePath -or $Fixture -cne 'Bridge notes.pdf')) {
    throw 'Use the generated bridge fixture and scan creation workflow.'
}
if ($Quantities -and (-not $TranslationPath -or $RotatedScan -or $Glossary)) {
    throw 'Quantities requires translation without a glossary or rotated scan.'
}
if ($Glossary -and (-not $TranslationPath -or -not $Illustrated)) {
    throw 'Glossary requires the illustrated translation test.'
}
if ($RotatedScan -and (-not $TranslationPath -or -not $Illustrated -or $Glossary)) {
    throw 'RotatedScan requires the illustrated translation test without a glossary.'
}
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$target = Get-Process -Id $TestProcessId
if ($target.Path -ne $Executable) { throw "Unexpected test process" }
$desktop = [System.Windows.Automation.AutomationElement]::RootElement
$processFilter = [System.Windows.Automation.PropertyCondition]::new(
    [System.Windows.Automation.AutomationElement]::ProcessIdProperty, $TestProcessId)
$children = [System.Windows.Automation.TreeScope]::Children
$descendants = [System.Windows.Automation.TreeScope]::Descendants

function Close-SuiteDocument([string]$appName, [string]$documentName=$Fixture) {
    $caption = "$documentName $([char]0x2014) XpeditePdf $appName"
    $watch = [Diagnostics.Stopwatch]::StartNew()
    do {
        $main = Wait-SuiteElement $caption
        if ($main.Current.IsEnabled) { break }
        Start-Sleep -Milliseconds 80
    } while ($watch.Elapsed.TotalSeconds -lt 5)
    if ($target.HasExited -or $main.Current.ProcessId -ne $TestProcessId -or !$main.Current.IsEnabled) {
        throw 'Expected the enabled document window'
    }
    $main.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern).Close()
    if (!$target.WaitForExit(5000)) {
        $titles = foreach ($window in $desktop.FindAll($children,$processFilter)) { $window.Current.Name }
        throw "Document still running after close. Remaining windows $titles"
    }
    Write-Output "Verified $appName exit"
}

function Wait-SuiteElement([string]$Name, [switch]$Edit, [switch]$Tab, [switch]$Combo, [switch]$Picker) {
    $timer = [System.Diagnostics.Stopwatch]::StartNew()
    $filter = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::NameProperty, $Name)
    if ($Picker) {
        # The ODS button and its native save dialog are both named Save ODS.
        $kind = [System.Windows.Automation.PropertyCondition]::new(
            [System.Windows.Automation.AutomationElement]::ClassNameProperty, '#32770')
        $filter = [System.Windows.Automation.AndCondition]::new($filter, $kind)
    }
    if ($Tab) {
        $kind = [System.Windows.Automation.PropertyCondition]::new(
            [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
            [System.Windows.Automation.ControlType]::TabItem)
        $filter = [System.Windows.Automation.AndCondition]::new($filter, $kind)
    }
    if ($Combo) {
        $kind = [System.Windows.Automation.PropertyCondition]::new(
            [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
            [System.Windows.Automation.ControlType]::ComboBox)
        $filter = [System.Windows.Automation.AndCondition]::new($filter, $kind)
    }
    if ($Edit) {
        # The label and the editable field share their accessible name.
        $kind = [System.Windows.Automation.PropertyCondition]::new(
            [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
            [System.Windows.Automation.ControlType]::Edit)
        $filter = [System.Windows.Automation.AndCondition]::new($filter, $kind)
    }
    do {
        if ($target.HasExited) { throw "Test process exited unexpectedly" }
        foreach ($window in $desktop.FindAll($children, $processFilter)) {
            try {
                if (-not ($Edit -or $Combo) -and $window.Current.Name -eq $Name -and
                    (!$Picker -or $window.Current.ClassName -eq '#32770')) { return $window }
                $control = $window.FindFirst($descendants, $filter)
                if ($null -ne $control -and $control.Current.IsEnabled -and
                    $control.Current.ProcessId -eq $TestProcessId) { return $control }
            } catch [System.Windows.Automation.ElementNotAvailableException] { continue }
        }
        Start-Sleep -Milliseconds 70
    } while ($timer.Elapsed.TotalSeconds -lt 12)
    throw "Timed out waiting for $Name"
}

function Invoke-SuiteButton([string]$Name) {
    $control = Wait-SuiteElement $Name
    $pattern = $control.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
    $pattern.Invoke()
    Write-Output "Invoked $Name"
}

function Find-SuiteWord([string]$Word, [string]$Count) {
    $field = Wait-SuiteElement 'Search document' -Edit
    $value = [System.Windows.Automation.ValuePattern]::Pattern
    $field.GetCurrentPattern($value).SetValue($Word)
    Invoke-SuiteButton 'Next'
    $null = Wait-SuiteElement "$Count on page 1. Enter moves to the next matching page."
    Write-Output "Found $Count for $Word on page 1."
}

$null = Wait-SuiteElement $Fixture
if ($Preview) {
    Invoke-SuiteButton 'Print preview   Ctrl+P'
    $null = Wait-SuiteElement 'Print preview of page 1'
    Invoke-SuiteButton 'All 4 pages'
    Invoke-SuiteButton 'Next sheet'
    $null = Wait-SuiteElement 'Print preview of page 2'
    Invoke-SuiteButton 'Close print preview'
    $null = Wait-SuiteElement 'Preview closed.'
    # InvokePattern may return before the modal window has released its parent.
    $timer = [System.Diagnostics.Stopwatch]::StartNew()
    do {
        $ready = $false
        foreach ($window in $desktop.FindAll($children, $processFilter)) {
            try {
                if ($window.Current.Name -eq "$Fixture $([char]0x2014) XpeditePdf Reader" -and $window.Current.IsEnabled) {
                    $reader = $window
                    $ready = $true
                }
            } catch [System.Windows.Automation.ElementNotAvailableException] { continue }
        }
        if ($ready) { break }
        Start-Sleep -Milliseconds 100
    } while ($timer.Elapsed.TotalSeconds -lt 10)
    if (-not $ready) { throw 'Reader stayed disabled after preview.' }
    $null = Wait-SuiteElement 'Print preview   Ctrl+P'
    $field = Wait-SuiteElement 'Page number' -Edit
    $pattern = $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    if ($pattern.Current.Value -ne '1') { throw 'Review changed the active page.' }
    $close = $reader.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern)
    $close.Close()
    exit 0
}
if ($Second) {
    function Confirm-SuitePage([string]$Number) {
        $timer = [System.Diagnostics.Stopwatch]::StartNew()
        do {
            $field = Wait-SuiteElement 'Page number' -Edit
            $pattern = $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
            if ($pattern.Current.Value -eq $Number) {
                Write-Output "Verified page $Number"
                return
            }
            Start-Sleep -Milliseconds 100
        } while ($timer.Elapsed.TotalSeconds -lt 10)
        throw "Unexpected page field. Expected $Number"
    }
    Invoke-SuiteButton 'Next page   PgDown'
    Confirm-SuitePage '2'
    $tab = Wait-SuiteElement $Second -Tab
    $selection = [System.Windows.Automation.SelectionItemPattern]::Pattern
    $tab.GetCurrentPattern($selection).Select()
    $null = Wait-SuiteElement "$Second $([char]0x2014) XpeditePdf Reader"
    Confirm-SuitePage '1'
    Invoke-SuiteButton 'Find text   Ctrl+F'
    Find-SuiteWord 'October' '2 matches'
    Invoke-SuiteButton 'Tabs and windows'
    Invoke-SuiteButton "Close tab`tCtrl+W"
    $null = Wait-SuiteElement "$Fixture $([char]0x2014) XpeditePdf Reader"
    Confirm-SuitePage '2'
    $target.Refresh()
    Close-SuiteDocument Reader
    exit 0
}
if ($FindPages -or $Dense) {
    if ($Dense) {
        $term = 'Field report'
        $heading = '1,280 matching pages'
        $from = '1215'
        $position = 'Result 1,215 of 1,280'
        $caption = 'Page 1,215 of 1,280'
        $destination = '1,215'
    } else {
        $term = 'ID09999'
        $heading = '10 matching pages'
        $from = '99995'
        $position = 'Result 6 of 10'
        $caption = 'Page 99,995 of 100,000'
        $destination = '99,995'
    }
    Invoke-SuiteButton 'Find text   Ctrl+F'
    $field = Wait-SuiteElement 'Search document' -Edit
    $value = [System.Windows.Automation.ValuePattern]::Pattern
    $field.GetCurrentPattern($value).SetValue($term)
    Invoke-SuiteButton 'Find pages'
    $null = Wait-SuiteElement $heading
    $start = Wait-SuiteElement 'First page to include' -Edit
    $start.GetCurrentPattern($value).SetValue($from)
    $null = Wait-SuiteElement $position
    $null = Wait-SuiteElement $caption
    Invoke-SuiteButton 'Go to page'
    $null = Wait-SuiteElement "Matching text on page ${destination}. Enter moves to the next matching page."
    $null = Wait-SuiteElement 'Original preserved'
    Close-SuiteDocument Reader
    exit 0
}
if ($CreatePath -or $TranslationPath -or $BatchPath) {
    # This native dialog's UIA subtree omits the lower filename and Save
    # controls on Windows 11. Address only the tested process's own modal
    # dialog and its empty filename field (1148) or expected save proposal.
    Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class SuiteSaveDialog {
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
    [DllImport("user32")] static extern bool EnumWindows(Visit fn,IntPtr param);
    [DllImport("user32")] static extern bool IsWindowEnabled(IntPtr h);
    public static void NextChoice(int pid, string title) {
        IntPtr dlg = IntPtr.Zero;
        int count = 0;
        EnumWindows(delegate(IntPtr h, IntPtr arg) {
            int own; GetWindowThreadProcessId(h,out own);
            if (own==pid && IsWindowVisible(h) && IsWindowEnabled(h) && Read(h)==title) {
                dlg=h;
                count++;
            }
            return true;
        },IntPtr.Zero);
        if (count!=1) throw new Exception("Expected one enabled test dialog " + title);
        // Extended Down arrow, scan code 0x50, including the transition bits on release.
        if (!PostMessage(dlg,256,(IntPtr)40,(IntPtr)0x01500001) ||
            !PostMessage(dlg,257,(IntPtr)40,(IntPtr)unchecked((int)0xC1500001)))
            throw new Exception("Cannot move test selection");
    }
    public static bool TryChoose(IntPtr dlg, int pid, string path, bool adding) {
        bool export = path.EndsWith("Exported.tiff", StringComparison.Ordinal);
        bool illustrated = path.EndsWith("Illustrated.html", StringComparison.Ordinal);
        bool report = illustrated || path.EndsWith("Bilingual.html", StringComparison.Ordinal);
        string proposal = illustrated ? "Bulletin - illustrated" : "Bulletin - bilingual";
        bool batch = adding && path.EndsWith("Library.pdf", StringComparison.Ordinal);
        bool xml = adding && path.EndsWith("000001-xml.xml", StringComparison.Ordinal);
        bool words = adding && path.EndsWith("000001-words.json", StringComparison.Ordinal);
        bool plain = adding && path.EndsWith("Field notes.txt", StringComparison.Ordinal);
        bool markdown = adding && path.EndsWith("Harbor.md", StringComparison.Ordinal);
        bool mdExport = !adding && path.EndsWith("Roundtrip.md", StringComparison.Ordinal);
        bool records = adding && path.EndsWith("Records.csv", StringComparison.Ordinal);
        string title = plain ? "Choose UTF-8 plain text" : xml ? "Choose XpeditePdf word positions XML v1" : records ? "Choose UTF-8 CSV" : words ? "Choose XpeditePdf word positions JSON v1" : batch ? "Add PDFs" : adding ? "Add images in page order" : (export || report) ? "Choose a new filename" : "Create a new PDF";
        if (plain && Read(dlg)=="Choose UTF-8 plain text or ODT") title="Choose UTF-8 plain text or ODT";
        if (records && Read(dlg)=="Choose UTF-8 CSV or ODS") title="Choose UTF-8 CSV or ODS";
        if (markdown) {
            string heading = Read(dlg);
            title = heading=="Choose Markdown, EPUB or HTML" || heading=="Choose Markdown or EPUB" ? heading : "Choose UTF-8 Markdown";
        }
        bool odsExport = !adding && path.EndsWith("Roundtrip.ods", StringComparison.Ordinal);
        bool odtExport = !adding && path.EndsWith("Roundtrip.odt", StringComparison.Ordinal);
        bool epubExport = !adding && path.EndsWith("Roundtrip.epub", StringComparison.Ordinal);
        bool htmlExport = !adding && path.EndsWith("Roundtrip.html", StringComparison.Ordinal);
        if (adding && (path.EndsWith("Document.epub", StringComparison.Ordinal) ||
                       path.EndsWith("Document.html", StringComparison.Ordinal))) title = "Choose Markdown, EPUB or HTML";
        if (adding && path.EndsWith("Document.ods", StringComparison.Ordinal)) title = "Choose UTF-8 CSV or ODS";
        if (adding && path.EndsWith("Document.odt", StringComparison.Ordinal)) title = "Choose UTF-8 plain text or ODT";
        if (odsExport) title = "Save ODS";
        if (odtExport || epubExport || htmlExport) title = "Choose a new filename";
        bool odpExport = !adding && path.EndsWith("Roundtrip.odp", StringComparison.Ordinal);
        if (adding && path.EndsWith("Slides.odp", StringComparison.Ordinal)) title = "Choose PPTX or ODP slides";
        bool pptxExport = !adding && path.EndsWith("Roundtrip.pptx", StringComparison.Ordinal);
        if (adding && path.EndsWith("Slides.pptx", StringComparison.Ordinal)) title = Read(dlg)=="Choose PPTX or ODP slides" ? "Choose PPTX or ODP slides" : "Choose PowerPoint slides";
        bool svgExport = !adding && path.EndsWith("Roundtrip.svg", StringComparison.Ordinal);
        if (adding && path.EndsWith("Drawing.svg", StringComparison.Ordinal)) title = "Choose Static SVG";
        if (odpExport || pptxExport || svgExport || mdExport) title = "Choose a new filename";
        if(!Owned(dlg,pid,"#32770") || Read(dlg)!=title) return false;
        IntPtr input=IntPtr.Zero,save=IntPtr.Zero;
        EnumChildWindows(dlg,delegate(IntPtr h,IntPtr arg) {
            if(Owned(h,pid,"Edit")) {
                string name=Read(h);
                if(adding ? (name=="" && GetDlgCtrlID(h)==1148) :
                        report ? (name==proposal+".html" || name==proposal) :
                        export ? (name=="Imported - export.tiff" || name=="Imported - export") :
                        odsExport ? (name=="Document - page 1 table 1.ods" || name=="Document - page 1 table 1") :
                        odtExport ? (name=="Document - export.odt" || name=="Document - export") :
                        epubExport ? (name=="Document - export.epub" || name=="Document - export") :
                        htmlExport ? (name=="Document - export.html" || name=="Document - export") :
                        path.EndsWith("Document.pdf", StringComparison.Ordinal) ? (name=="Document.pdf" || name=="Document") :
                        odpExport ? (name=="Slides - export.odp" || name=="Slides - export") :
                        pptxExport ? (name=="Slides - export.pptx" || name=="Slides - export") :
                        path.EndsWith("Slides.pdf", StringComparison.Ordinal) ? (name=="Slides.pdf" || name=="Slides") :
                        svgExport ? (name=="Drawing - export.svg" || name=="Drawing - export") :
                        path.EndsWith("Drawing.pdf", StringComparison.Ordinal) ? (name=="Drawing.pdf" || name=="Drawing") :
                        mdExport ? (name=="Harbor - export.md" || name=="Harbor - export") :
                        path.EndsWith("Harbor.pdf", StringComparison.Ordinal) ? (name=="Harbor.pdf" || name=="Harbor") :
                        path.EndsWith("Field notes.pdf", StringComparison.Ordinal) ? (name=="Field notes" || name=="Field notes.pdf") :
                        path.EndsWith("Table.pdf", StringComparison.Ordinal) ? (name=="Records - table.pdf" || name=="Records - table") :
                        path.EndsWith("Transcript.pdf", StringComparison.Ordinal) ? (name=="000001-words - text.pdf" || name=="000001-words - text" || name=="000001-xml - text.pdf" || name=="000001-xml - text") :
                        (name=="Blank.pdf" || name=="Blank" || name=="Images.pdf" || name=="Images"))
                        input=h;
            }
            if(Owned(h,pid,"Button") && GetDlgCtrlID(h)==1) save=h;
            return true;
        },IntPtr.Zero);
        if(input==IntPtr.Zero || save==IntPtr.Zero) return false;
        SendMessage(input,12,IntPtr.Zero,new StringBuilder(path));
        if(Read(input)!=path) throw new Exception("Unexpected filename");
        return PostMessage(save,245,IntPtr.Zero,IntPtr.Zero);
    }
}
"@
    function Confirm-SuitePath($picker, [string]$path, [bool]$adding) {
        $timer = [System.Diagnostics.Stopwatch]::StartNew()
        do {
            $accepted = [SuiteSaveDialog]::TryChoose($picker.Current.NativeWindowHandle, $TestProcessId, $path, $adding)
            if (-not $accepted) { Start-Sleep -Milliseconds 100 }
        } while (-not $accepted -and $timer.Elapsed.TotalSeconds -lt 6)
        if (-not $accepted) { throw 'Cannot identify test file picker controls.' }
    }
    if ($BatchPath) {
        if (!$env:ASTRA_CHECK_DESKTOP -or $Fixture -cne 'Library.pdf' -or
            [IO.Path]::GetFileName($BatchPath) -cne $Fixture) { throw 'Unexpected workflow fixture' }
        $outDir = Join-Path (Split-Path (Split-Path $BatchPath)) 'Results'
        $null = Wait-SuiteElement "$Fixture $([char]0x2014) XpeditePdf Editor"
        Invoke-SuiteButton 'Tabs and windows'
        Invoke-SuiteButton "Batch processing$([char]0x2026)"
        $field = Wait-SuiteElement 'Output folder' -Edit
        $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue($outDir)
        Invoke-SuiteButton "Add PDFs$([char]0x2026)"
        $picker = Wait-SuiteElement 'Add PDFs'
        Confirm-SuitePath $picker $BatchPath $true
        Invoke-SuiteButton 'Run batch'
        $null = Wait-SuiteElement 'Completed 1'
        Invoke-SuiteButton 'Run batch'
        $item = Wait-SuiteElement 'Verified 1'
        # Qt can nest a modal dialog in the Editor accessibility tree.
        # Walk only the process-owned ancestors of the verified status.
        $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
        $dialog = $null
        for ($depth = 0; $depth -lt 14 -and $item; $depth++) {
            if ($item.Current.ProcessId -ne $TestProcessId) { break }
            Write-Output "Status ancestor $($item.Current.ControlType.ProgrammaticName) $($item.Current.Name)"
            if ($item.Current.Name -ceq 'Batch workflows') { $dialog = $item; break }
            $item = $walker.GetParent($item)
        }
        if (!$dialog) { throw 'Expected batch dialog containing verified status' }
        $buttons = @($dialog.FindAll($descendants, [System.Windows.Automation.Condition]::TrueCondition) | Where-Object {
            $_.Current.Name -ceq 'Close' -and $_.Current.ProcessId -eq $TestProcessId -and
            $_.Current.ControlType -eq [System.Windows.Automation.ControlType]::Button -and $_.Current.IsEnabled
        })
        if ($buttons.Count -ne 1) { throw "Expected unique dialog Close button, found $($buttons.Count)" }
        $buttons[0].GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
        Start-Sleep -Milliseconds 400
        Write-Output 'Invoked batch dialog Close'
        Close-SuiteDocument Editor
        exit 0
    }
    function Select-SuiteChoice([string]$Title, [string]$Label, [string]$Initial, [string[]]$Steps) {
        $combo = Wait-SuiteElement $Label -Combo
        $value = $combo.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
        if ($value.Current.Value -ne $Initial) { throw "Unexpected initial choice for $Label" }
        if ($Steps) {
            $combo.SetFocus()
            $focus = [System.Windows.Automation.PropertyCondition]::new(
                [System.Windows.Automation.AutomationElement]::HasKeyboardFocusProperty, $true)
            $timer = [Diagnostics.Stopwatch]::StartNew()
            # The initial dialog focus can change while Qt finishes showing it.
            # Require consecutive focused observations before sending the first key.
            $stable = 0
            while ($stable -lt 3) {
                if ($target.HasExited -or $timer.ElapsedMilliseconds -ge 4000) {
                    throw "No keyboard focus on $Label in $Title"
                }
                Start-Sleep -Milliseconds 50
                if ($combo.Current.HasKeyboardFocus -or $null -ne $combo.FindFirst($descendants, $focus)) {
                    $stable++
                } else {
                    $stable = 0
                    $combo.SetFocus()
                }
            }
            if ($target.HasExited -or $combo.Current.ProcessId -ne $TestProcessId) {
                throw "Lost the owned choice in $Title"
            }
        }
        foreach ($choice in $Steps) {
            [SuiteSaveDialog]::NextChoice($TestProcessId, $Title)
            $step = [System.Diagnostics.Stopwatch]::StartNew()
            while ($value.Current.Value -ne $choice) {
                if ($target.HasExited -or $step.Elapsed.TotalSeconds -gt 3) {
                    throw "Cannot select $choice in $Title, current value $($value.Current.Value), focus $($combo.Current.HasKeyboardFocus), enabled $($combo.Current.IsEnabled)"
                }
                Start-Sleep -Milliseconds 60
            }
        }
        Invoke-SuiteButton 'OK'
    }
    function Export-SuiteRange([string]$Path) {
        $null = Wait-SuiteElement 'First page'
        Invoke-SuiteButton 'OK'
        $null = Wait-SuiteElement 'Last page'
        Invoke-SuiteButton 'OK'
        $picker = Wait-SuiteElement 'Choose a new filename'
        Confirm-SuitePath $picker $Path $false
        $finish = [System.Diagnostics.Stopwatch]::StartNew()
        while (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
            if ($target.HasExited -or $finish.Elapsed.TotalSeconds -gt 30) { throw "No export at $Path" }
            Start-Sleep -Milliseconds 100
        }
    }
    if ($TranslationPath) {
        $reportName = if ($Illustrated) { 'Illustrated.html' } else { 'Bilingual.html' }
        if ($Fixture -cne 'Bulletin.pdf' -or (Test-Path -LiteralPath $TranslationPath) -or
            [IO.Path]::GetFileName($TranslationPath) -cne $reportName) {
            throw 'Use the generated bulletin and a fresh test report path.'
        }
        Invoke-SuiteButton 'Translate'
        Select-SuiteChoice 'Offline translation' 'Language pair' 'English to Spanish'
        $scopeLabel = "Content`nExtracted pages can include hidden text. Review before sharing."
        if ($Glossary) {
            $terms = @('Page range or whole document to bilingual HTML',
                       'Bilingual HTML with page images',
                       "Glossary for this document$([char]0x2026)")
            Select-SuiteChoice 'Offline translation' $scopeLabel 'Current page' $terms
            $null = Wait-SuiteElement 'Glossary for this document'
            $original = 'The library has 125 books.'
            $approved = "La biblioteca municipal re$([char]0x00FA)ne 125 libros."
            $value = [System.Windows.Automation.ValuePattern]::Pattern
            $sourceField = Wait-SuiteElement 'English term or phrase' -Edit
            $targetField = Wait-SuiteElement 'Spanish translation' -Edit
            $sourceField.GetCurrentPattern($value).SetValue($original)
            $targetField.GetCurrentPattern($value).SetValue($approved)
            Invoke-SuiteButton 'Add'
            $entries = Wait-SuiteElement 'Glossary entries'
            $termsGrid = $entries.GetCurrentPattern([System.Windows.Automation.GridPattern]::Pattern)
            if ($termsGrid.Current.RowCount -ne 1 -or $termsGrid.Current.ColumnCount -ne 2 -or
                $termsGrid.GetItem(0,0).Current.Name -cne $original -or
                $termsGrid.GetItem(0,1).Current.Name -cne $approved) {
                throw 'Unexpected glossary entry before applying.'
            }
            Invoke-SuiteButton 'Apply'
            Invoke-SuiteButton 'Translate'
            Select-SuiteChoice 'Offline translation' 'Language pair' 'English to Spanish'
            $scopeLabel += "`nEnglish to Spanish glossary in this tab $([char]0x00B7) 1 active"
        }
        Select-SuiteChoice 'Offline translation' $scopeLabel 'Current page'
        $dialog = Wait-SuiteElement "Offline translation $([char]0x00B7) Review before use"
        $null = Wait-SuiteElement "Page 1 $([char]0x00B7) Extracted page"
        $table = Wait-SuiteElement 'Original and translation'
        $null = Wait-SuiteElement 'Copy original'
        $null = Wait-SuiteElement 'Copy translation'
        $grid = $table.GetCurrentPattern([System.Windows.Automation.GridPattern]::Pattern)
        if ($grid.Current.ColumnCount -ne 2 -or $grid.Current.RowCount -lt 1) {
            throw "Expected two language columns and a row"
        }
        if ($RotatedScan) {
            $lines = @('The library is open today.',
                       'Invoice number 7821 is due on 18 July 2026.',
                       'Station 14 records 125 liters.',
                       'Station 29 records 740 liters.')
            $terms = @('biblioteca', 'factura', 'litros', 'litros')
            if ($grid.Current.RowCount -ne $lines.Count) { throw 'Expected four paired OCR rows.' }
            for ($row = 0; $row -lt $lines.Count; $row++) {
                $english = $grid.GetItem($row,0).Current.Name
                $spanish = $grid.GetItem($row,1).Current.Name
                $expected = [regex]::Matches($lines[$row], '\d+') -join ' '
                $actual = [regex]::Matches($spanish, '\d+') -join ' '
                if (($english.Trim() -replace '\s+', ' ') -cne $lines[$row] -or
                    $spanish -notmatch $terms[$row] -or $actual -cne $expected) {
                    throw "Incorrect OCR source, translation or digit order on row $($row + 1)."
                }
            }
            $warning = Wait-SuiteElement 'Translation warnings' -Edit
            $value = $warning.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
            if ($value.Current.Value -notmatch 'Check|Review' -or $value.Current.Value -notmatch 'scan|OCR') {
                throw 'Missing warning to check the scan in paired review.'
            }
            Write-Output 'Verified four OCR rows, figure order and scan warning in paired review.'
        } elseif ($Direction) {
            if ($grid.Current.RowCount -ne 1 -or
                $grid.GetItem(0,0).Current.Name -cne 'Por favor, revise el archivo antes de cerrar.' -or
                !$grid.GetItem(0,1).Current.Name) { throw 'Wrong review text for language check' }
            $warning = Wait-SuiteElement 'Translation warnings' -Edit
            $value = $warning.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
            if (!$value.Current.Value.Contains('The original may already be in Spanish. Check the translation direction.')) {
                throw 'Missing direction warning in paired review'
            }
            Write-Output 'Verified direction warning in paired review.'
        } else {
            $english = $grid.GetItem(0,0).Current.Name
            $spanish = $grid.GetItem(0,1).Current.Name
            if ($english -cne 'The library has 125 books.' -or $spanish -notmatch 'biblioteca' -or
                $spanish -notmatch '125' -or $spanish -notmatch 'libros') {
                throw "Unexpected text columns in translation review."
            }
            if ($Glossary -and $spanish -cne $approved) {
                throw 'Review did not use the exact approved glossary phrase.'
            }
            if ($Quantities) {
                $line = 'Use .25 kg of salt.'
                if ($grid.Current.RowCount -ne 2 -or $grid.GetItem(1,0).Current.Name -cne $line -or
                    $grid.GetItem(1,1).Current.Name -cne $line) {
                    throw 'Expected the original quantity in both review columns.'
                }
                $warning = Wait-SuiteElement 'Translation warnings' -Edit
                $value = $warning.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
                if ($value.Current.Value -notmatch 'quantity' -or $value.Current.Value -notmatch 'original') {
                    throw 'Missing quantity warning in paired review.'
                }
            }
            Write-Output 'Verified current page, English, Spanish and number in paired review.'
        }
        $dialog.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern).Close()
        Invoke-SuiteButton 'Translate'
        Select-SuiteChoice 'Offline translation' 'Language pair' 'English to Spanish'
        $steps = @('Page range or whole document to bilingual HTML')
        if ($Illustrated) { $steps += 'Bilingual HTML with page images' }
        Select-SuiteChoice 'Offline translation' $scopeLabel 'Current page' $steps
        Export-SuiteRange $TranslationPath
        $null = Wait-SuiteElement 'Translate'
        $null = Wait-SuiteElement 'Original preserved'
        Close-SuiteDocument Reader
        exit 0
    }
    $outputName = if ($Postcards) { 'Postcards.pdf' } else { 'Three sheets.pdf' }
    if ($PlainImport) { $outputName = 'Field notes.pdf' }
    if ($documentTest) { $outputName = 'Document.pdf' }
    if ($slideTest) { $outputName = 'Slides.pdf' }
    if ($Svg) { $outputName = 'Drawing.pdf' }
    if ($Markdown) { $outputName = 'Harbor.pdf' }
    if ($CsvImport) { $outputName = 'Table.pdf' }
    if ($Transcript) { $outputName = 'Transcript.pdf' }
    if ($Scans) { $outputName = 'Imported.pdf' }
    if ((Test-Path -LiteralPath $CreatePath) -or [IO.Path]::GetFileName($CreatePath) -cne $outputName) {
        throw "Use a fresh creation test path."
    }
    Invoke-SuiteButton 'Create PDF   Ctrl+N'
    if ($CsvImport -or $PlainImport -or $Markdown -or $Svg -or $slideTest -or $documentTest) {
        if (!$env:ASTRA_CHECK_DESKTOP) { throw 'Use the isolated test desktop.' }
        $name = if ($PlainImport) { 'Field notes.txt' } else { 'Records.csv' }
        $kind = if ($PlainImport) { 'TXT' } else { 'CSV' }
        $sourceLabel = if ($PlainImport) { 'From text' } else { 'From CSV' }
        $title = if ($PlainImport) { 'Choose UTF-8 plain text' } else { 'Choose UTF-8 CSV' }
        if ($PlainImport -and [IO.File]::Exists((Join-Path (Split-Path -LiteralPath $Executable) 'notices\ODT.md'))) {
            $sourceLabel = 'TXT or ODT'
            $title = 'Choose UTF-8 plain text or ODT'
        }
        if ($CsvImport -and [IO.File]::Exists((Join-Path (Split-Path -LiteralPath $Executable) 'notices\ODS.md'))) {
            $sourceLabel = 'CSV or ODS'
            $title = 'Choose UTF-8 CSV or ODS'
        }
        if ($bookTest) {
            $name = if ($Html) { 'Document.html' } else { 'Document.epub' }
            $kind = if ($Html) { 'HTML' } else { 'EPUB' }
            $sourceLabel = 'MD, EPUB, HTML'
            $title = 'Choose Markdown, EPUB or HTML'
        } elseif ($documentTest) {
            $name = if ($Odt) { 'Document.odt' } else { 'Document.ods' }
            $kind = if ($Odt) { 'ODT' } else { 'ODS' }
            $sourceLabel = if ($Odt) { 'TXT or ODT' } else { 'CSV or ODS' }
            $title = if ($Odt) { 'Choose UTF-8 plain text or ODT' } else { 'Choose UTF-8 CSV or ODS' }
        }
        if ($slideTest) {
            $name = if ($Odp) { 'Slides.odp' } else { 'Slides.pptx' }
            $kind = if ($Odp) { 'ODP' } else { 'PPTX' }
            $sourceLabel = 'From PowerPoint'
            $title = 'Choose PowerPoint slides'
            if ([IO.File]::Exists((Join-Path (Split-Path -LiteralPath $Executable) 'notices\ODP.md'))) {
                $sourceLabel = 'PPTX or ODP'
                $title = 'Choose PPTX or ODP slides'
            }
        }
        if ($Svg) {
            $name = 'Drawing.svg'
            $kind = 'SVG'
            $sourceLabel = 'From SVG'
            $title = 'Choose Static SVG'
        }
        if ($Markdown) {
            $name = 'Harbor.md'
            $kind = 'MD'
            $sourceLabel = 'From Markdown'
            $title = 'Choose UTF-8 Markdown'
            if ([IO.File]::Exists((Join-Path (Split-Path -LiteralPath $Executable) 'notices\HTML.md'))) {
                $sourceLabel = 'MD, EPUB, HTML'
                $title = 'Choose Markdown, EPUB or HTML'
            } elseif ([IO.File]::Exists((Join-Path (Split-Path -LiteralPath $Executable) 'notices\EPUB.md'))) {
                $sourceLabel = 'MD or EPUB'
                $title = 'Choose Markdown or EPUB'
            }
        }
        $inputPath = Join-Path (Split-Path $CreatePath) $name
        if (-not (Test-Path -LiteralPath $inputPath -PathType Leaf)) { throw 'Missing text fixture' }
        $choice = Wait-SuiteElement $sourceLabel
        $choice.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern).Toggle()
        Invoke-SuiteButton "$title file"
        $picker = Wait-SuiteElement $title
        Confirm-SuitePath $picker $inputPath $true
        $null = Wait-SuiteElement "One $kind file   $([char]0x00B7)   Choose a new PDF filename."
    } elseif ($Transcript) {
        if (!$env:ASTRA_CHECK_DESKTOP) { throw 'Use the isolated test desktop.' }
        $kind = if ($XmlWords) { 'XML' } else { 'JSON' }
        $name = if ($XmlWords) { '000001-xml.xml' } else { '000001-words.json' }
        $inputPath = Join-Path (Split-Path $CreatePath) $name
        if (-not (Test-Path -LiteralPath $inputPath -PathType Leaf)) { throw 'Missing word fixture' }
        $choice = Wait-SuiteElement "From $kind"
        $choice.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern).Toggle()
        Invoke-SuiteButton "Choose XpeditePdf word positions $kind v1 file"
        $picker = Wait-SuiteElement "Choose XpeditePdf word positions $kind v1"
        Confirm-SuitePath $picker $inputPath $true
        $null = Wait-SuiteElement "One $kind file   $([char]0x00B7)   Choose a new PDF filename."
    } elseif ($Postcards -or $Scans) {
        $imageChoice = Wait-SuiteElement 'From images'
        $imageChoice.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern).Toggle()
        $names = if ($TiledScans) { 'Bridge scans.tif' } elseif ($Scans) { 'Library scans.tif' } else { '01 Mistral Bay.jpg', '02 Ember Peak.png' }
        foreach ($name in $names) {
            $image = Join-Path (Split-Path $CreatePath) $name
            if (-not (Test-Path -LiteralPath $image -PathType Leaf)) { throw 'Missing fixture' }
            Invoke-SuiteButton "Add images$([char]0x2026)"
            $picker = Wait-SuiteElement 'Add images in page order'
            Confirm-SuitePath $picker $image $true
            if ($Scans) {
                $null = Wait-SuiteElement "1 file   $([char]0x00B7)   One page per TIFF frame."
                continue
            }
            $count = if ($name -like '01*') { '1 page' } else { '2 pages' }
            $null = Wait-SuiteElement "$count   $([char]0x00B7)   Choose a new PDF filename."
        }
    } else {
        $field = Wait-SuiteElement "Pages (1$([char]0x2013)1,000)" -Edit
        $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue('3')
    }
    Invoke-SuiteButton "Create PDF$([char]0x2026)"
    $picker = Wait-SuiteElement 'Create a new PDF'
    Confirm-SuitePath $picker $CreatePath $false
    $null = Wait-SuiteElement 'PDF created'
    Invoke-SuiteButton 'Open'
    $null = Wait-SuiteElement $outputName
    $null = Wait-SuiteElement 'Original preserved'
    if ($Markdown -or $Svg -or $slideTest -or $documentTest) {
        $leaf = 'Roundtrip.' + $kind.ToLowerInvariant()
        $result = Join-Path (Split-Path $CreatePath) $leaf
        if (Test-Path -LiteralPath $result) { throw 'Use a fresh export name.' }
        $before = [Convert]::ToBase64String([IO.File]::ReadAllBytes($CreatePath))
        . (Join-Path $PSScriptRoot 'frozen_export_label.ps1')
        if (!$supportsMarkdown) { throw 'Missing packaged Markdown support.' }
        Invoke-SuiteButton 'Export'
        $null = Wait-SuiteElement 'OK'
        $pickerTitle = 'Choose a new filename'
        if ($slideTest -or $documentTest) {
            if (!$supportsPptx -or ($Odp -and !$supportsOdp) -or ($Ods -and !$supportsOds) -or ($Odt -and !$supportsOdt)) { throw 'Missing packaged format.' }
            $formats = @('PNG','JPEG','TIFF','TXT','JSON','DOCX','XLSX','CSV','WebP','MD','SVG','PPTX')
            if ($bookTest -and (!$supportsEpub -or !$supportsHtml)) { throw 'Missing packaged book formats.' }
            if ($Odp -or $documentTest) { $formats += 'ODS' }
            if ($Odp -or $Odt -or $bookTest) { $formats += 'ODT' }
            if ($Odp -or $bookTest) { $formats += 'ODP' }
            if ($bookTest) { $formats += 'EPUB' }
            if ($Html) { $formats += 'HTML' }
            Select-SuiteChoice 'Export' $exportLabel 'PDF' $formats
            if ($Ods) {
                $null = Wait-SuiteElement 'Export table to ODS'
                $pickerTitle = 'Save ODS'
                Invoke-SuiteButton $pickerTitle
            } else {
                $heading = if ($bookTest) { "Export to $kind" } elseif ($Odp) { 'Export to ODP' } elseif ($Odt) { 'Export to OpenDocument Text' } else { 'Export to PowerPoint' }
                $null = Wait-SuiteElement $heading
                $null = Wait-SuiteElement 'Review before sharing.'
                $null = Wait-SuiteElement '2 pages selected'
                Invoke-SuiteButton "Choose file$([char]0x2026)"
            }
        } elseif ($Svg) {
            if (!$supportsSVG) { throw 'Missing packaged SVG support.' }
            Select-SuiteChoice 'Export' $exportLabel 'PDF' @('PNG','JPEG','TIFF','TXT','JSON','DOCX','XLSX','CSV','WebP','MD','SVG')
        } else {
            Select-SuiteChoice 'Export' $exportLabel 'PDF' @('PNG','JPEG','TIFF','TXT','JSON','DOCX','XLSX','CSV','WebP','MD')
                $null = Wait-SuiteElement 'Export to Markdown'
                $null = Wait-SuiteElement 'Review before sharing.'
                $null = Wait-SuiteElement '1 page selected'
                Invoke-SuiteButton "Choose file$([char]0x2026)"
        }
        $picker = Wait-SuiteElement $pickerTitle -Picker:$Ods
        Confirm-SuitePath $picker $result $false
        $finish = [System.Diagnostics.Stopwatch]::StartNew()
        while (-not (Test-Path -LiteralPath $result -PathType Leaf)) {
            if ($target.HasExited -or $finish.Elapsed.TotalSeconds -gt 30) { throw 'No document export.' }
            Start-Sleep -Milliseconds 100
        }
        $null = Wait-SuiteElement 'Export'
        if ([Convert]::ToBase64String([IO.File]::ReadAllBytes($CreatePath)) -cne $before) {
            throw 'Export changed the created PDF.'
        }
    }
    if ($Scans) {
        $result = Join-Path (Split-Path $CreatePath) 'Exported.tiff'
        if (Test-Path -LiteralPath $result) { throw 'Use a fresh export name' }
        Invoke-SuiteButton 'Export'
        $null = Wait-SuiteElement 'OK'
        . (Join-Path $PSScriptRoot 'frozen_export_label.ps1')
        $label = $exportLabel
        Select-SuiteChoice 'Export' $label 'PDF' @('PNG', 'JPEG', 'TIFF')
        Export-SuiteRange $result
        $null = Wait-SuiteElement 'Export'
    }
    Close-SuiteDocument Editor $outputName
    exit 0
}
if ($Text) {
    Invoke-SuiteButton 'Find text   Ctrl+F'
    Find-SuiteWord 'October' '2 matches'
    Invoke-SuiteButton 'Select match'
    Invoke-SuiteButton 'Replace text'
    $field = Wait-SuiteElement 'Replacement text' -Edit
    $value = $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    if ($value.Current.Value -cne 'October') { throw "Unexpected selection" }
    $style = "Times-BoldItalic   $([char]0x00B7)   25 pt"
    $null = Wait-SuiteElement $style
    $null = Wait-SuiteElement 'Ink #006060'
    $value.SetValue('August')
    $spacing = Wait-SuiteElement 'Character spacing in points' -Edit
    $spacingValue = $spacing.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    if ($spacingValue.Current.Value -ne '0') { throw "Expected untracked text" }
    $spacingValue.SetValue('0.5')
    Invoke-SuiteButton 'Preview'
    $null = Wait-SuiteElement 'Preview of the edited PDF area'
    $null = Wait-SuiteElement 'Original size retained.'
    $null = Wait-SuiteElement "Page detail   $([char]0x00B7)   $style   $([char]0x00B7)   0.5 pt spacing"
    Invoke-SuiteButton 'Apply'
    $null = Wait-SuiteElement 'Unsaved changes'
    Find-SuiteWord 'August' '1 match'
    Invoke-SuiteButton 'Select match'
    Invoke-SuiteButton 'Replace text'
    $spacing = Wait-SuiteElement 'Character spacing in points' -Edit
    if ($spacing.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value -ne '0.5') {
        throw "Applied character spacing was not preserved"
    }
    Write-Output "Reopened August with 0.5 point character spacing."
    Invoke-SuiteButton 'Cancel'
    Invoke-SuiteButton 'Undo   Ctrl+Z'
    $null = Wait-SuiteElement 'Original preserved'
    $null = Wait-SuiteElement 'Redo   Ctrl+Y'
    Find-SuiteWord 'October' '2 matches'
    Close-SuiteDocument Editor
    exit 0
}
if ($Images) {
    Invoke-SuiteButton 'Edit image'
    $null = Wait-SuiteElement 'Page preview with numbered image positions'
    $list = Wait-SuiteElement 'Image placements on this page'
    $grid = $list.GetCurrentPattern([System.Windows.Automation.GridPattern]::Pattern)
    if ($grid.Current.RowCount -ne 2) { throw "Expected two placements" }
    $single = Wait-SuiteElement 'Only this placement'
    $every = Wait-SuiteElement 'Every use of this image in the PDF'
    $item = [System.Windows.Automation.SelectionItemPattern]::Pattern
    if (-not $single.GetCurrentPattern($item).Current.IsSelected) { throw "Unsafe default scope" }
    if ($every.GetCurrentPattern($item).Current.IsSelected) { throw "Unexpected global scope" }
    Write-Output 'Two images verified with individual placement selected.'
    Invoke-SuiteButton 'Cancel'
    $null = Wait-SuiteElement 'Original preserved'
    Close-SuiteDocument Editor
    exit 0
}
if ($Bookmarks) {
    $mode = Wait-SuiteElement 'Continuous scrolling   Ctrl+2'
    $toggle = $mode.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern)
    if ($toggle.Current.ToggleState -ne 'Off') { throw "Expected single-page layout" }
    $toggle.Toggle()
    if ($toggle.Current.ToggleState -ne 'On') { throw "Could not enter continuous layout" }
    Write-Output 'Activated continuous layout'
    Invoke-SuiteButton 'Bookmarks   Ctrl+B'
    $field = Wait-SuiteElement 'Find a bookmark'
    $value = [System.Windows.Automation.ValuePattern]::Pattern
    $field.GetCurrentPattern($value).SetValue('Access routes')
    Invoke-SuiteButton 'Go to page'
    $timer = [System.Diagnostics.Stopwatch]::StartNew()
    do {
        $page = Wait-SuiteElement 'Page number'
        if ($page.GetCurrentPattern($value).Current.Value -eq '2') {
            Invoke-SuiteButton 'Fit page   Ctrl+0'
            $null = Wait-SuiteElement 'Continuous scrolling   Ctrl+2'
            if ($toggle.Current.ToggleState -ne 'On') { throw "Lost continuous layout" }
            $toggle.Toggle()
            if ($toggle.Current.ToggleState -ne 'Off') { throw "Could not restore single-page layout" }
            Close-SuiteDocument Reader
            exit 0
        }
        Start-Sleep -Milliseconds 70
    } while ($timer.Elapsed.TotalSeconds -lt 8)
    throw "Bookmark did not open sheet two"
}
if ($CancelOcr) {
    $sample = Join-Path $env:LOCALAPPDATA $Fixture
    if ($Fixture -cne 'Recognition check.pdf' -or $env:TEMP -ne $env:LOCALAPPDATA -or
        -not [IO.File]::Exists($sample)) { throw 'Expected the isolated synthetic OCR sample' }
    $journal = Join-Path $env:LOCALAPPDATA 'PDFToRuleThemAll\Recovery'
    if ($Pending) {
        function Move-OcrSamplePage($command, $expectedPage) {
            Invoke-SuiteButton $command
            $elapsed = [Diagnostics.Stopwatch]::StartNew()
            do {
                $field = Wait-SuiteElement 'Page number' -Edit
                $pattern = $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
                if ($pattern.Current.Value -eq $expectedPage) { return }
                Start-Sleep -Milliseconds 50
            } while ($elapsed.Elapsed.TotalSeconds -lt 5)
            throw "Did not reach sample page $expectedPage"
        }
        # Page 2 has existing text. Rotating a scan would trigger the orientation guard.
        Move-OcrSamplePage 'Next page   PgDown' '2'
        Invoke-SuiteButton 'Rotate clockwise   Ctrl+R'
        $null = Wait-SuiteElement 'Unsaved changes'
        $null = Wait-SuiteElement 'Undo   Ctrl+Z'
        Move-OcrSamplePage 'Previous page   PgUp' '1'
        function Get-OcrRecoverySnapshot {
            Get-ChildItem -LiteralPath $journal -Filter '*.dpapi' -File -Recurse |
                ForEach-Object {
                    $bytes = [IO.File]::ReadAllBytes($_.FullName)
                    "$($_.FullName) $([Convert]::ToBase64String($bytes))"
                }
        }
        $beforeBytes = @(Get-OcrRecoverySnapshot)
        if (!$beforeBytes.Count) { throw 'No pending rotation journal' }
    }
    Invoke-SuiteButton 'Recognise scans across a page range'
    Invoke-SuiteButton 'Run OCR'
    $watch = [Diagnostics.Stopwatch]::StartNew()
    $progressTextFilter = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::Text)
    $seenLabels = @{}
    $progress = $null
    do {
        foreach ($window in $desktop.FindAll($children, $processFilter)) {
            foreach ($label in $window.FindAll($descendants, $progressTextFilter)) {
                try {
                    $value = $label.Current.Name
                    $seenLabels[$value] = 1
                    if ($value -match '^Recognising pages +[1-8] / 9$' -and
                        $label.Current.ProcessId -eq $TestProcessId) {
                        $progress = $value
                        break
                    }
                } catch [System.Windows.Automation.ElementNotAvailableException] { continue }
            }
        }
        if ($target.HasExited -or $watch.Elapsed.TotalSeconds -gt 20) {
            throw "Did not observe active recognition after the first sheet. Seen $($seenLabels.Keys)"
        }
        if (-not $progress) { Start-Sleep -Milliseconds 40 }
    } while (-not $progress)
    Write-Output "Interrupting $progress"
    $watch.Restart()
    Invoke-SuiteButton 'Cancel'
    $null = Wait-SuiteElement 'Recognise scans across a page range'
    $confirmed = $false
    foreach ($window in $desktop.FindAll($children, $processFilter)) {
        foreach ($label in $window.FindAll($descendants, $progressTextFilter)) {
            if ($label.Current.ProcessId -eq $TestProcessId -and
                $label.Current.Name -in @('Cancelled','OCR cancelled.','OCR cancelled. No pages changed.')) {
                $confirmed = $true
            }
        }
    }
    if (-not $confirmed) { throw 'No cancellation acknowledgement from Editor' }
    $stateName = if ($Pending) { 'Unsaved changes' } else { 'Original preserved' }
    $null = Wait-SuiteElement $stateName
    foreach ($name in @('Undo   Ctrl+Z', 'Redo   Ctrl+Y')) {
        $condition = [System.Windows.Automation.PropertyCondition]::new(
            [System.Windows.Automation.AutomationElement]::NameProperty, $name)
        $history = foreach ($window in $desktop.FindAll($children, $processFilter)) {
            $window.FindAll($descendants, $condition)
        }
        $enabled = $Pending -and $name -eq 'Undo   Ctrl+Z'
        if (@($history).Count -ne 1 -or $history.Current.IsEnabled -ne $enabled -or
            $history.Current.ProcessId -ne $TestProcessId) { throw "Unexpected history for $name" }
    }
    if ($Pending) {
        $afterBytes = @(Get-OcrRecoverySnapshot)
        if (Compare-Object $beforeBytes $afterBytes) { throw 'Pending journal changed' }
        Write-Output "Verified pending rotation and journal in $($watch.ElapsedMilliseconds) ms"
        Invoke-SuiteButton 'Undo   Ctrl+Z'
        $null = Wait-SuiteElement 'Original preserved'
    }
    if ([IO.Directory]::Exists($journal) -and [IO.Directory]::GetFileSystemEntries($journal).Length) {
        throw 'Cancelled OCR left a recovery file'
    }
    if (!$Pending) { Write-Output "Verified clean cancellation in $($watch.ElapsedMilliseconds) ms" }
}
Invoke-SuiteButton 'Recognise scans across a page range'
Invoke-SuiteButton 'Run OCR'
$null = Wait-SuiteElement 'OCR results'
if ($CancelOcr -or $Mixed) {
    $pages = if ($Mixed) { 6 } else { 9 }
    $table = Wait-SuiteElement 'OCR results by page'
    $grid = $table.GetCurrentPattern([System.Windows.Automation.GridPattern]::Pattern)
    if ($grid.Current.RowCount -ne $pages -or $grid.Current.ColumnCount -ne 3) {
        throw 'Missing OCR results'
    }
    foreach ($n in 1..$pages) {
        $expected = if ($Mixed -and $n -in 3,4,5) { "Skipped $([char]0xb7) Text + image" }
                    elseif ($Mixed -and $n -le 2) { 'Searchable text added' }
                    elseif ($n -in 1,3,5,9) { 'Searchable text added' }
                    elseif ($n -in 2,6,8) { "Skipped $([char]0xb7) Existing text" }
                    else { "Skipped $([char]0xb7) Blank" }
        $number = $grid.GetItem(($n-1),0)
        $result = $grid.GetItem(($n-1),1)
        if ($target.HasExited -or $number.Current.ProcessId -ne $TestProcessId -or
            $result.Current.ProcessId -ne $TestProcessId -or $number.Current.Name -cne "$n" -or
            $result.Current.Name -cne $expected) { throw "Wrong OCR result on page $n" }
    }
    if ($Mixed) { Write-Output 'Verified six rows including three skipped text and image pages' }
    else { Write-Output 'Verified all nine retry rows with four fresh text layers' }
}
Invoke-SuiteButton 'View page'
$null = Wait-SuiteElement 'Unsaved changes'
Invoke-SuiteButton 'Review OCR'
$null = Wait-SuiteElement 'OCR words and original confidence'
$null = Wait-SuiteElement 'Image of selected word'
Invoke-SuiteButton 'Cancel'
Invoke-SuiteButton 'Undo   Ctrl+Z'
$null = Wait-SuiteElement 'Original preserved'
$null = Wait-SuiteElement 'Redo   Ctrl+Y'
Close-SuiteDocument Editor
