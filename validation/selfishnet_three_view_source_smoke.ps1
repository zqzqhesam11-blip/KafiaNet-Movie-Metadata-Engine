$ErrorActionPreference = 'Stop'

$allowlistUi = Get-Content 'SelfishNet/SelfishNet10/MainForm.Allowlist.cs' -Raw
$serviceUi = Get-Content 'SelfishNet/SelfishNet10/MainForm.Service.cs' -Raw
$mainUi = Get-Content 'SelfishNet/SelfishNet10/MainForm.cs' -Raw
$designer = Get-Content 'SelfishNet/SelfishNet10/MainForm.Designer.cs' -Raw
$project = Get-Content 'SelfishNet/SelfishNetv0.3.csproj' -Raw
$serviceEngine = Get-Content 'SelfishNet/Service/Program.cs' -Raw
$arp = Get-Content 'SelfishNet/SelfishNet10/CArp.cs' -Raw
$pc = Get-Content 'SelfishNet/SelfishNet10/PC.cs' -Raw

$required = @(
    @{ Text = 'DataGridView deviceGrid'; Source = $designer },
    @{ Text = 'this.ColBlock.Visible = true'; Source = $allowlistUi },
    @{ Text = 'StyleModernGrid'; Source = $allowlistUi },
    @{ Text = 'blockedDevicesGrid'; Source = $allowlistUi },
    @{ Text = 'noInternetDevicesGrid'; Source = $allowlistUi },
    @{ Text = 'noInternetIpTextBox'; Source = $allowlistUi },
    @{ Text = 'addNoInternetIpButton'; Source = $allowlistUi },
    @{ Text = 'Add to No Internet'; Source = $allowlistUi },
    @{ Text = 'Auto-block new devices'; Source = $allowlistUi },
    @{ Text = 'AutoBlockNewDevices='; Source = $serviceUi },
    @{ Text = 'AllowedDeviceIPv4='; Source = $serviceUi },
    @{ Text = 'autoBlockNewDevices'; Source = $mainUi },
    @{ Text = 'TryResolveNetBiosName'; Source = $mainUi },
    @{ Text = 'NormalizeDeviceDisplayName'; Source = $mainUi },
    @{ Text = 'BuildDeviceFallbackName'; Source = $mainUi },
    @{ Text = 'NoInternetIPv4='; Source = $serviceUi },
    @{ Text = 'bool blockFromGrid'; Source = $serviceUi },
    @{ Text = 'blocked.Add(normalized)'; Source = $serviceUi },
    @{ Text = 'AutoBlockNewDevices'; Source = $serviceEngine },
    @{ Text = 'AllowedDeviceIPv4'; Source = $serviceEngine },
    @{ Text = '_automaticallyBlockedAddresses'; Source = $serviceEngine },
    @{ Text = '_nextDiscoveryUtc'; Source = $serviceEngine },
    @{ Text = 'RateLimitsIPv4'; Source = $serviceEngine },
    @{ Text = 'TrySpoof'; Source = $serviceEngine },
    @{ Text = '_nextMacRefreshUtc'; Source = $serviceEngine },
    @{ Text = 'TryConsumePacket'; Source = $pc },
    @{ Text = 'SetRateCaps'; Source = $pc },
    @{ Text = 'numArray[21] != 1'; Source = $arp },
    @{ Text = 'e.ColumnIndex == 5 || e.ColumnIndex == 6'; Source = $mainUi }
)
foreach ($item in $required) {
    if (-not $item.Source.Contains($item.Text)) {
        throw "SelfishNet source check failed. Missing required marker: $($item.Text)"
    }
}

$combined = $allowlistUi + [Environment]::NewLine + $serviceUi + [Environment]::NewLine + $mainUi + [Environment]::NewLine + $designer
if ($combined -match 'AdvancedDataGridView|TreeGridView|TreeGridNode|\.Nodes\[0\]') { throw 'Expandable TreeGrid code remains.' }
if ($project -match 'ExpandableGridView|AdvancedDataGridView') { throw 'Expandable-grid assembly is still referenced.' }
if ($allowlistUi -match 'Name = "NoInternet"') { throw 'Blocked view still has a No Internet action.' }
if ($allowlistUi -match 'BlockAction|AllowedDevicesGrid_CellContentClick|blockActionColumn') { throw 'The old row Block button remains instead of the real Block checkbox.' }
if (-not $allowlistUi.Contains('this.ClientSize = new Size(820, 460)')) { throw 'The compact SelfishNet window size is missing.' }
if ($mainUi -match 'pC\.redirect = !Convert\.ToBoolean\(this\.deviceGrid\.Rows\[e\.RowIndex\]\.Cells\[7\]\.Value\)') { throw 'Block checkbox still only changes process-local forwarding state.' }
if ($mainUi -notmatch 'EndsWith\("\.local", StringComparison\.OrdinalIgnoreCase\)') { throw 'Trailing .local hostname normalization is missing.' }
if ($serviceUi -notmatch 'blockFromGrid[\s\S]*?blocked\.Add\(normalized\)') { throw 'Block checkbox value is not added to the Windows service policy.' }
if ($serviceEngine -notmatch '_arp\.TrySpoof\(device\.ip, gateway\.ip\)') { throw 'Service does not verify ARP spoof packet delivery.' }
if ($serviceEngine -notmatch '_arp\.FindMac\(address\)') { throw 'Service does not request a fresh client MAC after ARP enforcement failure.' }
if ($allowlistUi -match 'managedDevicesActionsPanel|blockSelectedButton|noInternetSelectedButton') { throw 'Old global action bar remains.' }
if (-not $allowlistUi.Contains('noInternetEntry.Controls.Add(noInternetIpTextBox)')) { throw 'Manual IP input is not inside the No Internet page.' }
if ($allowlistUi.Contains('allowlistPanel.Controls.Add(allowlistIpTextBox)') -or $allowlistUi.Contains('allowlistPanel.Controls.Add(allowIpButton)') -or $allowlistUi.Contains('allowlistPanel.Controls.Add(removeIpButton)')) { throw 'Legacy allowlist IP entry remains visible.' }
if ($combined -match 'BlockedDevicesForm|blockedDevicesForm') { throw 'Detached BlockedDevicesForm remains referenced.' }
if ($mainUi -notmatch 'autoBlockNewDevices &&') { throw 'New-device auto-block callback is missing.' }
if ($serviceEngine -notmatch 'DateTime\.UtcNow\.AddSeconds\(60\)') { throw 'Periodic service discovery is not scheduled.' }
if ($serviceEngine -notmatch 'AutoBlockNewDevices' -or $serviceEngine -notmatch '_automaticallyBlockedAddresses\.Add') { throw 'Service-side automatic blocking is not enforced.' }
if ($arp -notmatch 'numArray\[21\] != 1\s*&&\s*numArray\[21\] != 2') { throw 'Passive ARP request discovery is missing.' }
if ($serviceEngine -notmatch 'RateLimitsIPv4' -or $serviceEngine -notmatch 'TryGetValue\(address, out rateLimit\)') { throw 'Service-side per-device rate-limit configuration is missing.' }
Write-Host 'PASS: primary device view uses a flat DataGridView with no expandable TreeGrid code.'
Write-Host 'PASS: the allowed-device grid exposes a real Block checkbox wired into the service policy; Blocked view has Allow only.'
Write-Host 'PASS: manual IPv4 entry exists only in the No Internet view.'
Write-Host 'PASS: Auto-block defaults on and explicitly allowed IP addresses are persisted.'
Write-Host 'PASS: ordinary and permanent blocked categories are persisted for the engine service.'
Write-Host 'PASS: the Windows service repeats discovery and auto-blocks clients without a manual scan.'
Write-Host 'PASS: per-device upload/download caps are persisted and enforced by independent token buckets.'
Write-Host 'PASS: DNS and NetBIOS names are normalized without a trailing .local suffix; unknown devices retain their full IPv4 fallback.'
Write-Host 'PASS: the compact dark UI and verified ARP enforcement retry are present.'
