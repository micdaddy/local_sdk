Add-Type @"
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
public class WinUtil {
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);
    public static int CloseExtra(HashSet<int> keep) {
        IntPtr fg = GetForegroundWindow();
        var targets = new HashSet<string>(StringComparer.OrdinalIgnoreCase) { "WindowsTerminal", "powershell", "pwsh" };
        int c = 0;
        EnumWindows((h, l) => {
            if (h == fg || !IsWindowVisible(h)) return true;
            uint pid; GetWindowThreadProcessId(h, out pid);
            if (keep.Contains((int)pid)) return true;
            try { if (targets.Contains(Process.GetProcessById((int)pid).ProcessName)) { PostMessage(h, 0x0010, IntPtr.Zero, IntPtr.Zero); c++; } } catch {}
            return true;
        }, IntPtr.Zero);
        return c;
    }
}
"@ -ErrorAction SilentlyContinue

function sts { python "$HOME\.local_sdk\ai_tools.py" sts }

function clr {
    $all = Get-CimInstance Win32_Process
    $all | Where-Object { $_.Name -eq 'aider.exe' -or ($_.Name -eq 'python.exe' -and $_.CommandLine -match '(aider|local_sdk|orchestra|agent)' -and $_.CommandLine -notmatch '(router\.py|8080)') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -EA 0 }
    Start-Sleep -Milliseconds 250
    $all = Get-CimInstance Win32_Process

    $liveRouter = (Get-NetTCPConnection -LocalPort 8080 -State Listen -EA 0 | Select-Object -First 1).OwningProcess
    $liveSet = New-Object 'System.Collections.Generic.HashSet[int]'
    if ($liveRouter) {
        $null = $liveSet.Add([int]$liveRouter)
        $all | Where-Object { [int]$_.ParentProcessId -eq [int]$liveRouter -and $_.Name -in @('llama-server.exe','ollama.exe','python.exe') } | ForEach-Object { $null = $liveSet.Add([int]$_.ProcessId) }
    }

    $orphans = $all | Where-Object { ($_.Name -in @('llama-server.exe','llama-cli.exe','ollama.exe') -or ($_.Name -eq 'python.exe' -and $_.CommandLine -match '(router\.py|llama|server|8080)')) -and -not $liveSet.Contains([int]$_.ProcessId) }
    if ($orphans) {
        $orphans | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -EA 0 }
        Write-Host "Stopped $(@($orphans).Count) orphaned engine/router process(es)." -ForegroundColor Yellow
        Start-Sleep -Milliseconds 250
        $all = Get-CimInstance Win32_Process
    }

    $pmap = @{}; foreach ($p in $all) { $pmap[[int]$p.ProcessId] = [int]$p.ParentProcessId }
    $keep = New-Object 'System.Collections.Generic.HashSet[int]'; $null = $keep.Add([int]$PID)
    $workers = $all | Where-Object { $liveSet.Contains([int]$_.ProcessId) -or $_.Name -in @('node.exe','git.exe') -or ($_.Name -in @('powershell.exe','pwsh.exe') -and $_.CommandLine -match '(-File|-Command|\.ps1)') }
    foreach ($w in $workers) {
        $c = [int]$w.ProcessId; while ($c -gt 0 -and $keep.Add($c) -and $pmap.ContainsKey($c)) { $c = $pmap[$c] }
    }

    $n = [WinUtil]::CloseExtra($keep)
    Get-Process "powershell","pwsh" -EA 0 | Where-Object { -not $keep.Contains([int]$_.Id) } | Stop-Process -Force -EA 0
    Write-Host "Closed $n inactive window(s). Live router and VRAM kept warm." -ForegroundColor Green
}

function rst {
    Get-Process "aider" -EA 0 | Stop-Process -Force -EA 0
    Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" | Where-Object { $_.CommandLine -match '(aider|orchestra|agent)' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -EA 0 }
    python "$HOME\.local_sdk\ai_tools.py" rst
    Start-Sleep -Milliseconds 400
    $sdkDir = python "$HOME\.local_sdk\ai_tools.py" sdk 2>$null
    if ($sdkDir -and (Test-Path "$sdkDir\.git\index.lock")) { Remove-Item "$sdkDir\.git\index.lock" -Force -EA 0 }
    $keep = New-Object 'System.Collections.Generic.HashSet[int]'; $null = $keep.Add([int]$PID)
    $n = [WinUtil]::CloseExtra($keep)
    Write-Host "Closed $n extra window(s)." -ForegroundColor Green
}

function sdk {
    $d = python "$HOME\.local_sdk\ai_tools.py" sdk
    if ($d -and (Test-Path $d)) { Set-Location $d; Write-Host "Ready in $d" -ForegroundColor Cyan }
}

function Start-Router {
    if (Get-NetTCPConnection -LocalPort 8080 -State Listen -EA 0) {
        Write-Host "Router already listening on port 8080." -ForegroundColor Cyan
        return
    }
    $dir = python "$HOME\.local_sdk\ai_tools.py" sdk
    $routerScript = Join-Path $dir "router.py"
    if (-not (Test-Path $routerScript)) { $routerScript = Join-Path $dir "src\router.py" }
    if (Test-Path $routerScript) {
        Start-Process powershell.exe -ArgumentList "-NoExit", "-Command", "`$Host.UI.RawUI.WindowTitle='Router-8080'; python `"$routerScript`""
        Write-Host "Started router on port 8080." -ForegroundColor Green
    } else {
        Write-Warning "Could not locate router.py inside $dir"
    }
}

function syncTools {
    $homeSdk   = Join-Path $HOME ".local_sdk"
    $sdkRoot   = python "$homeSdk\ai_tools.py" sdk
    $repoTools = Join-Path $sdkRoot "tools"
    $ahkSrc    = Join-Path ([Environment]::GetFolderPath("Startup")) "SnapPowerShellAgentTop.ahk"

    New-Item -ItemType Directory -Path $homeSdk, $repoTools -Force | Out-Null

    if (Test-Path $PROFILE) {
        Copy-Item $PROFILE (Join-Path $homeSdk "Microsoft.PowerShell_profile.ps1") -Force
        Copy-Item $PROFILE (Join-Path $repoTools "Microsoft.PowerShell_profile.ps1") -Force
    }
    if (Test-Path $ahkSrc) {
        Copy-Item $ahkSrc (Join-Path $homeSdk "SnapPowerShellAgentTop.ahk") -Force
        Copy-Item $ahkSrc (Join-Path $repoTools "SnapPowerShellAgentTop.ahk") -Force
    }
    foreach ($f in @("ai_tools.py", "ai_shell.sh")) {
        $cFile = Join-Path $homeSdk $f
        $eFile = Join-Path $repoTools $f
        if (Test-Path $cFile) { Copy-Item $cFile $eFile -Force }
        elseif (Test-Path $eFile) { Copy-Item $eFile $cFile -Force }
    }
    Write-Host "Mirrored all tools between $homeSdk and $repoTools" -ForegroundColor Green
}

function mycmds {
    Write-Host "`n--- My Commands ---" -ForegroundColor Cyan
    Write-Host "  Start-Router : Spin up the local router on port 8080" -ForegroundColor White
    Write-Host "  sts          : Check GPU VRAM, System RAM, active processes and port 8080" -ForegroundColor White
    Write-Host "  clr          : Close portrait-top agent, orphaned engines/routers and inactive windows" -ForegroundColor White
    Write-Host "  rst          : Full reset - stop everything, unload VRAM/RAM and close extra windows" -ForegroundColor White
    Write-Host "  sdk          : Jump to _LOCAL_AI_SDK" -ForegroundColor White
    Write-Host "  syncTools    : Mirror profile, AHK watcher and cross-platform scripts across C: and E:" -ForegroundColor White
    Write-Host "  mycmds       : Show this list`n" -ForegroundColor White
}
