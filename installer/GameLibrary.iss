; Game Library installer script (Inno Setup 6)
#define MyAppName "Game Library"
#define MyAppVersion "v1.0.5"
#define MyAppPublisher "Loopayeh"
#define MyAppExeName "GameLibrary.exe"

[Setup]
AppId={{3A7B2C11-8F4E-4A5D-9C1D-GameLibrary01}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\Loopayeh\Game Library
DefaultGroupName=Game Library
OutputDir=..\dist
OutputBaseFilename=GameLibrary-Setup-v1.0.5
Compression=lzma2/max
SolidCompression=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile=..\assets\logo.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "GameLibrary.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "logo.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "Uninstall.cmd"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Game Library"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\logo.ico"
Name: "{group}\Uninstall Game Library"; Filename: "{app}\Uninstall.cmd"
Name: "{autodesktop}\Game Library"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\logo.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,Game Library}"; Flags: nowait postinstall skipifsilent
