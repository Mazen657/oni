# Builds dist\ONI\ONI.exe (PyInstaller) and dist\ONI-Setup-<version>.exe (Inno Setup). Run from the repository root on Windows 10/11 x64.
param([string]$Version = "2.0.0", [switch]$WithVoice)
$ErrorActionPreference = "Stop"
$vParts = @($Version.Split('.')); while ($vParts.Count -lt 4) { $vParts += '0' }
$v4 = ($vParts[0..3] | ForEach-Object { [int]$_ }) -join ', '
$vi = @"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($v4), prodvers=($v4), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable(u'040904B0', [StringStruct(u'CompanyName', u'ONI'), StringStruct(u'FileDescription', u'ONI'), StringStruct(u'FileVersion', u'$Version'), StringStruct(u'InternalName', u'ONI'), StringStruct(u'LegalCopyright', u'Copyright (c) ONI'), StringStruct(u'OriginalFilename', u'ONI.exe'), StringStruct(u'ProductName', u'ONI'), StringStruct(u'ProductVersion', u'$Version')])]), VarFileInfo([VarStruct(u'Translation', [1033, 1200])])]
)
"@
Set-Content -LiteralPath packaging\version_info.txt -Value $vi -Encoding ASCII
python -m venv .build-venv; .\.build-venv\Scripts\Activate.ps1
python -m pip install --upgrade pip wheel
$extras = if ($WithVoice) { ".[desktop,launcher,voice]" } else { ".[desktop,launcher]" }
pip install $extras pyinstaller
$env:PATH = "$env:SystemRoot\System32;$env:SystemRoot;$env:PATH"
python -m PyInstaller --noconfirm --clean --distpath dist --workpath build packaging\oni.spec
if (-not (Test-Path dist\ONI\ONI.exe)) { throw "PyInstaller did not produce dist\ONI\ONI.exe" }
$iscc = (Get-Command iscc -ErrorAction SilentlyContinue).Source
if (-not $iscc) { $iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" }
if (-not (Test-Path $iscc)) { throw "Inno Setup 6 not found. Install it from https://jrsoftware.org/isinfo.php (or: choco install innosetup)." }
& $iscc "/DMyAppVersion=$Version" packaging\oni.iss
Write-Host "Built: dist\ONI-Setup-$Version.exe"
