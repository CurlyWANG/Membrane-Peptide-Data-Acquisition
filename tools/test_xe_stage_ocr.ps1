# Run in Windows PowerShell 5.1 on the XE computer.
param([string]$ImagePath)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Runtime.WindowsRuntime

if (-not $ImagePath) {
    Add-Type -AssemblyName System.Windows.Forms
    $dialog = New-Object System.Windows.Forms.OpenFileDialog
    $dialog.Filter = 'PNG screenshots (*.png)|*.png'
    if ($dialog.ShowDialog() -ne 'OK') { return }
    $ImagePath = $dialog.FileName
}

$awaitMethod = [System.WindowsRuntimeSystemExtensions].GetMethods() |
    Where-Object {
        $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and
        $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    } | Select-Object -First 1
function Wait-WinRT($Operation, [Type]$ResultType) {
    $task = $awaitMethod.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
    $task.GetAwaiter().GetResult()
}

$ocrType = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$fileType = [Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$decoderType = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$engine = $ocrType::TryCreateFromUserProfileLanguages()
if (-not $engine) { throw 'No Windows OCR language is available.' }

# Enlarge the small display without smoothing the decimal point.
$source = [Drawing.Image]::FromFile((Resolve-Path -LiteralPath $ImagePath).Path)
$temp = Join-Path ([IO.Path]::GetTempPath()) ("xe-stage-" + [guid]::NewGuid() + ".png")
try {
    $large = [Drawing.Bitmap]::new(($source.Width * 4), ($source.Height * 4))
    $g = [Drawing.Graphics]::FromImage($large)
    try {
        $g.InterpolationMode = [Drawing.Drawing2D.InterpolationMode]::NearestNeighbor
        $g.PixelOffsetMode = [Drawing.Drawing2D.PixelOffsetMode]::Half
        $g.DrawImage($source, 0, 0, $large.Width, $large.Height)
        $large.Save($temp, [Drawing.Imaging.ImageFormat]::Png)
    } finally { $g.Dispose(); $large.Dispose() }

    $file = Wait-WinRT ($fileType::GetFileFromPathAsync($temp)) $fileType
    $stream = Wait-WinRT ($file.OpenReadAsync()) ([Windows.Storage.Streams.IRandomAccessStreamWithContentType,Windows.Storage.Streams,ContentType=WindowsRuntime])
    try {
        $decoder = Wait-WinRT ($decoderType::CreateAsync($stream)) $decoderType
        $bitmap = Wait-WinRT ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime])
        try {
            $result = Wait-WinRT ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime])
            Write-Output ("OCR text: [" + $result.Text + "]")
        } finally { $bitmap.Dispose() }
    } finally { $stream.Dispose() }
} finally {
    $source.Dispose()
    if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp }
}
