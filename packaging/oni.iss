; Inno Setup 6 script -> dist\ONI-Setup-<version>.exe   Build: iscc /DMyAppVersion=2.0.0 packaging\oni.iss  (after PyInstaller produced dist\ONI)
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
OutputBaseFilename=ONI-Setup-{#MyAppVersion}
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
Name: "autostart"; Description: "Start ONI when I sign in to Windows (you can change this later in Settings)"; Flags: unchecked

[Files]
Source: "..\dist\ONI\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\ONI"; Filename: "{app}\ONI.exe"
Name: "{userdesktop}\ONI"; Filename: "{app}\ONI.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "ONI"; ValueData: """{app}\ONI.exe"" --background"; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\ONI.exe"; Description: "Launch ONI"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\ONI.exe"; Parameters: "--stop-all"; Flags: runhidden; RunOnceId: "StopONI"

[Code]
var RemoveData: Boolean;
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var DataDir: String; ResultCode: Integer;
begin
  DataDir := ExpandConstant('{localappdata}\ONI');
  if (CurUninstallStep = usUninstall) and DirExists(DataDir) then begin
    // Default is KEEP (also for silent uninstalls) so an uninstall/reinstall never loses the user's data.
    RemoveData := (MsgBox('Also remove your ONI data (database, settings, recordings) and saved credentials?' + #13#10 + 'Choose No to keep them for a future reinstall.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES);
    if RemoveData then Exec(ExpandConstant('{app}\ONI.exe'), '--purge-credentials', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  end;
  if (CurUninstallStep = usPostUninstall) and RemoveData then DelTree(DataDir, True, True, True);
end;
