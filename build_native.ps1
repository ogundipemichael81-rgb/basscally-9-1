$ErrorActionPreference = 'Stop'
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$installation = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $installation) { throw 'Visual Studio C++ Build Tools and the Windows SDK are required.' }
$vcvars = Join-Path $installation 'VC\Auxiliary\Build\vcvars64.bat'
Push-Location -LiteralPath $PSScriptRoot
try {
    & cmd.exe /d /s /c ('"' + $vcvars + '" >nul && cl /nologo /std:c++17 /EHsc /O2 /LD native_wasapi.cpp /link /OUT:native_wasapi.dll')
    if ($LASTEXITCODE -ne 0) { throw 'Basscally native build failed.' }
    foreach ($name in @('native_wasapi.obj','native_wasapi.lib','native_wasapi.exp')) {
        $artifact = Join-Path $PSScriptRoot $name
        if (Test-Path -LiteralPath $artifact) { Remove-Item -LiteralPath $artifact }
    }
} finally {
    Pop-Location
}
