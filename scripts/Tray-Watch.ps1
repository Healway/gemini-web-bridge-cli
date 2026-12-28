<#
.SYNOPSIS
    Optional Windows system tray controller & health monitor for Gemini Web Bridge CLI.
.DESCRIPTION
    Zero-dependency PowerShell + WinForms tray utility that polls /api/health
    (extension_connected, editor_ready, page_healthy, page_issue) and controls
    browser visibility via /api/browser/visibility. Strictly opt-in: does not
    install itself, create shortcuts, or register startup tasks.
.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File .\scripts\Tray-Watch.ps1
.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Tray-Watch.ps1 -PollSeconds 5 -Lang en
#>

[CmdletBinding()]
param(
    [ValidateSet('Watch', 'Start', 'Stop', 'Restart', 'Toggle')]
    [string]$Action = 'Watch',
    [int]$PollSeconds = 3,
    [string]$Profile = '',
    [ValidateSet('auto', 'edge', 'chrome')]
    [string]$Browser = 'auto',
    [ValidateSet('auto', 'en', 'zh')]
    [string]$Lang = 'auto',
    [switch]$NoBalloon
)

$ErrorActionPreference = 'Continue'

# Derive all paths from script location (no hardcoded personal paths or ports)
$script:Root = Split-Path -Parent $PSScriptRoot
$script:StartEngineScript = Join-Path $PSScriptRoot 'Start-Engine.ps1'
$script:StopAllScript = Join-Path $PSScriptRoot 'Stop-All.ps1'
$script:OpenCompanionScript = Join-Path $PSScriptRoot 'Open-Companion.ps1'
$script:ConfigPath = Join-Path $script:Root 'config.json'
$script:ExampleConfigPath = Join-Path $script:Root 'config.example.json'
$script:SelfPath = if ($PSCommandPath) { $PSCommandPath } else { $MyInvocation.MyCommand.Path }
$script:PsExe = Join-Path $PSHOME 'powershell.exe'
if (-not (Test-Path -LiteralPath $script:PsExe)) {
    $script:PsExe = 'powershell.exe'
}

function Get-BridgeConfig {
    $cfgObj = $null
    foreach ($p in @($script:ConfigPath, $script:ExampleConfigPath)) {
        if (Test-Path -LiteralPath $p -PathType Leaf) {
            try {
                $cfgObj = Get-Content -LiteralPath $p -Raw -Encoding UTF8 | ConvertFrom-Json
                if ($cfgObj) { break }
            } catch { }
        }
    }

    $bridgeHost = '127.0.0.1'
    $bridgePort = 18765
    $profilesRoot = Join-Path $script:Root 'profiles'
    $uiLang = 'en'

    if ($cfgObj) {
        if ($cfgObj.PSObject.Properties['host'] -and -not [string]::IsNullOrWhiteSpace([string]$cfgObj.host)) {
            $rawHost = ([string]$cfgObj.host).Trim()
            if ($rawHost -eq '0.0.0.0') {
                $bridgeHost = '127.0.0.1'
            } elseif ($rawHost -eq '::' -or $rawHost -eq '[::]') {
                $bridgeHost = '[::1]'
            } elseif ($rawHost.Contains(':') -and -not $rawHost.StartsWith('[')) {
                $bridgeHost = "[$rawHost]"
            } else {
                $bridgeHost = $rawHost
            }
        }
        if ($cfgObj.PSObject.Properties['port'] -and $cfgObj.port) {
            $parsedPort = 0
            if ([int]::TryParse([string]$cfgObj.port, [ref]$parsedPort) -and $parsedPort -ge 1 -and $parsedPort -le 65535) {
                $bridgePort = $parsedPort
            }
        }
        if ($cfgObj.PSObject.Properties['profiles'] -and $cfgObj.profiles -and $cfgObj.profiles.PSObject.Properties['root_dir']) {
            $candidateRoot = ([string]$cfgObj.profiles.root_dir).Trim()
            if (-not [string]::IsNullOrWhiteSpace($candidateRoot)) {
                if ([System.IO.Path]::IsPathRooted($candidateRoot)) {
                    $profilesRoot = [System.IO.Path]::GetFullPath($candidateRoot).TrimEnd('\', '/')
                } else {
                    $profilesRoot = [System.IO.Path]::GetFullPath((Join-Path $script:Root $candidateRoot)).TrimEnd('\', '/')
                }
            }
        }
        if ($cfgObj.PSObject.Properties['ui'] -and $cfgObj.ui -and $cfgObj.ui.PSObject.Properties['language']) {
            $langVal = ([string]$cfgObj.ui.language).Trim().ToLowerInvariant()
            if ($langVal.StartsWith('zh')) { $uiLang = 'zh' }
            elseif ($langVal.StartsWith('en')) { $uiLang = 'en' }
        }
    }

    return [PSCustomObject]@{
        Host         = $bridgeHost
        Port         = $bridgePort
        BaseUrl      = "http://${bridgeHost}:${bridgePort}"
        ProfilesRoot = $profilesRoot
        UiLang       = $uiLang
    }
}

$script:Cfg = Get-BridgeConfig
$script:HealthUrl = "$($script:Cfg.BaseUrl)/api/health"
$script:DomUrl = "$($script:Cfg.BaseUrl)/api/debug/dom"
$script:VisUrl = "$($script:Cfg.BaseUrl)/api/browser/visibility"
$script:UiLang = if ($Lang -eq 'auto') { $script:Cfg.UiLang } else { $Lang }

$script:Strings = if ($script:UiLang -eq 'zh') {
    @{
        AppName            = 'Gemini-Web-CLI'
        Checking           = 'Gemini-Web-CLI：检测中...'
        MenuCheck          = '立即复查状态'
        MenuBrowser        = '显示 / 隐藏隐身浏览器'
        MenuCompanion      = '打开伴生面板 (/ui)'
        MenuRestart        = '重启服务'
        MenuStart          = '启动服务'
        MenuStop           = '停止服务'
        MenuExit           = '退出托盘看守'
        TipOff             = 'Gemini-Web-CLI：服务未启动 ({0})'
        ReasonOff          = '本地桥接端口 {0} 未响应（服务未启动或已退出）'
        TipNoExt           = 'Gemini-Web-CLI：扩展未连接'
        ReasonNoExt        = '桥接服务 {0} 在线，但专用浏览器扩展尚未连接'
        TipReady           = 'Gemini-Web-CLI：已就绪 ({0})'
        ReasonReady        = '桥接 {0}、扩展与 Gemini 页面均已就绪（账号：{1}）'
        TipAuthRedirect    = 'Gemini-Web-CLI：页面已跳转（可能退登）'
        ReasonAuthRedirect = '专用浏览器已离开 Gemini 页面：{0}'
        TipSignedOut       = 'Gemini-Web-CLI：登录已断开'
        ReasonSignedOut    = '检测到 Gemini 页面登录断开：{0}'
        TipOffline         = 'Gemini-Web-CLI：浏览器离线'
        ReasonOffline      = '专用浏览器当前处于离线状态'
        TipPageError       = 'Gemini-Web-CLI：页面异常'
        ReasonPageError    = 'Gemini 页面返回异常：{0}'
        TipNotOnApp        = 'Gemini-Web-CLI：请切回 /app 对话页'
        ReasonNotOnApp     = '专用浏览器停留在非 /app 页面：{0}'
        TipNoEditor        = 'Gemini-Web-CLI：页面未就绪 (no_editor)'
        ReasonNoEditor     = '桥接与扩展在线，但未检测到 Gemini 输入框'
        BalloonWarnTitle   = 'Gemini-Web-CLI 状态异常'
        BalloonWarnHint    = "`n点击此提示或右键「显示 / 隐藏隐身浏览器」检查。"
        BalloonOffTitle    = 'Gemini-Web-CLI 已离线'
        BalloonRecTitle    = 'Gemini-Web-CLI 已恢复就绪'
        CheckWarnTitle     = '复查结果：异常'
        CheckOffTitle      = '复查结果：未启动'
        CheckOkTitle       = '复查结果：正常'
        NoBrowserTitle     = '未找到专用浏览器窗口'
        NoBrowserBody      = '当前未检测到专用浏览器窗口，可尝试右键「重启服务」。'
    }
} else {
    @{
        AppName            = 'Gemini-Web-CLI'
        Checking           = 'Gemini-Web-CLI: Checking...'
        MenuCheck          = 'Check Health Now'
        MenuBrowser        = 'Show / Hide Browser'
        MenuCompanion      = 'Open Companion UI (/ui)'
        MenuRestart        = 'Restart Service'
        MenuStart          = 'Start Service'
        MenuStop           = 'Stop Service'
        MenuExit           = 'Exit Tray Monitor'
        TipOff             = 'Gemini-Web-CLI: Offline ({0})'
        ReasonOff          = 'Local bridge port {0} is not responding (stopped or not started)'
        TipNoExt           = 'Gemini-Web-CLI: Extension disconnected'
        ReasonNoExt        = 'Bridge on port {0} is online, waiting for browser extension'
        TipReady           = 'Gemini-Web-CLI: Ready ({0})'
        ReasonReady        = 'Bridge :{0}, extension, and Gemini page are ready (profile: {1})'
        TipAuthRedirect    = 'Gemini-Web-CLI: Redirected (signed out?)'
        ReasonAuthRedirect = 'Dedicated browser navigated away from Gemini: {0}'
        TipSignedOut       = 'Gemini-Web-CLI: Signed out'
        ReasonSignedOut    = 'Gemini page appears signed out: {0}'
        TipOffline         = 'Gemini-Web-CLI: Browser offline'
        ReasonOffline      = 'Dedicated browser reports offline status'
        TipPageError       = 'Gemini-Web-CLI: Page error'
        ReasonPageError    = 'Gemini page reported an issue: {0}'
        TipNotOnApp        = 'Gemini-Web-CLI: Not on /app page'
        ReasonNotOnApp     = 'Dedicated browser is not on gemini.google.com/app: {0}'
        TipNoEditor        = 'Gemini-Web-CLI: Editor not ready'
        ReasonNoEditor     = 'Bridge and extension are connected, but Gemini input box is not ready'
        BalloonWarnTitle   = 'Gemini-Web-CLI Warning'
        BalloonWarnHint    = "`nClick this notification or right-click 'Show / Hide Browser' to inspect."
        BalloonOffTitle    = 'Gemini-Web-CLI Offline'
        BalloonRecTitle    = 'Gemini-Web-CLI Ready'
        CheckWarnTitle     = 'Health Check: Warning'
        CheckOffTitle      = 'Health Check: Offline'
        CheckOkTitle       = 'Health Check: Ready'
        NoBrowserTitle     = 'Browser Window Not Found'
        NoBrowserBody      = "No dedicated browser window was found. Try 'Restart Service'."
    }
}

$script:PendingStateKey = $null
$script:PendingStateCount = 0
$script:LastBalloonAt = @{}
$script:NotifiedAbnormal = $false
$script:LastStatus = $null
$script:TickCount = 0
$script:TrayIcon = $null
$script:TrayTimer = $null
$script:TrayMenu = $null
$script:IcoOn = $null
$script:IcoWarn = $null
$script:IcoOff = $null

function Invoke-BridgeHttp {
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [string]$Method = 'GET',
        [string]$JsonBody = '',
        [int]$TimeoutMs = 1800
    )
    $reqStream = $null
    $resp = $null
    $respStream = $null
    $reader = $null
    try {
        $req = [System.Net.WebRequest]::Create($Url)
        $req.Proxy = [System.Net.GlobalProxySelection]::GetEmptyWebProxy()
        $req.Method = $Method
        $req.Timeout = $TimeoutMs
        if ($Method -eq 'POST') {
            $req.ContentType = 'application/json'
            if ([string]::IsNullOrEmpty($JsonBody)) { $JsonBody = '{}' }
            $bytes = [System.Text.Encoding]::UTF8.GetBytes($JsonBody)
            $req.ContentLength = $bytes.Length
            $reqStream = $req.GetRequestStream()
            $reqStream.Write($bytes, 0, $bytes.Length)
            $reqStream.Close()
            $reqStream.Dispose()
            $reqStream = $null
        }
        $resp = $req.GetResponse()
        $respStream = $resp.GetResponseStream()
        $reader = New-Object System.IO.StreamReader($respStream, [System.Text.Encoding]::UTF8)
        $text = $reader.ReadToEnd()
        if ([string]::IsNullOrWhiteSpace($text)) { return $null }
        return ($text | ConvertFrom-Json)
    } finally {
        if ($reader) { try { $reader.Close(); $reader.Dispose() } catch { } }
        if ($respStream) { try { $respStream.Close(); $respStream.Dispose() } catch { } }
        if ($resp) { try { $resp.Close(); $resp.Dispose() } catch { } }
        if ($reqStream) { try { $reqStream.Close(); $reqStream.Dispose() } catch { } }
    }
}

function Format-TrayText([string]$Text) {
    if ([string]::IsNullOrEmpty($Text)) { return $script:Strings.AppName }
    if ($Text.Length -le 60) { return $Text }
    return ($Text.Substring(0, 59) + '...')
}

function Get-BridgeStatus([switch]$DeepDom) {
    $portStr = [string]$script:Cfg.Port
    $res = [PSCustomObject]@{
        State    = 'off'
        SubKind  = 'bridge_down'
        ShortTip = ($script:Strings.TipOff -f $portStr)
        Reason   = ($script:Strings.ReasonOff -f $portStr)
        Busy     = $false
        Profile  = ''
    }

    try {
        $health = Invoke-BridgeHttp -Url $script:HealthUrl -Method 'GET' -TimeoutMs 1500
        if (-not $health -or (-not $health.ok)) {
            return $res
        }

        $res.Busy = [bool]($health.PSObject.Properties['busy'] -and $health.busy)
        $res.Profile = if ($health.PSObject.Properties['active_profile'] -and $health.active_profile) {
            [string]$health.active_profile
        } else {
            'default'
        }

        if (-not ($health.PSObject.Properties['extension_connected'] -and [bool]$health.extension_connected)) {
            $res.State = 'warn'
            $res.SubKind = 'no_ext'
            $res.ShortTip = $script:Strings.TipNoExt
            $res.Reason = ($script:Strings.ReasonNoExt -f $portStr)
            return $res
        }

        $pageHealthy = $true
        if ($health.PSObject.Properties['page_healthy'] -and $null -ne $health.page_healthy) {
            $pageHealthy = [bool]$health.page_healthy
        }
        $editorReady = [bool]($health.PSObject.Properties['editor_ready'] -and $health.editor_ready)
        $issue = if ($health.PSObject.Properties['page_issue'] -and $health.page_issue) { [string]$health.page_issue } else { '' }
        $detail = if ($health.PSObject.Properties['page_issue_detail'] -and $health.page_issue_detail) { [string]$health.page_issue_detail } else { '' }

        if ($DeepDom -and (-not $res.Busy)) {
            try {
                $dom = Invoke-BridgeHttp -Url $script:DomUrl -Method 'POST' -JsonBody '{"action":"summary"}' -TimeoutMs 5000
                if ($dom -and $dom.PSObject.Properties['data'] -and $dom.data) {
                    $domUrl = if ($dom.data.PSObject.Properties['url'] -and $dom.data.url) { [string]$dom.data.url } else { '' }
                    if ($domUrl -and ($domUrl -notmatch '^https://gemini\.google\.com(/|$|\?)')) {
                        $pageHealthy = $false
                        $editorReady = $false
                        $issue = 'auth_redirect'
                        $detail = $domUrl
                    } elseif ($dom.data.PSObject.Properties['pageHealthy'] -and $null -ne $dom.data.pageHealthy -and (-not [bool]$dom.data.pageHealthy)) {
                        $pageHealthy = $false
                        $editorReady = $false
                        $issue = if ($dom.data.PSObject.Properties['pageIssue'] -and $dom.data.pageIssue) { [string]$dom.data.pageIssue } else { 'page_error' }
                        $detail = if ($dom.data.PSObject.Properties['pageIssueDetail'] -and $dom.data.pageIssueDetail) { [string]$dom.data.pageIssueDetail } else { '' }
                    } elseif ($dom.data.PSObject.Properties['editorFound'] -and $null -ne $dom.data.editorFound) {
                        $editorReady = [bool]$dom.data.editorFound
                        if (-not $editorReady -and [string]::IsNullOrEmpty($issue)) {
                            $issue = 'no_editor'
                        }
                    }
                }
            } catch {
                # Keep /api/health snapshot on transient deep-probe failure
            }
        }

        if ($pageHealthy -and $editorReady) {
            $res.State = 'on'
            $res.SubKind = 'ready'
            $res.ShortTip = ($script:Strings.TipReady -f $res.Profile)
            $res.Reason = ($script:Strings.ReasonReady -f $portStr, $res.Profile)
            return $res
        }

        if ([string]::IsNullOrEmpty($issue)) {
            $issue = if (-not $pageHealthy) { 'page_error' } else { 'no_editor' }
        }
        $res.State = 'warn'
        $res.SubKind = $issue
        switch ($issue) {
            'auth_redirect' {
                $res.ShortTip = $script:Strings.TipAuthRedirect
                $res.Reason = ($script:Strings.ReasonAuthRedirect -f $detail)
            }
            'signed_out' {
                $res.ShortTip = $script:Strings.TipSignedOut
                $res.Reason = ($script:Strings.ReasonSignedOut -f $detail)
            }
            'browser_offline' {
                $res.ShortTip = $script:Strings.TipOffline
                $res.Reason = $script:Strings.ReasonOffline
            }
            'not_on_app_page' {
                $res.ShortTip = $script:Strings.TipNotOnApp
                $res.Reason = ($script:Strings.ReasonNotOnApp -f $detail)
            }
            'page_error' {
                $res.ShortTip = $script:Strings.TipPageError
                $res.Reason = ($script:Strings.ReasonPageError -f $detail)
            }
            default {
                $res.ShortTip = $script:Strings.TipNoEditor
                $res.Reason = $script:Strings.ReasonNoEditor
            }
        }
        return $res
    } catch {
        return $res
    }
}

function Invoke-BrowserVisibility([string]$VisAction) {
    try {
        $payload = "{`"action`":`"$VisAction`"}"
        return (Invoke-BridgeHttp -Url $script:VisUrl -Method 'POST' -JsonBody $payload -TimeoutMs 3500)
    } catch {
        return $null
    }
}

function Stop-BridgeService {
    if (Test-Path -LiteralPath $script:StopAllScript) {
        & $script:StopAllScript | Out-Null
    }
    Start-Sleep -Milliseconds 400
}

function Start-BridgeService {
    if (-not (Test-Path -LiteralPath $script:StartEngineScript)) { return }
    $engArgs = @{
        OffScreen = $true
        Quiet     = $true
        Browser   = $Browser
    }
    if (-not [string]::IsNullOrWhiteSpace($Profile)) {
        $engArgs['Profile'] = $Profile
    }
    & $script:StartEngineScript @engArgs | Out-Null
    [void](Invoke-BrowserVisibility 'hide')
}

function Invoke-SelfAction([string]$Act) {
    $argList = @(
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden',
        '-File', "`"$script:SelfPath`"", '-Action', $Act, '-Browser', $Browser, '-Lang', $script:UiLang
    )
    if (-not [string]::IsNullOrWhiteSpace($Profile)) {
        $argList += @('-Profile', "`"$Profile`"")
    }
    Start-Process -FilePath $script:PsExe -ArgumentList $argList -WindowStyle Hidden | Out-Null
}

function New-StatusIcon {
    param(
        [Parameter(Mandatory = $true)][System.Drawing.Color]$FillColor,
        [Parameter(Mandatory = $true)][System.Drawing.Color]$BorderColor
    )
    if (-not ('GeminiWebBridgeTrayNative' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;

public static class GeminiWebBridgeTrayNative {
    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool DestroyIcon(IntPtr hIcon);
}
'@
    }
    $bmp = $null
    $g = $null
    $brush = $null
    $pen = $null
    $hIcon = [IntPtr]::Zero
    $tmpIcon = $null
    try {
        $bmp = New-Object System.Drawing.Bitmap(32, 32)
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
        $g.Clear([System.Drawing.Color]::Transparent)
        $brush = New-Object System.Drawing.SolidBrush($FillColor)
        $pen = New-Object System.Drawing.Pen($BorderColor, 2.5)
        $g.FillEllipse($brush, 4, 4, 24, 24)
        $g.DrawEllipse($pen, 4, 4, 24, 24)
        $hIcon = $bmp.GetHicon()
        $tmpIcon = [System.Drawing.Icon]::FromHandle($hIcon)
        return [System.Drawing.Icon]$tmpIcon.Clone()
    } finally {
        if ($tmpIcon) { try { $tmpIcon.Dispose() } catch { } }
        if ($hIcon -ne [IntPtr]::Zero) { try { [void][GeminiWebBridgeTrayNative]::DestroyIcon($hIcon) } catch { } }
        if ($pen) { try { $pen.Dispose() } catch { } }
        if ($brush) { try { $brush.Dispose() } catch { } }
        if ($g) { try { $g.Dispose() } catch { } }
        if ($bmp) { try { $bmp.Dispose() } catch { } }
    }
}

function Test-BalloonAllowed([string]$Key, [int]$CooldownSeconds) {
    if ($NoBalloon) { return $false }
    $now = Get-Date
    if ($script:LastBalloonAt.ContainsKey('__global_warn__') -and $Key.StartsWith('warn:')) {
        if (($now - $script:LastBalloonAt['__global_warn__']).TotalSeconds -lt 45) { return $false }
    }
    if ($script:LastBalloonAt.ContainsKey($Key)) {
        if (($now - $script:LastBalloonAt[$Key]).TotalSeconds -lt $CooldownSeconds) { return $false }
    }
    $script:LastBalloonAt[$Key] = $now
    if ($Key.StartsWith('warn:')) { $script:LastBalloonAt['__global_warn__'] = $now }
    return $true
}

function Apply-TrayStatus($St, [bool]$IsInitial, [switch]$ForceApply) {
    if (-not $script:TrayIcon) { return }
    $newKey = "$($St.State):$($St.SubKind)"
    $curKey = if ($script:LastStatus) { "$($script:LastStatus.State):$($script:LastStatus.SubKind)" } else { '' }

    if (-not $IsInitial -and -not $ForceApply) {
        if ($newKey -eq $curKey) {
            $script:PendingStateKey = $null
            $script:PendingStateCount = 0
            $script:TrayIcon.Text = Format-TrayText $St.ShortTip
            $script:TrayMiStatus.Text = $St.Reason
            $script:LastStatus = $St
            return
        }
        if ($script:PendingStateKey -eq $newKey) {
            $script:PendingStateCount++
        } else {
            $script:PendingStateKey = $newKey
            $script:PendingStateCount = 1
        }
        if ($script:PendingStateCount -lt 2) { return }
        $script:PendingStateKey = $null
        $script:PendingStateCount = 0
    } else {
        $script:PendingStateKey = $null
        $script:PendingStateCount = 0
    }

    $script:TrayIcon.Icon = switch ($St.State) {
        'on'    { $script:IcoOn }
        'warn'  { $script:IcoWarn }
        default { $script:IcoOff }
    }
    $script:TrayIcon.Text = Format-TrayText $St.ShortTip
    $script:TrayMiStatus.Text = $St.Reason
    $script:TrayMiStart.Enabled = ($St.State -eq 'off')
    $script:TrayMiStop.Enabled = ($St.State -ne 'off')
    $script:TrayMiBrowser.Enabled = ($St.State -ne 'off')

    if ($IsInitial) {
        if ($St.State -eq 'warn' -and (Test-BalloonAllowed ("warn:" + $St.SubKind) 300)) {
            $script:NotifiedAbnormal = $true
            $script:TrayIcon.ShowBalloonTip(5000, $script:Strings.BalloonWarnTitle, ($St.Reason + $script:Strings.BalloonWarnHint), [System.Windows.Forms.ToolTipIcon]::Warning)
        }
    } elseif (-not $ForceApply -and $script:LastStatus -and ($newKey -ne $curKey)) {
        if ($St.State -eq 'warn') {
            if (Test-BalloonAllowed ("warn:" + $St.SubKind) 300) {
                $script:NotifiedAbnormal = $true
                $script:TrayIcon.ShowBalloonTip(5000, $script:Strings.BalloonWarnTitle, ($St.Reason + $script:Strings.BalloonWarnHint), [System.Windows.Forms.ToolTipIcon]::Warning)
            }
        } elseif ($St.State -eq 'off' -and $script:LastStatus.State -ne 'off') {
            if (Test-BalloonAllowed 'off' 180) {
                $script:NotifiedAbnormal = $true
                $script:TrayIcon.ShowBalloonTip(4500, $script:Strings.BalloonOffTitle, $St.Reason, [System.Windows.Forms.ToolTipIcon]::Error)
            }
        } elseif ($St.State -eq 'on' -and $script:LastStatus.State -ne 'on') {
            if ($script:NotifiedAbnormal -and (Test-BalloonAllowed 'on:recover' 180)) {
                $script:TrayIcon.ShowBalloonTip(3000, $script:Strings.BalloonRecTitle, $St.Reason, [System.Windows.Forms.ToolTipIcon]::Info)
            }
            $script:NotifiedAbnormal = $false
        }
    }
    $script:LastStatus = $St
}

function Dispose-TrayResources {
    if ($script:TrayTimer) {
        try { $script:TrayTimer.Stop() } catch { }
        try { $script:TrayTimer.Dispose() } catch { }
        $script:TrayTimer = $null
    }
    if ($script:TrayIcon) {
        try { $script:TrayIcon.Visible = $false } catch { }
        try { $script:TrayIcon.Icon = $null } catch { }
        try { $script:TrayIcon.ContextMenuStrip = $null } catch { }
        try { $script:TrayIcon.Dispose() } catch { }
        $script:TrayIcon = $null
    }
    if ($script:TrayMenu) {
        try { $script:TrayMenu.Dispose() } catch { }
        $script:TrayMenu = $null
    }
    foreach ($icoVar in @('IcoOn', 'IcoWarn', 'IcoOff')) {
        $ico = Get-Variable -Scope Script -Name $icoVar -ValueOnly -ErrorAction SilentlyContinue
        if ($ico) {
            try { $ico.Dispose() } catch { }
            Set-Variable -Scope Script -Name $icoVar -Value $null
        }
    }
}

function Start-TrayWatch {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $hashBytes = $sha.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($script:Root.ToLowerInvariant()))
        $rootTag = ([System.BitConverter]::ToString($hashBytes, 0, 6)).Replace('-', '')
    } finally {
        $sha.Dispose()
    }

    $mutex = New-Object System.Threading.Mutex($false, "Local\GeminiWebBridgeTrayWatch_$rootTag")
    $gotMutex = $false
    try {
        try { $gotMutex = $mutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $gotMutex = $true }
        if (-not $gotMutex) { return }

        Add-Type -AssemblyName System.Windows.Forms
        Add-Type -AssemblyName System.Drawing
        [System.Windows.Forms.Application]::EnableVisualStyles()

        $script:IcoOn = New-StatusIcon ([System.Drawing.Color]::FromArgb(34, 197, 94)) ([System.Drawing.Color]::FromArgb(21, 128, 61))
        $script:IcoWarn = New-StatusIcon ([System.Drawing.Color]::FromArgb(245, 158, 11)) ([System.Drawing.Color]::FromArgb(180, 83, 9))
        $script:IcoOff = New-StatusIcon ([System.Drawing.Color]::FromArgb(148, 163, 184)) ([System.Drawing.Color]::FromArgb(71, 85, 105))

        $script:TrayIcon = New-Object System.Windows.Forms.NotifyIcon
        $script:TrayMenu = New-Object System.Windows.Forms.ContextMenuStrip

        $script:TrayMiStatus = New-Object System.Windows.Forms.ToolStripMenuItem
        $script:TrayMiStatus.Enabled = $false
        [void]$script:TrayMenu.Items.Add($script:TrayMiStatus)
        [void]$script:TrayMenu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator))

        $miCheck = New-Object System.Windows.Forms.ToolStripMenuItem($script:Strings.MenuCheck)
        $script:TrayMiBrowser = New-Object System.Windows.Forms.ToolStripMenuItem($script:Strings.MenuBrowser)
        $miCompanion = New-Object System.Windows.Forms.ToolStripMenuItem($script:Strings.MenuCompanion)
        [void]$script:TrayMenu.Items.Add($miCheck)
        [void]$script:TrayMenu.Items.Add($script:TrayMiBrowser)
        [void]$script:TrayMenu.Items.Add($miCompanion)
        [void]$script:TrayMenu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator))

        $miRestart = New-Object System.Windows.Forms.ToolStripMenuItem($script:Strings.MenuRestart)
        $script:TrayMiStart = New-Object System.Windows.Forms.ToolStripMenuItem($script:Strings.MenuStart)
        $script:TrayMiStop = New-Object System.Windows.Forms.ToolStripMenuItem($script:Strings.MenuStop)
        [void]$script:TrayMenu.Items.Add($miRestart)
        [void]$script:TrayMenu.Items.Add($script:TrayMiStart)
        [void]$script:TrayMenu.Items.Add($script:TrayMiStop)
        [void]$script:TrayMenu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator))

        $miExit = New-Object System.Windows.Forms.ToolStripMenuItem($script:Strings.MenuExit)
        [void]$script:TrayMenu.Items.Add($miExit)

        $script:TrayIcon.ContextMenuStrip = $script:TrayMenu
        $script:TrayIcon.Icon = $script:IcoOff
        $script:TrayIcon.Text = $script:Strings.Checking
        $script:TrayIcon.Visible = $true

        $initSt = Get-BridgeStatus -DeepDom
        Apply-TrayStatus $initSt $true

        $miCheck.Add_Click({
            $st = Get-BridgeStatus -DeepDom
            Apply-TrayStatus $st $false -ForceApply
            if (-not $NoBalloon -and $script:TrayIcon) {
                if ($st.State -eq 'warn') {
                    $script:TrayIcon.ShowBalloonTip(4500, $script:Strings.CheckWarnTitle, $st.Reason, [System.Windows.Forms.ToolTipIcon]::Warning)
                } elseif ($st.State -eq 'off') {
                    $script:TrayIcon.ShowBalloonTip(4000, $script:Strings.CheckOffTitle, $st.Reason, [System.Windows.Forms.ToolTipIcon]::Error)
                } else {
                    $script:TrayIcon.ShowBalloonTip(2500, $script:Strings.CheckOkTitle, $st.Reason, [System.Windows.Forms.ToolTipIcon]::Info)
                }
            }
        })

        $script:TrayMiBrowser.Add_Click({
            $r = Invoke-BrowserVisibility 'toggle'
            if ((-not $r -or (-not $r.ok)) -and (-not $NoBalloon) -and $script:TrayIcon) {
                $script:TrayIcon.ShowBalloonTip(4000, $script:Strings.NoBrowserTitle, $script:Strings.NoBrowserBody, [System.Windows.Forms.ToolTipIcon]::Warning)
            }
        })

        $miCompanion.Add_Click({
            if (Test-Path -LiteralPath $script:OpenCompanionScript) {
                Start-Process -FilePath $script:PsExe -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden', '-File', "`"$script:OpenCompanionScript`"") -WindowStyle Hidden | Out-Null
            }
        })

        $miRestart.Add_Click({ Invoke-SelfAction 'Restart' })
        $script:TrayMiStart.Add_Click({ Invoke-SelfAction 'Start' })
        $script:TrayMiStop.Add_Click({ Invoke-SelfAction 'Stop' })

        $script:TrayIcon.Add_DoubleClick({
            if ($script:LastStatus -and $script:LastStatus.State -eq 'off') {
                Invoke-SelfAction 'Start'
            } else {
                [void](Invoke-BrowserVisibility 'toggle')
            }
        })

        $script:TrayIcon.Add_BalloonTipClicked({
            if ($script:LastStatus -and $script:LastStatus.State -eq 'warn') {
                [void](Invoke-BrowserVisibility 'show')
            }
        })

        $script:TrayTimer = New-Object System.Windows.Forms.Timer
        $script:TrayTimer.Interval = [Math]::Max(1000, $PollSeconds * 1000)
        $script:TrayTimer.Add_Tick({
            try {
                $script:TickCount++
                $deep = ($script:TickCount % 6 -eq 0) -or ($null -ne $script:PendingStateKey)
                $st = Get-BridgeStatus -DeepDom:$deep
                Apply-TrayStatus $st $false
            } catch { }
        })

        $miExit.Add_Click({
            Dispose-TrayResources
            [System.Windows.Forms.Application]::Exit()
        })

        $script:TrayTimer.Start()
        [void][System.Windows.Forms.Application]::Run()
    } finally {
        Dispose-TrayResources
        if ($gotMutex) { try { $mutex.ReleaseMutex() } catch { } }
        try { $mutex.Dispose() } catch { }
    }
}

switch ($Action) {
    'Watch' {
        Start-TrayWatch
    }
    'Stop' {
        Stop-BridgeService
    }
    'Start' {
        Start-BridgeService
    }
    'Restart' {
        Stop-BridgeService
        Start-BridgeService
    }
    'Toggle' {
        $cur = Get-BridgeStatus
        if ($cur.State -ne 'off') {
            Stop-BridgeService
        } else {
            Start-BridgeService
        }
    }
}
