# Windows PowerShell 5.1. Run on the XE computer in an interactive desktop session.
param([switch]$Network, [switch]$PickScanner, [switch]$InstallShortcut, [switch]$StartAtLogin, [switch]$WaitForXE, [switch]$Recalibrate)
$ErrorActionPreference = 'Stop'
$readerHome = Join-Path $env:LOCALAPPDATA 'LDA Studio\SICM'
if ($InstallShortcut -or $StartAtLogin) {
    $null = New-Item -ItemType Directory -Force -Path $readerHome
    $installed = Join-Path $readerHome 'xe_stage_preview.ps1'
    if ([IO.Path]::GetFullPath($PSCommandPath) -ne $installed) {
        Copy-Item -LiteralPath $PSCommandPath -Destination $installed -Force
    }
    $shell = New-Object -ComObject WScript.Shell
    $folders = @('DesktopDirectory')
    if ($StartAtLogin) { $folders += 'Startup' }
    foreach ($folder in $folders) {
        $path = Join-Path ([Environment]::GetFolderPath($folder)) 'SICM Z Reader.lnk'
        $shortcut = $shell.CreateShortcut($path)
        $shortcut.TargetPath = Join-Path $PSHOME 'powershell.exe'
        $shortcut.Arguments = '-NoProfile -STA -ExecutionPolicy Bypass -File "' + $installed + '" -Network'
        if ($folder -eq 'Startup') { $shortcut.Arguments += ' -WaitForXE' }
        $shortcut.WorkingDirectory = $readerHome
        $shortcut.Save()
        Write-Host "Created $path"
    }
    return
}
if ($Network) {
    $mutex = [Threading.Mutex]::new($false,'Local\LDAStudioSicmZReader')
    try { $acquired = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $acquired = $true }
    if (-not $acquired) { Write-Host 'The SICM reader is already running.'; return }
}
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

function Test-Reference($path) {
    $ref = [Drawing.Bitmap]::new($path)
    try {
        $script:refWidth = $ref.Width
        $script:refHeight = $ref.Height
        $script:refLcd = Find-Lcd $ref
        return ($null -ne $refLcd -and (Read-Stage $ref $refLcd) -eq '27116.2')
    } finally { $ref.Dispose() }
}

$null = New-Item -ItemType Directory -Force -Path $readerHome
$reference = Join-Path $readerHome 'stage-reference.png'
$verified = $false
if ((Test-Path -LiteralPath $reference) -and -not $Recalibrate) {
    try { $verified = Test-Reference $reference } catch { $verified = $false }
}
if (-not $verified) {
    $pick = New-Object System.Windows.Forms.OpenFileDialog
    $pick.Filter = 'PNG images (*.png)|*.png'
    $pick.Title = 'Choose the verified 27116.2 reference PNG'
    try {
        if ($pick.ShowDialog() -ne 'OK') { return }
        if (-not (Test-Reference $pick.FileName)) { throw 'Reference mismatch. Select the original verified PNG.' }
        if ($pick.FileName -ne $reference) { Copy-Item -LiteralPath $pick.FileName -Destination $reference -Force }
    } finally { $pick.Dispose() }
}

$uia=[System.Windows.Automation.AutomationElement]
$walker=[System.Windows.Automation.TreeWalker]::RawViewWalker
function Get-MotorsPanel($element) {
    while ($element -and $element.Current.Name -ne 'Motors') { $element=$walker.GetParent($element) }
    return $element
}
function Find-VisibleStage {
    $root = $uia::RootElement
    $panels = [Windows.Automation.PropertyCondition]::new($uia::NameProperty,'Motors')
    $labels = [Windows.Automation.PropertyCondition]::new($uia::NameProperty,'Z Stage (um)')
    $targets = @{}
    foreach ($win in $root.FindAll([Windows.Automation.TreeScope]::Children,[Windows.Automation.Condition]::TrueCondition)) {
        if ($win.Current.Name -notmatch 'XE.*(Acquisition|SICM|BIO)|^Motors$') { continue }
        $groups = if ($win.Current.Name -eq 'Motors') { $win } else {
            $win.FindAll([Windows.Automation.TreeScope]::Descendants,$panels)
        }
        foreach ($group in $groups) {
            foreach ($label in $group.FindAll([Windows.Automation.TreeScope]::Descendants,$labels)) {
                $box = $label.Current.BoundingRectangle
                if ($box.IsEmpty -or $box.Height -le 0 -or $box.Width -le 0) { continue }
                if ($label.Current.ClassName -eq 'AfxOleControl80s') {
                    $center = [Windows.Point]::new($box.Left+$box.Width/2,$box.Top+$box.Height/2)
                    $visible = $uia::FromPoint($center)
                    $labelId = $label.GetRuntimeId() -join ','
                    if ($visible -and ($visible.GetRuntimeId() -join ',') -eq $labelId) {
                        $targets[$labelId] = $label
                    }
                    continue
                }
                foreach ($offset in 0.5,1.0) {
                    $point = [Windows.Point]::new($box.Left+$box.Width/2,$box.Bottom+$offset*$box.Height)
                    $candidate = $uia::FromPoint($point)
                    if ($null -eq $candidate -or $candidate.Current.ClassName -ne 'AfxOleControl80s') { continue }
                    $parent = Get-MotorsPanel $candidate
                    if ($parent -and ($parent.GetRuntimeId() -join ',') -eq ($group.GetRuntimeId() -join ',')) {
                        $targets[($candidate.GetRuntimeId() -join ',')] = $candidate
                    }
                }
            }
        }
    }
    if ($targets.Count -eq 1) { return @($targets.Values)[0] }
}

$item = $null
if (-not $Recalibrate) {
    if ($WaitForXE) { Write-Host 'Waiting for the visible XE Motors Z Stage. For manual selection, close and use the desktop shortcut.' }
    do {
        try { $item = Find-VisibleStage } catch { $item = $null }
        if ($null -eq $item -and $WaitForXE) { Start-Sleep 3 }
    } while ($null -eq $item -and $WaitForXE)
}
if ($null -eq $item) {
    Write-Host 'Point at the green Z Stage digits within 5 seconds. No click needed.'
    Start-Sleep -Seconds 5
    $pos=[Windows.Forms.Cursor]::Position
    $item=$uia::FromPoint([Windows.Point]::new($pos.X,$pos.Y))
    if (-not (Get-MotorsPanel $item) -or $item.Current.ClassName -ne 'AfxOleControl80s') {
        throw 'Pointer missed the Motors LCD. Run again and point at the digits.'
    }
}
$id=$item.GetRuntimeId() -join ','
Write-Host 'Move the mouse away. Keep the LCD visible. Ctrl+C stops preview.'
$out = Join-Path ([Environment]::GetFolderPath('MyDocuments')) ('XE-Z-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
$null = New-Item -ItemType Directory -Path $out -ErrorAction Stop
Write-Host "Recording Z Stage evidence in $out"
# XE exposes Z Scanner through UI Automation even though the Motors LCD is painted.
# Resolve the numeric text by its label and relative position in the XE window.
function Read-ScannerUm($control) {
    if ($null -eq $control) { return }
    $pattern = $null
    $texts = @($control.Current.Name)
    if ($control.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern, [ref]$pattern)) {
        $texts = @($pattern.Current.Value) + $texts
    }
    foreach ($raw in $texts) {
        $raw = ([string]$raw).Replace([char]0x2212, [char]'-')
        if ($raw -match '^\s*([+-]?(?:\d+(?:[.,]\d+)?|[.,]\d+))\s*(?:u|\u00b5|\u03bc)m\s*$') {
            return [double]::Parse($matches[1].Replace(',','.'),[Globalization.CultureInfo]::InvariantCulture)
        }
    }
}

function Find-ScannerControl {
    $root = $uia::RootElement
    $pidCondition = [Windows.Automation.PropertyCondition]::new($uia::ProcessIdProperty,$item.Current.ProcessId)
    $labelCondition = [Windows.Automation.PropertyCondition]::new($uia::NameProperty,'Z Scanner')
    $windows = $root.FindAll([Windows.Automation.TreeScope]::Children,$pidCondition)
    $found = @{}
    foreach ($window in $windows) {
        $labels = $window.FindAll([Windows.Automation.TreeScope]::Descendants,$labelCondition)
        foreach ($label in $labels) {
            # Some XE versions expose the value and title on separate UIA branches.
            # Hit-test the text line below the title, scaling offsets with the font.
            $box = $label.Current.BoundingRectangle
            $below = @{}
            if (-not $box.IsEmpty -and $box.Height -gt 0 -and $box.Width -gt 0) {
                foreach ($offset in 0.25, 0.65, 1.0) {
                    $point = [Windows.Point]::new($box.Left + $box.Width / 2,
                                                  $box.Bottom + $offset * $box.Height)
                    $candidate = $uia::FromPoint($point)
                    if ($null -eq $candidate -or $candidate.Current.ProcessId -ne $item.Current.ProcessId) { continue }
                    $bounds = $candidate.Current.BoundingRectangle
                    if ($bounds.IsEmpty -or $bounds.Top -lt $box.Top -or $bounds.Height -gt 2*$box.Height) { continue }
                    if ($null -ne (Read-ScannerUm $candidate)) {
                        $below[($candidate.GetRuntimeId() -join ',')] = $candidate
                    }
                }
            }
            if ($below.Count -gt 0) {
                foreach ($key in $below.Keys) { $found[$key] = $below[$key] }
                continue
            }
            $candidates = @($label)
            $children = $label.FindAll([Windows.Automation.TreeScope]::Descendants,[Windows.Automation.Condition]::TrueCondition)
            foreach ($child in $children) { $candidates += $child }
            $matchesHere = @($candidates | Where-Object { $null -ne (Read-ScannerUm $_) })
            if ($matchesHere.Count -eq 0) {
                $next = $walker.GetNextSibling($label)
                if ($null -ne (Read-ScannerUm $next)) { $matchesHere = @($next) }
            }
            foreach ($candidate in $matchesHere) { $found[($candidate.GetRuntimeId() -join ',')] = $candidate }
        }
    }
    if ($found.Count -eq 1) { return @($found.Values)[0] }
}

if ($Network) {
    $udp = [Net.Sockets.UdpClient]::new(48271)
    $session = [Guid]::NewGuid().ToString('N')
    $history = [Collections.Generic.Queue[object]]::new()
    $sequence = 0
    Write-Host "SICM reader ready on UDP 48271 ($env:COMPUTERNAME)"
}
$nextScannerSearch = Get-Date
$scanner = $null
if ($Network -and $PickScanner) {
    Write-Host 'Point at the numeric Z Scanner readout within 5 seconds.'
    Start-Sleep 5
    $point = [Windows.Forms.Cursor]::Position
    $candidate = $uia::FromPoint([Windows.Point]::new($point.X,$point.Y))
    if ($candidate.Current.ProcessId -ne $item.Current.ProcessId) { throw 'Pointer is outside XE.' }
    $value = Read-ScannerUm $candidate
    if ($null -eq $value -or (Read-Host "Confirm Z Scanner displays $value um by typing YES") -ne 'YES') {
        throw 'Z Scanner binding was not confirmed.'
    }
    $scanner = $candidate
}
$periodMs = if ($Network) { 200 } else { 400 }
$sha = [Security.Cryptography.SHA256]::Create()
while ($true) {
    $cycle = [Diagnostics.Stopwatch]::StartNew()
    $axes = @{}
    if ($Network) {
        try {
            if ($null -eq $scanner -and (Get-Date) -ge $nextScannerSearch) {
                $nextScannerSearch = (Get-Date).AddSeconds(5)
                $scanner = Find-ScannerControl
            }
            $scannerValue = Read-ScannerUm $scanner
            if ($null -ne $scannerValue) { $axes['Piezo Z'] = $scannerValue }
            else { $scanner = $null }
        } catch { $scanner = $null }
    }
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
    $row = [ordered]@{
        wall_time=$stamp.ToString('o')
        stage_um=$(if ($reading -match '^\d+\.\d+$') { $reading })
        status=$(if ($reading -like 'INVALID*') { $reading } else { 'decoded' })
        image=$imageName
    }
    $diskRow = [ordered]@{}
    foreach ($key in $row.Keys) { $diskRow[$key]=$row[$key] }
    if ($Network) { $diskRow['Piezo Z'] = $axes['Piezo Z'] }
    [pscustomobject]$diskRow | Export-Csv (Join-Path $out 'trace.csv') -Append -NoTypeInformation -ErrorAction Stop
    if ($Network) {
        $sequence++
        $row.period_ms = $periodMs
        $row.seq = $sequence
        $row.axes = $axes
        $history.Enqueue($row)
        if ($history.Count -gt 512) { [void]$history.Dequeue() }
    }
    $line = "{0:HH:mm:ss.fff}  Z Stage (um)  {1}" -f (Get-Date),$reading
    if ($Network) {
        $piezo = if ($axes.ContainsKey('Piezo Z')) { $axes['Piezo Z'] } else { 'unavailable' }
        $line += "    Z Scanner (um)  $piezo"
    }
    Write-Host $line
    do {
        if ($Network) {
            for ($n=0; $n -lt 16 -and $udp.Available; $n++) {
                $peer = [Net.IPEndPoint]::new([Net.IPAddress]::Any,0)
                try {
                    $query = [Text.Encoding]::ASCII.GetString($udp.Receive([ref]$peer))
                    $received = [DateTimeOffset]::UtcNow.ToString('o')
                    if ($query -notmatch '^LDA-XE/1 GET ([a-f0-9]{32}|-) ([0-9]{1,12})(?: ([a-f0-9]{16}) (100|200|400|1000))?$') { continue }
                    $nonce = $matches[3]
                    if ($nonce) { $periodMs = [int]$matches[4] }
                    $after = [long]$matches[2]
                    if ($matches[1] -ne $session) { $after = $sequence-1 }
                    $batch = @($history | Where-Object { $_.seq -gt $after } | Select-Object -First 12)
                    $packet = @{protocol='LDA-XE/1'; computer=$env:COMPUTERNAME; session=$session; latest=$sequence; rows=$batch; timing=1; period_ms=$periodMs}
                    if ($nonce) {
                        $packet.nonce = $nonce
                        $packet.rx = $received
                        $packet.tx = [DateTimeOffset]::UtcNow.ToString('o')
                    }
                    $bytes = [Text.Encoding]::UTF8.GetBytes((ConvertTo-Json $packet -Depth 6 -Compress))
                    [void]$udp.Send($bytes,$bytes.Length,$peer)
                } catch [Net.Sockets.SocketException] { Write-Verbose $_ }
            }
        }
        $remaining = $periodMs - $cycle.ElapsedMilliseconds
        if ($remaining -gt 0) {
            $sleepMs = if ($Network) { [Math]::Min(20, $remaining) } else { $remaining }
            Start-Sleep -Milliseconds $sleepMs
        }
    } while ($cycle.ElapsedMilliseconds -lt $periodMs)
}
