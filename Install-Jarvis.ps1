<#
.SYNOPSIS
  Jarvis (F.R.I.D.A.Y.) installer for Windows 10/11 x64.

.DESCRIPTION
  Downloads the latest Jarvis-Setup-x64.exe from GitHub Releases, verifies its SHA-256
  checksum and runs it. Optionally installs Ollama and pulls a local model.
  No administrator rights needed: Jarvis is installed to %LOCALAPPDATA%\Programs\Jarvis.
  Settings, keys and history in %APPDATA%\Jarvis are never touched by install/update.

.PARAMETER Ollama
  Also install Ollama (local AI) and download the model.
.PARAMETER Model
  Ollama model to download. Default: qwen3:8b (about 5 GB).
.PARAMETER Desktop
  Create a desktop shortcut.
.PARAMETER AutoStart
  Start Jarvis when you sign in to Windows.
.PARAMETER Silent
  No wizard, no questions (installer runs with /VERYSILENT).
.PARAMETER Version
  Release tag to install, for example v1.1.0. Default: latest.
.PARAMETER Uninstall
  Remove Jarvis. Settings are kept in %APPDATA%\Jarvis.

.EXAMPLE
  irm https://raw.githubusercontent.com/mukhametshin-s/Jarvis/main/Install-Jarvis.ps1 | iex

.EXAMPLE
  & ([scriptblock]::Create((irm https://raw.githubusercontent.com/mukhametshin-s/Jarvis/main/Install-Jarvis.ps1))) -Desktop -Ollama
#>
[CmdletBinding()]
param(
  [switch]$Ollama,
  [string]$Model = 'qwen3:8b',
  [switch]$Desktop,
  [switch]$AutoStart,
  [switch]$Silent,
  [string]$Version = 'latest',
  [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }

$Repo = 'mukhametshin-s/Jarvis'
$AssetName = 'Jarvis-Setup-x64.exe'
$AppId = 'Jarvis.Friday.HUD'
$UA = @{ 'User-Agent' = 'Jarvis-Installer' }

function Say([string]$Text, [string]$Color = 'Cyan') { Write-Host "  $Text" -ForegroundColor $Color }
function Step([string]$Text) { Write-Host ''; Write-Host "==> $Text" -ForegroundColor White }
function Fail([string]$Text) { Write-Host ''; Write-Host "  ERROR: $Text" -ForegroundColor Red; throw $Text }

function Get-JarvisUninstaller {
  foreach ($root in 'HKCU:', 'HKLM:') {
    $key = "$root\Software\Microsoft\Windows\CurrentVersion\Uninstall\${AppId}_is1"
    if (Test-Path $key) {
      $cmd = (Get-ItemProperty $key).UninstallString
      if ($cmd) { return $cmd.Trim('"') }
    }
  }
  $local = Join-Path $env:LOCALAPPDATA 'Programs\Jarvis\unins000.exe'
  if (Test-Path $local) { return $local }
  return $null
}

function Find-Ollama {
  $cmd = Get-Command ollama -ErrorAction SilentlyContinue
  if ($cmd) { return $cmd.Source }
  $path = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe'
  if (Test-Path $path) { return $path }
  return $null
}

function Test-OllamaServer {
  try { Invoke-RestMethod 'http://localhost:11434/api/version' -TimeoutSec 2 | Out-Null; return $true } catch { return $false }
}

function Install-OllamaAndModel([string]$ModelName) {
  Step 'Ollama (local AI)'
  $exe = Find-Ollama
  if ($exe) {
    Say "Ollama is already installed: $exe" 'Green'
  } else {
    $installed = $false
    if (Get-Command winget -ErrorAction SilentlyContinue) {
      Say 'Installing Ollama with winget...'
      & winget install -e --id Ollama.Ollama --silent --accept-package-agreements --accept-source-agreements | Out-Null
      $installed = ($LASTEXITCODE -eq 0)
    }
    if (-not $installed) {
      Say 'Downloading OllamaSetup.exe from ollama.com...'
      $file = Join-Path $env:TEMP 'OllamaSetup.exe'
      Invoke-WebRequest 'https://ollama.com/download/OllamaSetup.exe' -OutFile $file -UseBasicParsing
      Start-Process $file -ArgumentList '/SILENT' -Wait
      Remove-Item $file -Force -ErrorAction SilentlyContinue
    }
    $exe = Find-Ollama
    if (-not $exe) { Fail "Ollama was installed but ollama.exe was not found. Reopen the terminal and run: ollama pull $ModelName" }
    Say 'Ollama installed.' 'Green'
  }

  if (-not (Test-OllamaServer)) {
    Say 'Starting the Ollama server...'
    Start-Process $exe -ArgumentList 'serve' -WindowStyle Hidden
    for ($i = 0; $i -lt 30 -and -not (Test-OllamaServer); $i++) { Start-Sleep -Seconds 1 }
    if (-not (Test-OllamaServer)) { Fail "Ollama server did not start. Start Ollama manually, then run: ollama pull $ModelName" }
  }

  Say "Downloading model $ModelName (this can take a while)..."
  & $exe pull $ModelName
  if ($LASTEXITCODE -ne 0) { Fail "Could not download model $ModelName. Check the name with: ollama list" }
  Say "Model $ModelName is ready. Choose Ollama in Jarvis settings." 'Green'
}

Write-Host ''
Write-Host '  JARVIS / F.R.I.D.A.Y. installer' -ForegroundColor Cyan
Write-Host '  github.com/mukhametshin-s/Jarvis' -ForegroundColor DarkGray

# ---- system checks ---------------------------------------------------------
if ($env:OS -ne 'Windows_NT') { Fail 'Jarvis installer works on Windows only.' }
if (-not [Environment]::Is64BitOperatingSystem) { Fail 'Windows x64 is required.' }
if ([Environment]::OSVersion.Version.Major -lt 10) { Fail 'Windows 10 or newer is required.' }

# ---- uninstall -------------------------------------------------------------
if ($Uninstall) {
  Step 'Removing Jarvis'
  $un = Get-JarvisUninstaller
  if (-not $un) { Say 'Jarvis is not installed.' 'Yellow'; return }
  if ($Silent) { Start-Process $un -ArgumentList '/VERYSILENT', '/NORESTART' -Wait } else { Start-Process $un -Wait }
  Say 'Done. Settings are kept unless you chose to delete them (%APPDATA%\Jarvis).' 'Green'
  return
}

# ---- find the release ------------------------------------------------------
Step 'Looking for the Jarvis release'
$apiUrl = if ($Version -eq 'latest') { "https://api.github.com/repos/$Repo/releases/latest" } else { "https://api.github.com/repos/$Repo/releases/tags/$Version" }
$tag = $Version
$exeUrl = $null
$shaUrl = $null
try {
  $release = Invoke-RestMethod $apiUrl -Headers $UA
  $tag = $release.tag_name
  $exeUrl = ($release.assets | Where-Object { $_.name -eq $AssetName }).browser_download_url
  $shaUrl = ($release.assets | Where-Object { $_.name -eq "$AssetName.sha256" }).browser_download_url
} catch {
  Say 'GitHub API is unavailable, using direct links.' 'Yellow'
}
if (-not $exeUrl -or -not $shaUrl) {
  $base = if ($Version -eq 'latest') { "https://github.com/$Repo/releases/latest/download" } else { "https://github.com/$Repo/releases/download/$Version" }
  $exeUrl = "$base/$AssetName"
  $shaUrl = "$base/$AssetName.sha256"
}
Say "Version: $tag" 'Green'

# ---- download and verify ---------------------------------------------------
Step 'Downloading the installer (about 60 MB)'
$setup = Join-Path $env:TEMP $AssetName
Remove-Item $setup -Force -ErrorAction SilentlyContinue
try { Invoke-WebRequest $exeUrl -OutFile $setup -UseBasicParsing -Headers $UA }
catch { Fail "Download failed: $($_.Exception.Message)" }

Step 'Verifying SHA-256'
try {
  $raw = (Invoke-WebRequest $shaUrl -UseBasicParsing -Headers $UA).Content
  if ($raw -is [byte[]]) { $raw = [Text.Encoding]::ASCII.GetString($raw) }
  $expected = (($raw -split '\s+') | Where-Object { $_ })[0].Trim().ToLower()
} catch { Fail 'Could not download the checksum file. The installer was not started.' }
$actual = (Get-FileHash $setup -Algorithm SHA256).Hash.ToLower()
if ($actual -ne $expected) {
  Remove-Item $setup -Force -ErrorAction SilentlyContinue
  Fail "Checksum mismatch. Expected $expected, got $actual. The installer was removed."
}
Say "OK  $actual" 'Green'

# ---- run the installer -----------------------------------------------------
Step 'Installing Jarvis'
$tasks = @()
if ($Desktop) { $tasks += 'desktopicon' }
if ($AutoStart) { $tasks += 'autostart' }
$iArgs = @()
if ($Silent) { $iArgs += '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART' }
if ($tasks.Count -gt 0) { $iArgs += ('/TASKS="' + ($tasks -join ',') + '"') }
if (-not $Silent) { Say 'The setup wizard will open. If SmartScreen warns about an unknown publisher: More info > Run anyway.' 'Yellow' }
if ($iArgs.Count -gt 0) { $proc = Start-Process $setup -ArgumentList $iArgs -Wait -PassThru } else { $proc = Start-Process $setup -Wait -PassThru }
Remove-Item $setup -Force -ErrorAction SilentlyContinue
if ($proc.ExitCode -ne 0) { Fail "Installer finished with code $($proc.ExitCode)." }
Say 'Jarvis is installed: Start menu > Jarvis' 'Green'

# ---- optional: Ollama ------------------------------------------------------
$wantOllama = $Ollama.IsPresent
if (-not $Silent -and -not $PSBoundParameters.ContainsKey('Ollama') -and [Environment]::UserInteractive) {
  Write-Host ''
  $answer = Read-Host "  Also install Ollama and the local model $Model (about 5 GB)? [y/N]"
  $wantOllama = $answer -match '^(y|yes)$'
}
if ($wantOllama) { Install-OllamaAndModel $Model }

Write-Host ''
Write-Host '  Done. Say "Friday, what time is it?" or type "time" in the HUD.' -ForegroundColor Cyan
Write-Host '  Log file: %APPDATA%\Jarvis\jarvis.log' -ForegroundColor DarkGray
