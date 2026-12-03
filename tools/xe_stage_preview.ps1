# Windows PowerShell 5.1. Run on the XE computer in an interactive desktop session.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName WindowsBase

# Locate the LCD background independently in the reference crop and the live control.
function Find-Lcd($bmp) {
    $left = $bmp.Width; $top = $bmp.Height; $right = -1; $bottom = -1
    for ($y = 0; $y -lt $bmp.Height; $y++) {
        $count = 0; $rowLeft = $bmp.Width; $rowRight = -1
        for ($x = 0; $x -lt $bmp.Width; $x++) {
            $p = $bmp.GetPixel($x, $y)
            if ($p.G -ge 100 -and $p.G -gt $p.R + 10 -and $p.G -gt $p.B + 10) {
                $count++
                $rowLeft = [Math]::Min($rowLeft, $x); $rowRight = $x
            }
        }
        if ($count -ge $bmp.Width / 4) {
            $left = [Math]::Min($left, $rowLeft); $right = [Math]::Max($right, $rowRight)
            $top = [Math]::Min($top, $y); $bottom = $y
        }
    }
    if ($right -le $left -or $bottom -le $top) { return }
    [Drawing.Rectangle]::FromLTRB($left,$top,$right+1,$bottom+1)
}

$digits = @{
    '1111110'='0'; '0110000'='1'; '1101101'='2'; '1111001'='3'
    '0110011'='4'; '1011011'='5'; '1011111'='6'; '1110000'='7'
    '1110010'='7'; '1111111'='8'; '1111011'='9'
}
function Read-Bit($bmp,$lcd,$x,$y) {
    # Match the rounding used in the verified single-image probe.
    $rx = [Math]::Round($x * $refWidth / 149.0) - $refLcd.Left
    $ry = [Math]::Round($y * $refHeight / 58.0) - $refLcd.Top
    $px = $lcd.Left + [int][Math]::Round($rx * ($lcd.Width-1) / ($refLcd.Width-1))
    $py = $lcd.Top + [int][Math]::Round($ry * ($lcd.Height-1) / ($refLcd.Height-1))
    # Probe along the stroke and allow small shifts perpendicular to it.
    # The decimal point is much smaller and remains a separate sample.
    $vertical = $y -in 33,45
    if ($x -ne 107) {
        foreach ($offset in -2..2) {
            $hits = 0
            foreach ($along in -1..1) {
                if ($vertical) { $dx=$offset; $dy=$along }
                else { $dx=$along; $dy=$offset }
                $xx=$px+$dx; $yy=$py+$dy
                if ($lcd.Contains([int]$xx,[int]$yy) -and $bmp.GetPixel($xx,$yy).G -lt 100) { $hits++ }
            }
            if ($hits -eq 3) { return '1' }
        }
    }
    $p = $bmp.GetPixel($px,$py)
    if ($p.G -lt 100) { return '1' }
    if ($p.G -gt $p.R + 10 -and $p.G -gt $p.B + 10) { return '0' }
    throw 'LCD covered or color changed'
}
function Read-Stage($bmp,$lcd) {
    if (-not $lcd) { throw 'No green LCD pixels in captured control' }
    $scaleX = $lcd.Width / $refLcd.Width
    $scaleY = $lcd.Height / $refLcd.Height
    if ([Math]::Abs($scaleX/$scaleY - 1) -gt 0.12) { throw "LCD shape mismatch: live=$lcd reference=$refLcd" }
    $left = 19,37,55,73,90,112
    $right = 30,48,66,84,101,123
    $value = ''
    for ($i=0; $i -lt 6; $i++) {
        $l=$left[$i]; $r=$right[$i]; $c=[Math]::Floor(($l+$r)/2)
        $key = @(
            Read-Bit $bmp $lcd $c 26
            Read-Bit $bmp $lcd $r 33
            Read-Bit $bmp $lcd $r 45
            Read-Bit $bmp $lcd $c 50
            Read-Bit $bmp $lcd $l 45
            Read-Bit $bmp $lcd $l 33
            Read-Bit $bmp $lcd $c 39
        ) -join ''
        if (-not $digits.ContainsKey($key)) { throw "Digit $($i+1) has unknown segments $key" }
        if ($i -eq 5) { $value += '.' }
        $value += $digits[$key]
    }
    if ((Read-Bit $bmp $lcd 107 50) -ne '1') { throw 'Decimal point missing' }
    return $value
}

$pick = New-Object System.Windows.Forms.OpenFileDialog
$pick.Filter = 'PNG images (*.png)|*.png'
$pick.Title = 'Choose the verified 27116.2 reference PNG'
if ($pick.ShowDialog() -ne 'OK') { return }
$ref = [Drawing.Bitmap]::new($pick.FileName)
try {
    $refWidth=$ref.Width; $refHeight=$ref.Height
    $refLcd=Find-Lcd $ref
    if (-not $refLcd -or (Read-Stage $ref $refLcd) -ne '27116.2') {
        throw 'Reference mismatch. Select the original verified PNG.'
    }
} finally { $ref.Dispose(); $pick.Dispose() }

Write-Host 'Point at the green Z Stage digits within 5 seconds. No click needed.'
Start-Sleep -Seconds 5
$pos=[Windows.Forms.Cursor]::Position
$uia=[System.Windows.Automation.AutomationElement]
$item=$uia::FromPoint([Windows.Point]::new($pos.X,$pos.Y))
$walker=[System.Windows.Automation.TreeWalker]::RawViewWalker
$parent=$item
while ($parent -and $parent.Current.Name -ne 'Motors') {
    $parent=$walker.GetParent($parent)
}
if (-not $parent -or $item.Current.ClassName -ne 'AfxOleControl80s') {
    throw 'Pointer missed the Motors LCD. Run again and point at the digits.'
}
$id=$item.GetRuntimeId() -join ','
Write-Host 'Move the mouse away. Keep the LCD visible. Ctrl+C stops preview.'
$out = Join-Path ([Environment]::GetFolderPath('MyDocuments')) ('XE-Z-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
$null = New-Item -ItemType Directory -Path $out -ErrorAction Stop
Write-Host "Recording Z Stage evidence in $out"
$sha = [Security.Cryptography.SHA256]::Create()
while ($true) {
    $stamp = [DateTimeOffset]::Now
    $imageName = ''
    try {
        $rect=$item.Current.BoundingRectangle
        if ($rect.IsEmpty -or $rect.Width -lt 10 -or $rect.Height -lt 5 -or
            $rect.Width -gt 1200 -or $rect.Height -gt 300) { throw 'LCD unavailable' }
        $point=[Windows.Point]::new($rect.Left+$rect.Width/2,$rect.Top+$rect.Height/2)
        if (($uia::FromPoint($point).GetRuntimeId() -join ',') -ne $id) { throw 'LCD covered' }
        $frame=[Drawing.Bitmap]::new([int]$rect.Width,[int]$rect.Height)
        try {
            $g=[Drawing.Graphics]::FromImage($frame)
            try { $g.CopyFromScreen([int]$rect.Left,[int]$rect.Top,0,0,$frame.Size) }
            finally { $g.Dispose() }
            $stamp = [DateTimeOffset]::Now
            $mem = [IO.MemoryStream]::new()
            try {
                $frame.Save($mem,[Drawing.Imaging.ImageFormat]::Png)
                $bytes = $mem.ToArray()
            } finally { $mem.Dispose() }
            $name = [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-','') + '.png'
            $path = Join-Path $out $name
            if (-not [IO.File]::Exists($path)) { [IO.File]::WriteAllBytes($path,$bytes) }
            $imageName = $name
            $reading=Read-Stage $frame (Find-Lcd $frame)
        } finally { $frame.Dispose() }
    } catch { $reading="INVALID - $($_.Exception.Message)" }
    [pscustomobject]@{wall_time=$stamp.ToString('o'); stage_um=$(if ($reading -match '^\d+\.\d+$') { $reading }); status=$(if ($reading -like 'INVALID*') { $reading } else { 'decoded' }); image=$imageName} |
        Export-Csv (Join-Path $out 'trace.csv') -Append -NoTypeInformation -ErrorAction Stop
    Write-Host ("{0:HH:mm:ss.fff}  Z Stage (um)  {1}" -f (Get-Date),$reading)
    Start-Sleep -Milliseconds 400
}
