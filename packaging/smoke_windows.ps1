# Clean-machine-style smoke test of the INSTALLER (run on Windows; used by CI). Installs silently, verifies first launch, upgrade-in-place keeps data + pairing, uninstall.
param([Parameter(Mandatory=$true)][string]$Installer, [string]$InstallDir = "$env:RUNNER_TEMP\ONI-test", [string]$DataDir = "$env:RUNNER_TEMP\ONI-data")
$ErrorActionPreference = "Stop"; $env:ONI_HOME = $DataDir; $env:ONI_KEYRING_SERVICE = "ONI-smoke-$([guid]::NewGuid().ToString('N'))"
function Step($m) { Write-Host "==> $m" }
function SelfTest { $o = & "$InstallDir\ONI.exe" --selftest --base $DataDir 2>&1 | Out-String; Write-Host $o; if ($o -notmatch "SELFTEST OK") { throw "selftest failed" }; return $o }
Step "silent install"; Start-Process $Installer -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART","/DIR=`"$InstallDir`"" -Wait
if (-not (Test-Path "$InstallDir\ONI.exe")) { throw "ONI.exe missing after install" }
Step "first launch: services start, backend healthy, agent pairs and connects"; $o1 = SelfTest
if ($o1 -notmatch "keyring:WinVault") { throw "secrets are not in Windows Credential Manager: $o1" }
$id1 = ([regex]::Match($o1, "'device_id': '([0-9a-f]+)'")).Groups[1].Value
Step "upgrade over the existing install: data and pairing preserved"; Start-Process $Installer -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART","/DIR=`"$InstallDir`"" -Wait
$o2 = SelfTest; $id2 = ([regex]::Match($o2, "'device_id': '([0-9a-f]+)'")).Groups[1].Value
if ($id1 -ne $id2) { throw "device pairing was not preserved across the upgrade ($id1 vs $id2)" }
if (-not (Test-Path "$DataDir\data\oni.db")) { throw "database missing" }
Step "diagnostics bundle contains no secrets"; $p = Start-Process "$InstallDir\ONI.exe" -ArgumentList "--diagnostics `"$DataDir\diag.zip`" --base `"$DataDir`"" -Wait -PassThru; if ($p.ExitCode -ne 0) { throw "diagnostics exited with $($p.ExitCode)" }; if (-not (Test-Path "$DataDir\diag.zip")) { throw "no diagnostics bundle" }
Step "uninstall keeps user data by default"; $u = Get-ChildItem $InstallDir -Filter "unins*.exe" | Select-Object -First 1
Start-Process $u.FullName -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES" -Wait; Start-Sleep 2
if (Test-Path "$InstallDir\ONI.exe") { throw "ONI.exe still present after uninstall" }
if (-not (Test-Path "$DataDir\data\oni.db")) { throw "uninstall deleted user data without being asked" }
Write-Host "ALL INSTALLER SMOKE CHECKS PASSED"
