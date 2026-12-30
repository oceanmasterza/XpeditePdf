#requires -Version 5.1
# Run only on a fresh disposable Windows 10/11 x64 VM with an unlocked desktop.
# Supply SHA-256 values from a trusted release record, never from the files under test.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Artifacts,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{7,40}$')][string]$Build,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$SetupSha256,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$PortableSha256,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$SamplesSha256
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSEdition -ne 'Desktop' -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64' -or
    -not [Environment]::UserInteractive) { throw 'Use 64-bit Windows PowerShell 5.1 on the VM desktop.' }
$principal = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
if ($principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Run unelevated.' }

$local = [Environment]::GetFolderPath('LocalApplicationData')
$run = Join-Path $local ('PDFCheck-' + [guid]::NewGuid().ToString('N'))
$work = Join-Path $run 'work'
$profileDir = Join-Path $work 'profile'
$installed = Join-Path $work 'test install'
$portable = Join-Path $work 'XpeditePdf'
$sample = Join-Path $work 'Library report.pdf'
$setup = Join-Path $work 'XpeditePdf-Setup.exe'
$log = Join-Path $run 'events.jsonl'
$null = New-Item -ItemType Directory -Path $run
Write-Output "Evidence folder: $run"

function Write-CheckEvent([string]$Step, $Details) {
    $entry = [ordered]@{utc=[DateTime]::UtcNow.ToString('o'); step=$Step; details=$Details}
    ConvertTo-Json -InputObject $entry -Depth 5 -Compress | Add-Content -LiteralPath $log -Encoding UTF8
}
function Get-Digest([string]$File) {
    (Get-FileHash -Algorithm SHA256 -LiteralPath $File).Hash.ToLowerInvariant()
}
function Confirm-Hash([string]$File, [string]$Expected) {
    if ((Get-Digest $File) -ne $Expected) { throw "SHA-256 mismatch: $File" }
}
function Get-CheckedFiles([string]$Directory) {
    # Inspect before descent. Never enumerate or delete through a junction.
    foreach ($item in Get-ChildItem -LiteralPath $Directory -Force) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Link: $item" }
        if ($item.PSIsContainer) { Get-CheckedFiles $item.FullName } else { $item.FullName }
    }
}
function Confirm-Tree([string]$Directory, [hashtable]$Expected) {
    if ((Get-Item -LiteralPath $Directory -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "Unexpected link: $Directory"
    }
    $files = @(Get-CheckedFiles $Directory)
    if ($files.Count -ne $Expected.Count) { throw "Unexpected file count under $Directory" }
    foreach ($file in $files) {
        $name = $file.Substring($Directory.Length + 1)
        if (-not $Expected.ContainsKey($name)) { throw "Unlisted file: $name" }
        Confirm-Hash $file $Expected[$name]
    }
    Write-CheckEvent 'verified tree' @{folder=(Split-Path $Directory -Leaf); files=$files.Count}
}
function Get-IntegrationState {
    $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\XpeditePdf-Engineering'
    $menu = Join-Path ([Environment]::GetFolderPath('Programs')) 'XpeditePdf (engineering)'
    if ((Test-Path -LiteralPath $key) -or (Test-Path -LiteralPath $menu) -or
        (Test-Path -LiteralPath (Join-Path $local 'Programs\XpeditePdf'))) {
        throw 'Unexpected registration, shortcuts or default installation.'
    }
    $choice = 'HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\.pdf\UserChoice'
    [ordered]@{
        userChoice=[Microsoft.Win32.Registry]::GetValue($choice,'ProgId',$null)
        userClass=[Microsoft.Win32.Registry]::GetValue('HKEY_CURRENT_USER\Software\Classes\.pdf','',$null)
        systemClass=[Microsoft.Win32.Registry]::GetValue('HKEY_LOCAL_MACHINE\Software\Classes\.pdf','',$null)
    } | ConvertTo-Json -Compress
}

function Start-CheckProcess([string]$Exe, [string]$CommandLine, [switch]$Silent) {
    $start = [Diagnostics.ProcessStartInfo]::new($Exe, $CommandLine)
    $start.UseShellExecute = $false
    $start.WorkingDirectory = $work
    foreach ($key in 'LOCALAPPDATA','APPDATA','TEMP','TMP') { $start.EnvironmentVariables[$key] = $profileDir }
    foreach ($key in 'PYTHONHOME','PYTHONPATH','QT_PLUGIN_PATH','QT_QPA_PLATFORM','SBK_EMBED') {
        $start.EnvironmentVariables.Remove($key)
    }
    $start.EnvironmentVariables['PATH'] = "$env:SystemRoot\System32;$env:SystemRoot"
    if ($Silent) { $start.WindowStyle = 'Hidden'; $start.CreateNoWindow = $true }
    [Diagnostics.Process]::Start($start)
}
function Invoke-SilentSetup([string]$Exe, [string]$CommandLine) {
    $process = Start-CheckProcess $Exe $CommandLine -Silent
    try {
        if (-not $process.WaitForExit(120000)) { throw "Timeout: $Exe" }
        if ($process.ExitCode -ne 0) { throw "Exit $($process.ExitCode) from $Exe" }
        Write-CheckEvent 'setup exit' @{file=(Split-Path $Exe -Leaf); code=$process.ExitCode}
    } finally { $process.Dispose() }
}
function Wait-CheckControl($Process, [string]$Title, [string]$Name, [switch]$Edit) {
    $filter = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::NameProperty, $Name)
    if ($Edit) {
        $kind = [System.Windows.Automation.PropertyCondition]::new(
            [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
            [System.Windows.Automation.ControlType]::Edit)
        $filter = [System.Windows.Automation.AndCondition]::new($filter, $kind)
    }
    $timer = [Diagnostics.Stopwatch]::StartNew()
    do {
        $Process.Refresh()
        if ($Process.HasExited) { throw "Unexpected exit $($Process.ExitCode) during $Title" }
        if ($Process.MainWindowTitle -eq $Title -and $Process.Responding) {
            try {
                $window = [System.Windows.Automation.AutomationElement]::FromHandle($Process.MainWindowHandle)
                $item = $window.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $filter)
                if ($null -ne $item -and $item.Current.ProcessId -eq $Process.Id -and
                    $item.Current.IsEnabled) { return $item }
            } catch [System.Windows.Automation.ElementNotAvailableException] { continue }
        }
        Start-Sleep -Milliseconds 100
    } while ($timer.Elapsed.TotalSeconds -lt 35)
    throw "Timed out waiting for $Name in $Title"
}
function Test-Application([string]$Directory, [string]$Name) {
    $exe = Join-Path $Directory "$Name.exe"
    Confirm-Hash $exe $payload["$Name.exe"]
    Confirm-Hash $sample $sampleHash
    $title = "Library report.pdf $([char]0x2014) XpeditePdf $Name"
    $process = Start-CheckProcess $exe ('"' + $sample + '"')
    try {
        $invoke = [System.Windows.Automation.InvokePattern]::Pattern
        $value = [System.Windows.Automation.ValuePattern]::Pattern
        $find = Wait-CheckControl $process $title 'Find text   Ctrl+F'
        if ($process.MainModule.FileName -ne $exe) { throw "Wrong executable: $Name" }
        $find.GetCurrentPattern($invoke).Invoke()
        $field = Wait-CheckControl $process $title 'Search document' -Edit
        $field.GetCurrentPattern($value).SetValue('AZ-1203')
        $next = Wait-CheckControl $process $title 'Next'
        $next.GetCurrentPattern($invoke).Invoke()
        $null = Wait-CheckControl $process $title '1 match on page 2. Enter moves to the next matching page.'
        $null = Wait-CheckControl $process $title 'Continuous scrolling   Ctrl+2'
        if (-not $process.CloseMainWindow() -or -not $process.WaitForExit(15000) -or
            $process.ExitCode -ne 0) { throw "Abnormal shutdown: $Name" }
        Confirm-Hash $sample $sampleHash
        Write-CheckEvent 'opened, found AZ-1203 on page 2, closed' @{
            folder=(Split-Path $Directory -Leaf); app=$Name; pid=$process.Id; exit=$process.ExitCode
        }
    } finally {
        if (-not $process.HasExited) { $null = $process.CloseMainWindow() }
        $process.Dispose()
    }
}

try {
    $Artifacts = (Resolve-Path -LiteralPath $Artifacts).ProviderPath
    $os = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
    Write-CheckEvent 'start' @{build=$Build; os=$os.CurrentBuildNumber; update=$os.UBR;
        architecture=$env:PROCESSOR_ARCHITECTURE; powershell=$PSVersionTable.PSVersion.ToString()}
    $baseline = Get-IntegrationState
    Write-CheckEvent 'association baseline' $baseline
    $inputs = @{'XpeditePdf-Setup.exe'=$SetupSha256; 'XpeditePdf-portable.zip'=$PortableSha256;
                "XpeditePdf-samples-$Build.zip"=$SamplesSha256}
    foreach ($name in $inputs.Keys) { Confirm-Hash (Join-Path $Artifacts $name) $inputs[$name] }
    Write-CheckEvent 'verified artifacts' $inputs

    Add-Type -AssemblyName System.IO.Compression.FileSystem, UIAutomationClient, UIAutomationTypes
    $null = New-Item -ItemType Directory -Path $work
    $null = New-Item -ItemType Directory -Path $profileDir
    foreach ($name in $inputs.Keys) {
        $localFile = Join-Path $work $name
        Copy-Item -LiteralPath (Join-Path $Artifacts $name) -Destination $localFile
        Confirm-Hash $localFile $inputs[$name]
    }
    [IO.Compression.ZipFile]::ExtractToDirectory((Join-Path $work 'XpeditePdf-portable.zip'),$work)
    $kit = [IO.Compression.ZipFile]::OpenRead((Join-Path $work "XpeditePdf-samples-$Build.zip"))
    try {
        $entry = $kit.GetEntry('Samples/Library report.pdf')
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entry,$sample,$false)
    } finally { $kit.Dispose() }
    $sampleHash = Get-Digest $sample
    $manifest = Join-Path $portable 'files.sha256.json'
    $payload = @{'files.sha256.json'=(Get-Digest $manifest)}
    $declared = Get-Content -Raw -Encoding UTF8 -LiteralPath $manifest | ConvertFrom-Json
    foreach ($item in $declared.PSObject.Properties) { $payload.Add($item.Name,$item.Value) }
    Confirm-Tree $portable $payload
    if (-not $payload.ContainsKey('HELP.html')) { throw 'Offline help missing from the manifest.' }
    if ((Get-Content -LiteralPath (Join-Path $portable 'BUILD.txt') -TotalCount 1) -ne
        "Private engineering build $Build") { throw 'Unexpected build label.' }
    Write-CheckEvent 'payload' @{sample=$sampleHash; manifest=$payload['files.sha256.json']}
    Copy-Item -LiteralPath $manifest -Destination (Join-Path $run 'verified-manifest.json')

    # NSIS requires the final /D to be unquoted even when the path contains spaces.
    Confirm-Hash $setup $SetupSha256
    Invoke-SilentSetup $setup "/S /D=$installed"
    $marker = Join-Path $installed '.xpeditepdf.ini'
    $uninstall = Join-Path $installed 'Uninstall.exe'
    $installedFiles = $payload.Clone()
    $installedFiles.Add('.xpeditepdf.ini',(Get-Digest $marker))
    $installedFiles.Add('Uninstall.exe',(Get-Digest $uninstall))
    $lines = [IO.File]::ReadAllLines($marker)
    if (@($lines -match '^Registered\s*=').Count -ne 1 -or $lines -notcontains 'Registered=0' -or
        $lines -notcontains ('Manifest=' + $payload['files.sha256.json']) -or
        $lines -notcontains ('Uninstaller=' + $installedFiles['Uninstall.exe'])) {
        throw 'Unverified or registered installation. Do not run the uninstaller.'
    }
    if ((Get-IntegrationState) -ne $baseline) { throw 'PDF handler changed during setup.' }
    Write-CheckEvent 'verified silent unregistered marker' @{
        uninstaller=$installedFiles['Uninstall.exe']; marker=$installedFiles['.xpeditepdf.ini']
    }
    Confirm-Tree $installed $installedFiles
    foreach ($folder in $portable,$installed) {
        $helpFile = Join-Path $folder 'HELP.html'
        if ((Get-Item -LiteralPath $helpFile).Length -eq 0) { throw 'Offline help is empty.' }
        Confirm-Hash $helpFile $payload['HELP.html']
        Write-CheckEvent 'verified offline help' @{folder=(Split-Path $folder -Leaf); sha256=$payload['HELP.html']}
        foreach ($app in 'Reader','Editor') { Test-Application $folder $app }
    }
    Confirm-Tree $installed $installedFiles
    Invoke-SilentSetup $uninstall '/S'
    $deadline = [DateTime]::UtcNow.AddSeconds(30)
    while ((Test-Path -LiteralPath $installed) -and [DateTime]::UtcNow -lt $deadline) {
        Start-Sleep -Milliseconds 200
    }
    if (Test-Path -LiteralPath $installed) { throw 'Uninstall did not remove the installation.' }
    if ((Get-IntegrationState) -ne $baseline) { throw 'PDF handler changed.' }
    foreach ($name in $inputs.Keys) { Confirm-Hash (Join-Path $Artifacts $name) $inputs[$name] }

    # Only the verified scratch tree is removable. Any unknown file stops cleanup.
    $remaining = $inputs.Clone()
    $remaining.Add('Library report.pdf',$sampleHash)
    foreach ($name in $payload.Keys) { $remaining.Add("XpeditePdf\$name",$payload[$name]) }
    # The NSIS uninstaller can leave its own temporary executable behind
    # in this isolated profile. Accept only its exact name and verified hash.
    foreach ($file in Get-CheckedFiles $profileDir) {
        $relative = $file.Substring($work.Length + 1)
        if ($relative -notmatch '^profile\\~nsu[0-9a-f]+\.tmp\\Un\.exe$') {
            throw "Unexpected profile file: $relative"
        }
        Confirm-Hash $file $installedFiles['Uninstall.exe']
        $remaining.Add($relative,$installedFiles['Uninstall.exe'])
        Write-CheckEvent 'matched NSIS uninstaller scratch file' $relative
    }
    Confirm-Tree $work $remaining
    $resolved = (Resolve-Path -LiteralPath $work).ProviderPath
    if ($resolved -ne [IO.Path]::GetFullPath((Join-Path $run 'work')) -or
        ((Get-Item -LiteralPath $run).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Unsafe cleanup path.'
    }
    Remove-Item -LiteralPath $resolved -Force -Recurse
    Write-CheckEvent 'PASS' 'Four app runs, isolated setup and removal, payload and input hashes verified.'
    Write-Output "PASS: $log"
} catch {
    Write-CheckEvent 'FAIL' $_.Exception.Message
    throw
}
