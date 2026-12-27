# Gracefully stop the local bridge daemon AND close only the dedicated Gemini Bridge browser windows
# (strictly filters by <project-root>\profiles\; never touches your normal Chrome/Edge).

$ErrorActionPreference = "SilentlyContinue"
$Root = Split-Path -Parent $PSScriptRoot
$ProfilesRoot = Join-Path $Root "profiles"
$ConfigPath = Join-Path $Root "config.json"
if (Test-Path $ConfigPath) {
    try {
        $cfgTmp = Get-Content -Raw -Encoding UTF8 $ConfigPath | ConvertFrom-Json
        if ($cfgTmp.profiles -and $cfgTmp.profiles.root_dir) {
            $candidateRoot = ([string]$cfgTmp.profiles.root_dir).Trim()
            if (-not [string]::IsNullOrWhiteSpace($candidateRoot) -and [System.IO.Path]::IsPathRooted($candidateRoot)) {
                $fullRoot = [System.IO.Path]::GetFullPath($candidateRoot).TrimEnd('\', '/')
                if ($fullRoot.Length -gt 2) {
                    $ProfilesRoot = $fullRoot
                }
            }
        }
    } catch {}
}

& (Join-Path $Root "scripts\Stop-Bridge.ps1")

# Hidden (SW_HIDE) Chromium/Edge windows have MainWindowHandle == 0, so
# Process.CloseMainWindow() silently returns False and falls through to
# Stop-Process -Force (causing EXIT_TYPE=Crashed & DBSC/Cookie loss).
# Send WM_CLOSE directly to every top-level window owned by the dedicated
# browser root PID(s) without flashing them on screen, and wait up to 5s.
if (-not ('GeminiWebCliGracefulClose' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

public static class GeminiWebCliGracefulClose {
    private delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

    [DllImport("user32.dll")]
    private static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);

    [DllImport("user32.dll")]
    private static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);

    [DllImport("user32.dll")]
    private static extern bool PostMessage(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);

    private const uint WM_CLOSE = 0x0010;

    public static int CloseProcessWindows(int pid) {
        int sent = 0;
        EnumWindows((hWnd, lParam) => {
            uint wpid = 0;
            GetWindowThreadProcessId(hWnd, out wpid);
            if ((int)wpid == pid) {
                if (PostMessage(hWnd, WM_CLOSE, IntPtr.Zero, IntPtr.Zero)) {
                    sent++;
                }
            }
            return true;
        }, IntPtr.Zero);
        return sent;
    }
}
'@
}

$closed = @()
Get-CimInstance Win32_Process -Filter "Name='msedge.exe' OR Name='chrome.exe'" | Where-Object {
    $_.CommandLine -and $_.CommandLine.IndexOf($ProfilesRoot, [System.StringComparison]::OrdinalIgnoreCase) -ge 0 -and $_.CommandLine -notlike "*--type=*"
} | ForEach-Object {
    $pidVal = [int]$_.ProcessId
    $p = Get-Process -Id $pidVal -ErrorAction SilentlyContinue
    if ($p) {
        $sent = 0
        try { $sent = [GeminiWebCliGracefulClose]::CloseProcessWindows($pidVal) } catch {}
        if ($sent -eq 0) {
            $p.CloseMainWindow() | Out-Null
        }
        $closed += $pidVal
    }
}

if ($closed.Count -gt 0) {
    $deadline = [DateTime]::UtcNow.AddSeconds(5)
    while ([DateTime]::UtcNow -lt $deadline) {
        $alive = @()
        foreach ($pidVal in $closed) {
            if (Get-Process -Id $pidVal -ErrorAction SilentlyContinue) {
                $alive += $pidVal
            }
        }
        if ($alive.Count -eq 0) { break }
        Start-Sleep -Milliseconds 250
    }
    $forced = @()
    foreach ($pidVal in $closed) {
        $still = Get-Process -Id $pidVal -ErrorAction SilentlyContinue
        if ($still) {
            Stop-Process -Id $pidVal -Force -ErrorAction SilentlyContinue
            $forced += $pidVal
        }
    }
    if ($forced.Count -gt 0) {
        Write-Host "[Stop-All] Closed dedicated Gemini browser window(s): $($closed -join ', ') (forced: $($forced -join ', '))" -ForegroundColor Yellow
    } else {
        Write-Host "[Stop-All] Gracefully closed dedicated Gemini browser window(s): $($closed -join ', ')" -ForegroundColor Green
    }
} else {
    Write-Host "[Stop-All] No dedicated Gemini browser windows running." -ForegroundColor Gray
}
