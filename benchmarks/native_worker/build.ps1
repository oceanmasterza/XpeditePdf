# Local diagnostic only. All compiler products and temporary files stay under build.
$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path -LiteralPath "$PSScriptRoot\..\..").Path
$Mu = "$Root\.venv\Lib\site-packages\pymupdf"
$VS = & "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products '*' -version '[17,18)' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (!$VS) { throw 'VS2022 x64 tools required' }
$Bin = (New-Item -ItemType Directory -Path "$Root\build\native_worker\bin" -Force).FullName
$VcVars = Join-Path $VS 'VC\Auxiliary\Build\vcvars64.bat'
$Prepare = 'set "PATH=%SystemRoot%\System32;%SystemRoot%;%SystemRoot%\System32\Wbem" && set "TEMP=' + $Bin + '" && set "TMP=' + $Bin + '" && call "' + $VcVars + '" >nul'
$Compile = 'cl.exe /nologo /std:c17 /O2 /MD /W4 /WX /GS /guard:cf /D_CRT_SECURE_NO_WARNINGS /external:W0 /external:I"' + $Mu + '\mupdf-devel\include" "' + $PSScriptRoot + '\worker.c" /link "' + $Mu + '\mupdf-devel\lib\mupdfcpp64.lib" /INCREMENTAL:NO /NXCOMPAT /DYNAMICBASE /guard:cf'
Push-Location -LiteralPath $Bin
try {
    & $env:ComSpec /d /c "$Prepare && $Compile"
    if ($LASTEXITCODE) { throw 'Failed compiling local worker trial' }
    Copy-Item -LiteralPath "$Mu\mupdfcpp64.dll" -Destination "$Bin\mupdfcpp64.dll"
}
finally {
    Pop-Location
}
