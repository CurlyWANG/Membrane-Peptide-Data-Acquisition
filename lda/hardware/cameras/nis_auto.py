"""Invoke the accessible camera Auto button in a running NIS-Elements F instance."""

# Run UI Automation out of process so a stalled NIS provider cannot block acquisition.
AUTO_COMMAND = r"""
$ErrorActionPreference = 'Stop'
try {
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes
    $nis = @(Get-Process -Name nis_f | Where-Object {
        $_.MainWindowHandle -ne 0 -and $_.MainWindowTitle -like 'NIS-Elements F*'
    })
    if ($nis.Count -ne 1) { throw 'Open one NIS-Elements F window.' }
    $root = [Windows.Automation.AutomationElement]::FromHandle($nis[0].MainWindowHandle)
    $buttonType = [Windows.Automation.PropertyCondition]::new(
        [Windows.Automation.AutomationElement]::ControlTypeProperty,
        [Windows.Automation.ControlType]::Button)
    $buttons = $root.FindAll([Windows.Automation.TreeScope]::Descendants, $buttonType)
    $matchesAuto = @($buttons | Where-Object {
        ($_.Current.Name.Replace('&','').Trim() -in 'Auto','Auto Capture') -and
        $_.Current.IsEnabled -and -not $_.Current.IsOffscreen
    } | Where-Object {
        $container = [Windows.Automation.TreeWalker]::ControlViewWalker.GetParent($_)
        $cameraGroup = $false
        for ($i = 0; $i -lt 3 -and $container -and -not $cameraGroup; $i++) {
            if ([Windows.Automation.Automation]::Compare($container, $root)) { break }
            $names = @($container.FindAll([Windows.Automation.TreeScope]::Descendants, $buttonType) |
                ForEach-Object { $_.Current.Name.Replace('&','').Trim() })
            $cameraGroup = ('Live' -in $names -and 'Capture' -in $names)
            $container = [Windows.Automation.TreeWalker]::ControlViewWalker.GetParent($container)
        }
        $cameraGroup
    })
    if ($matchesAuto.Count -ne 1) {
        throw 'Cannot identify one camera Auto button. Restore NIS and show its Camera panel.'
    }
    $matchesAuto[0].GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke()
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
"""
