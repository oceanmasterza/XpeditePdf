# Run only via tests.frozen_compact on its generated, locked North Pier PDF.
param([Parameter(Mandatory)][int]$TestProcessId,
      [Parameter(Mandatory)][long]$StartMillis,
      [Parameter(Mandatory)][string]$Executable,
      [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$SourceSHA256)
$ErrorActionPreference = 'Stop'
$folder = (Get-Location).ProviderPath
$run = Split-Path -Parent $folder
$base = Join-Path (Split-Path -Parent $PSScriptRoot) 'build\b11-mkt'
$Fixture = 'North Pier.pdf'
$source = Join-Path $folder $Fixture
$copy = Join-Path $folder 'Smaller.pdf'
$journal = Join-Path $folder 'PDFToRuleThemAll\Recovery'
if ($folder -ne $env:LOCALAPPDATA -or $folder -ne $env:TEMP -or
    (Split-Path -Leaf $folder) -cne 'profile' -or (Split-Path -Parent $run) -ne $base -or
    (Split-Path -Leaf $run) -cnotmatch '^run-[a-z0-9_]{8}$' -or
    [IO.Path]::GetFileName($Executable) -cne 'Editor.exe' -or
    -not [IO.File]::Exists($source) -or (Test-Path -LiteralPath $copy)) {
    throw 'Unexpected compression profile, Editor, fixture or destination'
}
$hash = [Security.Cryptography.SHA256]::Create()
try {
    $stream = [IO.File]::OpenRead($source)
    try {
        $actual = [BitConverter]::ToString($hash.ComputeHash($stream)).Replace('-', '')
        $before = $stream.Length
    } finally { $stream.Dispose() }
} finally { $hash.Dispose() }
if ($actual -ne $SourceSHA256) { throw 'Wrong compression fixture' }
. (Join-Path $PSScriptRoot 'frozen_edit_helpers.ps1')
. (Join-Path $PSScriptRoot 'frozen_pages_helpers.ps1')
$title = "$Fixture $([char]0x2014) XpeditePdf Editor"

function Confirm-CompactPage {
    $null = Wait-SuiteElement $title
    $null = Wait-SuiteElement 'Original preserved'
    $null = Wait-SuiteElement 'Rotate clockwise   Ctrl+R'
    Confirm-SuitePage '1'
    if ([IO.Directory]::Exists($journal) -and [IO.Directory]::GetFileSystemEntries($journal).Length) {
        throw 'Unexpected compression checkpoint'
    }
}

Confirm-CompactPage
Invoke-SuiteMenu "Compress PDF$([char]0x2026)"
$caption = 'Choose a new filename'
$picker = Wait-SuiteElement $caption
$timer = [Diagnostics.Stopwatch]::StartNew()
do {
    if ($target.HasExited -or $timer.Elapsed.TotalSeconds -gt 10) { throw 'Lost the PDF picker' }
    if ([ManagementDialog]::Choose($picker.Current.NativeWindowHandle, $TestProcessId,
        $caption, 'North Pier - compressed.pdf', $copy)) { break }
    Start-Sleep -Milliseconds 90
} while ($true)

$timer.Restart()
while (-not [IO.File]::Exists($copy)) {
    if ($target.HasExited -or $timer.Elapsed.TotalSeconds -gt 30) { throw 'No compressed copy' }
    Start-Sleep -Milliseconds 80
}
$after = (Get-Item -LiteralPath $copy).Length
if ($before -lt 1MB -or $after -lt 1KB -or $after -ge 1MB) { throw 'Unexpected fixture sizes' }
# Assert the status using the actual byte lengths, independent of machine locale.
$culture = [Globalization.CultureInfo]::InvariantCulture
$large = ($before / 1MB).ToString('F2', $culture)
$small = ($after / 1KB).ToString('F1', $culture)
$saving = (($before - $after) * 100.0 / $before).ToString('F1', $culture)
$dot = [char]0x00B7
$arrow = [char]0x2192
$summary = "Compressed copy saved   $dot   $large MiB $arrow $small KiB   $dot   Saved $saving%"
$null = Wait-SuiteElement $summary
Write-Output $summary
Confirm-CompactPage
$timer.Restart()
do {
    if ($target.HasExited -or $timer.Elapsed.TotalSeconds -gt 8) { throw 'Cannot identify clean Editor' }
    if ([ManagementDialog]::CloseClean($TestProcessId,$title)) { break }
    Start-Sleep -Milliseconds 130
} while ($true)
if (-not $target.WaitForExit(12000)) { throw 'Editor did not exit' }
Write-Output 'Confirmed compressed copy, exact savings, unchanged document, clean exit'
