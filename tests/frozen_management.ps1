# Invoke only through frozen_management.py in an isolated, generated profile.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidateSet('organise','assembly','manage','convert','save','collision','layers','orientation','dense','word','reflow')][string]$Phase)
$ErrorActionPreference = 'Stop'
$dense = $Phase -eq 'dense'
$Fixture = if ($dense) { 'survey.pdf' } else { 'Packet.pdf' }
$folder = (Get-Location).ProviderPath
$source = Join-Path $folder $Fixture
if ($dense) {
    # Python holds the verified survey read-only outside the private profile.
    $request = Get-Content -LiteralPath (Join-Path $folder 'dense-request.json') -Encoding UTF8 -Raw | ConvertFrom-Json
    $source = $request.source
    if ($request.pid -ne $TestProcessId -or $request.first -ne 1011 -or $request.last -ne 1280 -or
        [IO.Path]::GetFileName($source) -cne $Fixture -or
        [IO.Directory]::GetParent($folder).Name -notlike 'dense-ui-*' -or
        [IO.Directory]::GetParent($source).Name -notlike 'dense-*' -or
        [IO.Directory]::GetParent($source).Parent.Name -ne 'fixtures') {
        throw 'Wrong generated survey or profile'
    }
}
$appendix = Join-Path $folder 'Appendix.pdf'
$split = Join-Path $folder 'Packet - split'
$journal = Join-Path $folder 'PDFToRuleThemAll\Recovery'
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:TEMP -or
    [IO.Path]::GetFileName($folder) -cne 'profile' -or
    [IO.Path]::GetFileName($Executable) -ne 'Editor.exe' -or
    -not [IO.File]::Exists($source) -or
    (-not $dense -and $Phase -notin @('orientation','word','reflow') -and -not [IO.File]::Exists($appendix))) {
    throw 'Unexpected process, fixture or profile'
}
# Shared PID/start-time guard, UIA lookup, buttons and filename picker.
. (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')

. (Join-Path $PSScriptRoot 'frozen_pages_helpers.ps1')
. (Join-Path $PSScriptRoot 'frozen_export_label.ps1')

$title = "$Fixture $([char]0x2014) XpeditePdf Editor"

function Set-SuitePath([string]$Caption, [string]$Destination, [string]$Proposal='') {
    Write-Output "Waiting for picker $Caption"
    $null = Wait-SuiteElement $Caption
    $clock = [Diagnostics.Stopwatch]::StartNew()
    do {
        if ($target.HasExited) { throw 'Unexpected exit in native picker' }
        if ([ManagementDialog]::ChooseCurrent($TestProcessId,
            $Caption, $Proposal, $Destination)) {
            Write-Output "Chose $Destination"
            return
        }
        Start-Sleep -Milliseconds 90
    } while ($clock.Elapsed.TotalSeconds -lt 7)
    throw "Cannot identify the expected picker for $Caption"
}

function Get-SuiteField($Dialog, $Kind) {
    $filter = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty, $Kind)
    $all = $Dialog.FindAll($descendants, $filter)
    if ($target.HasExited -or $all.Count -ne 1 -or $all[0].Current.ProcessId -ne $TestProcessId) {
        throw "Expected a single field of type $Kind"
    }
    return $all[0]
}

function Set-SuiteNumber([string]$Caption, [string]$Label, [int]$From, [int]$To) {
    if ($Label) { $null = Wait-SuiteElement $Label }
    $dialog = Wait-SuiteElement $Caption
    $spin = Get-SuiteField $dialog ([System.Windows.Automation.ControlType]::Spinner)
    $value = $spin.GetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern)
    if ($value.Current.Value -ne $From) { throw "Unexpected initial value for $Caption" }
    $value.SetValue($To)
    if ($value.Current.Value -ne $To) { throw "Could not change $Caption to $To" }
    Write-Output "$Caption set to $To"
    Invoke-SuiteButton 'OK'
}

function Set-SuiteRange([switch]$Pdf) {
    if ($Pdf) {
        $null = Wait-SuiteElement 'Extraction cannot redact content.'
        if ($dense) {
            $null = Wait-SuiteElement '1,280 pages selected'
            $rows = @(@('First page', '1', '1011'), @('Last page', '1280', '1280'))
            $expected = '270 pages selected'
        } else {
            $null = Wait-SuiteElement '5 pages selected'
            $rows = @(@('First page', '1', '2'), @('Last page', '5', '4'))
            $expected = '3 pages selected'
        }
        foreach ($row in $rows) {
            $field = Wait-SuiteElement $row[0] -Edit
            $value = $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
            if ($value.Current.Value -cne $row[1]) { throw "Unexpected initial $($row[0])" }
            $value.SetValue($row[2])
            if ($value.Current.Value -cne $row[2]) { throw "Unable to set $($row[0])" }
        }
        $null = Wait-SuiteElement $expected
        Invoke-SuiteButton "Choose file$([char]0x2026)"
        return
    }
    Set-SuiteNumber 'Page range' 'First page' 1 2
    Set-SuiteNumber 'Page range' 'Last page' 5 4
}

function Save-SuiteFile([string]$Proposal,[string]$Name) {
    $path = Join-Path $folder $Name
    if (Test-Path -LiteralPath $path) { throw "Occupied output $path" }
    if ($Name -ceq 'Combined.pdf') { Confirm-EditPicker $path }
    else { Set-SuitePath 'Choose a new filename' $path $Proposal }
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $seconds = if ($dense) { 150 } else { 15 }
    $lastStatus = ''
    while (-not [IO.File]::Exists($path)) {
        if ($target.HasExited -or $clock.Elapsed.TotalSeconds -gt $seconds) { throw "No output at $path" }
        if ($dense -and $null -ne $denseStatus) {
            try {
                $current = $denseStatus.Current
                if ($current.ProcessId -eq $TestProcessId -and $current.Name -ne $lastStatus -and
                    $current.Name -match '^(Preparing|Writing|Checking|Finishing) PDF') {
                    $lastStatus = $current.Name
                    Write-Output "Activity $($clock.ElapsedMilliseconds) ms $lastStatus"
                }
            } catch { $denseStatus = $null } # Progress is observational only.
        }
        Start-Sleep -Milliseconds 80
    }
    if ($dense) { Write-Output "Published after $($clock.ElapsedMilliseconds) ms" }
    $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
}

function Invoke-SuiteSplit([bool]$Collision) {
    if ((Test-Path -LiteralPath $split) -ne $Collision) { throw 'Unexpected split folder state' }
    Invoke-SuiteMenu "Split into files$([char]0x2026)"
    $files = if ($Collision) { 2 } else { 3 }
    $size = Wait-SuiteElement 'Pages per file' -Edit
    $field = $size.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    if ($field.Current.Value -ne '1') { throw 'Unexpected initial split size' }
    $field.SetValue('2')
    $pages = if ($Collision) { 3 } else { 5 }
    $null = Wait-SuiteElement "$files PDFs   $([char]0xb7)   $pages pages"
    $edit = Wait-SuiteElement 'New folder name' -Edit
    $text = $edit.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    if ($text.Current.Value -cne 'Packet - split') { throw 'Wrong split folder' }
    Invoke-SuiteButton "Choose parent folder$([char]0x2026)"
    Set-SuitePath 'Choose a parent folder for the new PDFs' $folder
    if ($Collision) {
        $null = Wait-SuiteElement 'Document operation failed'
        $null = Wait-SuiteElement 'Choose a new folder. Existing files and folders are never replaced.'
        Invoke-SuiteButton 'OK'
        Write-Output 'Confirmed split collision refusal'
    } else {
        $clock = [Diagnostics.Stopwatch]::StartNew()
        while (-not [IO.Directory]::Exists($split)) {
            if ($target.HasExited -or $clock.Elapsed.TotalSeconds -gt 12) { throw 'No split batch' }
            Start-Sleep -Milliseconds 80
        }
    }
    $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
}

function Export-SuiteFormat([string]$Format,[string]$Name) {
    Invoke-SuiteButton 'Export'
    $label = $exportLabel
    $null = Wait-SuiteElement $label
    $dialog = Wait-SuiteElement 'Export'
    $combo = Get-SuiteField $dialog ([System.Windows.Automation.ControlType]::ComboBox)
    $value = $combo.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    if ($value.Current.Value -ne 'PDF') { throw 'Unexpected initial format' }
    $combo.SetFocus()
    foreach ($choice in @('PNG','JPEG','TIFF','TXT','JSON','DOCX','XLSX','CSV','WebP')) {
        [ManagementDialog]::NextChoice($TestProcessId, 'Export')
        $clock = [Diagnostics.Stopwatch]::StartNew()
        while ($value.Current.Value -ne $choice) {
            if ($target.HasExited -or $clock.Elapsed.TotalSeconds -gt 3) { throw "Cannot select $choice" }
            Start-Sleep -Milliseconds 80
        }
        if ($choice -eq $Format) { break }
    }
    if ($value.Current.Value -cne $Format) { throw "Wrong conversion format $Format" }
    Invoke-SuiteButton 'OK'
    if ($Format -in @('TXT','JSON')) { Set-SuiteRange }
    if ($Format -eq 'DOCX') {
        $null = Wait-SuiteElement 'Export to Word'
        $null = Wait-SuiteElement 'Review before sharing.'
        $null = Wait-SuiteElement '3 pages selected'
        $field = Wait-SuiteElement 'Last page' -Edit
        $value = $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
        if ($value.Current.Value -cne '3') { throw 'Expected a three-page fixture' }
        $value.SetValue('2')
        $null = Wait-SuiteElement '2 pages selected'
        Invoke-SuiteButton "Choose file$([char]0x2026)"
    }
    Save-SuiteFile "Packet - export.$($Format.ToLowerInvariant())" $Name
}

function Confirm-SuiteDirty {
    $null = Wait-SuiteElement "* $title"
    $null = Wait-SuiteElement 'Unsaved changes'
    $null = Wait-SuiteElement 'Undo   Ctrl+Z'
    $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
    Confirm-SuitePage '4'
}

if ($Phase -in @('organise','assembly','manage','collision','layers','orientation','dense','word','reflow')) {
    $null = Wait-SuiteElement $title
    $details = Wait-SuiteElement 'Original preserved'
    $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
}
if ($dense) {
    Confirm-SuitePage '1'
    # Capture a read-only status label when the accessibility tree exposes it.
    try {
        $walker = [System.Windows.Automation.TreeWalker]::RawViewWalker
        $denseStatus = $walker.GetPreviousSibling($details)
        # Walk past visible status-bar actions, including Read aloud and
        # Form fields. Only observe a label that belongs to this Editor.
        for ($skip = 0; $skip -lt 4 -and $null -ne $denseStatus; $skip++) {
            if ($denseStatus.Current.ProcessId -ne $TestProcessId) { $denseStatus = $null; break }
            if ($denseStatus.Current.ControlType -ne [System.Windows.Automation.ControlType]::Button) { break }
            $denseStatus = $walker.GetPreviousSibling($denseStatus)
        }
        if ($null -ne $denseStatus -and $denseStatus.Current.ProcessId -ne $TestProcessId) {
            $denseStatus = $null
        }
    } catch { $denseStatus = $null }
    Invoke-SuiteMenu "Extract pages$([char]0x2026)"
    Set-SuiteRange -Pdf
    Save-SuiteFile 'survey - export.pdf' 'Range.pdf'
    Confirm-SuitePage '1'
} elseif ($Phase -eq 'reflow') {
    Confirm-SuitePage '1'
    $original = 'Check the pier. Record the tide levels. File it.'
    $revised = 'Inspect the west pier before next high tide, then log all readings.'
    Invoke-SuiteButton 'Find text   Ctrl+F'
    Find-SuiteWord $original '3 highlights'
    Invoke-SuiteButton 'Select match'
    $null = Wait-SuiteElement 'Selected phrase 1 of 1 on page 1.'
    Invoke-SuiteButton 'Replace text'
    $field = Wait-SuiteElement 'Replacement paragraph' -Edit
    $pattern = [System.Windows.Automation.ValuePattern]::Pattern
    $value = $field.GetCurrentPattern($pattern)
    if ($value.Current.Value -cne $original) { throw 'Unexpected paragraph selection' }
    $value.SetValue("$revised Record another set of readings.")
    Invoke-SuiteButton 'Preview'
    $null = Wait-SuiteElement 'The paragraph needs more lines. Shorten it to fit the selected area.'
    if ([IO.Directory]::Exists($journal) -and [IO.Directory]::GetFileSystemEntries($journal).Length) {
        throw 'The refused paragraph preview left a recovery file'
    }
    Write-Output 'Confirmed inline overflow refusal'
    $value.SetValue($revised)
    Invoke-SuiteButton 'Preview'
    $null = Wait-SuiteElement 'Preview of the edited PDF area'
    $null = Wait-SuiteElement 'Review the line breaks before applying.'
    $dot = [char]0x00B7
    $null = Wait-SuiteElement "Page detail   $dot   Helvetica   $dot   14 pt   $dot   3 of 3 lines"
    Invoke-SuiteButton 'Apply'
    $null = Wait-SuiteElement 'Unsaved changes'
    Invoke-SuiteButton 'Replace text'
    $field = Wait-SuiteElement 'Replacement paragraph' -Edit
    if ($field.GetCurrentPattern($pattern).Current.Value -cne $revised) {
        throw 'New paragraph did not remain selected'
    }
    Invoke-SuiteButton 'Cancel'
    Invoke-SuiteButton 'Undo   Ctrl+Z'
    $null = Wait-SuiteElement 'Original preserved'
    Find-SuiteWord 'levels.' '1 match'
    Invoke-SuiteButton 'Redo   Ctrl+Y'
    $null = Wait-SuiteElement 'Unsaved changes'
    Find-SuiteWord 'readings.' '1 match'
    Invoke-SuiteButton 'Save a new PDF   Ctrl+Shift+S'
    Save-SuiteFile 'Packet - edited.pdf' 'Combined.pdf'
    Confirm-SuitePage '1'
} elseif ($Phase -eq 'word') {
    Confirm-SuitePage '1'
    Export-SuiteFormat 'DOCX' 'Harbour.docx'
    Confirm-SuitePage '1'
} elseif ($Phase -eq 'orientation') {
    Confirm-SuitePage '1'
    foreach ($choice in @('Keep original','Rotate page')) {
        Invoke-SuiteMenu "Check scan orientation$([char]0x2026)"
        $null = Wait-SuiteElement 'Language of the scanned text'
        Invoke-SuiteButton 'OK'
        $null = Wait-SuiteElement "Rotate this page 90$([char]0xb0) counterclockwise?" -Seconds 30
        $null = Wait-SuiteElement 'Proposed rotation'
        $null = Wait-SuiteElement 'Current page'
        Invoke-SuiteButton $choice
        if ($choice -eq 'Keep original') {
            $null = Wait-SuiteElement 'Original preserved'
            $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
            if ([IO.Directory]::Exists($journal) -and [IO.Directory]::GetFiles($journal,'*.dpapi').Length) {
                throw 'Dismissed proposal saved an edit'
            }
        }
    }
    $null = Wait-SuiteElement 'Unsaved changes'
    Invoke-SuiteButton 'Undo   Ctrl+Z'
    $null = Wait-SuiteElement 'Original preserved'
    $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
    Invoke-SuiteButton 'Redo   Ctrl+Y'
    $null = Wait-SuiteElement 'Unsaved changes'
    $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
    Confirm-SuitePage '1'
    Invoke-SuiteButton 'Save a new PDF   Ctrl+Shift+S'
    Save-SuiteFile 'Packet - edited.pdf' 'Upright.pdf'
} elseif ($Phase -eq 'organise') {
    if (!$env:ASTRA_CHECK_DESKTOP) { throw 'Expected private test desktop' }
    Confirm-SuitePage '1'
    Invoke-SuiteMenu "Resize page$([char]0x2026)"
    $dialog = Wait-SuiteElement 'Resize page'
    Invoke-SuiteButton 'Swap width and height'
    $null = Wait-SuiteElement "434.00 $([char]0xd7) 358.00 pt   $([char]0xb7)   82.49% scale"
    $filter = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::NameProperty, 'Resize page')
    $button = $dialog.FindFirst($descendants, $filter)
    $button.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    $null = Wait-SuiteElement "* $title"
    $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
    Invoke-SuiteMenu "Organise pages$([char]0x2026)"
    $field = Wait-SuiteElement 'Original page number' -Edit
    $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue('3')
    $null = Wait-SuiteElement 'Selection becomes page 2 of 3. Original selection order is preserved.'
    Invoke-SuiteButton 'Move pages'
    # Resize already marked the document dirty. Wait for the moved page
    # itself, since the old toolbar may still be visible after Invoke.
    $clock = [Diagnostics.Stopwatch]::StartNew()
    do {
        $page = Wait-SuiteElement 'Page number' -Edit
        $number = $page.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value
        Write-Output "Page after move at $($clock.ElapsedMilliseconds) ms = $number"
        if ($number -ceq '2') { break }
        if ($clock.Elapsed.TotalSeconds -gt 12) { throw 'Move did not select the second page' }
        Start-Sleep -Milliseconds 150
    } while ($true)
    $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
    Confirm-SuitePage '2'
    Invoke-SuiteButton 'Save a new PDF   Ctrl+Shift+S'
    Save-SuiteFile 'Packet - edited.pdf' 'Organised.pdf'
} elseif ($Phase -eq 'assembly') {
    if (!$env:ASTRA_CHECK_DESKTOP) { throw 'Expected private test desktop' }
    Confirm-SuitePage '1'
    Invoke-SuiteMenu "Insert pages from PDF$([char]0x2026)"
    Set-SuitePath 'Insert pages from PDF' $appendix
    $first = Wait-SuiteElement 'First source page' -Edit
    $field = $first.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    if ($field.Current.Value -ne '1') { throw 'Unexpected source interval' }
    $field.SetValue('2')
    $null = Wait-SuiteElement "Page 2 in the updated PDF   $([char]0xb7)   4 pages total"
    Invoke-SuiteButton 'Insert pages'
    $null = Wait-SuiteElement "* $title"
    $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
    Confirm-SuitePage '2'
    Invoke-SuiteButton 'Undo   Ctrl+Z'
    $null = Wait-SuiteElement 'Original preserved'
    $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
    Invoke-SuiteButton 'Redo   Ctrl+Y'
    $null = Wait-SuiteElement "* $title"
    $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
    Invoke-SuiteMenu "Split into files$([char]0x2026)"
    $combo = Wait-SuiteElement 'Split method'
    $combo.SetFocus()
    [ManagementDialog]::NextChoice($TestProcessId, 'Split into files')
    $breaks = Wait-SuiteElement 'Split after pages' -Edit
    $breaks.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue('1,3')
    $null = Wait-SuiteElement "3 PDFs   $([char]0xb7)   4 pages"
    Invoke-SuiteButton "Choose parent folder$([char]0x2026)"
    Set-SuitePath 'Choose a parent folder for the new PDFs' $folder
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while (-not [IO.Directory]::Exists($split)) {
        if ($target.HasExited -or $clock.Elapsed.TotalSeconds -gt 12) { throw 'No split batch' }
        Start-Sleep -Milliseconds 80
    }
    $null = Wait-SuiteElement 'Unsaved changes'
    $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
    Invoke-SuiteButton 'Save a new PDF   Ctrl+Shift+S'
    Save-SuiteFile 'Packet - edited.pdf' 'Combined.pdf'
} elseif ($Phase -eq 'layers') {
    Invoke-SuiteMenu "Append PDF$([char]0x2026)"
    Set-SuitePath 'Append pages from PDF' (Join-Path $folder 'Hidden.pdf')
    $null = Wait-SuiteElement 'Document operation failed'
    $null = Wait-SuiteElement 'Merge cannot safely preserve optional content layers.'
    Invoke-SuiteButton 'OK'
    Confirm-SuitePage '1'
} elseif ($Phase -eq 'collision') {
    Invoke-SuiteSplit $true
    Confirm-SuitePage '1'
} elseif ($Phase -eq 'manage') {
    Invoke-SuiteMenu "Append PDF$([char]0x2026)"
    Set-SuitePath 'Append pages from PDF' $appendix
    $null = Wait-SuiteElement "* $title"
    $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
    Invoke-SuiteButton 'Undo   Ctrl+Z'
    $null = Wait-SuiteElement 'Original preserved'
    $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
    Invoke-SuiteButton 'Redo   Ctrl+Y'
    $null = Wait-SuiteElement "* $title"
    $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
    Invoke-SuiteButton 'Find text   Ctrl+F'
    $field = Wait-SuiteElement 'Search document' -Edit
    $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue('Orchid')
    Invoke-SuiteButton 'Next'
    $null = Wait-SuiteElement '1 match on page 4. Enter moves to the next matching page.'
    Confirm-SuiteDirty
    Invoke-SuiteMenu "Extract pages$([char]0x2026)"
    Set-SuiteRange -Pdf
    Save-SuiteFile 'Packet - export.pdf' 'Middle.pdf'
    Invoke-SuiteSplit $false
    Confirm-SuiteDirty
} elseif ($Phase -eq 'convert') {
    Confirm-SuiteDirty
    Export-SuiteFormat 'PNG' 'Orchid.png'
    Export-SuiteFormat 'JPEG' 'Orchid.jpeg'
    if ($supportsWebP) { Export-SuiteFormat 'WebP' 'Orchid.webp' }
    Export-SuiteFormat 'TXT' 'Range.txt'
    Export-SuiteFormat 'JSON' 'Range.json'
    Confirm-SuiteDirty
} else {
    Confirm-SuiteDirty
    Invoke-SuiteButton 'Save a new PDF   Ctrl+Shift+S'
    Save-SuiteFile 'Packet - edited.pdf' 'Combined.pdf'
}
if ($Phase -in @('organise','assembly','save','collision','layers','orientation','dense','word','reflow')) {
    $null = Wait-SuiteElement 'Original preserved'
    $null = Wait-SuiteElement $title
    if ([IO.Directory]::Exists($journal) -and [IO.Directory]::GetFileSystemEntries($journal).Length) { throw 'Recovery folder not cleared' }
    $clock = [Diagnostics.Stopwatch]::StartNew()
    do {
        if ($target.HasExited) { throw 'Unexpected exit before close' }
        if ([ManagementDialog]::CloseClean($TestProcessId,$title)) { break }
        if ($clock.Elapsed.TotalSeconds -gt 8) { throw 'Cannot identify enabled clean Editor' }
        Start-Sleep -Milliseconds 130
    } while ($true)
    if (-not $target.WaitForExit(12000)) { throw 'Editor failed to exit in time' }
}
Write-Output "Confirmed $Phase"
