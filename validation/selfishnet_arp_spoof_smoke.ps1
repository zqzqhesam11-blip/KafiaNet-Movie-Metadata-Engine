$ErrorActionPreference = 'Stop'

$sourcePath = Join-Path (Get-Location) 'SelfishNet/SelfishNet10/CArp.cs'
if (-not (Test-Path -LiteralPath $sourcePath -PathType Leaf)) {
    throw "SelfishNet ARP source is missing: $sourcePath"
}

$source = Get-Content -LiteralPath $sourcePath -Raw
$methodStart = $source.IndexOf('public bool TrySpoof(', [StringComparison]::Ordinal)
$methodEnd = $source.IndexOf('public int startArpDiscovery()', $methodStart, [StringComparison]::Ordinal)
if ($methodStart -lt 0 -or $methodEnd -le $methodStart) {
    throw 'Could not isolate CArp.TrySpoof for the ARP packet regression check.'
}

$method = $source.Substring($methodStart, $methodEnd - $methodStart)

# In the client-bound poison frame, the gateway IP is the ARP sender protocol
# address and the client IP is the target protocol address.
$clientAnnouncement = 'buildArpPacket\s*\(\s*clientMac\s*,\s*localMAC\s*,\s*2\s*,\s*localMAC\s*,\s*gateway\.ip\.GetAddressBytes\(\)\s*,\s*clientMac\s*,\s*client\.ip\.GetAddressBytes\(\)\s*\)'
# In the gateway-bound poison frame, the client IP is the sender protocol
# address and the gateway IP is the target protocol address.
$gatewayAnnouncement = 'buildArpPacket\s*\(\s*gatewayMac\s*,\s*localMAC\s*,\s*2\s*,\s*localMAC\s*,\s*client\.ip\.GetAddressBytes\(\)\s*,\s*gatewayMac\s*,\s*gateway\.ip\.GetAddressBytes\(\)\s*\)'

if ([regex]::Matches($method, $clientAnnouncement).Count -ne 1) {
    throw 'The ARP announcement sent to the client must target client.ip while advertising gateway.ip.'
}
if ([regex]::Matches($method, $gatewayAnnouncement).Count -ne 1) {
    throw 'The ARP announcement sent to the gateway must target gateway.ip while advertising client.ip.'
}

Write-Host 'SelfishNet ARP spoof sender/target protocol-address regression checks passed.'
