#ifndef AppVersion
  #define AppVersion "1.2.1"
#endif

[Setup]
AppId=Jarvis.Friday.HUD
AppName=Jarvis (F.R.I.D.A.Y.)
AppVersion={#AppVersion}
AppVerName=Jarvis {#AppVersion}
AppPublisher=mukhametshin-s
AppPublisherURL=https://github.com/mukhametshin-s/Jarvis
AppSupportURL=https://github.com/mukhametshin-s/Jarvis/issues
AppUpdatesURL=https://github.com/mukhametshin-s/Jarvis/releases
AppMutex=Jarvis.Friday.HUD.Mutex
DefaultDirName={localappdata}\Programs\Jarvis
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=yes
RestartApplications=no
SetupIconFile=build\jarvis.ico
UninstallDisplayIcon={app}\Jarvis.exe
UninstallDisplayName=Jarvis (F.R.I.D.A.Y.)
VersionInfoVersion={#AppVersion}.0
VersionInfoProductName=Jarvis
VersionInfoDescription=Установщик Jarvis
OutputDir=dist\installer
OutputBaseFilename=Jarvis-Setup-x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
ru.AutoStart=Запускать Jarvis при входе в Windows
en.AutoStart=Start Jarvis when I sign in to Windows
ru.WebView2Failed=Не удалось скачать Microsoft Edge WebView2 Runtime. Jarvis установится, но не запустится без него. Установите WebView2 вручную: https://go.microsoft.com/fwlink/p/?LinkId=2124703
en.WebView2Failed=Could not download Microsoft Edge WebView2 Runtime. Jarvis will be installed but cannot start without it. Install WebView2 manually: https://go.microsoft.com/fwlink/p/?LinkId=2124703
ru.InstallingWebView2=Установка Microsoft Edge WebView2 Runtime...
en.InstallingWebView2=Installing Microsoft Edge WebView2 Runtime...
ru.InstallOllama=Скачать и установить Ollama для локального ИИ (около 1 ГБ; модель потом: ollama pull qwen3:8b)
en.InstallOllama=Download and install Ollama for local AI (about 1 GB; then run: ollama pull qwen3:8b)
ru.OllamaFailed=Не удалось скачать Ollama. Jarvis установится, а Ollama можно поставить позже с https://ollama.com/download
en.OllamaFailed=Could not download Ollama. Jarvis will be installed; you can install Ollama later from https://ollama.com/download
ru.InstallingOllama=Установка Ollama...
en.InstallingOllama=Installing Ollama...
ru.DeleteData=Удалить также настройки, API-ключи, историю диалога и память Jarvis?%n%nПапка: %1
en.DeleteData=Also delete Jarvis settings, API keys, dialog history and memory?%n%nFolder: %1

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked
Name: "autostart"; Description: "{cm:AutoStart}"; Flags: unchecked
Name: "installollama"; Description: "{cm:InstallOllama}"; Flags: unchecked; Check: not OllamaInstalled

[Files]
Source: "dist\Jarvis\Jarvis.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "dist\Jarvis\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\Jarvis"; Filename: "{app}\Jarvis.exe"; WorkingDir: "{app}"
Name: "{userdesktop}\Jarvis"; Filename: "{app}\Jarvis.exe"; WorkingDir: "{app}"; Tasks: desktopicon
Name: "{userstartup}\Jarvis"; Filename: "{app}\Jarvis.exe"; WorkingDir: "{app}"; Tasks: autostart

[Run]
Filename: "{app}\Jarvis.exe"; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,Jarvis}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/f /im Jarvis.exe"; Flags: runhidden; RunOnceId: "StopJarvis"

[Code]
const
  WebView2Guid = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  WebView2Url = 'https://go.microsoft.com/fwlink/p/?LinkId=2124703';
  OllamaUrl = 'https://ollama.com/download/OllamaSetup.exe';

var
  DownloadPage: TDownloadWizardPage;
  WebView2Downloaded: Boolean;
  OllamaDownloaded: Boolean;

function RuntimeVersionValid(const Version: String): Boolean;
begin
  Result := (Version <> '') and (Version <> '0.0.0.0');
end;

function WebView2Installed: Boolean;
var
  Version: String;
begin
  Result := False;
  if RegQueryStringValue(HKLM32, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\' + WebView2Guid, 'pv', Version) then
    Result := RuntimeVersionValid(Version);
  if (not Result) and RegQueryStringValue(HKLM64, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\' + WebView2Guid, 'pv', Version) then
    Result := RuntimeVersionValid(Version);
  if (not Result) and RegQueryStringValue(HKCU, 'Software\Microsoft\EdgeUpdate\Clients\' + WebView2Guid, 'pv', Version) then
    Result := RuntimeVersionValid(Version);
end;

function OllamaInstalled: Boolean;
begin
  Result := FileExists(ExpandConstant('{localappdata}\Programs\Ollama\ollama.exe'))
    or FileExists(ExpandConstant('{commonpf}\Ollama\ollama.exe'))
    or FileExists(ExpandConstant('{commonpf32}\Ollama\ollama.exe'));
end;

procedure InitializeWizard;
begin
  DownloadPage := CreateDownloadPage(SetupMessage(msgWizardPreparing), SetupMessage(msgPreparingDesc), nil);
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  NeedWebView2, NeedOllama: Boolean;
begin
  Result := True;
  if CurPageID <> wpReady then
    Exit;
  NeedWebView2 := not WebView2Installed;
  NeedOllama := WizardIsTaskSelected('installollama') and (not OllamaInstalled);
  if (not NeedWebView2) and (not NeedOllama) then
    Exit;

  DownloadPage.Clear;
  if NeedWebView2 then
    DownloadPage.Add(WebView2Url, 'MicrosoftEdgeWebview2Setup.exe', '');
  if NeedOllama then
    DownloadPage.Add(OllamaUrl, 'OllamaSetup.exe', '');
  DownloadPage.Show;
  try
    try
      DownloadPage.Download;
      WebView2Downloaded := NeedWebView2;
      OllamaDownloaded := NeedOllama;
    except
      if DownloadPage.AbortedByUser then
        Result := False
      else
      begin
        if NeedWebView2 then
          SuppressibleMsgBox(CustomMessage('WebView2Failed'), mbError, MB_OK, IDOK);
        if NeedOllama then
          SuppressibleMsgBox(CustomMessage('OllamaFailed'), mbError, MB_OK, IDOK);
      end;
    end;
  finally
    DownloadPage.Hide;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
begin
  if CurStep <> ssPostInstall then
    Exit;
  if WebView2Downloaded then
  begin
    WizardForm.StatusLabel.Caption := CustomMessage('InstallingWebView2');
    if not Exec(ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe'), '/silent /install', '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
      Log('WebView2 setup could not be started');
  end;
  if OllamaDownloaded then
  begin
    WizardForm.StatusLabel.Caption := CustomMessage('InstallingOllama');
    if not Exec(ExpandConstant('{tmp}\OllamaSetup.exe'), '/VERYSILENT /NORESTART', '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
      Log('Ollama setup could not be started');
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if (CurUninstallStep = usPostUninstall) and (not UninstallSilent) then
  begin
    DataDir := ExpandConstant('{userappdata}\Jarvis');
    if DirExists(DataDir) then
      if SuppressibleMsgBox(FmtMessage(CustomMessage('DeleteData'), [DataDir]), mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
        DelTree(DataDir, True, True, True);
  end;
end;
