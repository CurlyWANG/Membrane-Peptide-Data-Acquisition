# Windows PowerShell 5.1. Review distinct saved LCD images, without moving the stage.
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$ErrorActionPreference = 'Stop'
$pick = [Windows.Forms.OpenFileDialog]::new()
$pick.Filter = 'XE trace (trace.csv)|trace.csv'
$pick.InitialDirectory = [Environment]::GetFolderPath('MyDocuments')
if ($pick.ShowDialog() -ne 'OK') { return }
$dir = Split-Path $pick.FileName
$labels = Join-Path $dir 'stage_labels.csv'
$known = @{}
$covered = @{}
function Mark($s) {
    $n = $s.Replace('.','')
    for ($i=0; $i -lt $n.Length; $i++) { $covered["$i-$($n[$i])"] = $true }
}
if (Test-Path $labels) {
    foreach ($r in (Import-Csv $labels)) { $known[$r.image]=$r.confirmed; Mark $r.confirmed }
}
$rows = @(Import-Csv $pick.FileName)
$seen = @{}
$candidates = @(foreach ($r in $rows) {
    if ($r.image -and -not $known.ContainsKey($r.image) -and -not $seen.ContainsKey($r.image)) {
        $seen[$r.image]=$true
        $r
    }
})
while ($candidates.Count) {
    # Favor new position/digit combinations. Failed reads also deserve inspection.
    $best=-1; $index=0
    for ($j=0; $j -lt $candidates.Count; $j++) {
        $s=([string]$candidates[$j].stage_um).Replace('.','')
        $score=0
        if (-not $s) { $score=1 }
        for ($i=0; $i -lt $s.Length; $i++) {
            if (-not $covered.ContainsKey("$i-$($s[$i])")) { $score++ }
        }
        if ($score -gt $best) { $best=$score; $index=$j }
    }
    $r=$candidates[$index]
    $form=[Windows.Forms.Form]::new()
    $form.Text="Read the LCD | $($covered.Count) position/digit pairs checked"
    $form.ClientSize=[Drawing.Size]::new(520,190)
    $pic=[Windows.Forms.PictureBox]::new()
    $pic.SetBounds(5,5,510,110)
    $pic.SizeMode='Zoom'
    $img=[Drawing.Image]::FromFile((Join-Path $dir $r.image))
    try {
        $pic.Image=$img
        $box=[Windows.Forms.TextBox]::new()
        $box.SetBounds(10,135,180,30)
        $ok=[Windows.Forms.Button]::new()
        $ok.SetBounds(200,130,120,32)
        $ok.Text='Save / Next'
        $ok.Add_Click({
            if ($box.Text -match '^\d{5}\.\d$') { $form.DialogResult='OK' }
            else { [void][Windows.Forms.MessageBox]::Show('Enter five digits, a dot and one digit.') }
        })
        $form.Controls.AddRange(@($pic,$box,$ok))
        $form.AcceptButton=$ok
        $form.ActiveControl=$box
        if ($form.ShowDialog() -ne 'OK') { break }
        $v=$box.Text
        [pscustomobject]@{image=$r.image;confirmed=$v;decoded=$r.stage_um} |
            Export-Csv $labels -Append -NoTypeInformation
        $known[$r.image]=$v
        Mark $v
        $candidates=@($candidates | Where-Object { $_.image -ne $r.image })
    } finally { $form.Dispose(); $img.Dispose() }
}
$rows | Select-Object *,@{n='confirmed_um';e={if ($_.image) { $known[$_.image] }}} |
    Export-Csv (Join-Path $dir 'trace_reviewed.csv') -NoTypeInformation
foreach ($i in 0..5) {
    $verified=@(0..9 | Where-Object { $covered.ContainsKey("$i-$_") })
    Write-Host ("Position {0}: {1}" -f ($i+1),($verified -join ' '))
}
