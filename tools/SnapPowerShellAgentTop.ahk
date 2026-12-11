#Requires AutoHotkey v2.0
#SingleInstance Force

global SeenAgentPIDs := Map()
global SeenBackendPIDs := Map()

GetPortraitWorkArea(&Left, &Top, &Width, &Height) {
    Loop MonitorGetCount() {
        MonitorGetWorkArea(A_Index, &L, &T, &R, &B)
        W := R - L
        H := B - T
        if (H > W) {
            Left := L
            Top := T
            Width := W
            Height := H
            return true
        }
    }
    return false
}

; Adjust coordinates for Windows 10/11 invisible DWM resize borders so windows fill edge-to-edge
MoveWindowFlush(hwnd, targetX, targetY, targetW, targetH) {
    if !hwnd || !WinExist("ahk_id " hwnd)
        return false

    WinRestore("ahk_id " hwnd)
    ; Initial move onto the target monitor so DPI scaling matches before measuring DWM borders
    WinMove(targetX, targetY, targetW, targetH, "ahk_id " hwnd)

    WinGetPos(&winX, &winY, &winW, &winH, "ahk_id " hwnd)
    rect := Buffer(16, 0)
    ; DWMWA_EXTENDED_FRAME_BOUNDS = 9
    if (DllCall("dwmapi\DwmGetWindowAttribute", "Ptr", hwnd, "UInt", 9, "Ptr", rect, "UInt", 16) = 0) {
        frameL := NumGet(rect, 0, "Int")
        frameT := NumGet(rect, 4, "Int")
        frameR := NumGet(rect, 8, "Int")
        frameB := NumGet(rect, 12, "Int")

        offsetL := frameL - winX
        offsetT := frameT - winY
        offsetR := (winX + winW) - frameR
        offsetB := (winY + winH) - frameB

        WinMove(
            targetX - offsetL,
            targetY - offsetT,
            targetW + offsetL + offsetR,
            targetH + offsetT + offsetB,
            "ahk_id " hwnd
        )
    }
    return true
}

MoveWindowToPortraitHalf(hwnd, half) {
    if !GetPortraitWorkArea(&Left, &Top, &Width, &Height)
        return false

    halfH := Height // 2
    if (half = "top") {
        return MoveWindowFlush(hwnd, Left, Top, Width, halfH)
    } else {
        return MoveWindowFlush(hwnd, Left, Top + halfH, Width, Height - halfH)
    }
}

; Walk up the process tree from a child PID to find the exact terminal window (HWND) that owns it
GetOwnerTerminalHwnd(childPid) {
    try {
        wmi := ComObjGet("winmgmts:")
        procMap := Map()
        for item in wmi.ExecQuery("SELECT ProcessId, ParentProcessId, Name FROM Win32_Process") {
            procMap[Integer(item.ProcessId)] := {
                ppid: Integer(item.ParentProcessId),
                name: item.Name
            }
        }

        curr := Integer(childPid)
        visited := Map()
        while (curr > 0 && procMap.Has(curr) && !visited.Has(curr)) {
            visited[curr] := true
            pName := procMap[curr].name

            ; If hosted inside Windows Terminal, find the active WindowsTerminal.exe window
            if (pName = "WindowsTerminal.exe") {
                for hwnd in WinGetList("ahk_pid " curr) {
                    return hwnd
                }
                ; Windows Terminal sometimes delegates tabs to a single primary UI process
                wtHwnd := WinExist("ahk_exe WindowsTerminal.exe")
                if (wtHwnd)
                    return wtHwnd
            }

            ; Direct console host (powershell.exe or pwsh.exe)
            if (pName = "powershell.exe" || pName = "pwsh.exe") {
                for hwnd in WinGetList("ahk_pid " curr) {
                    return hwnd
                }
            }

            curr := procMap[curr].ppid
        }
    }
    return 0
}

; Find the purple backend PowerShell window strictly by backend PID or backend title
FindBackendWindow(backendPid := 0) {
    if (backendPid) {
        hwnd := GetOwnerTerminalHwnd(backendPid)
        if (hwnd)
            return hwnd
    }

    for hwnd in WinGetList() {
        proc := WinGetProcessName("ahk_id " hwnd)
        if (proc = "powershell.exe" || proc = "WindowsTerminal.exe" || proc = "pwsh.exe") {
            title := WinGetTitle("ahk_id " hwnd)
            if (title ~= "i)(router|llama-server|8080|backend|Start-Router)") {
                return hwnd
            }
        }
    }
    return 0
}

SetTimer(WatchAgentAndBackend, 1000)

WatchAgentAndBackend() {
    global SeenAgentPIDs, SeenBackendPIDs
    currAgentPIDs := Map()
    currBackendPIDs := Map()
    newAgentPid := 0
    newBackendPid := 0

    ; 1. Detect foreground agent processes (aider.exe)
    for proc in ["aider.exe"] {
        pid := ProcessExist(proc)
        if (pid) {
            currAgentPIDs[pid] := true
            if !SeenAgentPIDs.Has(pid)
                newAgentPid := pid
        }
    }

    ; 2. Detect backend server processes (llama-server.exe, ollama.exe)
    for proc in ["llama-server.exe", "ollama.exe"] {
        pid := ProcessExist(proc)
        if (pid) {
            currBackendPIDs[pid] := true
            if !SeenBackendPIDs.Has(pid)
                newBackendPid := pid
        }
    }

    ; 3. Inspect python.exe command lines to separate foreground agent vs backend router
    try {
        wmi := ComObjGet("winmgmts:")
        for item in wmi.ExecQuery("SELECT ProcessId, CommandLine FROM Win32_Process WHERE Name = 'python.exe'") {
            pid := Integer(item.ProcessId)
            cmd := item.CommandLine
            if (cmd ~= "i)(router\.py|llama|server|8080)") {
                currBackendPIDs[pid] := true
                if !SeenBackendPIDs.Has(pid)
                    newBackendPid := pid
            } else if (cmd ~= "i)(aider|local_sdk|orchestra|agent)") {
                currAgentPIDs[pid] := true
                if !SeenAgentPIDs.Has(pid)
                    newAgentPid := pid
            }
        }
    }

    SeenAgentPIDs := currAgentPIDs
    SeenBackendPIDs := currBackendPIDs

    ; ONLY move the exact window that spawned the new agent/backend
    if (newAgentPid || newBackendPid) {
        Sleep(350)

        agentHwnd := newAgentPid ? GetOwnerTerminalHwnd(newAgentPid) : 0
        backendHwnd := FindBackendWindow(newBackendPid)

        if (agentHwnd && agentHwnd != backendHwnd) {
            MoveWindowToPortraitHalf(agentHwnd, "top")
        }

        if (backendHwnd) {
            MoveWindowToPortraitHalf(backendHwnd, "bottom")
        }
    }
}

; Manual backup hotkey (Right Alt): only moves the active terminal if it actually owns a running agent
RAlt:: {
    activeHwnd := WinExist("A")
    if !activeHwnd
        return
    proc := WinGetProcessName("ahk_id " activeHwnd)
    if (proc != "WindowsTerminal.exe" && proc != "powershell.exe" && proc != "pwsh.exe")
        return

    backendHwnd := FindBackendWindow()
    MoveWindowToPortraitHalf(activeHwnd, "top")
    if (backendHwnd && backendHwnd != activeHwnd) {
        MoveWindowToPortraitHalf(backendHwnd, "bottom")
    }
}

; --- Auto-close old engine & router instances/windows when a new session starts ---
global LastBackendPids := Map()
SetTimer(PruneOldBackends, 1500)

PruneOldBackends() {
    global LastBackendPids
    curr := Map()
    hasNew := false
    try {
        wmi := ComObjGet("winmgmts:")
        for item in wmi.ExecQuery("SELECT ProcessId, Name, CommandLine FROM Win32_Process WHERE Name = 'llama-server.exe' OR Name = 'ollama.exe' OR Name = 'python.exe'") {
            pid := Integer(item.ProcessId), n := StrLower(item.Name), c := item.CommandLine
            if (n = "llama-server.exe" || n = "ollama.exe" || (n = "python.exe" && (c ~= "i)(router\.py|llama|server|8080)"))) {
                curr[pid] := true
                if !LastBackendPids.Has(pid)
                    hasNew := true
            }
        }
    }
    if (hasNew && LastBackendPids.Count > 0) {
        for oldPid, _ in LastBackendPids {
            if !curr.Has(oldPid)
                continue
            hwnd := GetOwnerTerminalHwnd(oldPid)
            ProcessClose(oldPid)
            curr.Delete(oldPid)
            if (hwnd && (WinGetProcessName("ahk_id " hwnd) = "powershell.exe" || WinGetProcessName("ahk_id " hwnd) = "pwsh.exe"))
                WinClose("ahk_id " hwnd)
        }
    }
    LastBackendPids := curr
}
