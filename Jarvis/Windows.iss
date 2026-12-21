[Setup]
AppId=Jarvis.Friday.HUD
AppName=Jarvis (F.R.I.D.A.Y.)
AppVersion=1.0.0
AppSupportURL=https://github.com/mukhametshin-s/Jarvis
DefaultDirName={localappdata}\Programs\Jarvis
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
UninstallDisplayIcon={app}\Jarvis.exe
OutputDir=dist\installer
OutputBaseFilename=Jarvis-Setup-x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[Files]
Source: "dist\Jarvis\Jarvis.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "dist\Jarvis\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\Jarvis"; Filename: "{app}\Jarvis.exe"; WorkingDir: "{app}"
Name: "{userdesktop}\Jarvis"; Filename: "{app}\Jarvis.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\Jarvis.exe"; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,Jarvis}"; Flags: nowait postinstall skipifsilent unchecked
