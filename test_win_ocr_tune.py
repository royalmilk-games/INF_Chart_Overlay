"""Offline Windows OCR comparison; all PNG variants stay in memory."""
import base64
import io
from pathlib import Path
import subprocess

from PIL import Image, ImageOps, ImageFilter

CROPS = Path(__file__).resolve().parent / "debug_final_crops"
PS = r"""
# Run with Windows PowerShell 5.1. Comparison images stay in memory.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
Add-Type -AssemblyName System.Drawing
$engineType = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$languages = @($engineType::AvailableRecognizerLanguages)
"AvailableRecognizerLanguages: $($languages.LanguageTag -join ', ')"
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

function Read-OcrImage($engine, $stream, $label) {
    $stream.Position = 0
    $random = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($stream)
    try {
        $decoder = Wait-OcrOperation ($decoderType::CreateAsync($random)) $decoderType
        $bitmap = Wait-OcrOperation ($decoder.GetSoftwareBitmapAsync()) $bitmapType
        try {
            $result = Wait-OcrOperation ($engine.RecognizeAsync($bitmap)) $resultType
            Write-Host "$label Text=[$($result.Text)]"
            return $result.Text
        } finally { $bitmap.Dispose() }
    } finally { $random.Dispose() }
}
$cases = [Console]::In.ReadToEnd() -split '\s+'
foreach ($tag in 'en-US','ja') {
    $language = $languages | Where-Object { $_.LanguageTag -eq $tag }
    if (!$language) { throw "Missing language $tag" }
    $engine = $engineType::TryCreateFromLanguage($language)
    foreach ($case in $cases) {
        $name, $png = $case.Split(':')
        $stream = [IO.MemoryStream]::new([Convert]::FromBase64String($png))
        $null = Read-OcrImage $engine $stream "$name $tag"
    }
}
"""


def variants():
    with Image.open(CROPS / "song_title_prep.png") as im:
        prep = im.convert("L")
    with Image.open(CROPS / "song_title.png") as im:
        gray = im.convert("L")
    assert prep.size == tuple(3 * d for d in gray.size)
    box = prep.point(lambda v: 255 if v < 128 else 0).getbbox()
    if not box:
        raise ValueError("No black pixels")
    print("Bounding box (right/bottom excluded):", box, flush=True)
    base = ImageOps.expand(prep.crop(box), 24, fill=255)
    for scale in range(1, 5):
        scaled = base.resize(tuple(scale * d for d in base.size), Image.Resampling.NEAREST)
        yield str(scale), scaled
    yield "4-bold", scaled.filter(ImageFilter.MinFilter(3))
    x, y, r, b = box
    tight = gray.crop((x // 3, y // 3, (r + 2) // 3, (b + 2) // 3))
    enlarged = tight.resize(tuple(3 * d for d in tight.size), Image.Resampling.BICUBIC)
    yield "5", ImageOps.expand(enlarged, 24, fill=255)


def main():
    cases = []
    for label, image in variants():
        buffer = io.BytesIO()
        image.save(buffer, "PNG")
        cases.append(label + ":" + base64.b64encode(buffer.getvalue()).decode("ascii"))
        print(label, image.size, flush=True)
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", PS],
                   input=" ".join(cases).encode("ascii"), check=True)


# For short titles with empty OCR, compare normalized binary glyphs against
# labeled OpenCV templates. Reject weak or ambiguous matches using thresholds
# calibrated on separate screenshots, including similar and unknown titles.
if __name__ == "__main__":
    main()
