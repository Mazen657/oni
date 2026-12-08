; Inno Setup 6 script for the Flutter Windows shell + bundled Python backend.
; Build with packaging\build_flutter_windows.ps1.
#ifndef MyAppVersion
  #define MyAppVersion "2.0.0"
#endif
[Setup]
AppId={{8F3C2A41-5B7E-4D9A-A1C3-7E2B9D4F6A10}
AppName=ONI
AppVersion={#MyAppVersion}
VersionInfoVersion={#MyAppVersion}.0
VersionInfoCompany=ONI
VersionInfoDescription=ONI Setup
VersionInfoProductName=ONI
VersionInfoProductVersion={#MyAppVersion}
AppPublisher=ONI
DefaultDirName={localappdata}\Programs\ONI
DefaultGroupName=ONI
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=ONI-Flutter-Setup-{#MyAppVersion}
SetupIconFile=..\branding\generated\oni.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=yes
RestartApplications=no
UninstallDisplayIcon={app}\ONI.exe
DisableProgramGroupPage=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; Flags: unchecked

[Files]
Source: "..\dist\ONI-Flutter\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\ONI"; Filename: "{app}\ONI.exe"
Name: "{userdesktop}\ONI"; Filename: "{app}\ONI.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\ONI.exe"; Description: "Launch ONI"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/F /T /IM ONI-backend.exe"; Flags: runhidden; RunOnceId: "StopONIBackend"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var DataDir: String;
begin
  DataDir := ExpandConstant('{localappdata}\ONI');
  if (CurUninstallStep = usPostUninstall) and DirExists(DataDir) then begin
    if MsgBox('Also remove your ONI data (database, settings, recordings) and saved credentials?' + #13#10 + 'Choose No to keep them for a future reinstall.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DelTree(DataDir, True, True, True);
  end;
end;
