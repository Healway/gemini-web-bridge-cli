# One-click All-in-One Launcher:
#   1. Ensures local bridge daemon (127.0.0.1:18765) is running
#   2. Ensures dedicated Gemini Engine browser profile is running (off-screen, unthrottled)
#   3. Launches standalone CLI immediately (Companion UI is opened on demand via `/ui`)
#   4. Automatically stops bridge daemon + dedicated browser processes when CLI closes

param(
    [switch]$HideBrowser,
    [switch]$WithCompanion,
    [switch]$NoCompanion,
    [switch]$UseAgy,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$CliArgs
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$ConfigPath = Join-Path $Root "config.json"
$ExampleConfigPath = Join-Path $Root "config.example.json"
if (-not (Test-Path $ConfigPath) -and (Test-Path $ExampleConfigPath)) {
    Copy-Item -Path $ExampleConfigPath -Destination $ConfigPath
}

$cfg = Get-Content -Raw -Encoding UTF8 $ConfigPath | ConvertFrom-Json
$bridgeHost = if ($cfg.host) { [string]$cfg.host } else { "127.0.0.1" }
$bridgePort = if ($cfg.port) { [int]$cfg.port } else { 18765 }
$baseUrl = "http://${bridgeHost}:${bridgePort}"

function Get-BridgeHealth {
    try {
        $req = [System.Net.WebRequest]::Create("${baseUrl}/api/health")
        $req.Proxy = [System.Net.GlobalProxySelection]::GetEmptyWebProxy()
        $req.Timeout = 1500
        $resp = $req.GetResponse()
        $sr = New-Object System.IO.StreamReader($resp.GetResponseStream())
        $body = $sr.ReadToEnd()
        $sr.Close()
        $resp.Close()
        return ($body | ConvertFrom-Json)
    } catch {
        return $null
    }
}

# 1. Ensure bridge daemon is up
$health = Get-BridgeHealth
if (-not $health) {
    & (Join-Path $Root "scripts\Start-Engine.ps1") -SkipBrowser -Quiet
    $health = Get-BridgeHealth
}

# 2. Ensure dedicated Gemini browser engine is running & connected
$activeProfile = if ($cfg.profiles -and $cfg.profiles.active) { [string]$cfg.profiles.active } else { "default" }
$profilesRoot = if ($cfg.profiles -and $cfg.profiles.root_dir) { [string]$cfg.profiles.root_dir } else { Join-Path $Root "profiles" }
$profileDir = Join-Path $profilesRoot $activeProfile
$engineRunning = $false
try {
    $profileDirRe = [regex]::Escape($profileDir) + '(?=["\s]|$)'
    $procs = Get-CimInstance Win32_Process -Filter "Name='msedge.exe' OR Name='chrome.exe'" -ErrorAction SilentlyContinue | Where-Object {
        $_.CommandLine -and ($_.CommandLine -imatch $profileDirRe) -and $_.CommandLine -notlike "*--type=*"
    }
    if ($procs) { $engineRunning = $true }
} catch {}

if (-not $engineRunning -and (-not $health -or -not $health.extension_connected)) {
    # Launch off-screen (-2400,-2400) as a full normal window so it stays invisible off desktop
    # while running at 100% full speed with zero Chromium minimized/hidden throttling!
    & (Join-Path $Root "scripts\Start-Engine.ps1") -Profile $activeProfile -OffScreen -Quiet | Out-Null
    for ($i = 0; $i -lt 24; $i++) {
        Start-Sleep -Milliseconds 500
        $h = Get-BridgeHealth
        if ($h -and $h.extension_connected) {
            $health = $h
            break
        }
    }
}

# Always hide dedicated Edge from both desktop AND taskbar (WS_EX_TOOLWINDOW, 100% unthrottled in background)
try {
    $req = [System.Net.WebRequest]::Create("${baseUrl}/api/browser/visibility")
    $req.Proxy = [System.Net.GlobalProxySelection]::GetEmptyWebProxy()
    $req.Method = "POST"
    $req.ContentType = "application/json"
    $req.Timeout = 5000
    $bytes = [System.Text.Encoding]::UTF8.GetBytes('{"action":"hide"}')
    $req.ContentLength = $bytes.Length
    $st = $req.GetRequestStream()
    $st.Write($bytes, 0, $bytes.Length)
    $st.Close()
    $resp = $req.GetResponse()
    $resp.Close()
} catch {}

# 3. Companion mini-window is now opened on demand from CLI via `/ui` (or pass -WithCompanion)
if ($WithCompanion -and -not $NoCompanion) {
    $compDir = Join-Path $Root "profiles\_companion"
    $compRunning = $false
    try {
        $cprocs = Get-CimInstance Win32_Process -Filter "Name='msedge.exe' OR Name='chrome.exe'" -ErrorAction SilentlyContinue | Where-Object {
            $_.CommandLine -and $_.CommandLine.IndexOf($compDir, [System.StringComparison]::OrdinalIgnoreCase) -ge 0 -and $_.CommandLine -notlike "*--type=*"
        }
        if ($cprocs) { $compRunning = $true }
    } catch {}
    if (-not $compRunning) {
        & (Join-Path $Root "scripts\Open-Companion.ps1")
    }
}

# Brief settle wait so auto-switch to default Task mode completes before CLI banner renders
$desiredMode = if ($cfg.gemini_mode) { [string]$cfg.gemini_mode } else { "task" }
if ($desiredMode -eq "task") {
    for ($i = 0; $i -lt 10; $i++) {
        try {
            $req = [System.Net.WebRequest]::Create("${baseUrl}/api/state")
            $req.Proxy = [System.Net.GlobalProxySelection]::GetEmptyWebProxy()
            $req.Timeout = 1000
            $resp = $req.GetResponse()
            $sr = New-Object System.IO.StreamReader($resp.GetResponseStream())
            $st = ($sr.ReadToEnd() | ConvertFrom-Json)
            $sr.Close(); $resp.Close()
            if ($st -and $st.extension -and $st.extension.chat_mode -eq "Task") { break }
        } catch {}
        Start-Sleep -Milliseconds 300
    }
}

# 4. Launch standalone dedicated Bridge CLI (auto-stops all bridge & dedicated browser processes on exit)
$exitCode = 0
try {
    if ($UseAgy) {
        if ($CliArgs -and $CliArgs.Count -gt 0) {
            & (Join-Path $Root "scripts\Start-Agy-GWeb.ps1") @CliArgs
        } else {
            & (Join-Path $Root "scripts\Start-Agy-GWeb.ps1")
        }
    } else {
        if ($CliArgs -and $CliArgs.Count -gt 0) {
            & (Join-Path $Root "scripts\Start-Bridge-CLI.ps1") @CliArgs
        } else {
            & (Join-Path $Root "scripts\Start-Bridge-CLI.ps1")
        }
    }
    $exitCode = $LASTEXITCODE
} finally {
    & (Join-Path $Root "scripts\Stop-All.ps1") | Out-Null
}
exit $exitCode
