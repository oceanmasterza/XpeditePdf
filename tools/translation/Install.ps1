# Optional Windows x64 English/Spanish language pack. Run as the desktop user.
[CmdletBinding()]
param(
    [string]$Destination = (Join-Path $env:LOCALAPPDATA 'PDFToRuleThemAll\translation\v1'),
    [string]$OfflineCache
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.IO.Compression.FileSystem

$target = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Destination)
if (Test-Path -LiteralPath $target) {
    throw "A directory already exists at $target. Move it aside before reinstalling."
}
$parent = Split-Path -Parent $target
$null = [System.IO.Directory]::CreateDirectory($parent)
$stageName = '.install-' + [guid]::NewGuid().ToString('N')
$stage = Join-Path $parent $stageName
$null = New-Item -ItemType Directory -Path $stage
try {
    $runtime = Join-Path $stage 'runtime'
    $null = New-Item -ItemType Directory -Path $runtime
    foreach ($file in 'worker.py','manifest.json','NOTICES.md') {
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination $stage
    }
    $manifest = Get-Content -Raw -LiteralPath (Join-Path $stage 'manifest.json') | ConvertFrom-Json
    foreach ($entry in $manifest) {
        $name = $entry.name
        if ($name -notmatch '^((en-es|es-en)/)?[A-Za-z0-9_-][A-Za-z0-9_.-]*$') {
            throw 'Invalid language pack filename.'
        }
        Write-Host "Preparing $name"
        $download = Join-Path $stage 'download.tmp'
        if ($OfflineCache) {
            $cached = Join-Path $OfflineCache ($name.Replace('/', '-'))
            Copy-Item -LiteralPath $cached -Destination $download
        } else {
            for ($attempt = 1; ; $attempt++) {
                try {
                    Invoke-WebRequest -UseBasicParsing -Uri $entry.url -OutFile $download -TimeoutSec 180
                    break
                } catch {
                    if ($attempt -ge 3) { throw }
                    Start-Sleep -Seconds $attempt
                }
            }
        }
        if ((Get-FileHash -LiteralPath $download -Algorithm SHA256).Hash -ne $entry.sha256) {
            throw "SHA-256 check failed for $name."
        }
        if ($name -like '*.whl' -or $name -eq 'python.zip') {
            # All pinned wheels are flat, self-contained Python packages.
            [System.IO.Compression.ZipFile]::ExtractToDirectory($download, $runtime)
            Remove-Item -LiteralPath $download
        } else {
            $output = Join-Path $stage $name
            $null = [System.IO.Directory]::CreateDirectory((Split-Path -Parent $output))
            Move-Item -LiteralPath $download -Destination $output
        }
    }
    # Verify CPU inference before publishing the directory. No user data is used.
    foreach ($sample in @(@('en-es','Hello world.','mundo'), @('es-en','Hola mundo.','world'))) {
        $request = ConvertTo-Json -InputObject $sample[1] -Compress
        $reply = $request | & (Join-Path $runtime 'python.exe') -I -B (Join-Path $stage 'worker.py') $sample[0]
        if ($LASTEXITCODE -ne 0 -or ($reply | ConvertFrom-Json).text -notmatch $sample[2]) {
            throw "Translation self-test failed for $($sample[0]). Check the x64 Visual C++ runtime."
        }
    }
    [System.IO.Directory]::Move($stage, $target)
    Write-Host "Installed and checked both translation directions in $target"
} finally {
    if (Test-Path -LiteralPath $stage) {
        $resolved = (Resolve-Path -LiteralPath $stage).ProviderPath
        if (((Split-Path -Parent $resolved) -eq $parent) -and ((Split-Path -Leaf $resolved) -eq $stageName)) {
            Remove-Item -LiteralPath $resolved -Recurse -Force
        }
    }
}
