# Build the release: dist/ImgSearch/ folder + dist/ImgSearch-<version>-win-x64.zip
# Usage: pwsh scripts/build.ps1 [-DistRoot dist-next] [-NoZip]
#   -DistRoot lets you build to another folder while dist/ImgSearch is running; the zip still lands in dist/.
#   -NoZip skips the zip during testing; just run dist/ImgSearch/ImgSearch.exe directly.
# (ASCII only: Windows PowerShell 5.1 reads .ps1 as ANSI unless it has a BOM)
param([string]$DistRoot = "dist", [switch]$NoZip)
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$outRoot = Join-Path $root $DistRoot

if (-not (Test-Path .venv)) { uv sync }
if (-not (Test-Path packaging\icon.ico)) { & .venv\Scripts\python.exe scripts\make_icon.py }

$version = (& .venv\Scripts\python.exe -c "import imgsearch; print(imgsearch.__version__)").Trim()
"building ImgSearch $version"

# Dev machines with an old VC++ runtime in System32 need the preload in every interpreter
# process (PyInstaller's isolated child imports onnxruntime). Only when the DLLs exist in the venv.
$msvc = Join-Path $root ".venv\msvcp140.dll"
if (Test-Path $msvc) {
    Copy-Item (Join-Path $root "scripts\dev_sitecustomize.py") (Join-Path $root ".venv\Lib\site-packages\sitecustomize.py") -Force
}

& .venv\Scripts\python.exe -m PyInstaller packaging\ImgSearch.spec --noconfirm --clean --log-level WARN --distpath $outRoot 2>&1 | ForEach-Object { "$_" } | Where-Object { $_ -match "ERROR|Error|WARNING|Traceback" } | Select-Object -First 40
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

$dist = Join-Path $outRoot "ImgSearch"
Copy-Item LICENSE, README.md -Destination $dist -Force
New-Item -ItemType Directory -Force -Path "$dist\licenses" | Out-Null
& .venv\Scripts\python.exe scripts\collect_licenses.py "$dist\licenses"

# "Qi Dong.bat" (= "Start.bat" in Chinese): same as double-clicking ImgSearch.exe
$batName = (-join [char[]](0x542F, 0x52A8)) + ".bat"
$bat = Join-Path $dist $batName
$lines = @("@echo off", "start `"`" `"%~dp0ImgSearch.exe`"")
[System.IO.File]::WriteAllLines($bat, $lines, [System.Text.Encoding]::Default)

if ($NoZip) {
    "done: $dist (zip skipped)"
    exit 0
}

$zip = Join-Path $root "dist\ImgSearch-$version-win-x64"
if (Test-Path "$zip.zip") { Remove-Item "$zip.zip" }
# Fresh DLLs may be briefly locked by an antivirus scan; retry a few times.
# base_dir='ImgSearch' puts everything inside a single top-level folder in the zip,
# so extracting it never scatters files into the user's download directory.
$ok = $false
for ($i = 1; $i -le 5 -and -not $ok; $i++) {
    & .venv\Scripts\python.exe -c "import shutil,sys; shutil.make_archive(sys.argv[1], 'zip', root_dir=sys.argv[2], base_dir='ImgSearch')" $zip $outRoot 2>&1 | ForEach-Object { "$_" }
    if ($LASTEXITCODE -eq 0 -and (Test-Path "$zip.zip")) { $ok = $true } else { "zip attempt $i failed, retrying..."; Start-Sleep -Seconds 3 }
}
if (-not $ok) { throw "zip failed" }
$mb = [math]::Round((Get-Item "$zip.zip").Length / 1MB, 1)
"done: $zip.zip ($mb MB)"
