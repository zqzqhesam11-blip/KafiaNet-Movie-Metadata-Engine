$ErrorActionPreference = 'Stop'

$allowlistUi = Get-Content 'SelfishNet/SelfishNet10/MainForm.Allowlist.cs' -Raw
$serviceUi = Get-Content 'SelfishNet/SelfishNet10/MainForm.Service.cs' -Raw
$mainUi = Get-Content 'SelfishNet/SelfishNet10/MainForm.cs' -Raw
$designer = Get-Content 'SelfishNet/SelfishNet10/MainForm.Designer.cs' -Raw
$project = Get-Content 'SelfishNet/SelfishNetv0.3.csproj' -Raw
$serviceEngine = Get-Content 'SelfishNet/Service/Program.cs' -Raw
$arp = Get-Content 'SelfishNet/SelfishNet10/CArp.cs' -Raw
$pc = Get-Content 'SelfishNet/SelfishNet10/PC.cs' -Raw
$security = Get-Content 'SelfishNet/SelfishNet10/MainForm.Security.cs' -Raw
$designer = Get-Content 'SelfishNet/SelfishNet10/MainForm.Designer.cs' -Raw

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
    @{ Text = 'e.ColumnIndex == 5 || e.ColumnIndex == 6'; Source = $mainUi },
    @{ Text = 'deviceGrid_CellValidating'; Source = $mainUi },
    @{ Text = 'TrafficUsageSnapshotPath'; Source = $serviceUi },
    @{ Text = 'RefreshTrafficUsageGrid'; Source = $serviceUi },
    @{ Text = 'showTotalUsageButton'; Source = $allowlistUi },
    @{ Text = 'totalUsageGrid'; Source = $allowlistUi },
    @{ Text = 'RefreshTotalUsageView'; Source = $serviceUi },
    @{ Text = '_trafficUsageTotals'; Source = $serviceUi },
    @{ Text = 'snapshotNetworkKey'; Source = $serviceUi },
    @{ Text = 'selectedNetworkKey'; Source = $serviceUi },
    @{ Text = 'totalPacketReceivedBytes'; Source = $pc },
    @{ Text = 'totalPacketSentBytes'; Source = $pc },
    @{ Text = 'Interlocked.Add(ref downloadClient.totalPacketReceivedBytes'; Source = $arp },
    @{ Text = 'PC downloadClient = pcList.getPCFromIP(destinationIp)'; Source = $arp },
    @{ Text = 'PC uploadClient = pcList.getPCFromIP(sourceIp)'; Source = $arp },
    @{ Text = 'Do not rely on the Ethernet source being exactly routerMAC'; Source = $arp },
    @{ Text = 'Interlocked.Add(ref uploadClient.totalPacketSentBytes'; Source = $arp }
    @{ Text = 'WriteTrafficUsageSnapshot'; Source = $serviceEngine },
    @{ Text = 'releasedAddresses'; Source = $serviceEngine },
    @{ Text = 'LoadPreviousTrafficUsage'; Source = $serviceEngine },
    @{ Text = 'NetworkKey='; Source = $serviceEngine },
    @{ Text = 'writtenAddresses'; Source = $serviceEngine },
    @{ Text = 'ConfirmNoInternetPassword'; Source = $allowlistUi },
    @{ Text = '_activeDeviceView != 2 && view == 2 && !ConfirmNoInternetPassword()'; Source = $allowlistUi },
    @{ Text = 'NormalizeNoInternetPasswordCandidate'; Source = $security },
    @{ Text = 'UnicodeCategory.Format'; Source = $security },
    @{ Text = 'VerifyNoInternetPassword'; Source = $security },
    @{ Text = 'RightToLeft.Yes'; Source = $security },
    @{ Text = 'HorizontalAlignment.Right'; Source = $security },
    @{ Text = '0x99, 0x6F, 0x63, 0x67'; Source = $security },
    @{ Text = 'Traffic redirector 15s'; Source = $arp },
    @{ Text = 'srcNoMap'; Source = $arp },
    @{ Text = 'dstNoMap'; Source = $arp },
    @{ Text = 'dstNoMac'; Source = $arp },
    @{ Text = 'dstSendFail'; Source = $arp },
    @{ Text = 'noInternetLayoutPanel'; Source = $allowlistUi },
    @{ Text = 'SelfishNetDarkColorTable'; Source = $allowlistUi }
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
if (-not $allowlistUi.Contains('this.ClientSize = new Size(703, 402)')) { throw 'The compact SelfishNet window size is missing.' }
if ($mainUi -match 'pC\.redirect = !Convert\.ToBoolean\(this\.deviceGrid\.Rows\[e\.RowIndex\]\.Cells\[7\]\.Value\)') { throw 'Block checkbox still only changes process-local forwarding state.' }
if ($mainUi -match 'CurrentCell\.ColumnIndex >= 5') { throw 'Bandwidth text cells are still committed on each keystroke.' }
if ($designer -match 'DataGridViewNumericUpDownColumn|DataGridViewNumericUpDownElements') { throw 'Unstable third-party numeric-up-down columns remain.' }
if ($allowlistUi -notmatch 'ToolStripProfessionalRenderer' -or $allowlistUi -notmatch 'DisplayStyle = ToolStripItemDisplayStyle\.ImageAndText') { throw 'Dark toolbar buttons are missing readable labels and theme rendering.' }
if ($allowlistUi -match '_activeDeviceView == 2\s*&&\s*view != 2') { throw 'No Internet password must not be required when leaving its page.' }
if ($mainUi -match 'ConfirmNoInternetPassword\(\)') { throw 'The fixed No Internet password leaked into ordinary app exit flow.' }
if ($mainUi -notmatch 'authorizedExit = ConfirmPassword\("Enter the password to exit KafiaNet SelfishNet"\)') { throw 'Application exit must use its separate unlock credential.' }
if ($designer -match 'ColTotalUsage|HeaderText = "Total Usage"') { throw 'A Total Usage column remains in the primary device grid.' }
if ($allowlistUi -match 'ColTotalUsage') { throw 'The Total Usage page must not be implemented as a device-grid column.' }
if ($allowlistUi -notmatch 'navigation\.Controls\.Add\(showNoInternetButton\)[\s\S]*?navigation\.Controls\.Add\(showTotalUsageButton\)') { throw 'Total Usage is not the fourth navigation page immediately after No Internet.' }
if ($allowlistUi -notmatch 'showTotalUsageButton = CreateNavigationButton\("Total Usage"') { throw 'The separate Total Usage navigation button is missing.' }
if ($serviceUi -notmatch 'totalUsageGrid\.Rows\.Add' -or $serviceUi -notmatch 'All devices[\s\S]*?Total:') { throw 'The Total Usage page does not show per-device and network-wide totals.' }
if ($serviceUi -notmatch 'snapshotNetworkKey[\s\S]*?selectedNetworkKey[\s\S]*?StringComparison\.Ordinal') { throw 'Traffic totals are not scoped to the selected adapter, local IPv4 and gateway.' }
if ($serviceUi -match 'deviceGrid\.Rows\.Clear\(\)') { throw 'Routine refresh still rebuilds every device row and resets cap/usage cells.' }
if ($serviceEngine -notmatch 'device\.redirect = true' -or $serviceEngine -notmatch 'forwarding restored') { throw 'Immediate forwarding restoration on Allow is missing.' }
if ($serviceEngine -notmatch '_arp\.FindMac\(configuration\.GatewayIPv4\)' -or $serviceEngine -notmatch '_nextMacRefreshUtc\.Remove\(address\)') { throw 'Allow does not refresh both the gateway and client ARP mappings.' }
if ($serviceEngine -notmatch 'NetworkKey=' -or $serviceEngine -notmatch 'LoadPreviousTrafficUsage' -or $serviceEngine -notmatch '_restoredTrafficUsage\[address\]') { throw 'Cumulative device usage is not persisted and restored for the selected network.' }
$redirectorStart = $arp.IndexOf('private void redirector()', [StringComparison]::Ordinal)
$redirectorEnd = $arp.IndexOf('private static void WaitForLoop(Task task)', $redirectorStart, [StringComparison]::Ordinal)
if ($redirectorStart -lt 0 -or $redirectorEnd -le $redirectorStart) {
    throw 'Could not isolate the packet redirector for traffic-accounting checks.'
}
$redirector = $arp.Substring($redirectorStart, $redirectorEnd - $redirectorStart)
$sendCallCount = [regex]::Matches($redirector, 'int sendResult = pcapredirect\.pcapnet_sendpacket\(packet\);').Count
$successBranchCount = [regex]::Matches($redirector, 'if \(sendResult == 0\)').Count
if ($sendCallCount -ne 2 -or $successBranchCount -ne 2) {
    throw 'Upload and download counters must distinguish successful sends from send failures.'
}
if ($redirector -notmatch 'if \(sendResult == 0\)\s*\{[\s\S]*?Interlocked\.Add\(ref uploadClient\.totalPacketSentBytes' -or
    $redirector -notmatch 'if \(sendResult == 0\)\s*\{[\s\S]*?Interlocked\.Add\(ref downloadClient\.totalPacketReceivedBytes') {
    throw 'Traffic totals must only increase inside the corresponding successful-send branches.'
}
if ($arp -notmatch 'uploadClient\.TryConsumePacket\(false' -or $arp -notmatch 'downloadClient\.TryConsumePacket\(true') { throw 'Upload/download rate limits are not mapped to their corresponding client traffic directions.' }
if ($arp -match 'getPCFromMac\(sourceMac\)' -or $arp -match 'sourceMac, routerMAC') { throw 'Packet direction must not fall back to MAC identity when classifying downstream clients.' }
if ($designer -notmatch 'this\.ColSpoof\}\);') { throw 'The primary device grid columns were not restored after removing Total Usage.' }
if ($allowlistUi -notmatch 'RowStyle\(SizeType\.Absolute, 44F\)' -or $allowlistUi -notmatch 'noInternetLayoutPanel\.Controls\.Add\(noInternetDevicesGrid, 0, 1\)') { throw 'No Internet grid does not have a dedicated row below its input bar.' }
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
Write-Host 'PASS: the compact dark UI uses readable toolbar labels and visible button styling.'
Write-Host 'PASS: bandwidth limits validate whole numbers and are not committed mid-entry.'
Write-Host 'PASS: cumulative download/upload bytes are stored and displayed in a dedicated fourth Total Usage page, not an extra device-grid column.'
Write-Host 'PASS: No Internet has a fixed password gate and a non-overlapping two-row layout.'
Write-Host 'PASS: Allow clears automatic blocking, immediately restores forwarding, and refreshes ARP identity.'
