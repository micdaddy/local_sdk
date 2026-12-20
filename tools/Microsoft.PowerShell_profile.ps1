function _Kill-PortAndApp([int]$Port) {
    Get-NetTCPConnection -LocalPort $Port -State Listen -EA 0 | ForEach-Object {
        Stop-Process -Id $_.OwningProcess -Force -EA 0
    }
    $tag = if ($Port -eq 8092) { "Aider-Agent" } elseif ($Port -eq 8091) { "Engine-Monitor" } else { ":$Port" }
    Get-Process -EA 0 | Where-Object { $_.MainWindowTitle -and $_.MainWindowTitle.Contains($tag) } | ForEach-Object { $null = $_.CloseMainWindow() }
}
function sts { python "$HOME\.local_sdk\ai_tools.py" sts }

function clr {
    $all = Get-CimInstance Win32_Process
    $all | Where-Object { $_.Name -eq 'aider.exe' -or ($_.Name -eq 'python.exe' -and $_.CommandLine -match '(aider|local_sdk|orchestra|agent)' -and $_.CommandLine -notmatch '((?:mix_)?router\.py|8080)') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -EA 0 }
    Start-Sleep -Milliseconds 250
    $all = Get-CimInstance Win32_Process

    $liveRouter = (Get-NetTCPConnection -LocalPort 8080 -State Listen -EA 0 | Select-Object -First 1).OwningProcess
    $liveSet = New-Object 'System.Collections.Generic.HashSet[int]'
    if ($liveRouter) {
        $null = $liveSet.Add([int]$liveRouter)
        $all | Where-Object { [int]$_.ParentProcessId -eq [int]$liveRouter -and $_.Name -in @('llama-swap.exe','llama-server.exe','ollama.exe','python.exe') } | ForEach-Object { $null = $liveSet.Add([int]$_.ProcessId) }
    }

    $orphans = $all | Where-Object { ($_.Name -in @('llama-swap.exe','llama-server.exe','llama-cli.exe','ollama.exe') -or ($_.Name -eq 'python.exe' -and $_.CommandLine -match '((?:mix_)?router\.py|llama|server|8080)')) -and -not $liveSet.Contains([int]$_.ProcessId) }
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


function syncTools {
    $homeSdk   = Join-Path $HOME ".local_sdk"
    $sdkRoot   = python "$homeSdk\ai_tools.py" sdk
    $repoTools = Join-Path $sdkRoot "tools"
    $ahkSrc    = Join-Path ([Environment]::GetFolderPath("Startup")) "SnapPowerShellAgentTop.ahk"

    New-Item -ItemType Directory -Path $homeSdk, $repoTools -Force | Out-Null

    $repoProf = Join-Path $repoTools "Microsoft.PowerShell_profile.ps1"
    if ((Test-Path $PROFILE) -and (Test-Path $repoProf)) {
        if ((Get-Item $repoProf).LastWriteTime -gt (Get-Item $PROFILE).LastWriteTime) {
            Copy-Item $repoProf $PROFILE -Force
        } else {
            Copy-Item $PROFILE $repoProf -Force
        }
    } elseif (Test-Path $PROFILE) {
        Copy-Item $PROFILE $repoProf -Force
    }
    if (Test-Path $PROFILE) {
        Copy-Item $PROFILE (Join-Path $homeSdk "Microsoft.PowerShell_profile.ps1") -Force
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
    Sync-Extensions
    if (Test-Path (Join-Path $sdkRoot ".git")) {
        $binDir = Join-Path $sdkRoot "bin"
        New-Item -ItemType Directory -Path $binDir -Force | Out-Null
        $bundlePath = Join-Path $binDir "local_sdk.bundle"
        git -C $sdkRoot bundle create $bundlePath --all 2>$null
        if (Test-Path $bundlePath) {
            Get-PSDrive -PSProvider FileSystem | Where-Object { $_.Root -match '^[C-Z]:\\$' } | ForEach-Object {
                $bDir = Join-Path $_.Root "_BACKUPS"
                if (Test-Path $bDir) {
                    Copy-Item $bundlePath (Join-Path $bDir "local_sdk.bundle") -Force
                    Write-Host "Backed up local_sdk.bundle -> $bDir" -ForegroundColor Green
                }
            }
        }
    }
    Write-Host "Mirrored all tools, extensions, and offline bundles between $homeSdk and $repoTools" -ForegroundColor Green
}



function mycmds {
    Write-Host "`n--- My Commands ---" -ForegroundColor Cyan
    Write-Host "  Start-Router : Spin up the local router on port 8080" -ForegroundColor White
    Write-Host "  aider        : Launch local aider CLI from its venv" -ForegroundColor White`n    Write-Host "  qwen         : Launch local Qwen3.5-9B coding agent in top portrait window" -ForegroundColor White`n    Write-Host "  gemma        : Launch local Gemma4 agent (or visual_critique for URLs)" -ForegroundColor White`n    Write-Host "  refine       : Run multi-round Qwen <-> Gemma visual UI polish loop" -ForegroundColor White`n    Write-Host "  rta          : Run any command with live Disk/CPU/GPU FFT RTA & hourglass ETA" -ForegroundColor White
    Write-Host "  sts          : Check GPU VRAM, System RAM, active processes and port 8080" -ForegroundColor White
    Write-Host "  clr          : Close portrait-top agent, orphaned engines/routers and inactive windows" -ForegroundColor White
    Write-Host "  rst          : Full reset - stop everything, unload VRAM/RAM and close extra windows" -ForegroundColor White
    Write-Host "  sdk          : Jump to _LOCAL_AI_SDK" -ForegroundColor White
    Write-Host "  syncTools    : Mirror profile, AHK watcher and cross-platform scripts across C: and E:" -ForegroundColor White
    Write-Host "  mycmds       : Show this list`n" -ForegroundColor White
}




function _OldAgentUnused {
    Get-CimInstance Win32_Process -EA 0 |
        Where-Object { $_.Name -eq 'aider.exe' -or ($_.Name -eq 'python.exe' -and $_.CommandLine -match '(aider|local_sdk\s+agent|visual_critique|ui_refine)') } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -EA 0 }
    Get-Process WindowsTerminal,powershell,pwsh,conhost -EA 0 |
        Where-Object { $_.Id -ne $PID -and $_.MainWindowTitle -match 'Aider-Agent' } |
        ForEach-Object { $_.CloseMainWindow() | Out-Null; Start-Sleep -Milliseconds 120; if (-not $_.HasExited) { Stop-Process -Id $_.Id -Force -EA 0 } }
}

function _OldMonitorUnused {
    Get-CimInstance Win32_Process -EA 0 |
        Where-Object { $_.CommandLine -match 'brave-hud-monitor' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -EA 0 }
    Get-CimInstance Win32_Process -EA 0 |
        Where-Object { $_.Name -eq 'python.exe' -and $_.CommandLine -match 'engine_monitor\.py' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -EA 0 }
    Get-Process WindowsTerminal,powershell,pwsh,conhost -EA 0 |
        Where-Object { $_.Id -ne $PID -and $_.MainWindowTitle -match 'Engine-Monitor' } |
        ForEach-Object { $_.CloseMainWindow() | Out-Null; Start-Sleep -Milliseconds 120; if (-not $_.HasExited) { Stop-Process -Id $_.Id -Force -EA 0 } }
}

function _Launch-PortraitWt {
    param([string]$Title, [string]$WorkDir, [string]$Command, [string]$ProfileName = 'Aider-Agent')
    $b64 = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($Command))
    $wt = (Get-Command wt.exe -EA 0).Source
    if ($wt) {
        Start-Process -FilePath $wt -ArgumentList @('-w', 'new', '-p', $ProfileName, '--title', $Title, '-d', $WorkDir, 'powershell.exe', '-NoProfile', '-NoExit', '-EncodedCommand', $b64)
    } else {
        Start-Process conhost.exe -WorkingDirectory $WorkDir -ArgumentList @('powershell.exe', '-NoProfile', '-NoExit', '-EncodedCommand', $b64)
    }
}

function _Find-LocalSdk {
    $r = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root '_LOCAL_AI_SDK' } | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $r -and (Test-Path "$HOME\_LOCAL_AI_SDK")) { $r = "$HOME\_LOCAL_AI_SDK" }
    return $r
}

function _Find-SdkPython {
    $p = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root '_ENGINES\ComfyUI\venv\Scripts\python.exe' } | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $p) { $p = (Get-Command python -ErrorAction SilentlyContinue).Source }
    return $p
}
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

function sts { python "$HOME\.local_sdk\ai_tools.py" sts }

function clr {
    $all = Get-CimInstance Win32_Process
    $all | Where-Object { $_.Name -eq 'aider.exe' -or ($_.Name -eq 'python.exe' -and $_.CommandLine -match '(aider|local_sdk|orchestra|agent)' -and $_.CommandLine -notmatch '((?:mix_)?router\.py|8080)') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -EA 0 }
    Start-Sleep -Milliseconds 250
    $all = Get-CimInstance Win32_Process

    $liveRouter = (Get-NetTCPConnection -LocalPort 8080 -State Listen -EA 0 | Select-Object -First 1).OwningProcess
    $liveSet = New-Object 'System.Collections.Generic.HashSet[int]'
    if ($liveRouter) {
        $null = $liveSet.Add([int]$liveRouter)
        $all | Where-Object { [int]$_.ParentProcessId -eq [int]$liveRouter -and $_.Name -in @('llama-swap.exe','llama-server.exe','ollama.exe','python.exe') } | ForEach-Object { $null = $liveSet.Add([int]$_.ProcessId) }
    }

    $orphans = $all | Where-Object { ($_.Name -in @('llama-swap.exe','llama-server.exe','llama-cli.exe','ollama.exe') -or ($_.Name -eq 'python.exe' -and $_.CommandLine -match '((?:mix_)?router\.py|llama|server|8080)')) -and -not $liveSet.Contains([int]$_.ProcessId) }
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
    Write-Host "  aider        : Launch local aider CLI from its venv" -ForegroundColor White`n    Write-Host "  qwen         : Launch local Qwen3.5-9B coding agent in top portrait window" -ForegroundColor White`n    Write-Host "  gemma        : Launch local Gemma4 agent (or visual_critique for URLs)" -ForegroundColor White`n    Write-Host "  refine       : Run multi-round Qwen <-> Gemma visual UI polish loop" -ForegroundColor White`n    Write-Host "  rta          : Run any command with live Disk/CPU/GPU FFT RTA & hourglass ETA" -ForegroundColor White
    Write-Host "  sts          : Check GPU VRAM, System RAM, active processes and port 8080" -ForegroundColor White
    Write-Host "  clr          : Close portrait-top agent, orphaned engines/routers and inactive windows" -ForegroundColor White
    Write-Host "  rst          : Full reset - stop everything, unload VRAM/RAM and close extra windows" -ForegroundColor White
    Write-Host "  sdk          : Jump to _LOCAL_AI_SDK" -ForegroundColor White
    Write-Host "  syncTools    : Mirror profile, AHK watcher and cross-platform scripts across C: and E:" -ForegroundColor White
    Write-Host "  mycmds       : Show this list`n" -ForegroundColor White
}

function _Find-LocalSdk {
    $r = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root '_LOCAL_AI_SDK' } | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $r -and (Test-Path "$HOME\_LOCAL_AI_SDK")) { $r = "$HOME\_LOCAL_AI_SDK" }
    return $r
}

function _Find-SdkPython {
    $p = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root '_ENGINES\ComfyUI\venv\Scripts\python.exe' } | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $p) { $p = (Get-Command python -ErrorAction SilentlyContinue).Source }
    return $p
}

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

    _Kill-PortAndApp 8091
    if ($true) {
        $pyExe  = (Get-Command (_Find-SdkPython) -EA 0).Source; if (-not $pyExe) { $pyExe = _Find-SdkPython }
        $sdkDir = _Find-LocalSdk
        $monPy  = Join-Path $sdkDir 'tools\engine_monitor.py'
        $monCmd = "`$Host.UI.RawUI.WindowTitle='Engine-Monitor'; chcp 65001 | Out-Null; [Console]::OutputEncoding=[Text.Encoding]::UTF8; & '$pyExe' '$monPy'"
        if (-not (Get-Process -Name 'AutoHotkey*' -EA 0)) {
            $ahk = Join-Path ([Environment]::GetFolderPath('Startup')) 'SnapPowerShellAgentTop.ahk'
            if (Test-Path $ahk) { Start-Process $ahk; Start-Sleep -Milliseconds 300 }
        }
                Start-Process -FilePath $pyExe -WorkingDirectory $sdkDir -ArgumentList @($monPy, '--port', '8091') -WindowStyle Hidden
    }
}

function qwen {
    param([Parameter(ValueFromRemainingArguments=$true)][string[]]$PromptArgs)
    $sdkRoot = _Find-LocalSdk
    $pyExe   = _Find-SdkPython
    if (-not $sdkRoot) { throw 'Could not find _LOCAL_AI_SDK on any drive.' }
    if (-not $pyExe)   { throw 'Could not find Python executable.' }

    Start-Router

    $workDir = (Get-Location).Path
    $promptTxt = ($PromptArgs -join ' ')
    _Kill-PortAndApp 8092
    $agArgs = @('-m', 'local_sdk', 'agent', '--gui', '-m', 'qwen4', '--port', '8092')
    if (-not [string]::IsNullOrWhiteSpace($promptTxt)) { $agArgs += $promptTxt }
    Start-Process -FilePath $pyExe -WorkingDirectory $workDir -ArgumentList $agArgs -WindowStyle Hidden
}

function gemma {
    param([Parameter(ValueFromRemainingArguments=$true)][string[]]$PromptArgs)
    $sdkRoot = _Find-LocalSdk
    $pyExe   = _Find-SdkPython
    if (-not $sdkRoot) { throw 'Could not find _LOCAL_AI_SDK on any drive.' }
    if (-not $pyExe)   { throw 'Could not find Python executable.' }

    $argStr = ($PromptArgs -join ' ')
    if ($argStr -match '^https?://') {
        & $pyExe (Join-Path $sdkRoot 'toolsisual_critique.py') $argStr --viewport both
        return
    }

    Start-Router

    $workDir = (Get-Location).Path
    _Kill-PortAndApp 8092
    $agArgs = @('-m', 'local_sdk', 'agent', '--gui', '-m', 'gemma4', '--port', '8092')
    if (-not [string]::IsNullOrWhiteSpace($argStr)) { $agArgs += $argStr }
    Start-Process -FilePath $pyExe -WorkingDirectory $workDir -ArgumentList $agArgs -WindowStyle Hidden
}

function refine {
    param([Parameter(ValueFromRemainingArguments=$true)][string[]]$RefineArgs)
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
    $url = if ($RefineArgs -and $RefineArgs[0] -match '^https?://') { $RefineArgs[0] } else { 'http://127.0.0.1:8090' }
    $goal = if ($RefineArgs -and $RefineArgs[0] -match '^https?://') { ($RefineArgs | Select-Object -Skip 1) -join ' ' } else { $RefineArgs -join ' ' }
    $env:REFINE_URL = $url
    $env:REFINE_GOAL = $goal
    $cmd = "`$Host.UI.RawUI.WindowTitle='Aider-Agent'; Set-Location '$workDir'; & '$pyExe' (Join-Path '$sdkRoot' 'tools\ui_refine.py') `$env:REFINE_URL `$env:REFINE_GOAL --workspace '$workDir' --rounds 2"
    _Kill-PortAndApp 8092; _Launch-PortraitWt -Title "Aider-Agent" -WorkDir $workDir -Command $cmd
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

function Next-MonitorBg {
    param([string]$Name)
    $sdk = _Find-LocalSdk; $py = _Find-SdkPython
    if ($Name) { & $py (Join-Path $sdk 'tools\bg_rotate.py') $Name } else { & $py (Join-Path $sdk 'tools\bg_rotate.py') }
}

function Add-MonitorBg {
    param([Parameter(Mandatory=$true)][string]$ImagePath)
    $sdk = _Find-LocalSdk
    $destDir = Join-Path $sdk 'assets\backgrounds'
    New-Item -ItemType Directory -Path $destDir -Force | Out-Null
    $item = Get-Item $ImagePath -ErrorAction Stop
    Copy-Item $item.FullName -Destination (Join-Path $destDir $item.Name) -Force
    Next-MonitorBg -Name $item.Name
}

function vcheck {
    $r = (Get-PSDrive -PSProvider FileSystem | Where-Object { $_.Root -match '^[A-Z]:\\$' }).Root |
        ForEach-Object { Join-Path $_ '_LOCAL_AI_SDK' } | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $r) { throw "_LOCAL_AI_SDK not found." }
    New-Item -ItemType Directory -Force -Path "$r\tmp" | Out-Null
    $env:PYTHONPATH = $r
    $py = _Find-SdkPython
    Start-Router
    $p = Start-Process -FilePath $py -ArgumentList @('-m', 'local_sdk', 'ui', '--host', '127.0.0.1', '--port', '8090', '--no-browser') -PassThru -WindowStyle Hidden
    Start-Sleep -Seconds 2
    try {
        & $py "$r\tools\visual_critique.py" 'http://127.0.0.1:8090' --viewport both 2>&1 |
            Tee-Object -FilePath "$r\tmp\visual_inspection_report.md"
    } finally {
        if ($p -and -not $p.HasExited) { Stop-Process -Id $p.Id -Force -EA 0 }
    }
}

function aider {
    param([Parameter(ValueFromRemainingArguments=$true)][string[]]$PromptArgs)
    if ($PromptArgs -contains '--raw') {
        $rawArgs = $PromptArgs | Where-Object { $_ -ne '--raw' }
        $venvPy = @("E:\_TOOLS\aider\venv\Scripts\python.exe", "C:\_TOOLS\aider\venv\Scripts\python.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
        if (-not $venvPy) { $venvPy = _Find-SdkPython }
        & $venvPy -m aider @rawArgs
        return
    }
    $clean = @()
    for ($i = 0; $i -lt $PromptArgs.Count; $i++) {
        if ($PromptArgs[$i] -in @('--message', '-m')) { $i++; if ($i -lt $PromptArgs.Count) { $clean += $PromptArgs[$i] } }
        elseif ($PromptArgs[$i] -notmatch '^--yes') { $clean += $PromptArgs[$i] }
    }
    qwen @clean
}
function ruff { python -m ruff @args }
function pytest { python -m pytest @args }

function Sync-Extensions {

    param([switch]$MirrorDelete)
    $flag = if ($MirrorDelete) { '/MIR' } else { '/E', '/XO' }
    $roots = Get-PSDrive -PSProvider FileSystem | Where-Object { $_.Root -match '^[C-Z]:\\$' }
    $overrides = @{
        'deal-scraper'      = @{ Sub = 'deal-scraper\extension'; Rel = 'deal-scraper\extension' }
        'steam-deals-radar' = @{ Sub = 'steam-deals-radar\ext'; Rel = 'steam-deals-radar\ext' }
        'pokemarket_ext'    = @{ Sub = 'pokemarket_ext'; Rel = '_LOCAL_AI_SDK\tools\pokemarket_ext' }
    }
    $names = @($overrides.Keys)
    @("$env:USERPROFILE\brave-extensions") + ($roots | ForEach-Object { "$($_.Root)_LOCAL_AI_SDK\extensions" }) |
        Where-Object { Test-Path $_ } | ForEach-Object { Get-ChildItem $_ -Directory -ErrorAction SilentlyContinue } |
        ForEach-Object { if ($names -notcontains $_.Name) { $names += $_.Name } }
    $map = $names | ForEach-Object {
        if ($overrides.ContainsKey($_)) { @{ Name = $_; Sub = $overrides[$_].Sub; Rel = $overrides[$_].Rel } }
        else { @{ Name = $_; Sub = $_; Rel = "_LOCAL_AI_SDK\extensions\$_" } }
    }
    foreach ($m in $map) {
        $paths = @("$env:USERPROFILE\brave-extensions\$($m.Sub)")
        $roots | ForEach-Object {
            $paths += Join-Path $_.Root $m.Rel
            if ($_.Name -ne 'C') {
                if (Test-Path (Join-Path $_.Root '_LOCAL_AI_SDK')) { $paths += "$($_.Root)_LOCAL_AI_SDK\extensions\$($m.Sub)" }
                if (Test-Path (Join-Path $_.Root 'brave-extensions')) { $paths += "$($_.Root)brave-extensions\$($m.Sub)" }
            }
        }
        $existing = $paths | Select-Object -Unique | Where-Object { Test-Path $_ }
        if ($existing.Count -lt 2) { Write-Host "Skipped $($m.Name) (only 1 location mounted)" -ForegroundColor DarkGray; continue }
        $src = $existing | Sort-Object { (Get-ChildItem $_ -Recurse -File | Sort-Object LastWriteTime -Desc | Select-Object -First 1).LastWriteTime } -Desc | Select-Object -First 1
        foreach ($d in $existing) {
            if ($d -ne $src) { robocopy $src $d @flag /NFL /NDL /NJH /NJS | Out-Null }
        }
        Write-Host "Synced $($m.Name) from $src" -ForegroundColor Green
    }
    Sync-BraveExtensions

}

function Find-LocalSdk {
    $rList = if ($IsWindows -or $PSVersionTable.PSVersion.Major -lt 6) {
        (Get-PSDrive -PSProvider FileSystem).Root
    } else { @($HOME, '/opt', '/srv', '/mnt', '/media', '/Volumes') | Where-Object { Test-Path $_ } }
    foreach ($r in $rList) {
        $cand = Join-Path $r '_LOCAL_AI_SDK'
        if (Test-Path $cand) { return $cand }
    }
}

function Get-SdkPython {
    param([string]$SdkRoot = (Find-LocalSdk))
    $rels = if ($IsLinux -or $IsMacOS) { @('.venv/bin/python', 'venv/bin/python') } else { @('.venv\Scripts\python.exe', 'venv\Scripts\python.exe') }
    foreach ($rel in $rels) {
        $p = Join-Path $SdkRoot $rel
        if (Test-Path $p) { return $p }
    }
    $cmd = Get-Command python, python3 -ErrorAction SilentlyContinue | Where-Object Source -notlike '*WindowsApps*' | Select-Object -First 1
    if ($cmd) { return $cmd.Source }
}

function Add-LocalModel {
    param([Parameter(Mandatory)][string]$Name, [string]$Aliases = "", [string]$Tags = "chat", [switch]$Reasoning)
    $sdk = Find-LocalSdk; $py = Get-SdkPython -SdkRoot $sdk
    $argsList = @('-m', 'local_sdk', 'add-model', $Name, '--tags', $Tags)
    if ($Aliases) { $argsList += @('--aliases', $Aliases) }
    if ($Reasoning) { $argsList += '--reasoning' }
    Push-Location $sdk; try { & $py @argsList } finally { Pop-Location }
}

function Invoke-SdkNode {
    param([Parameter(Mandatory)][string]$Target, [string]$Command = "python3 ~/.local_sdk/ai_tools.py sts")
    if (Get-Command ssh -ErrorAction SilentlyContinue) { ssh $Target $Command }
    else { Write-Warning "OpenSSH client not found on this host." }
}

function Sync-BraveExtensions {
  $src = Join-Path $HOME "brave-extensions"
  if (-not (Test-Path $src)) { return }
  Get-PSDrive -PSProvider FileSystem | ForEach-Object {
    Join-Path $_.Root "_BACKUPS"
  } | Where-Object { Test-Path $_ } | ForEach-Object {
    $dst = Join-Path $_ "brave-extensions"
    robocopy $src $dst /MIR /R:1 /W:1 /NFL /NDL /NJH /NJS | Out-Null
    Write-Host "Mirrored brave-extensions -> $dst" -ForegroundColor Green
  }
}
