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
        var targets = new HashSet<string>(StringComparer.OrdinalIgnoreCase) { "WindowsTerminal", "powershell", "pwsh", "conhost" };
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

function Start-Router {
    if (-not (Get-NetTCPConnection -LocalPort 8080 -State Listen -EA 0)) {
        $swapExe = Get-PSDrive -PSProvider FileSystem | ForEach-Object {
            @(
                (Join-Path $_.Root '_ENGINES\llama-swap\llama-swap.exe'),
                (Join-Path $_.Root '_ENGINES\llama.cpp\llama-swap.exe'),
                (Join-Path $_.Root '_TOOLS\llama-swap\llama-swap.exe')
            )
        } | Where-Object { Test-Path $_ } | Select-Object -First 1
        if (-not $swapExe) { $swapExe = (Get-Command llama-swap.exe -EA 0).Source }

        $cfg = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root '_MODELS\llm\llama-swap-orchestra.yaml' } | Where-Object { Test-Path $_ } | Select-Object -First 1
        if ($swapExe -and $cfg) {
            Start-Process -FilePath $swapExe -ArgumentList "--config `"$cfg`" --listen 127.0.0.1:8080" -WindowStyle Hidden
            Write-Host "Started llama-swap silently on port 8080." -ForegroundColor Green
            Start-Sleep -Milliseconds 600
        } else {
            Write-Warning "Could not locate llama-swap.exe or llama-swap-orchestra.yaml on any drive."
            return
        }
    } else {
        Write-Host "Router (llama-swap) already listening on port 8080." -ForegroundColor Cyan
    }

    if (-not (Get-Process "powershell","conhost" -EA 0 | Where-Object { $_.MainWindowTitle -match "Engine-Monitor" })) {
        $pyExe  = _Find-SdkPython
        $sdkDir = _Find-LocalSdk
        $monPy  = Join-Path $sdkDir 'tools\engine_monitor.py'
        $monCmd = "`$Host.UI.RawUI.WindowTitle='Engine-Monitor'; chcp 65001 > `$null; [Console]::OutputEncoding=[Text.Encoding]::UTF8; & '$pyExe' '$monPy'"
        if (-not (Get-Process -Name 'AutoHotkey*' -EA 0)) {
            $ahk = Join-Path ([Environment]::GetFolderPath('Startup')) 'SnapPowerShellAgentTop.ahk'
            if (Test-Path $ahk) { Start-Process $ahk; Start-Sleep -Milliseconds 300 }
        }
        $pyExe = (Get-Command python -EA 0).Source; if (-not $pyExe) { $pyExe = _Find-SdkPython }
        $monCmd = "`$Host.UI.RawUI.WindowTitle='Engine-Monitor'; chcp 65001 > `$null; [Console]::OutputEncoding=[Text.Encoding]::UTF8; & '$pyExe' '$monPy'"
        Start-Process conhost.exe -ArgumentList @('powershell.exe', '-NoProfile', '-NoExit', '-Command', $monCmd)
    }
}

function qwen {
    param([Parameter(ValueFromRemainingArguments=$true)][string[]]$PromptArgs)
    $sdkRoot = _Find-LocalSdk
    $pyExe   = _Find-SdkPython
    if (-not $sdkRoot) { throw 'Could not find _LOCAL_AI_SDK on any drive.' }
    if (-not $pyExe)   { throw 'Could not find Python executable.' }

    if (-not (Get-Process -Name 'AutoHotkey*' -EA 0)) {
        $ahk = @(
            (Join-Path ([Environment]::GetFolderPath('Startup')) 'SnapPowerShellAgentTop.ahk'),
            (Join-Path $sdkRoot 'tools\SnapPowerShellAgentTop.ahk')
        ) | Where-Object { Test-Path $_ } | Select-Object -First 1
        if ($ahk) { Start-Process $ahk; Start-Sleep -Milliseconds 300 }
    }

    Start-Router

    $workDir = (Get-Location).Path
    $b64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes(($PromptArgs -join ' ')))
    $cmd = "`$Host.UI.RawUI.WindowTitle='Aider-Agent'; chcp 65001 > `$null; [Console]::OutputEncoding=[Text.Encoding]::UTF8; Set-Location '$workDir'; `$msg = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('$b64')); & '$pyExe' -m local_sdk agent -m qwen3.5-9b --edit `$msg"
    Start-Process conhost.exe -ArgumentList @("powershell.exe", "-NoProfile", "-NoExit", "-Command", $cmd)
}

function rta {
    param([Parameter(ValueFromRemainingArguments=$true)][string[]]$CmdArgs)
    $sdkRoot = _Find-LocalSdk
    $pyExe   = _Find-SdkPython
    $prev = (Get-Location).Path
    if ($sdkRoot) { Set-Location $sdkRoot }
    try { & $pyExe -m local_sdk.rta_exec @CmdArgs } finally { Set-Location $prev }
}
function handoff {
    $sdk = _Find-LocalSdk
    $st  = if ($sdk) { (git -C $sdk status -s) -join '; ' } else { 'unknown' }
    $txt = @"
Continue working on _LOCAL_AI_SDK (locate dynamically via Get-PSDrive -PSProvider FileSystem; locate Python via _ENGINES\ComfyUI\venv\Scripts\python.exe with fallback to python).
MANDATORY RULES:
1. Keep EVERY PowerShell or code block compact and strictly UNDER 55 LINES so markdown fences never break out.
2. Break Qwen edits into small modular files (<85 lines) to stay within Qwen3.5-9B's 32K context budget.
3. Always dot-source `$PROFILE and run syncTools after modifying anything in tools\.
4. Launch Qwen tasks via `$PROFILE `qwen` ('single-quoted prompt') so Aider-Agent snaps top-portrait and Start-Router/Engine-Monitor runs bottom-portrait.
5. Do NOT run git commit or git push until live tests pass and I confirm.
Current repo status: $st
"@
    Set-Clipboard -Value $txt
    Write-Host "Copied new-tab bootstrap prompt to clipboard! Paste it into any new tab." -ForegroundColor Cyan
}
function steam-deals { & (Join-Path $PSScriptRoot 'Get-SteamDeals.ps1') }


function Start-SdkUI {
  param([switch]$Open)
  $s = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path "$($_.Name):\" "_LOCAL_AI_SDK" } | Where-Object { Test-Path $_ } | Select-Object -First 1
  $p = @((Join-Path $s ".venv\Scripts\python.exe"), (Join-Path $s "venv\Scripts\python.exe"), "python") | Where-Object { $_ -eq "python" -or (Test-Path $_) } | Select-Object -First 1
  $u = "http://" + "127.0.0." + "1:80" + "90/"
  if (-not (Get-NetTCPConnection -LocalPort 8090 -State Listen -ErrorAction SilentlyContinue)) {
    Start-Process -FilePath $p -ArgumentList "-m local_sdk ui --port 8090 --no-browser" -WorkingDirectory $s -WindowStyle Minimized
    Start-Sleep -Milliseconds 800
    Write-Host "Started local_sdk UI on $u" -ForegroundColor Green
  } else { Write-Host "local_sdk UI already listening on 8090" -ForegroundColor Cyan }
  if ($Open) {
    $b = @("$env:ProgramFiles\BraveSoftware\Brave-Browser\Application\brave.exe","${env:ProgramFiles(x86)}\BraveSoftware\Brave-Browser\Application\brave.exe","$env:LocalAppData\BraveSoftware\Brave-Browser\Application\brave.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($b) { Start-Process $b $u }
  }
}



function mycmds {
    Write-Host "`n--- My Commands ---" -ForegroundColor Cyan
    Write-Host "  Start-Router : Spin up the local router on port 8080" -ForegroundColor White
    Write-Host "  Start-SdkUI  : Start local_sdk web dashboard on port 8090 (-Open for Brave)" -ForegroundColor White
    Write-Host "  aider        : Launch local aider CLI from its venv" -ForegroundColor White
    Write-Host "  qwen         : Launch local Qwen3.5-9B coding agent in top portrait window" -ForegroundColor White
    Write-Host "  gemma        : Launch local Gemma4 agent (or visual_critique for URLs)" -ForegroundColor White
    Write-Host "  refine       : Run multi-round Qwen <-> Gemma visual UI polish loop" -ForegroundColor White
    Write-Host "  rta          : Run any command with live Disk/CPU/GPU FFT RTA & hourglass ETA" -ForegroundColor White
    Write-Host "  sts          : Check GPU VRAM, System RAM, active processes and port 8080" -ForegroundColor White
    Write-Host "  clr          : Close portrait-top agent, orphaned engines/routers and inactive windows" -ForegroundColor White
    Write-Host "  rst          : Full reset - stop everything, unload VRAM/RAM and close extra windows" -ForegroundColor White
    Write-Host "  sdk          : Jump to _LOCAL_AI_SDK" -ForegroundColor White
    Write-Host "  syncTools    : Mirror profile, AHK watcher and cross-platform scripts across C: and E:" -ForegroundColor White
    Write-Host "  mycmds       : Show this list`n" -ForegroundColor White
}


