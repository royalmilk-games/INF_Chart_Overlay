"""One serialized, restartable Windows OCR subprocess per application."""
import atexit
import json
import subprocess
import threading
import time

LANGUAGES = ("ja", "en-US")

PS = r"""
# Decode a single in-memory PNG; emit only JSON.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
$engineType = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$languages = @($engineType::AvailableRecognizerLanguages)

if (!$languages.Count) { throw 'No OCR languages available' }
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
                $engine = $engines[$tag]
                $result = Wait-OcrOperation ($engine.RecognizeAsync($bitmap)) $resultType
                $outputs[$tag] = [string]$result.Text
            }
        } finally { $bitmap.Dispose() }
    } finally { $random.Dispose() }
}
$engines = @{}
foreach ($tag in 'ja','en-US') {
    $language = $languages | Where-Object { $_.LanguageTag -eq $tag }
    if (!$language) { throw "Missing language $tag" }
    $engines[$tag] = $engineType::TryCreateFromLanguage($language)
    if (!$engines[$tag]) { throw "Unavailable engine $tag" }
}
while ($null -ne ($line = [Console]::ReadLine())) {
    try {
        $request = ConvertFrom-Json -InputObject $line
        $outputs = @{}
        $stream = [IO.MemoryStream]::new([IO.File]::ReadAllBytes($request.path))
        try { Read-OcrImage $stream } finally { $stream.Dispose() }
        $reply = @{ok=$true; texts=$outputs; pid=$PID}
    } catch {
        $reply = @{ok=$false; pid=$PID}
    }
    [Console]::WriteLine((ConvertTo-Json -InputObject $reply -Compress -Depth 4))
    [Console]::Out.Flush()
}
"""


def _drain(stream):
    # Do not log PowerShell diagnostics, which may contain local paths.
    while stream.read(4096):
        pass


class OcrWorker:
    def __init__(self, timeout=4.0):
        self.timeout = timeout
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._process = None
        self.last_stats = {}

    def _start(self):
        proc = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", PS],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)
        self._process = proc
        self._stderr = threading.Thread(target=_drain, args=(proc.stderr,), daemon=True)
        self._stderr.start()
        return proc

    def _discard(self):
        proc = self._process
        if proc is None:
            return
        if proc.poll() is None:
            proc.kill()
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

    def recognize(self, path):
        request = json.dumps(dict(path=str(path.resolve()), languages=LANGUAGES))
        with self._lock:
            if self._closed.is_set():
                raise OSError("OCR worker closed")
            start = time.perf_counter()
            reused = self._process is not None and self._process.poll() is None
            try:
                if not reused:
                    self._discard()
                    self._start()
                proc = self._process
                response = []

                def exchange():
                    try:
                        proc.stdin.write(request + "\n")
                        proc.stdin.flush()
                        response.append(proc.stdout.readline())
                    except (OSError, ValueError):
                        pass

                # Bound both the write and read, including a hung PowerShell startup.
                io = threading.Thread(target=exchange, daemon=True)
                io.start()
                deadline = start + self.timeout
                while io.is_alive():
                    if self._closed.is_set():
                        raise OSError("OCR worker closed")
                    remaining = deadline - time.perf_counter()
                    if remaining <= 0:
                        raise TimeoutError("OCR response timeout")
                    io.join(min(0.05, remaining))
                if not response or not response[0]:
                    raise BrokenPipeError("OCR worker exited")
                reply = json.loads(response[0])
                if (not isinstance(reply, dict) or reply.get("ok") is not True
                        or reply.get("pid") != proc.pid or not isinstance(reply.get("texts"), dict)
                        or not all(isinstance(reply["texts"].get(k), str) for k in LANGUAGES)):
                    raise OSError("Invalid OCR response")
                self.last_stats = dict(pid=proc.pid, reused=reused,
                                       ocr_ms=round((time.perf_counter() - start) * 1000, 2))
                return reply["texts"]
            except Exception:
                self._discard()
                raise


worker = OcrWorker()
atexit.register(worker.close)
