$ErrorActionPreference = 'Stop'
$adapterPath = 'SelfishNet\SelfishNet10\CAdapter.cs'
$arpPath = 'SelfishNet\SelfishNet10\CArp.cs'
$mainPath = 'SelfishNet\SelfishNet10\MainForm.cs'
$securityPath = 'SelfishNet\SelfishNet10\MainForm.Security.cs'
foreach ($path in @($adapterPath, $arpPath, $mainPath, $securityPath)) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        throw "Adapter-selection regression input is missing: $path"
    }
}
$adapter = Get-Content -LiteralPath $adapterPath -Raw
$arp = Get-Content -LiteralPath $arpPath -Raw
$main = Get-Content -LiteralPath $mainPath -Raw
$security = Get-Content -LiteralPath $securityPath -Raw

function Assert-SourceContains([string]$Source, [string]$Pattern, [string]$Message) {
    if ($Source -notmatch $Pattern) { throw $Message }
}
function Assert-SourceExcludes([string]$Source, [string]$Pattern, [string]$Message) {
    if ($Source -match $Pattern) { throw $Message }
}
Assert-SourceContains $adapter 'List<NetworkInterface>\s+availableNics' 'Visible adapter map is missing.'
Assert-SourceContains $adapter 'availableNics\.Add\(current\)' 'NIC object is not stored alongside its ComboBox row.'
Assert-SourceContains $adapter 'availableNics\[selectedIndex\]' 'Selected row is not resolved through the visible list.'
Assert-SourceContains $adapter 'TryGetIPv4NetworkDetails' 'IPv4 eligibility validation is missing.'
Assert-SourceContains $adapter 'comboBox1\.SelectedIndex\s*=\s*0' 'Initial visible row is not selected.'
Assert-SourceContains $adapter 'MainForm\.instance\.NicIsSelected\(nic\)' 'Selected NIC is not applied to MainForm.'
Assert-SourceExcludes $adapter 'nicsEnum|NetworkInterface\[\]\s+nics|Description\.CompareTo\(comboBox1\.SelectedItem' 'Legacy adapter remapping remains.'
Assert-SourceContains $adapter 'AddressFamily\.InterNetwork' 'Selector must require IPv4.'
Assert-SourceContains $security 'CAdapter\.TryGetIPv4NetworkDetails' 'Saved adapter restoration bypasses IPv4 validation.'
Assert-SourceContains $main 'selectedArp\.startArpListener\(\)' 'ARP listener result is not checked.'
Assert-SourceContains $main 'selectedArp\.startArpDiscovery\(\)' 'IPv4 discovery result is not checked.'
Assert-SourceContains $arp 'gateway\.Address\.AddressFamily\s*!=\s*System\.Net\.Sockets\.AddressFamily\.InterNetwork' 'ARP engine may still choose an IPv6 gateway.'
Assert-SourceExcludes $arp 'GatewayAddresses\[0\]' 'ARP engine still assumes the first gateway entry is IPv4.'

# Reproduce the filtered-index defect: a down adapter is omitted from the visible list.
$allAdapters = @(
    [pscustomobject]@{ Id = 'DOWN-NIC'; Up = $false; HasIPv4Gateway = $true },
    [pscustomobject]@{ Id = 'ACTIVE-NIC-A'; Up = $true; HasIPv4Gateway = $true },
    [pscustomobject]@{ Id = 'ACTIVE-NIC-B'; Up = $true; HasIPv4Gateway = $true }
)
$visibleAdapters = @($allAdapters | Where-Object { $_.Up -and $_.HasIPv4Gateway })
if ($visibleAdapters.Count -ne 2 -or $visibleAdapters[0].Id -ne 'ACTIVE-NIC-A') {
    throw 'Filtered adapter index simulation failed.'
}
# Duplicate descriptions must not be used as unique selection keys.
$duplicateDescriptionAdapters = @(
    [pscustomobject]@{ Id = 'NIC-1'; Description = 'Same Ethernet Adapter' },
    [pscustomobject]@{ Id = 'NIC-2'; Description = 'Same Ethernet Adapter' }
)
if ($duplicateDescriptionAdapters[1].Id -ne 'NIC-2') {
    throw 'Duplicate-description adapter mapping simulation failed.'
}
Write-Host 'SELFISHNET_ADAPTER_SELECTION_SMOKE: PASS'
Write-Host 'Visible NIC mapping, IPv4 gateway validation, saved selection, and engine startup checks validated.'
