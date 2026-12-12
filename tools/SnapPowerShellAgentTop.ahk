#Requires AutoHotkey v2.0
#SingleInstance Ignore

DllCall("SetThreadDpiAwarenessContext", "Ptr", -3, "Ptr") ; Per-Monitor DPI Aware v2

global SnappedAgentHwnds := Map()
global SnappedEngineHwnds := Map()

GetPortraitWorkArea(&Left, &Top, &Width, &Height) {
    Loop MonitorGetCount() {
        MonitorGetWorkArea(A_Index, &L, &T, &R, &B)
        W := R - L, H := B - T
        if (H > W) {
            Left := L, Top := T, Width := W, Height := H
            return true
        }
    }
    return false
}

MoveWindowFlush(hwnd, targetX, targetY, targetW, targetH) {
    try {
        if !hwnd || !WinExist("ahk_id " hwnd)
            return false
        WinRestore("ahk_id " hwnd)
        WinMove(targetX + 20, targetY + 20, targetW - 40, targetH - 40, "ahk_id " hwnd)
        Sleep(80)
        WinMove(targetX, targetY, targetW, targetH, "ahk_id " hwnd)
        Sleep(40)

        WinGetPos(&winX, &winY, &winW, &winH, "ahk_id " hwnd)
        rect := Buffer(16, 0)
        if (DllCall("dwmapi\DwmGetWindowAttribute", "Ptr", hwnd, "UInt", 9, "Ptr", rect, "UInt", 16) = 0) {
            fL := NumGet(rect, 0, "Int"), fT := NumGet(rect, 4, "Int")
            fR := NumGet(rect, 8, "Int"), fB := NumGet(rect, 12, "Int")
            WinMove(targetX - (fL - winX), targetY - (fT - winY), targetW + (fL - winX) + ((winX + winW) - fR), targetH + (fT - winY) + ((winY + winH) - fB), "ahk_id " hwnd)
        }
        return true
    } catch {
        return false
    }
}

SetTimer(TilePortraitWindows, 600)

TilePortraitWindows() {
    global SnappedAgentHwnds, SnappedEngineHwnds

    if !GetPortraitWorkArea(&Left, &Top, &Width, &Height)
        return

    halfH := Height // 2

    for hwnd in WinGetList() {
        proc := ""
        try proc := WinGetProcessName("ahk_id " hwnd)
        if !(proc ~= "i)^(WindowsTerminal|pwsh|powershell|conhost)\.exe$")
            continue
        title := ""
        try title := WinGetTitle("ahk_id " hwnd)
        if (!title)
            continue

        ; 1. Snap new Aider-Agent window to TOP HALF and close any older Aider-Agent window
        if (title ~= "i)Aider-Agent" && !SnappedAgentHwnds.Has(hwnd)) {
            for oldHwnd, _ in SnappedAgentHwnds {
                try if (oldHwnd != hwnd && WinExist("ahk_id " oldHwnd))
                    WinClose("ahk_id " oldHwnd)
            }
            SnappedAgentHwnds := Map()
            if MoveWindowFlush(hwnd, Left, Top, Width, halfH)
                SnappedAgentHwnds[hwnd] := true
        }

        ; 2. Snap new Engine-Monitor window to BOTTOM HALF and close any older Engine-Monitor window
        if (title ~= "i)(Engine-Monitor|llama-server)" && !SnappedEngineHwnds.Has(hwnd)) {
            for oldHwnd, _ in SnappedEngineHwnds {
                try if (oldHwnd != hwnd && WinExist("ahk_id " oldHwnd))
                    WinClose("ahk_id " oldHwnd)
            }
            SnappedEngineHwnds := Map()
            if MoveWindowFlush(hwnd, Left, Top + halfH, Width, Height - halfH)
                SnappedEngineHwnds[hwnd] := true
        }
    }

    for hwnd, _ in SnappedAgentHwnds.Clone() {
        if !WinExist("ahk_id " hwnd)
            SnappedAgentHwnds.Delete(hwnd)
    }
    for hwnd, _ in SnappedEngineHwnds.Clone() {
        if !WinExist("ahk_id " hwnd)
            SnappedEngineHwnds.Delete(hwnd)
    }
}

#HotIf WinActive("Aider-Agent") && (WinActive("ahk_exe conhost.exe") || WinActive("ahk_exe WindowsTerminal.exe") || WinActive("ahk_exe powershell.exe") || WinActive("ahk_exe pwsh.exe"))
global HasConsoleSelection := false

^a:: {
    global HasConsoleSelection
    Send("!{Space}")
    Sleep(40)
    Send("es")
    HasConsoleSelection := true
}

~LButton Up:: {
    global HasConsoleSelection
    HasConsoleSelection := true
}

^c:: {
    global HasConsoleSelection
    if (HasConsoleSelection) {
        Send("{Enter}")
        HasConsoleSelection := false
    } else {
        Send("^c")
    }
}
#HotIf



