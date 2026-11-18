; Inno Setup script for SpookySetup.exe. Compiled by scripts\build_installer.ps1 after the
; PyInstaller build; paths are relative to this file's folder (scripts\).
;
; A per-user install: no admin prompt, files in %LOCALAPPDATA%\Programs\Spooky, a Start
; menu shortcut, an optional "start at sign-in" entry and a normal uninstaller listed in
; Settings > Apps. Spooky's own data (%LOCALAPPDATA%\SpookyWindows: preferences, log,
; downloaded voice model) is kept on uninstall, so a reinstall picks up where it left off.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppExeName "Spooky.exe"

[Setup]
; Never change AppId: Windows matches upgrades and the uninstaller to an app by it.
AppId={{7C4B2E91-5D3A-4F8E-A6B2-1E9D0C3F5A74}
AppName=Spooky
AppVersion={#AppVersion}
AppVerName=Spooky {#AppVersion}
AppPublisher=Spooky
AppPublisherURL=https://hellospooky.pages.dev
AppSupportURL=https://hellospooky.pages.dev
VersionInfoVersion={#AppVersion}
; "lowest" = install for the current user only, without asking for admin rights.
; {autopf} then means %LOCALAPPDATA%\Programs and {autoprograms} the user's Start menu.
PrivilegesRequired=lowest
DefaultDirName={autopf}\Spooky
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Windows 10 version 2004, the oldest Spooky supports (screen-capture exclusion).
MinVersion=10.0.19041
SetupIconFile=..\build\spooky.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName=Spooky
WizardStyle=modern
OutputDir=..\dist
OutputBaseFilename=SpookySetup
Compression=lzma2/ultra64
SolidCompression=yes
LZMAUseSeparateProcess=yes
; Spooky is stopped by the [Code] below before files are replaced, so Restart Manager has nothing to do.
CloseApplications=no
#if defined(SignRelease)
SignTool=AzureArtifactSigning
SignedUninstaller=yes
#endif

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "startatsignin"; Description: "Start Spooky when I sign in to Windows"; Flags: unchecked

[InstallDelete]
; An upgrade replaces the whole bundle, so DLLs an older version shipped do not linger.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\build\dist\Spooky\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\build\licenses\*"; DestDir: "{app}\licenses"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Spooky"; Filename: "{app}\{#AppExeName}"; Comment: "Your AI buddy next to the cursor"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Spooky"; ValueData: """{app}\{#AppExeName}"""; Flags: uninsdeletevalue; Tasks: startatsignin
; Unticked on a reinstall: take away the entry an earlier install made.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "Spooky"; Flags: deletevalue; Tasks: not startatsignin

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Start Spooky now"; Flags: nowait postinstall skipifsilent

[Code]
// Spooky lives in the tray with hidden windows only, so it cannot be asked to close, and
// its files stay locked while it runs. It saves preferences as they change, so ending it
// loses nothing.
procedure StopRunningSpooky();
var
  ResultCode: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM {#AppExeName}', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  // taskkill returns before Windows has released the process's files.
  Sleep(500);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopRunningSpooky();
  Result := '';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    StopRunningSpooky();
end;
