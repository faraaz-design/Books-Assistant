# Reads the words off a picture with the text reader built into Windows 10 and 11. Called by scan.py, which also sets the time limit.
#
#   powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File read.ps1 "C:\folder\bill.jpg"
#
# Always prints one line of ASCII JSON and exits 0 (the technical reason of an error goes to stderr):
#   {"width":..,"height":..,"words":[["text",x,y,w,h],..]}   in pixels of the upright picture, which may be larger than the file
#   {"error":"plain sentence","missing":true}                 missing: Windows has no text reader, so another one may be tried
#
# Keep this file ASCII: PowerShell 5.1 reads a script without a byte order mark in the Windows code page.
#
# Marked parts are copied, some shortened, under the MIT License:
#   [J] https://github.com/Vihan-2008/jarvis  jcc/pdf_bridge.ps1  Copyright (c) 2026 The JARVIS contributors
#   [R] https://github.com/raycast/extensions  extensions/hide-details/assets/windows/hide-details.ps1
#       Copyright (c) 2021 Raycast
#   [A] https://github.com/AntonyLang/audio-learning-assistant  scripts/Read-LocalDocument.ps1
#       Copyright (c) 2026 Antony (AntonyLang)
#   [H] https://github.com/HumanEquivalentUnit/PowerShell-Misc  Get-Win10OcrTextFromImage.ps1
#       Copyright (c) 2018 HumanEquivalentUnit
#   [N] https://github.com/nhuvaoanh123/hoadon-kho  internal/ocr/ocr.ps1  Copyright (c) 2026 nhuvaoanh123
# Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
# documentation files (the "Software"), to deal in the Software without restriction, including without limitation the
# rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to
# permit persons to whom the Software is furnished to do so, subject to the following conditions: The above copyright
# notice and this permission notice shall be included in all copies or substantial portions of the Software.
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
# WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
# COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
# OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
param([string]$Path = '')
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

# A locked-down PC allows no .NET calls, so this answer is plain text.
if ($ExecutionContext.SessionState.LanguageMode -ne 'FullLanguage') {
    '{"error":"This computer is set to block scripts, so bills cannot be read on it. Ask the person who looks after it.","missing":true}'
    exit 0
}

# [R] Non-ASCII is escaped so the answer survives any console code page.
function Say($value) {
    $json = ConvertTo-Json -InputObject $value -Depth 6 -Compress
    $json = [regex]::Replace($json, '[^\x00-\x7F]', { param($m) '\u{0:x4}' -f [int][char]$m.Value })
    [Console]::Out.WriteLine($json)
    [Console]::Out.Flush()
}
# [J]
function Inner($err) {
    $e = $err.Exception
    while ($e.InnerException) { $e = $e.InnerException }
    return $e
}
function Fail([string]$sentence, $err, [bool]$missing = $false) {
    if ($err) { $e = Inner $err; [Console]::Error.WriteLine(('0x{0:X8} {1}' -f $e.HResult, $e.Message)) }
    Say @{ error = $sentence; missing = $missing }
    exit 0
}

try { $Path = [IO.Path]::GetFullPath($Path) } catch { $Path = '' }   # WinRT needs a full path with backslashes
if (-not [IO.File]::Exists($Path)) { Fail 'The bill file was not found.' }

# [J] load the Windows types and the two adapters that wait for them ([A] for BitmapTransform)
try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
    $null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
    $null = [Windows.Graphics.Imaging.BitmapTransform, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
    $null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
    $null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
    $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
    $ext = [System.WindowsRuntimeSystemExtensions].GetMethods()
    $asOp = $ext | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
} catch { Fail 'Bills can be read only on Windows 10 or 11, with the Windows PowerShell 5.1 that comes with it.' $_ $true }
function Wait-Op($op, [Type]$type) {
    $task = $asOp.MakeGenericMethod($type).Invoke($null, @($op))
    $null = $task.Wait(-1)
    return $task.Result
}

# English first: bills are in English even when Windows is set to another language. [N], [H] for the fallback.
$engine = $null
try {
    $tag = @([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object { $_.LanguageTag }) -like 'en*' | Select-Object -First 1
    if ($tag) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new($tag)) }
    if (-not $engine) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
} catch { Fail 'Windows could not start its text reader. Restart the computer and try again.' $_ $true }
if (-not $engine) {
    Fail 'Windows has no text reader for English yet. Connect to the internet, open Settings, Time & language, Language & region (Language on Windows 10), add English (United States), wait until it is installed, then try again.' $null $true
}
$limit = [double][Windows.Media.Ocr.OcrEngine]::MaxImageDimension
$pixels = 16e6      # shortcut: 16 megapixels is 64 MB in memory, raise it if small print on huge scans is missed

function Read-Picture($file, [double]$grow) {
    # [J] open and decode
    $stream = Wait-Op ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    try {
        $decoder = Wait-Op ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        if ($decoder.FrameCount -gt 1) { Fail ('This picture file holds {0} pages. Save it as a PDF and add it again.' -f $decoder.FrameCount) }
        # [N] make a small photo up to 3 times larger, towards 2400 pixels across (A4 at 290 dots per inch)
        $scale = [Math]::Min($grow, [Math]::Max(1.0, 2400.0 / $decoder.OrientedPixelWidth))
        $scale = [Math]::Min($scale, $limit / [Math]::Max($decoder.PixelWidth, $decoder.PixelHeight))
        $scale = [Math]::Min($scale, [Math]::Sqrt($pixels / ([double]$decoder.PixelWidth * $decoder.PixelHeight)))
        # [A] scaled sizes are in the stored picture's frame, before the camera's turn is applied
        $transform = New-Object Windows.Graphics.Imaging.BitmapTransform
        $transform.ScaledWidth = [uint32][Math]::Max(1, [Math]::Floor($decoder.PixelWidth * $scale))
        $transform.ScaledHeight = [uint32][Math]::Max(1, [Math]::Floor($decoder.PixelHeight * $scale))
        $transform.InterpolationMode = [Windows.Graphics.Imaging.BitmapInterpolationMode]::Fant   # [N]
        $bitmap = Wait-Op ($decoder.GetSoftwareBitmapAsync([Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8, [Windows.Graphics.Imaging.BitmapAlphaMode]::Premultiplied, $transform, [Windows.Graphics.Imaging.ExifOrientationMode]::RespectExifOrientation, [Windows.Graphics.Imaging.ColorManagementMode]::DoNotColorManage)) ([Windows.Graphics.Imaging.SoftwareBitmap])
        try {
            $result = Wait-Op ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])   # [J]
            $words = New-Object System.Collections.ArrayList
            foreach ($line in $result.Lines) {
                foreach ($word in $line.Words) {
                    $r = $word.BoundingRect
                    $null = $words.Add(@($word.Text, [int]$r.X, [int]$r.Y, [int]$r.Width, [int]$r.Height))
                }
            }
            return @{ width = $bitmap.PixelWidth; height = $bitmap.PixelHeight; words = $words }
        } finally { $bitmap.Dispose() }
    } finally { $stream.Dispose() }
}

try {
    $file = Wait-Op ([Windows.Storage.StorageFile]::GetFileFromPathAsync($Path)) ([Windows.Storage.StorageFile])   # [H]
    $page = Read-Picture $file 3.0
} catch { Fail 'Windows could not read this picture. Save it as a JPG or PNG and add it again.' $_ }
Say $page
