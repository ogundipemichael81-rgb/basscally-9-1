param(
    [Parameter(Mandatory=$true)][string]$DriverArchive,
    [Parameter(Mandatory=$true)][string]$InnoCompiler,
    [string]$PythonPath
)
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
if (-not $PythonPath) { $PythonPath=Join-Path $root '.venv-installer\Scripts\python.exe' }
$python=(Resolve-Path -LiteralPath $PythonPath).Path
$driver=(Resolve-Path -LiteralPath $DriverArchive).Path
$compiler=(Resolve-Path -LiteralPath $InnoCompiler).Path
Push-Location -LiteralPath $root
try {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\build_native.ps1
    if ($LASTEXITCODE -ne 0) { throw 'Native bridge build failed' }
    & $python .\installer\prepare_release.py --driver-archive $driver --staging .\installer\staging
    if ($LASTEXITCODE -ne 0) { throw 'Release staging failed' }
    $driverSignature=Get-AuthenticodeSignature -LiteralPath .\installer\staging\driver\VBCABLE_Setup_x64.exe
    if ($driverSignature.Status -ne 'Valid' -or $driverSignature.SignerCertificate.Subject -notmatch 'BUREL VINCENT') {
        throw 'VB-CABLE vendor setup signature verification failed'
    }
    & $python -m unittest discover -s . -p test_realtime_dsp.py -v
    if ($LASTEXITCODE -ne 0) { throw 'DSP regression tests failed' }
    $assets=(Resolve-Path .\assets).Path
    $profile=(Resolve-Path .\installer\staging\Release_Native_Profile.json).Path
    $nativeDll=(Resolve-Path .\native_wasapi.dll).Path
    & $python -m PyInstaller --noconfirm --onedir --noconsole --noupx --name Basscally `
        --distpath .\installer\dist --workpath .\installer\build --specpath .\installer\build `
        --add-data "$assets;assets" --add-data "$profile;." `
        --add-binary "$nativeDll;." launch.py
    if ($LASTEXITCODE -ne 0) { throw 'Application bundle failed' }
    $exe=(Resolve-Path .\installer\dist\Basscally\Basscally.exe).Path
    $report=Join-Path $PSScriptRoot 'staging\packaged-self-test.json'
    $previousState=$env:BASSCALLY_STATE_DIR
    try {
        $env:BASSCALLY_STATE_DIR=Join-Path $PSScriptRoot 'staging\self-test-state'
        $check=Start-Process -FilePath $exe -ArgumentList @('--self-test',('"'+$report+'"')) -WindowStyle Hidden -Wait -PassThru
        if ($check.ExitCode -ne 0) { throw "Packaged runtime test failed: $report" }
    } finally {
        if ($null -eq $previousState) { Remove-Item Env:BASSCALLY_STATE_DIR -ErrorAction SilentlyContinue }
        else { $env:BASSCALLY_STATE_DIR=$previousState }
    }
    & $compiler .\installer\Basscally.iss
    if ($LASTEXITCODE -ne 0) { throw 'Windows installer compilation failed' }
    $setup=Join-Path $PSScriptRoot 'output\Basscally-9.1-Setup-v0.1.0-x64.exe'
    $hash=(Get-FileHash -Algorithm SHA256 -LiteralPath $setup).Hash.ToLowerInvariant()
    "$hash  $(Split-Path -Leaf $setup)" | Set-Content -Encoding ascii -LiteralPath (Join-Path $PSScriptRoot 'output\SHA256SUMS.txt')
    Get-Item -LiteralPath $setup | Select FullName,Length
} finally {
    Pop-Location
}
