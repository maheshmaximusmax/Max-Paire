; Inno Setup 6 script for Max Paire v2.0 — One-Click Per-User Windows Installer
; Zero Admin UAC prompt. Installs to %LOCALAPPDATA%\Programs\MaxPaire.
; Works on Windows 10 (1809+) and Windows 11 (x64).

#define AppName "Max Paire"
#define AppVersion "2.0.0"
#define AppPublisher "Max (maheshmaximusmax)"
#define AppURL "https://github.com/maheshmaximusmax/Max-Paire"
#define AppExeName "MaxPaire.exe"

[Setup]
AppId={{D6F8A9C2-4B31-4E9A-9D7E-8C2F1A5B6E02}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} v{#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases/latest
DefaultDirName={localappdata}\Programs\MaxPaire
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir=..\dist\installer
OutputBaseFilename=MaxPaire-Setup
SetupIconFile=..\assets\app_icon.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
RestartApplications=no
LicenseFile=..\LICENSE
VersionInfoVersion=2.0.0.0
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} One-Click Installer

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &Desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "startup"; Description: "Start Max Paire automatically with Windows (minimized to tray)"; GroupDescription: "Startup:"; Flags: unchecked

[Files]
Source: "..\dist\MaxPaire\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Comment: "Mirror PC audio to multiple Bluetooth earbuds"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon; Comment: "Mirror PC audio to multiple Bluetooth earbuds"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "MaxPaire"; ValueData: """{app}\{#AppExeName}"" --minimized"; Tasks: startup; Flags: uninsdeletevalue

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Launch {#AppName} now"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[UninstallRun]
Filename: "{cmd}"; Parameters: "/c taskkill /F /IM {#AppExeName} >nul 2>&1"; Flags: runhidden; RunOnceId: "KillMaxPaire"
