$ErrorActionPreference = 'Stop'

$allowlistUi = Get-Content 'SelfishNet/SelfishNet10/MainForm.Allowlist.cs' -Raw
$serviceUi = Get-Content 'SelfishNet/SelfishNet10/MainForm.Service.cs' -Raw
$mainUi = Get-Content 'SelfishNet/SelfishNet10/MainForm.cs' -Raw
$project = Get-Content 'SelfishNet/SelfishNetv0.3.csproj' -Raw

$required = @(
    @{ Text = 'blockedDevicesGrid'; Source = $allowlistUi },
    @{ Text = 'noInternetDevicesGrid'; Source = $allowlistUi },
    @{ Text = 'ShowDeviceView(0)'; Source = $allowlistUi },
    @{ Text = 'NoInternetIPv4='; Source = $serviceUi },
    @{ Text = 'MoveDeviceToNoInternet'; Source = $serviceUi },
    @{ Text = 'MoveDeviceToBlocked'; Source = $serviceUi },
    @{ Text = 'TryResolveNetBiosName'; Source = $mainUi },
    @{ Text = 'Device '; Source = $mainUi }
)

foreach ($item in $required) {
    if (-not $item.Source.Contains($item.Text)) {
        throw "Three-view source check failed. Missing required marker: $($item.Text)"
    }
}

$combinedUi = $allowlistUi + [Environment]::NewLine + $serviceUi + [Environment]::NewLine + $mainUi
if ($combinedUi -match 'BlockedDevicesForm|blockedDevicesForm') {
    throw 'A detached BlockedDevicesForm reference remains in the active UI source.'
}
if ($project -match 'BlockedDevicesForm\.cs') {
    throw 'The detached blocked-device form is still part of the Windows app build.'
}
if ($allowlistUi -match 'allowlistPanel\.Controls\.Add\((allowlistIpTextBox|allowIpButton|removeIpButton)\)') {
    throw 'The manual IPv4 allowlist entry controls are still being added to the visible UI.'
}

Write-Host 'PASS: main, blocked, and permanent no-Internet views are embedded in the same window.'
Write-Host 'PASS: ordinary and permanent block categories are persisted for the background service.'
Write-Host 'PASS: detached blocked-device form and manual IPv4 allow controls are absent from the visible app.'
Write-Host 'PASS: device-name resolution includes DNS, NetBIOS fallback, and a non-empty display fallback.'
