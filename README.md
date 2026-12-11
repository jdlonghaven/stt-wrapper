# stt-wrapper

Hold-to-talk speech-to-text for Windows. Hold **Right Ctrl**, speak, release — your words are
transcribed locally and pasted into whatever app has focus. Two profiles, swapped live with
`Ctrl+Alt+S`: **large-v3-turbo** on your GPU for speed, or **small.en** on CPU when you want
silence or battery. Both are Whisper models, run locally by
[faster-whisper](https://github.com/SYSTRAN/faster-whisper) — no cloud, no API keys, no telemetry.

![Hold-to-talk in action](sttdemo.gif)

- **Client:** a tiny [AutoHotkey v2](https://www.autohotkey.com/) script (`voice.ahk`)
- **Server:** a local Python daemon (`stt_server.py`) that loads a Whisper model, records from
  your microphone, and transcribes
- **Idle unload:** the model frees VRAM/RAM after a configurable idle period and reloads on
  demand (~4 s)

## Requirements

- Windows 10/11
- [AutoHotkey v2](https://www.autohotkey.com/download/)
- Python 3.10+ (from [python.org](https://www.python.org/downloads/) or `winget install Python.Python.3.12`)
- Optional: an NVIDIA GPU with a recent driver for the `gpu` profile (CUDA via pip wheels —
  no CUDA Toolkit install needed)

## Install

```powershell
# from the repo folder
.\install.ps1
```

The script asks whether you have an NVIDIA GPU — answering no presets `profile = cpu` in
`config.ini` and skips the ~2 GB of CUDA wheels — then creates a `.venv`, installs
`requirements.txt`, lists the microphones it finds and lets you pick one (or keep the system
default), creates a **Hold to Talk** shortcut on your desktop, and (optionally) adds it to
Startup so voice is ready at login.

Then point the client at the venv: open `voice.ahk` and set

```ahk
PYTHON_EXE := "C:\full\path\to\.venv\Scripts\python.exe"
```

(or leave it as `python` if you installed the requirements into a global Python). Finally,
double-click the **Hold to Talk** desktop shortcut (or `voice.ahk` itself) to run it. The first
transcription downloads the model weights
(~1.6 GB for `large-v3-turbo`) and caches them under `%USERPROFILE%\.cache\huggingface`.

## Usage

| Action | Result |
| --- | --- |
| Hold **Right Ctrl** and speak | Recording (overlay shows status) |
| Release **Right Ctrl** | Transcription is pasted at the cursor |
| **Ctrl+Alt+S** | Swap between GPU and CPU model profiles |

The Right Ctrl hotkey is a *pass-through* hotkey (`~`): the physical key still reaches other
apps, so Discord/Steam push-to-talk and normal Ctrl usage keep working while you record.
Transcribed text is injected via the clipboard (your previous clipboard is restored ~0.75 s
later); if that fails it falls back to typed input.

## Configuration (`config.ini`)

| Section / key | Meaning | Default |
| --- | --- | --- |
| `[hotkey] key` | Hold-to-talk key (AHK key name) | `RControl` |
| `[hotkey] passthrough` | Let the key reach other apps too | `true` |
| `[audio] device` | Microphone device name, or `default` to follow the system default input (the installer lists your mics) | `default` |
| `[model] profile` | `gpu` or `cpu` — active profile at startup | `gpu` |
| `[model] idle_unload_min` | Minutes idle before the model unloads; `0` disables | `30` |
| `[model:<profile>] size` | Model size, e.g. `large-v3-turbo`, `small.en` | per profile |
| `[model:<profile>] language` | Force a language (`en`, `de`, …) or leave for auto | `en` |
| `[model:<profile>] beam_size` | Beam size (1 = fastest) | `1` |
| `[model:<profile>] device` | `cuda` or `cpu` | per profile |
| `[model:<profile>] compute_type` | e.g. `int8_float16`, `int8` | per profile |
| `[server] port` | Local HTTP port for the daemon | `8765` |
| `[tuning] pre_roll` | Seconds of audio kept before the hotkey press | `0.3` |
| `[tuning] silence_hang` | Seconds of silence that ends a recording | `1.5` |
| `[tuning] max_duration` | Hard cap on recording length (seconds) | `120` |
| `[tuning] min_speech` | Minimum voiced duration to count as speech | `0.3` |
| `[tuning] noise_mult` | Noise-floor multiplier for speech detection | `2.0` |

## How it works

1. `voice.ahk` starts `stt_server.py` (hidden window) if it isn't already running, then waits
   for `/health`.
2. Holding the hotkey POSTs `/start`; the daemon opens the microphone and buffers audio
   (including a short pre-roll).
3. Releasing POSTs `/stop`; the daemon runs VAD + faster-whisper and returns the text, which
   the client pastes at the cursor.
4. After `idle_unload_min` minutes without requests the model is unloaded; the next request
   reloads it (a few seconds). `Ctrl+Alt+S` calls `/model/toggle` to swap profiles and swaps
   the loaded model in place.

## Troubleshooting

- **"Could not launch python"** — `PYTHON_EXE` in `voice.ahk` doesn't point at a Python that
  has the requirements installed. Point it at `.venv\Scripts\python.exe`.
- **Wrong / no microphone** — run `python list_mics.py` to see device names (`*` marks the
  system default) and put the exact name in `[audio] device`; `default` follows whatever
  Windows uses as its default input. If the mic fails to open, the daemon logs the full device
  list to `stt_server.log`.
- **`Library cublas64_12.dll is not found`** — you have CUDA 12.9+ wheels; re-run
  `pip install -r requirements.txt` (the 12.8 pin in `requirements.txt` avoids this).
- **First use is slow** — the model downloads on first run; afterwards it's cached.
- **Server logs** — the daemon writes to `stt_server.log` next to the script (gitignored).

## License

MIT — see [LICENSE](LICENSE). Third-party components and their licenses are listed in
[THIRD-PARTY-LICENSES.md](THIRD-PARTY-LICENSES.md).