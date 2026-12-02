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
if (Test-Path -LiteralPath $output) { throw 'Build folder already exists; will not overwrite an EXE' }
& $Python -m PyInstaller --onefile --windowed --noupx --name TXT_Duplicate_Organizer_v2.0.0 --distpath $output --workpath "build-v2\$buildId" --specpath build-v2 --manifest $manifest --hidden-import send2trash.win.modern --hidden-import win32com.shell.shell --exclude-module pytest --exclude-module psutil --exclude-module unittest TXT_Duplicate_Organizer_v2.py
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed' }
$exe = Join-Path $output 'TXT_Duplicate_Organizer_v2.0.0.exe'
Get-FileHash -LiteralPath $exe -Algorithm SHA256 | Format-List
Write-Output $exe
