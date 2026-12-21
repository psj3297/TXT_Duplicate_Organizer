param([string]$Python = '.\.venv-v2\Scripts\python.exe', [switch]$Install)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if ($Install) {
    & $Python -m pip install -r requirements-build.txt
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed' }
}
$buildId = Get-Date -Format 'yyyyMMdd-HHmmss'
$output = Join-Path $PSScriptRoot "dist-v2\$buildId"
$manifest = Join-Path $PSScriptRoot 'app.manifest'
$version = & $Python -c 'from organizer_v2 import __version__; print(__version__)'
if ($LASTEXITCODE -ne 0 -or $version -notmatch '^\d+\.\d+\.\d+$') { throw 'Invalid release version' }
$name = "TXT_Duplicate_Organizer_v$version"
$nativeDir = Join-Path $PSScriptRoot "build-v2\$buildId\native"
$library = Join-Path $nativeDir 'organizer_sample_ratio.dll'
New-Item -ItemType Directory -Path $nativeDir -Force | Out-Null
& rustc --edition=2021 --crate-type=cdylib -C opt-level=3 -C panic=abort -o $library native/sample_ratio.rs
if ($LASTEXITCODE -ne 0) { throw 'Native sample scorer build failed' }
if (Test-Path -LiteralPath $output) { throw 'Build folder already exists; will not overwrite an EXE' }
& $Python -m PyInstaller --onefile --windowed --noupx --name $name --distpath $output --workpath "build-v2\$buildId" --specpath build-v2 --manifest $manifest --add-binary "${library}:organizer_v2" --hidden-import send2trash.win.modern --hidden-import win32com.shell.shell --exclude-module pytest --exclude-module psutil --exclude-module unittest TXT_Duplicate_Organizer_v2.py
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed' }
$exe = Join-Path $output "$name.exe"
Get-FileHash -LiteralPath $exe -Algorithm SHA256 | Format-List
Write-Output $exe
