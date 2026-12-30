# Process-scoped helpers adapted from tests/frozen_recovery.ps1 and tests/frozen_ocr.ps1.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable)
$ErrorActionPreference = 'Stop'
$Fixture = 'Service review.pdf'
$folder = (Get-Location).ProviderPath
$CopyPath = Join-Path $folder 'After text.pdf'
$journal = Join-Path $folder 'PDFToRuleThemAll\Recovery'
$source = Join-Path $folder $Fixture
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:TEMP -or
    [IO.Path]::GetFileName($folder) -cne 'profile' -or
    [IO.Path]::GetFileName($Executable) -ne 'Editor.exe' -or
    -not [IO.File]::Exists($source) -or (Test-Path -LiteralPath $CopyPath)) {
    throw 'Unexpected process, fixture, profile or destination'
}
$png = Join-Path $folder 'Replacement.png'
if (-not [IO.File]::Exists($png) -or (Test-Path -LiteralPath (Join-Path $folder 'After image.pdf'))) {
    throw 'Unexpected replacement or second output'
}
. "$PSScriptRoot\frozen_edit_helpers.ps1"

function Save-EditedCopy([string]$Name) {
    $file = Join-Path $folder $Name
    if (Test-Path -LiteralPath $file) { throw 'Destination exists' }
    $null = Wait-SuiteElement "* $title"
    Invoke-SuiteButton 'Save a new PDF   Ctrl+Shift+S'
    Confirm-EditPicker $file
    $null = Wait-SuiteElement 'Original preserved'
    $null = Wait-SuiteElement $title
    Confirm-SuitePage '1'
    if (-not [IO.File]::Exists($file) -or [IO.Directory]::GetFileSystemEntries($journal).Length) {
        throw 'Save or recovery cleanup failed'
    }
    Write-Output "Confirmed $Name and an empty recovery folder"
}

$title = "$Fixture $([char]0x2014) XpeditePdf Editor"
$null = Wait-SuiteElement $title
$null = Wait-SuiteElement 'Original preserved'
$null = Wait-SuiteElement 'Edit image'
Confirm-SuitePage '1'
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
# No intervening search. Verify that Apply carried the selection to August.
Invoke-SuiteButton 'Replace text'
$field = Wait-SuiteElement 'Replacement text' -Edit
if ($field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value -cne 'August') {
    throw 'The replacement did not remain selected'
}
$spacing = Wait-SuiteElement 'Character spacing in points' -Edit
if ($spacing.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value -ne '0.5') {
    throw "Applied character spacing was not preserved"
}
Write-Output "Reopened August with 0.5 point character spacing."
Invoke-SuiteButton 'Cancel'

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
$null = Wait-SuiteElement 'Other placements of this image will stay unchanged.'
Invoke-SuiteButton "Choose replacement$([char]0x2026)"
Confirm-EditPicker $png -Open
$null = Wait-SuiteElement 'Change applied. Use Save copy to keep your edits.'
$null = Wait-SuiteElement 'Edit image'
Invoke-SuiteButton 'Undo   Ctrl+Z'
$null = Wait-SuiteElement 'Redo   Ctrl+Y'
$null = Wait-SuiteElement 'Unsaved changes'
$null = Wait-SuiteElement 'Edit image'
Find-SuiteWord 'August' '1 match'
Invoke-SuiteButton 'Undo   Ctrl+Z'
$null = Wait-SuiteElement 'Original preserved'
$null = Wait-SuiteElement 'Redo   Ctrl+Y'
Find-SuiteWord 'October' '2 matches'
Invoke-SuiteButton 'Redo   Ctrl+Y'
$null = Wait-SuiteElement 'Unsaved changes'
$null = Wait-SuiteElement 'Edit image'
Find-SuiteWord 'August' '1 match'
Save-EditedCopy 'After text.pdf'
Invoke-SuiteButton 'Redo   Ctrl+Y'
$null = Wait-SuiteElement 'Unsaved changes'
$null = Wait-SuiteElement 'Edit image'
Save-EditedCopy 'After image.pdf'

$target.Refresh()
if ($target.MainWindowTitle -ne $title -or -not $target.CloseMainWindow()) {
    throw 'Cannot close a clean Editor'
}
if (-not $target.WaitForExit(12000)) { throw 'Editor failed to exit in time' }
Write-Output 'Confirmed both edits, two undos, two redos, two saved copies and clean close'
