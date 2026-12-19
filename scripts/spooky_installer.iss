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
AppPublisherURL=https://tiwarishivam-pixel.github.io/spooky-releases/
AppSupportURL=https://tiwarishivam-pixel.github.io/spooky-releases/#faq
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
CloseApplications=yes
RestartApplications=no
#if defined(SignRelease)
SignTool=AzureArtifactSigning
SignedUninstaller=yes
#endif

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "startatsignin"; Description: "Start Spooky when I sign in to Windows"; Flags: unchecked

[InstallDelete]
; Only clear the legacy runtime during a manual migration. During automatic
; updates let Setup back up replaced files, so it can roll back a failed copy.
Type: filesandordirs; Name: "{app}\_internal"; Check: not IsSpookyUpdate

[Files]
Source: "..\build\dist\Spooky\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\build\licenses\*"; DestDir: "{app}\licenses"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Spooky"; Filename: "{app}\{#AppExeName}"; Comment: "Your AI buddy next to the cursor"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Spooky"; ValueData: """{app}\{#AppExeName}"""; Flags: uninsdeletevalue; Tasks: startatsignin; Check: not IsSpookyUpdate
; Unticked on a reinstall: take away the entry an earlier install made.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "Spooky"; Flags: deletevalue; Tasks: not startatsignin; Check: not IsSpookyUpdate

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Start Spooky now"; Flags: nowait postinstall skipifsilent
Filename: "{app}\{#AppExeName}"; Flags: nowait skipifnotsilent; Check: IsSpookyUpdate

[Code]
function OpenProcess(Access: Cardinal; Inherit: Boolean; PID: Cardinal): THandle;
  external 'OpenProcess@kernel32.dll stdcall';
function WaitForSingleObject(Handle: THandle; Milliseconds: Cardinal): Cardinal;
  external 'WaitForSingleObject@kernel32.dll stdcall';
function CloseHandle(Handle: THandle): Boolean;
  external 'CloseHandle@kernel32.dll stdcall';

function IsSpookyUpdate(): Boolean;
begin
  Result := StrToIntDef(ExpandConstant('{param:SPOOKYUPDATE|0}'), 0) > 0;
end;

procedure InitializeWizard();
begin
  // The {app} constant is unavailable until the directory selection is finalized.
  if FileExists(AddBackslash(WizardDirValue) + '{#AppExeName}') then begin
    if RegValueExists(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'Spooky') then
      WizardSelectTasks('startatsignin')
    else
      WizardSelectTasks('!startatsignin');
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Parent: THandle;
begin
  Result := '';
  if not IsSpookyUpdate() then Exit;
  Parent := OpenProcess($00100000, False, StrToInt(ExpandConstant('{param:SPOOKYUPDATE|0}')));
  if Parent <> 0 then begin
    if WaitForSingleObject(Parent, 30000) <> 0 then
      Result := 'Spooky is still busy. Please try the update again later.';
    CloseHandle(Parent);
  end;
end;
