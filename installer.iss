; 店脉 ShopPulse 安装包脚本（Inno Setup 6）
; 先用 build_desktop.ps1 生成 dist\ShopPulse，再编译本脚本。
#define AppName "店脉 ShopPulse"
#define AppVersion "1.7.0"
#define AppExe "ShopPulse.exe"

[Setup]
AppId={{8E5B3A2C-6D1F-4B7A-9C2E-5F0A1D3B7C91}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=店脉
DefaultDirName={localappdata}\ShopPulse
DefaultGroupName=店脉
DisableProgramGroupPage=yes
OutputDir=dist
OutputBaseFilename=店脉看板-{#AppVersion}-setup
SetupIconFile=assets\app.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："; Flags: unchecked

[Files]
Source: "dist\ShopPulse\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "启动{#AppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\data\backups"
