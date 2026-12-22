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

$path = Join-Path $PSScriptRoot 'debug_final_crops\song_title_prep.png'
foreach ($language in $languages) {
    $engine = $engineType::TryCreateFromLanguage($language)
    if (!$engine) { throw "Engine unavailable: $($language.LanguageTag)" }
    $tag = $language.LanguageTag
    $raw = Read-OcrImage $engine ([IO.File]::OpenRead($path)) "$tag original"
    # The reference selection is the single capital letter A.
    if ($raw -ceq 'A') { continue }
    $source = [Drawing.Bitmap]::new($path)
    try {
        foreach ($variant in 'padding32','bold1') {
            $pad = if ($variant -eq 'padding32') { 32 } else { 0 }
            $copy = [Drawing.Bitmap]::new(($source.Width+2*$pad), ($source.Height+2*$pad))
            try {
                $g = [Drawing.Graphics]::FromImage($copy)
                try {
                    $g.Clear([Drawing.Color]::White)
                    $g.DrawImageUnscaled($source, $pad, $pad)
                } finally { $g.Dispose() }
                if (!$pad) {
                    for ($y=0; $y -lt $source.Height; $y++) {
                        for ($x=0; $x -lt $source.Width; $x++) {
                            if ($source.GetPixel($x,$y).R -ge 128) { continue }
                            foreach ($i in -1,0,1) {
                                foreach ($j in -1,0,1) {
                                    if ($x+$i -ge 0 -and $x+$i -lt $copy.Width -and $y+$j -ge 0 -and $y+$j -lt $copy.Height) {
                                        $copy.SetPixel(($x+$i),($y+$j),[Drawing.Color]::Black)
                                    }
                                }
                            }
                        }
                    }
                }
                $memory = [IO.MemoryStream]::new()
                $copy.Save($memory, [Drawing.Imaging.ImageFormat]::Png)
                $null = Read-OcrImage $engine $memory "$tag $variant"
            } finally { $copy.Dispose() }
        }
    } finally { $source.Dispose() }
}