; voice.ahk — Hold to record, release to transcribe, inject into active window
; Requires: AutoHotkey v2  (https://www.autohotkey.com/)
; talks to stt_server.py over http://127.0.0.1:8765

#Requires AutoHotkey v2.0
#SingleInstance Force

; ── Config ────────────────────────────────────────────────────────────────────
STT_SERVER_SCRIPT := A_ScriptDir "\stt_server.py"
HOTKEY_HOLD       := "RControl"
PYTHON_EXE        := "python"  ; Adjust if python is not in PATH
BASE_URL          := "http://127.0.0.1:8765"

; ── State ─────────────────────────────────────────────────────────────────────
global recording  := false
global serverReady := false
global sttPID     := 0
global overlayGui := ""

; ── HTTP helpers ──────────────────────────────────────────────────────────────
HttpReq(method, path, receiveMs := 35000) {
    try {
        req := ComObject("WinHttp.WinHttpRequest.5.1")
        req.Open(method, BASE_URL path, false)
        req.SetTimeouts(2000, 2000, 5000, receiveMs)
        req.Send()
        return {status: req.Status, body: req.ResponseText}
    } catch {
        return {status: -1, body: ""}
    }
}

Health() {
    r := HttpReq("GET", "/health", 2000)
    return (r.status = 200) ? r.body : ""
}

EnsureServerRunning() {
    global sttPID
    if !ProcessExist(sttPID) {
        try {
            Run(PYTHON_EXE " `"" STT_SERVER_SCRIPT "`"",, "Hide", &sttPID)
        } catch {
            return false
        }
    }
    return true
}

WaitForReady(maxMs) {
    deadline := A_TickCount + maxMs
    loop {
        h := Health()
        if (h = "ok")
            return true
        if InStr(h, "[STT ERROR]")
            return false
        if !ProcessExist(sttPID)
            return false
        if (A_TickCount > deadline)
            return false
        Sleep(500)
    }
}

RestartServer() {
    global sttPID
    if ProcessExist(sttPID) {
        try ProcessClose(sttPID)
        Sleep(500)
    }
    sttPID := 0
    return EnsureServerRunning()
}

; ── Startup: launch server and wait for model ─────────────────────────────────
global lastStartupMsg := ""
ShowOverlay("Starting STT...")
lastStartupMsg := "starting"

if EnsureServerRunning() {
    deadline := A_TickCount + 300000
    loop {
        h := Health()
        if (h = "ok") {
            serverReady := true
            break
        }
        if InStr(h, "[STT ERROR]") {
            ShowOverlay("❌ STT model error", 4000)
            break
        }
        if (h = "") {
            if !ProcessExist(sttPID) {
                ShowOverlay("❌ STT exited (see stt_server.log)", 4000)
                break
            }
            if (lastStartupMsg != "starting") {
                lastStartupMsg := "starting"
                ShowOverlay("Starting STT...")
            }
        } else {
            if (lastStartupMsg != "loading") {
                lastStartupMsg := "loading"
                ShowOverlay("Loading model...")
            }
        }
        if (A_TickCount > deadline) {
            ShowOverlay("❌ STT startup timeout", 4000)
            break
        }
        Sleep(500)
    }
} else {
    ShowOverlay("❌ Could not launch python", 4000)
}

if serverReady {
    m := HttpReq("GET", "/model", 2000)
    ShowOverlay(m.body = "cpu" ? "✅ Voice ready (CPU)" : "✅ Voice ready (GPU)", 1500)
}

; ── Hotkey: hold to record, release to transcribe ─────────────────────────────
; "~" pass-through: the physical keypress also reaches other apps, so Discord
; push-to-mute (and normal Ctrl usage) still works while recording.
HotKey("~" HOTKEY_HOLD, StartRecording)
HotKey("~" HOTKEY_HOLD " up", StopAndTranscribe)

; Ctrl+Alt+S: live swap between GPU (turbo) and CPU (small) models
HotKey("^!s", ToggleModel)

StartRecording(thisKey) {
    global recording, serverReady

    if recording
        return

    if !serverReady {
        ShowOverlay("⏳ STT not ready...")
        if !EnsureServerRunning() || !WaitForReady(120000) {
            ShowOverlay("❌ STT unavailable", 2000)
            return
        }
        serverReady := true
    }

    r := HttpReq("POST", "/start", 3000)
    if (r.status != 200 || InStr(r.body, "[STT ERROR]")) {
        ; Server died or mic failed — restart once and retry
        ShowOverlay("⏳ Restarting STT...")
        if !RestartServer() || !WaitForReady(120000) {
            serverReady := false
            ShowOverlay("❌ STT unavailable", 2000)
            return
        }
        r := HttpReq("POST", "/start", 3000)
        if (r.status != 200 || InStr(r.body, "[STT ERROR]")) {
            ShowOverlay("❌ " (r.body != "" ? r.body : "STT unavailable"), 2500)
            return
        }
    }

    recording := true
    ShowOverlay("🎙 Listening...")
}

StopAndTranscribe(thisKey) {
    global recording

    if !recording
        return

    recording := false
    ShowOverlay("⏳ Transcribing...")

    r := HttpReq("POST", "/stop", 60000)
    HideOverlay()

    if (r.status = 200 && r.body != "" && !InStr(r.body, "[STT ERROR]")) {
        PasteText(r.body)
    } else {
        ShowOverlay("❌ No text", 1500)
    }
}

; ── Model toggle (GPU <-> CPU) ────────────────────────────────────────────────
ToggleModel(thisKey) {
    ShowOverlay("⏳ Switching voice model...")
    r := HttpReq("POST", "/model/toggle", 30000)
    if (r.status = 200 && r.body = "gpu")
        ShowOverlay("🎙 Voice: GPU (turbo)", 1800)
    else if (r.status = 200 && r.body = "cpu")
        ShowOverlay("🔈 Voice: CPU (small)", 1800)
    else if (r.status = 200)
        ShowOverlay("⚠ " r.body, 2000)
    else
        ShowOverlay("❌ STT server offline", 2000)
}

; ── Clipboard injection ───────────────────────────────────────────────────────
PasteText(text) {
    text := Trim(text)
    text := StrReplace(text, "`r", " ")
    text := StrReplace(text, "`n", " ")

    saved := ClipboardAll()
    try {
        A_Clipboard := ""
        A_Clipboard := text
        if !ClipWait(1)
            throw Error("clipboard failed")
        Send "^v"
        SetTimer(RestoreClipboard.Bind(saved), -750)
    } catch {
        SendText(text)
    }
}

RestoreClipboard(data) {
    try {
        A_Clipboard := ""
        A_Clipboard := data
    }
}

; ── Lifecycle ─────────────────────────────────────────────────────────────────
OnExit(ExitFunc)

ExitFunc(ExitReason, ExitCode) {
    global sttPID
    if (sttPID != 0) {
        try HttpReq("POST", "/shutdown", 2000)
        Sleep(600)
        if ProcessExist(sttPID)
            try ProcessClose(sttPID)
    }
}

; ── Overlay ───────────────────────────────────────────────────────────────────
ShowOverlay(text, autoHideMs := 0) {
    global overlayGui

    if overlayGui
        overlayGui.Destroy()

    overlayGui := Gui("+AlwaysOnTop -Caption +ToolWindow")
    overlayGui.SetFont("s11 bold", "Segoe UI")
    overlayGui.BackColor := "1a1a2e"
    overlayGui.Add("Text", "cWhite w180 Center", text)
    overlayGui.Show("NoActivate x" (A_ScreenWidth - 220) " y40")

    if autoHideMs > 0
        SetTimer(() => HideOverlay(), -autoHideMs)
}

HideOverlay() {
    global overlayGui
    if overlayGui {
        overlayGui.Destroy()
        overlayGui := ""
    }
}
