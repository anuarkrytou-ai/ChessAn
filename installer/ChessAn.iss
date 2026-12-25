; Inno Setup script for ChessAn
; Build: ISCC.exe installer\ChessAn.iss  (Inno Setup 6.3+)

#define MyAppName "ChessAn"
#define MyAppVersion "1.1.0"
#define MyAppPublisher "ChessAn"
#define MyAppExeName "ChessAn.exe"
#define MyAppId "{{2CE7AD40-D8F1-4ADA-A3A5-D347F2595B0B}"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
VersionInfoVersion=1.1.0.0
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}
VersionInfoDescription=ChessAn Setup
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
; Установка в папку пользователя (без запроса прав администратора):
; игра хранит chessan_settings.json рядом с exe, поэтому папка должна быть доступна на запись.
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=ChessAn-Setup-{#MyAppVersion}
SetupIconFile=..\assets\chessan.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
AllowNoIcons=yes
AppComments=Шахматы с анализом Stockfish, боты-соперники, редактор позиций, «Угадай Эло» и Discord RPC

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\ChessAn.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\stockfish\*"; DestDir: "{app}\stockfish"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\assets\bg.png"; DestDir: "{app}\assets"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: files; Name: "{app}\chessan_settings.json"
Type: files; Name: "{app}\chessan_settings.json.tmp"
Type: dirifempty; Name: "{app}\assets"
Type: dirifempty; Name: "{app}\stockfish"
Type: dirifempty; Name: "{app}"
