"""
stt_server.py - Background HTTP daemon for voice-to-text.

Keeps a Whisper model resident and a microphone stream open, serving a tiny
localhost API used by voice.ahk:

    GET  /health    -> "ok" | "loading" | "[STT ERROR] ..."
    POST /start     -> begin capture (pre-roll included)
    POST /stop      -> end capture, transcribe, return text as response body
    POST /shutdown  -> graceful exit
"""

import os
import sys
import time
import gc
import threading
import tempfile
import configparser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import sounddevice as sd
import soundfile as sf

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(BASE_DIR, "stt_server.log")
CONFIG_FILE = os.path.join(BASE_DIR, "config.ini")

# ── Logging ───────────────────────────────────────────────────────────────────
_log_lock = threading.Lock()
log_fh = open(LOG_FILE, "a", buffering=1, encoding="utf-8")

def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, file=sys.stderr, flush=True)
    try:
        with _log_lock:
            log_fh.write(line + "\n")
    except Exception:
        pass

# ── Config (config.ini) ───────────────────────────────────────────────────────
DEFAULTS = {
    "hotkey": {"key": "RControl", "passthrough": "true"},
    "audio":  {"device": "default"},
    "model":  {"profile": "gpu", "idle_unload_min": "30"},
    "model:gpu": {"size": "large-v3-turbo", "language": "en", "beam_size": "1",
                  "device": "cuda", "compute_type": "int8_float16"},
    "model:cpu": {"size": "small.en", "language": "en", "beam_size": "1",
                  "device": "cpu", "compute_type": "int8"},
    "server": {"port": "8765"},
    "tuning": {"pre_roll": "0.3", "silence_hang": "1.5", "max_duration": "120",
               "min_speech": "0.3", "noise_mult": "2.0"},
}

def _load_config():
    cp = configparser.ConfigParser()
    if os.path.exists(CONFIG_FILE):
        try:
            cp.read(CONFIG_FILE, encoding="utf-8-sig")
        except Exception as e:
            log(f"[CONFIG] Failed to parse config.ini ({e}), using defaults")
            cp = configparser.ConfigParser()
    else:
        try:
            seed = configparser.ConfigParser()
            seed.read_dict(DEFAULTS)
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                seed.write(f)
            log("Created default config.ini")
            cp.read_dict(DEFAULTS)
        except Exception as e:
            log(f"[CONFIG] Could not write config.ini: {e}")
            cp.read_dict(DEFAULTS)
    for section, opts in DEFAULTS.items():
        if not cp.has_section(section):
            cp.add_section(section)
        for key, val in opts.items():
            if not cp.has_option(section, key):
                cp.set(section, key, val)
    return cp

CFG = _load_config()

def cnum(section, key, fallback, cast=float):
    try:
        return cast(CFG.get(section, key))
    except Exception:
        return fallback

PROFILE          = (CFG.get("model", "profile") or "gpu").strip().lower() or "gpu"
IDLE_UNLOAD_SECS = max(0.0, cnum("model", "idle_unload_min", 30)) * 60
if PROFILE not in ("gpu", "cpu"):
    log(f"[CONFIG] Unknown model profile '{PROFILE}', using 'gpu'")
    PROFILE = "gpu"

def profile_spec(name):
    """Read a [model:<name>] section into a plain dict."""
    def get(key, fallback):
        try:
            val = CFG.get(f"model:{name}", key).strip()
            return val or fallback
        except Exception:
            return fallback
    return {
        "name": name,
        "size": get("size", "large-v3-turbo" if name == "gpu" else "small.en"),
        "language": get("language", "en"),
        "beam_size": cnum(f"model:{name}", "beam_size", 1, int),
        "device": get("device", "cuda" if name == "gpu" else "cpu"),
        "compute_type": get("compute_type", "int8_float16" if name == "gpu" else "int8"),
    }

HOST = "127.0.0.1"
PORT = cnum("server", "port", 8765, int)

AUDIO_DEVICE = CFG.get("audio", "device").strip()

MAX_DURATION   = cnum("tuning", "max_duration", 30.0)
PRE_ROLL       = cnum("tuning", "pre_roll", 0.3)
SILENCE_HANG   = cnum("tuning", "silence_hang", 1.5)
MIN_SPEECH     = cnum("tuning", "min_speech", 0.3)
NOISE_MULT     = cnum("tuning", "noise_mult", 2.0)
MIN_RECORDING  = 1.5
RMS_FLOOR_MIN  = 0.0005

# ── Model ─────────────────────────────────────────────────────────────────────
model = None                # active WhisperModel or None
ACTIVE = None               # spec dict of the currently loaded model
model_status = "unloaded"   # loading | ready | unloaded | error
model_error = None
model_ready = threading.Event()
model_lock = threading.Lock()   # held during model swaps and inference
op_lock = threading.Lock()      # serializes load kicks and live swaps
op_seq = 0                      # bumped to invalidate in-flight loads
last_use = time.monotonic()
MAX_MODEL_WAIT = 60             # seconds a transcribe waits for a pending load

_DLL_DIRS = []  # keep add_dll_directory cookies alive; GC would undo the registration

def _add_nvidia_dll_dirs():
    """Expose pip-installed CUDA libraries (nvidia-*-cu12) to CTranslate2 on Windows.

    CTranslate2 loads CUDA via native LoadLibrary, which ignores
    os.add_dll_directory() and only honors the process PATH, so both are set.
    """
    if sys.platform != "win32":
        return
    try:
        import nvidia  # namespace package provided by the pip nvidia-* wheels
        for base in list(nvidia.__path__):
            for sub in os.listdir(base):
                bindir = os.path.join(base, sub, "bin")
                if os.path.isdir(bindir):
                    _DLL_DIRS.append(os.add_dll_directory(bindir))
                    os.environ["PATH"] = bindir + os.pathsep + os.environ.get("PATH", "")
    except ImportError:
        pass

def persist_profile(name):
    """Remember the active profile across restarts."""
    global PROFILE
    PROFILE = name
    try:
        CFG.set("model", "profile", name)
        tmp = CONFIG_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            CFG.write(f)
        os.replace(tmp, CONFIG_FILE)
    except Exception as e:
        log(f"[CONFIG] Could not persist profile '{name}': {e}")

def _load_whisper(spec):
    _add_nvidia_dll_dirs()
    log(f"Loading '{spec['size']}' (device={spec['device']}, compute={spec['compute_type']})...")
    from faster_whisper import WhisperModel
    m = WhisperModel(spec["size"], device=spec["device"], compute_type=spec["compute_type"])
    # Warm-up so the first real dictation doesn't pay one-off init costs. Kept
    # inside the load path so GPU problems surfacing on first use also trigger
    # the profile fallback below.
    warmup = np.zeros(16000 // 2, dtype=np.float32)
    list(m.transcribe(warmup, language=spec["language"] or None,
                      beam_size=1, vad_filter=False)[0])
    return m

def _load_with_fallback(spec):
    """Load spec; a GPU profile falls back to the cpu profile on any failure."""
    try:
        return _load_whisper(spec), spec
    except Exception as e:
        if spec["device"] == "cpu":
            raise
        log(f"[MODEL WARNING] {spec['name']} profile failed ({e}); falling back to cpu profile")
        fb = profile_spec("cpu")
        return _load_whisper(fb), fb

def ensure_model_async():
    """Start loading the configured profile in the background if nothing is loaded."""
    global op_seq, model_status
    if model is not None or model_status == "loading":
        return
    if not op_lock.acquire(blocking=False):
        return  # a swap or load kick is already in flight
    try:
        op_seq += 1
        my_seq = op_seq
        target = PROFILE
        model_status = "loading"
        model_ready.clear()
    finally:
        op_lock.release()
    threading.Thread(target=_load_in_background, args=(target, my_seq), daemon=True).start()

def _load_in_background(target, my_seq):
    global model, ACTIVE, model_status, model_error, last_use
    try:
        new_model, used = _load_with_fallback(profile_spec(target))
        with model_lock:
            if my_seq != op_seq:  # a swap/unload happened while loading; discard
                return
            model, ACTIVE = new_model, used
            model_status = "ready"
            last_use = time.monotonic()
            model_ready.set()
        log(f"Model ready ({used['name']}).")
    except Exception as e:
        with model_lock:
            if my_seq != op_seq:
                return
            model_status = "error"
            model_error = str(e)
        log(f"[MODEL ERROR] {e}")

def swap_model(target=None):
    """Switch gpu <-> cpu live. The old model keeps serving while the new loads."""
    global model, ACTIVE, model_status, model_error, op_seq, last_use
    if target not in ("gpu", "cpu"):
        current = ACTIVE["name"] if ACTIVE else PROFILE
        target = "cpu" if current == "gpu" else "gpu"
    if not op_lock.acquire(blocking=False):
        return "busy"
    try:
        op_seq += 1  # invalidate in-flight background loads
        new_model, used = _load_with_fallback(profile_spec(target))
        with model_lock:
            old = model
            model, ACTIVE = new_model, used
            model_status = "ready"
            model_error = None
            last_use = time.monotonic()
            model_ready.set()
        del old
        gc.collect()
        persist_profile(used["name"])
        log(f"Active profile: {used['name']}.")
        return used["name"]
    except Exception as e:
        if model is None:
            model_status = "error"
            model_error = str(e)
        log(f"[MODEL ERROR] swap to {target} failed: {e}")
        return f"[STT ERROR] {e}"
    finally:
        op_lock.release()

def unload_model(reason=""):
    global model, ACTIVE, model_status, op_seq
    with model_lock:
        if model is None:
            return False
        op_seq += 1
        model = None
        ACTIVE = None
        model_status = "unloaded"
        model_ready.clear()
    gc.collect()
    log("Model unloaded" + (f" ({reason})." if reason else "."))
    return True

def check_idle_unload():
    if (model is not None and ACTIVE and ACTIVE["device"] == "cuda"
            and IDLE_UNLOAD_SECS > 0
            and time.monotonic() - last_use > IDLE_UNLOAD_SECS):
        unload_model("idle")

# ── Audio device detection ────────────────────────────────────────────────────
DEVICE_IDX = None
ACTUAL_SAMPLE_RATE = 48000

def use_system_default():
    global DEVICE_IDX, ACTUAL_SAMPLE_RATE
    default_in = sd.default.device[0]
    if default_in is not None and default_in >= 0:
        DEVICE_IDX = default_in
        ACTUAL_SAMPLE_RATE = int(sd.query_devices(default_in)['default_samplerate'])

try:
    devices = sd.query_devices()
    hostapis = sd.query_hostapis()
    preferred_apis = ["Windows WASAPI", "Windows DirectSound", "MME", "Windows WDM-KS"]

    if AUDIO_DEVICE and AUDIO_DEVICE.lower() != "default":
        needle = AUDIO_DEVICE.lower()
        found_apis = []
        for i, dev in enumerate(devices):
            if needle in dev['name'].lower() and dev['max_input_channels'] > 0:
                found_apis.append((i, hostapis[dev['hostapi']]['name']))

        if found_apis:
            found_apis.sort(key=lambda x: preferred_apis.index(x[1]) if x[1] in preferred_apis else 99)
            DEVICE_IDX = found_apis[0][0]
            ACTUAL_SAMPLE_RATE = int(sd.query_devices(DEVICE_IDX)['default_samplerate'])
            log(f"Using '{devices[DEVICE_IDX]['name']}' (API: {found_apis[0][1]}) index {DEVICE_IDX} @ {ACTUAL_SAMPLE_RATE}Hz")
        else:
            log(f"Input device matching '{AUDIO_DEVICE}' not found, using system default.")
            use_system_default()
    else:
        log("Using system default input device.")
        use_system_default()
except Exception as e:
    log(f"[WARNING] Device detection failed: {e}")

def list_input_devices():
    names, seen = [], set()
    for dev in sd.query_devices():
        if dev['max_input_channels'] > 0 and dev['name'] not in seen:
            seen.add(dev['name'])
            names.append(dev['name'])
    return "\n".join(names)

# ── Capture state (persistent stream + pre-roll ring) ─────────────────────────
audio_lock = threading.Lock()
stream = None
preroll = np.empty((0, 2), dtype=np.float32)

recording = False
frames = []
rec_start = 0.0
floor = None
floor_samples = []
speech_seen = False
speech_time = 0.0
last_loud = 0.0

def audio_callback(indata, frame_count, time_info, status):
    global preroll, floor, speech_seen, speech_time, last_loud, recording
    if status:
        log(f"[AUDIO] status: {status}")

    chunk = indata.copy()
    rms = float(np.sqrt(np.mean(chunk.astype(np.float64) ** 2)))
    chunk_dur = chunk.shape[0] / ACTUAL_SAMPLE_RATE
    now = time.monotonic()

    with audio_lock:
        n_keep = int(PRE_ROLL * ACTUAL_SAMPLE_RATE)
        preroll = np.concatenate([preroll, chunk])[-n_keep:]

        if not recording:
            return

        frames.append(chunk)

        if floor is None:
            floor_samples.append(rms)
            if len(floor_samples) >= 3:
                floor = float(np.median(floor_samples))

        threshold = max(NOISE_MULT * floor, RMS_FLOOR_MIN) if floor is not None else RMS_FLOOR_MIN

        if rms > threshold:
            speech_time += chunk_dur
            if speech_time >= MIN_SPEECH:
                speech_seen = True
            last_loud = now
        elif speech_seen and now - last_loud > SILENCE_HANG and now - rec_start > MIN_RECORDING:
            log("Silence detected, auto-stopping capture.")
            recording = False

        if now - rec_start > MAX_DURATION:
            log("Max duration reached, stopping capture.")
            recording = False

def stream_is_alive():
    if stream is None:
        return False
    try:
        return bool(stream.active)
    except Exception:
        return False

# PortAudio/WASAPI only starts streams reliably on the MAIN thread,
# so HTTP handler threads never touch the stream directly. They set
# stream_request and the main loop performs the open.
stream_request = threading.Event()
stream_done = threading.Event()
stream_ok = False
shutdown_event = threading.Event()

def request_stream(timeout=15.0):
    global stream_ok
    if stream_is_alive():
        return True
    stream_done.clear()
    stream_request.set()
    if not stream_done.wait(timeout):
        return False
    return stream_ok

def ensure_stream():
    # Must only be called from the MAIN thread.
    global stream, stream_ok
    if stream_is_alive():
        stream_ok = True
        return True

    if stream is not None:
        try:
            stream.close()
        except Exception:
            pass
        stream = None

    last_err = None
    for attempt in range(3):
        try:
            stream = sd.InputStream(
                samplerate=ACTUAL_SAMPLE_RATE,
                channels=2,
                dtype="float32",
                blocksize=2400,
                callback=audio_callback,
                device=DEVICE_IDX,
            )
            stream.start()
            stream_ok = True
            log("Microphone stream open.")
            return True
        except Exception as e:
            last_err = e
            log(f"[AUDIO] Stream open attempt {attempt + 1}/3 failed: {e}")
            try:
                if stream is not None:
                    stream.close()
            except Exception:
                pass
            stream = None
            time.sleep(0.3)

    stream_ok = False
    log(f"[AUDIO] Failed to open stream after retries: {last_err}")
    log("[AUDIO] Available input devices:\n" + list_input_devices())
    return False

# ── Recording control ─────────────────────────────────────────────────────────
def start_recording():
    global recording, frames, floor, floor_samples, speech_seen, speech_time, rec_start, last_loud, last_use
    with audio_lock:
        if recording:
            return
        frames = [preroll.copy()] if len(preroll) else []
        floor = None
        floor_samples = []
        speech_seen = False
        speech_time = 0.0
        rec_start = time.monotonic()
        last_loud = rec_start
        recording = True
    last_use = time.monotonic()

def stop_and_transcribe():
    global recording
    with audio_lock:
        was_recording = recording
        recording = False
        data = np.concatenate(frames, axis=0) if frames else np.empty((0, 2), dtype=np.float32)
        frames.clear()

    if not was_recording and len(data) == 0:
        return ""
    if len(data) < int(0.2 * ACTUAL_SAMPLE_RATE):
        return ""

    audio = np.mean(data, axis=1).astype(np.float32)
    return transcribe(audio)

def transcribe(audio):
    global last_use
    ensure_model_async()
    if not model_ready.wait(MAX_MODEL_WAIT):
        if model_status == "error":
            return f"[STT ERROR] {model_error}"
        return "[STT ERROR] Model still loading; try again in a few seconds"
    with model_lock:
        if model is None:
            return "[STT ERROR] Model unavailable"
        spec = ACTIVE
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            tmp_path = f.name
        try:
            sf.write(tmp_path, audio, ACTUAL_SAMPLE_RATE)
            segments, _ = model.transcribe(
                tmp_path,
                beam_size=spec["beam_size"],
                language=spec["language"],
                vad_filter=False,
            )
            text = " ".join(seg.text.strip() for seg in segments)
            log(f"Transcribed {len(audio) / ACTUAL_SAMPLE_RATE:.1f}s of audio "
                f"[{spec['name']}]: '{text}'")
            last_use = time.monotonic()
            return text.strip()
        except Exception as e:
            if "out of memory" in str(e).lower():
                log("[WARNING] GPU out of memory. Press Ctrl+Alt+S to switch to the "
                    "CPU profile, or free VRAM and press again.")
            raise
        finally:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)

# ── HTTP server ───────────────────────────────────────────────────────────────
server = None

def shutdown_server():
    time.sleep(0.3)
    server.shutdown()

class Handler(BaseHTTPRequestHandler):
    def _send(self, body):
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/health":
            if model_ready.is_set():
                self._send("ok")
            elif model_status == "error" and model is None:
                self._send(f"[STT ERROR] {model_error}")
            else:
                if model is None and model_status == "unloaded":
                    ensure_model_async()  # a health probe counts as intent to use
                self._send("loading")
        elif self.path == "/model":
            self._send(ACTIVE["name"] if (model_ready.is_set() and ACTIVE) else model_status)
        else:
            self._send("")

    def do_POST(self):
        if self.path == "/start":
            if not request_stream():
                self._send("[STT ERROR] microphone unavailable - device list in stt_server.log")
            else:
                ensure_model_async()  # reload after idle unload overlaps the dictation
                start_recording()
                self._send("ok")
        elif self.path == "/stop":
            try:
                self._send(stop_and_transcribe())
            except Exception as e:
                log(f"[ERROR] {e}")
                self._send(f"[STT ERROR] {e}")
        elif self.path.startswith("/model/"):
            req = self.path.rsplit("/", 1)[-1]
            if req == "unload":
                unload_model("manual")
                self._send("ok")
            elif req in ("toggle", "gpu", "cpu"):
                self._send(swap_model(None if req == "toggle" else req))
            else:
                self._send("")
        elif self.path == "/shutdown":
            self._send("bye")
            shutdown_event.set()
            threading.Thread(target=shutdown_server, daemon=True).start()
        else:
            self._send("")

    def log_message(self, *args):
        pass

def main():
    global server
    ensure_model_async()

    server = ThreadingHTTPServer((HOST, PORT), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log(f"Listening on http://{HOST}:{PORT}")

    # Stream lives on the main thread only (WASAPI requirement); open it now
    # so the pre-roll is already rolling when the first /start arrives.
    ensure_stream()

    try:
        while not shutdown_event.wait(0.25):
            if stream_request.is_set():
                stream_request.clear()
                ensure_stream()
                stream_done.set()
            elif not stream_is_alive():
                log("[AUDIO] Stream lost, reopening...")
                ensure_stream()
            check_idle_unload()
    except KeyboardInterrupt:
        pass
    finally:
        log("Shutting down.")
        try:
            if stream is not None:
                stream.stop()
                stream.close()
        except Exception:
            pass
        server.shutdown()
        server.server_close()

if __name__ == "__main__":
    main()
