# Builds the Flutter Windows shell, the Python backend sidecar, and the installer.
# Outputs: dist\ONI-Flutter\ONI.exe and dist\ONI-Flutter-Setup-<version>.exe
param([string]$Version = "2.0.0", [switch]$SkipBackend)
$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $root

$vParts = @($Version.Split('.')); while ($vParts.Count -lt 4) { $vParts += '0' }
$v4 = ($vParts[0..3] | ForEach-Object { [int]$_ }) -join ', '
$vi = @"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($v4), prodvers=($v4), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable(u'040904B0', [StringStruct(u'CompanyName', u'ONI'), StringStruct(u'FileDescription', u'ONI'), StringStruct(u'FileVersion', u'$Version'), StringStruct(u'InternalName', u'ONI'), StringStruct(u'LegalCopyright', u'Proprietary'), StringStruct(u'OriginalFilename', u'ONI.exe'), StringStruct(u'ProductName', u'ONI'), StringStruct(u'ProductVersion', u'$Version')])]), VarFileInfo([VarStruct(u'Translation', [1033, 1200])])]
)
"@
Set-Content -LiteralPath packaging\version_info.txt -Value $vi -Encoding ASCII

Push-Location mobile
try {
  $nugetDir = "C:\Users\Mazen_PC\AppData\Local\Temp\opencode\tools"
  if (Test-Path $nugetDir) { $env:PATH = "$nugetDir;$env:PATH" }
  flutter build windows --release
} finally {
  Pop-Location
}

$stage = Join-Path $root "dist\ONI-Flutter"
if (Test-Path $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
New-Item -ItemType Directory -Path $stage | Out-Null
Copy-Item -Path "mobile\build\windows\x64\runner\Release\*" -Destination $stage -Recurse -Force

$backend = Join-Path $root "dist-backend"
if (-not $SkipBackend) {
  if (Test-Path $backend) { Remove-Item -LiteralPath $backend -Recurse -Force }
  $work = Join-Path $root "build-backend"
  if (Test-Path $work) { Remove-Item -LiteralPath $work -Recurse -Force }
  python -m PyInstaller --noconfirm --clean --distpath $backend --workpath $work packaging\oni_backend.spec
}
$backendExe = Join-Path $backend "ONI-backend\ONI-backend.exe"
if (-not (Test-Path $backendExe)) { throw "ONI-backend.exe is missing; run without -SkipBackend first" }
New-Item -ItemType Directory -Path (Join-Path $stage "backend") | Out-Null
Copy-Item -Path (Join-Path $backend "ONI-backend\*") -Destination (Join-Path $stage "backend") -Recurse -Force

$iscc = (Get-Command iscc -ErrorAction SilentlyContinue).Source
if (-not $iscc) { $iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" }
if (-not (Test-Path $iscc)) { throw "Inno Setup 6 not found. Install it from https://jrsoftware.org/isinfo.php" }
& $iscc "/DMyAppVersion=$Version" packaging\flutter_oni.iss
Write-Host "Built: dist\ONI-Flutter\ONI.exe and dist\ONI-Flutter-Setup-$Version.exe"
