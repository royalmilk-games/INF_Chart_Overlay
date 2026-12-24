"""One serialized, restartable Windows OCR subprocess per application."""
import atexit
import base64
from collections import deque
from app_paths import runtime_root
import json
import subprocess
import threading
import time

LANGUAGES = ("ja", "en-US")

PS = r"""
# Decode a single in-memory PNG; emit only JSON.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$utf8 = [Text.UTF8Encoding]::new($false)
try { [Console]::InputEncoding = $utf8 } catch {}
try { [Console]::OutputEncoding = $utf8 } catch {}
$OutputEncoding = $utf8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$engineType = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$languageType = [Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]
$decoderType = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$bitmapType = [Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$resultType = [Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation' + [char]96 + '1'
} | Select-Object -First 1

function Wait-OcrOperation($operation, [type]$type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
    $task.GetAwaiter().GetResult()
}

function Read-OcrImage($stream) {
    $stream.Position = 0
    $random = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($stream)
    try {
        $decoder = Wait-OcrOperation ($decoderType::CreateAsync($random)) $decoderType
        $bitmap = Wait-OcrOperation ($decoder.GetSoftwareBitmapAsync()) $bitmapType
        try {
            foreach ($tag in $request.languages) {
                $engine = $active[$tag]
                if ($null -eq $engine) { continue }
                $result = Wait-OcrOperation ($engine.RecognizeAsync($bitmap)) $resultType
                $outputs[$tag] = [string]$result.Text
            }
        } finally { $bitmap.Dispose() }
    } finally { $random.Dispose() }
}
$engines = @{}
function Select-OcrEngines($tags) {
    foreach ($tag in $tags) {
        if (!$engines.ContainsKey($tag)) {
            $engines[$tag] = $null
            try {
                $language = $languageType::new($tag)
                $engines[$tag] = $engineType::TryCreateFromLanguage($language)
            } catch {}
        }
        if ($null -ne $engines[$tag]) { $active[$tag] = $engines[$tag] }
    }
    if (!$active.Count) {
        try {
            if (!$engines.ContainsKey('_profile')) {
                $engines['_profile'] = $engineType::TryCreateFromUserProfileLanguages()
            }
            if ($null -ne $engines['_profile']) { $active[$tags[0]] = $engines['_profile'] }
        } catch {}
    }
}
while ($null -ne ($line = [Console]::ReadLine())) {
    try {
        $request = ConvertFrom-Json -InputObject $line
        $active = @{}
        Select-OcrEngines $request.languages
        if (!$active.Count) { throw 'No OCR engine' }
        $outputs = @{}
        $stream = [IO.MemoryStream]::new([IO.File]::ReadAllBytes($request.path))
        try { Read-OcrImage $stream } finally { $stream.Dispose() }
        $reply = @{ok=$true; texts=$outputs; pid=$PID}
    } catch {
        $reason = if ($_.Exception.Message -eq 'No OCR engine') { 'no_engine' } else { 'image_error' }
        $reply = @{ok=$false; error=$reason; pid=$PID}
    }
    [Console]::WriteLine((ConvertTo-Json -InputObject $reply -Compress -Depth 4))
    [Console]::Out.Flush()
}
"""


def _command():
    encoded = base64.b64encode(PS.encode("utf-16le")).decode("ascii")
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
            "Bypass", "-EncodedCommand", encoded]


def _drain(stream, diagnostics):
    # Keep only known error categories. PowerShell can echo paths and script text.
    markers = ("ExecutionPolicy", "UnauthorizedAccess", "AccessDenied", "CommandNotFound",
               "ParserError", "TypeNotFound", "FileNotFound", "LanguageMode", "RuntimeException")
    try:
        while chunk := stream.read(2048):
            category = next((key for key in markers if key in chunk), "other")
            if category != "other" or not diagnostics:
                diagnostics.append(category)
    except (OSError, ValueError):
        pass


class OcrUnavailable(OSError):
    """A valid worker reply reported a local OCR failure."""


class OcrWorker:
    def __init__(self, timeout=4.0):
        self.timeout = timeout
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._process = None
        self._diagnostics = deque(maxlen=8)
        self.last_stats = {}

    def _start(self):
        proc = subprocess.Popen(
            _command(),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)
        self._process = proc
        self._diagnostics.clear()
        self._stderr = threading.Thread(target=_drain, args=(proc.stderr, self._diagnostics), daemon=True)
        self._stderr.start()
        return proc

    def _discard(self):
        proc = self._process
        if proc is None:
            return
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                if proc.poll() is None:
                    raise
        proc.wait(timeout=2)
        self._stderr.join(timeout=1)
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try:
                stream.close()
            except OSError:
                pass
        self._process = None

    def close(self):
        self._closed.set()
        with self._lock:
            self._discard()

    def _log_failure(self, reason, attempt, proc):
        path = runtime_root() / "data/debug_ocr_worker.log"
        record = dict(attempt=attempt, reason=reason, exit_code=proc.poll() if proc else None,
                      stderr=list(self._diagnostics) if proc else [])
        try:
            path.parent.mkdir(exist_ok=True)
            mode = "w" if path.exists() and path.stat().st_size >= 32768 else "a"
            with path.open(mode, encoding="utf8") as log:
                log.write(json.dumps(record) + "\n")
        except OSError:
            pass

    def _exchange(self, proc, request, single):
        response = []

        def exchange():
            try:
                if proc.poll() is not None:
                    raise BrokenPipeError("worker exited")
                proc.stdin.write(request + "\n")
                proc.stdin.flush()
                if single:
                    proc.stdin.close()
                response.append(proc.stdout.readline())
            except (OSError, ValueError) as exc:
                response.append(exc)

        io = threading.Thread(target=exchange, daemon=True)
        deadline = time.perf_counter() + self.timeout
        io.start()
        while io.is_alive():
            if self._closed.is_set():
                raise OSError("OCR worker closed")
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                raise TimeoutError("OCR response timeout")
            io.join(min(.05, remaining))
        if not response or not response[0]:
            raise EOFError("empty OCR reply")
        if isinstance(response[0], Exception):
            raise response[0]
        reply = json.loads(response[0])
        if not isinstance(reply, dict) or reply.get("pid") != proc.pid:
            raise ValueError("Invalid OCR response")
        if reply.get("ok") is False:
            raise OcrUnavailable("no_engine" if reply.get("error") == "no_engine" else "image_error")
        texts = reply.get("texts")
        if (reply.get("ok") is not True or not isinstance(texts, dict) or not texts
                or not all(k in LANGUAGES and isinstance(v, str) for k, v in texts.items())):
            raise ValueError("Invalid OCR texts")
        return texts

    def recognize(self, path):
        request = json.dumps(dict(path=str(path.resolve()), languages=LANGUAGES))
        with self._lock:
            start = time.perf_counter()
            for attempt in ("resident", "restart", "single"):
                if self._closed.is_set():
                    raise OSError("OCR worker closed")
                proc = self._process
                reused = proc is not None
                try:
                    if proc is None:
                        proc = self._start()
                    texts = self._exchange(proc, request, attempt == "single")
                except OcrUnavailable as exc:
                    self._log_failure(str(exc), attempt, proc)
                    raise
                except (OSError, ValueError, EOFError) as exc:
                    self._discard()
                    if self._closed.is_set():
                        raise OSError("OCR worker closed") from None
                    self._log_failure(type(exc).__name__, attempt, proc)
                    if isinstance(exc, TimeoutError):
                        raise
                    if attempt == "single":
                        raise OcrUnavailable("communication_error") from None
                    continue
                finally:
                    if attempt == "single":
                        self._discard()
                self.last_stats = dict(pid=proc.pid, reused=reused, mode=attempt,
                                       ocr_ms=round((time.perf_counter() - start) * 1000, 2))
                return texts


worker = OcrWorker()
atexit.register(worker.close)
