; Built by desktop\build.py, which passes Version and Files.
[Setup]
AppId={{6E0B4C1B-52B0-4C53-9B5C-2D7C0D5A3F41}
AppName=Snipsave
AppVersion={#Version}
AppVerName=Snipsave {#Version}
AppPublisherURL=https://github.com/Likhithmessi10/Snipsave
VersionInfoVersion={#Version}
DefaultDirName={localappdata}\Programs\Snipsave
; Installs for this person only, so Windows never asks for an administrator.
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
DisableDirPage=yes
DisableReadyPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
CloseApplications=force
RestartApplications=no
SetupIconFile=snipsave.ico
UninstallDisplayIcon={app}\Snipsave.exe
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
OutputBaseFilename=Snipsave-Setup

[Tasks]
Name: desktopicon; Description: "Add a desktop shortcut"

[InstallDelete]
; Nothing from the previous version may linger.
Type: filesandordirs; Name: "{app}\engine"

[Files]
Source: "{#Files}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs

[Icons]
Name: "{userprograms}\Snipsave"; Filename: "{app}\Snipsave.exe"; AppUserModelID: "Snipsave.App"
Name: "{userdesktop}\Snipsave"; Filename: "{app}\Snipsave.exe"; AppUserModelID: "Snipsave.App"; Tasks: desktopicon

[Run]
Filename: "{app}\Snipsave.exe"; Description: "Open Snipsave"; Flags: nowait postinstall skipifsilent
; An update runs silently and brings the app straight back.
Filename: "{app}\Snipsave.exe"; Flags: nowait; Check: WizardSilent

[Registry]
; The app adds this itself when asked to start with Windows; uninstalling takes it away.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "Snipsave"; Flags: uninsdeletevalue dontcreatekey

[UninstallDelete]
; Saved videos in Downloads\Snipsave are left alone.
Type: filesandordirs; Name: "{app}\engine"
Type: filesandordirs; Name: "{localappdata}\Snipsave"
