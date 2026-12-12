; ======================================================================
;  Devil Purge - Inno Setup script  (Inno Setup 6.0 or newer)
;  https://jrsoftware.org/isdl.php
;
;  HOW TO BUILD (Windows):
;    1) double-click  installer\build_installer.bat
;       -- or manually:
;           pyinstaller --noconfirm --clean installer\devil_purge.spec
;           iscc installer\devil_purge.iss
;    2) the installer appears at
;           installer\output\DevilPurge-Setup-2.2.4.exe
;
;  WHAT IT DOES:
;    - installs into Program Files\Devil Purge (per-user or per-machine)
;    - Start Menu + optional Desktop shortcuts
;    - Add/Remove Programs entry with the app icon
;    - clean uninstall (asks before deleting logs / backups)
;
;  NOTE: keep this file ASCII-only. Inno Setup reads it in the system ANSI
;        codepage, and non-ASCII characters in comments have broken compiles
;        on some machines. Bangla documentation lives in
;        installer\README_INSTALLER.md
; ======================================================================

#define MyAppName "Devil Purge"
#define MyAppVersion "2.2.4"
#define MyAppPublisher "Guardian_X"
#define MyAppURL "https://example.com/devil-purge"
#define MyAppExeName "DevilPurge.exe"
#define MyAppId "{{A7C41F62-9B3D-4E8A-9C2E-6D1B4F8E2A31}"

[Setup]
; AppId must never change between versions - it is the identity Windows uses.
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}

DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes

; -- Permissions -------------------------------------------------------
; lowest = nobody needs admin to *install*; the app asks for elevation
; itself when it actually needs to touch HKLM or services.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog

; Inno 6.3+ understands x64compatible (and does not warn); older 6.x only x64.
#if VER >= EncodeVer(6,3,0,0)
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
#else
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
#endif
MinVersion=10.0

OutputDir=output
OutputBaseFilename=DevilPurge-Setup-{#MyAppVersion}
SetupIconFile=assets\devil_purge.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName} {#MyAppVersion}

Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=no

; -- Uninstall behaviour -----------------------------------------------
; User data (logs, backups, size cache) lives in %LOCALAPPDATA%\DevilPurge.
; It is kept by default and only removed if the user says yes at uninstall.
CloseApplications=yes
RestartApplications=no
AllowNoIcons=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
; If you have the official Bangla translation, uncomment:
; Name: "bangla"; MessagesFile: "compiler:Languages\Bengali.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce
Name: "quicklaunchicon"; Description: "{cm:CreateQuickLaunchIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; The single self-contained GUI executable built by PyInstaller.
Source: "..\dist\DevilPurge.exe"; DestDir: "{app}"; Flags: ignoreversion
; Optional wallpaper (skipped automatically when absent).
Source: "..\Wallpaper.png"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist
Source: "assets\devil_purge.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion isreadme
Source: "..\WINDOWS_SETUP.md"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\devil_purge.ico"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon; IconFilename: "{app}\devil_purge.ico"
Name: "{userappdata}\Microsoft\Internet Explorer\Quick Launch\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: quicklaunchicon

[Run]
; Optional: launch right after install (unchecked by default).
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent unchecked

[UninstallDelete]
; Only things the app itself created inside {app}; user data lives in
; %LOCALAPPDATA%\DevilPurge and is handled in [Code] below.
Type: filesandordirs; Name: "{app}\assets"

[Code]
// -------------------------------------------------------------------
//  Uninstall: ask before wiping the user's logs / backups / size cache
// -------------------------------------------------------------------
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{localappdata}\DevilPurge');
    if DirExists(DataDir) then
    begin
      if MsgBox('Also delete Devil Purge user data?' + #13#10 + #13#10 +
                'This removes saved size measurements, activity logs and the' + #13#10 +
                'registry backups created before registry cleanups:' + #13#10 +
                DataDir + #13#10 + #13#10 +
                'Keep them if you may need to restore a registry key.',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      begin
        DelTree(DataDir, True, True, True);
      end;
    end;
  end;
end;

// -------------------------------------------------------------------
//  Hook kept for future upgrade checks (the single-instance guard
//  lives inside the app itself).
// -------------------------------------------------------------------
function InitializeSetup(): Boolean;
begin
  Result := True;
end;
