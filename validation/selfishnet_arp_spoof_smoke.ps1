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


# ARP listening and packet injection must not share a pcap handle: the listener
# owns the capture handle while discovery/spoof operations serialize on pcapsend.
if ($source -notmatch 'private CPcapNet pcapsend;') {
    throw 'CArp must own a dedicated Npcap handle for ARP packet injection.'
}
if ($source -notmatch 'SendArpPacket\s*\(byte\[\] packet\)') {
    throw 'All ARP packet injection must pass through the serialized send helper.'
}
$listenerStart = $source.IndexOf('private async Task arpListener(', [StringComparison]::Ordinal)
$listenerEnd = $source.IndexOf('public byte[] buildArpPacket(', $listenerStart, [StringComparison]::Ordinal)
if ($listenerStart -lt 0 -or $listenerEnd -le $listenerStart) {
    throw 'Could not isolate the ARP listener for handle-ownership checks.'
}
$listener = $source.Substring($listenerStart, $listenerEnd - $listenerStart)
if ($listener -notmatch 'pcaparp\.pcapnet_next_ex') {
    throw 'The ARP listener must continue reading from the dedicated capture handle.'
}
if ($listener -match 'SendArpPacket|pcapsend\.pcapnet_next_ex') {
    throw 'The ARP listener must not perform packet injection or read from the send handle.'
}
$spoofStart = $source.IndexOf('public bool TrySpoof(', [StringComparison]::Ordinal)
$spoofEnd = $source.IndexOf('public int startArpDiscovery()', $spoofStart, [StringComparison]::Ordinal)
$spoof = $source.Substring($spoofStart, $spoofEnd - $spoofStart)
foreach ($sendName in @('clientGateway', 'gatewayClient', 'clientLocal', 'gatewayLocal')) {
    if ($spoof -notmatch ('int\s+' + $sendName + '\s*=\s*SendArpPacket\s*\(')) {
        throw "The $sendName ARP send must use the dedicated serialized injection handle."
    }
}
if ($spoof -notmatch 'ReportSpoofDiagnostic' -or
    $spoof -notmatch 'clientGateway=' -or
    $spoof -notmatch 'gatewayClient=' -or
    $spoof -notmatch 'clientLocal=' -or
    $spoof -notmatch 'gatewayLocal=') {
    throw 'TrySpoof must report the result of all four ARP frames.'
}
if ($source -notmatch 'pcapsend\.pcapnet_close') {
    throw 'The dedicated ARP send handle must be closed during CArp disposal.'
}

Write-Host 'SelfishNet ARP address, handle-isolation, send-result, and disposal checks passed.'
