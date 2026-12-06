$ErrorActionPreference = 'Stop'

$sourcePath = Join-Path (Get-Location) 'SelfishNet/SelfishNet10/MainForm.cs'
if (-not (Test-Path -LiteralPath $sourcePath -PathType Leaf)) {
    throw "SelfishNet UI source is missing: $sourcePath"
}

$source = Get-Content -LiteralPath $sourcePath -Raw
$startMarker = 'private void toolStripButton2_Click('
$stopMarker = 'private void toolStripButton3_Click('
$startIndex = $source.IndexOf($startMarker, [StringComparison]::Ordinal)
$stopIndex = $source.IndexOf($stopMarker, $startIndex, [StringComparison]::Ordinal)
if ($startIndex -lt 0 -or $stopIndex -le $startIndex) {
    throw 'Could not isolate the Start and Stop handlers for traffic timer regression checks.'
}

$startHandler = $source.Substring($startIndex, $stopIndex - $startIndex)
$nextHandler = $source.IndexOf('private void toolStripButton4_Click(', $stopIndex, [StringComparison]::Ordinal)
if ($nextHandler -le $stopIndex) {
    throw 'Could not isolate the Stop handler for traffic timer regression checks.'
}
$stopHandler = $source.Substring($stopIndex, $nextHandler - $stopIndex)

if ($stopHandler -notmatch 'timer1\.Stop\s*\(\s*\)') {
    throw 'Stop must pause the traffic UI sampler while enforcement is disabled.'
}
if ($startHandler -notmatch 'timer1\.Start\s*\(\s*\)') {
    throw 'Start must resume the traffic UI sampler after Stop.'
}

Write-Host 'SelfishNet Stop/Start traffic UI timer regression checks passed.'
