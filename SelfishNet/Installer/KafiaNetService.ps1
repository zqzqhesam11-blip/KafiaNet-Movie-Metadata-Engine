[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('Install', 'Remove')]
    [string]$Mode,
    [string]$Executable
)

$ErrorActionPreference = 'Stop'
$serviceName = 'KafiaNetSelfishNetEngine'
$displayName = 'KafiaNet SelfishNet Background Engine'
$configDirectory = Join-Path $env:ProgramData 'KafiaNet\SelfishNet'
$configPath = Join-Path $configDirectory 'engine.cfg'

function Set-ConfigDisabled {
    if (-not (Test-Path -LiteralPath $configPath -PathType Leaf)) { return }
    $lines = @(Get-Content -LiteralPath $configPath)
    $found = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match '^Enabled=') {
            $lines[$i] = 'Enabled=0'
            $found = $true
            break
        }
    }
    if (-not $found) { $lines = @('Enabled=0') + $lines }
    $temporary = "$configPath.tmp"
    Set-Content -LiteralPath $temporary -Value $lines -Encoding ascii
    Move-Item -LiteralPath $temporary -Destination $configPath -Force
}

function Set-ConfigDirectoryAcl {
    New-Item -ItemType Directory -Path $configDirectory -Force | Out-Null
    & icacls.exe $configDirectory /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "Could not secure the service configuration directory (icacls exit $LASTEXITCODE)."
    }
}

if ($Mode -eq 'Remove') {
    Set-ConfigDisabled
    $existing = Get-Service -Name $serviceName -ErrorAction SilentlyContinue
    if ($null -ne $existing) {
        if ($existing.Status -ne 'Stopped') {
            Stop-Service -Name $serviceName -Force -ErrorAction Stop
            (Get-Service -Name $serviceName).WaitForStatus('Stopped', [TimeSpan]::FromSeconds(20))
        }
        & sc.exe delete $serviceName | Out-Null
        if ($LASTEXITCODE -ne 0) {
            throw "Could not remove Windows service $serviceName (sc.exe exit $LASTEXITCODE)."
        }
    }
    exit 0
}

if ([string]::IsNullOrWhiteSpace($Executable) -or -not (Test-Path -LiteralPath $Executable -PathType Leaf)) {
    throw 'The KafiaNet SelfishNet service executable was not found.'
}

Set-ConfigDirectoryAcl

$existing = Get-Service -Name $serviceName -ErrorAction SilentlyContinue
if ($null -eq $existing) {
    $binaryPath = '"' + $Executable + '"'
    New-Service -Name $serviceName -BinaryPathName $binaryPath -DisplayName $displayName -Description 'Runs the KafiaNet SelfishNet packet engine independently of its user interface.' -StartupType Automatic | Out-Null
}
else {
    if ($existing.Status -ne 'Stopped') {
        Stop-Service -Name $serviceName -Force -ErrorAction Stop
        (Get-Service -Name $serviceName).WaitForStatus('Stopped', [TimeSpan]::FromSeconds(20))
    }
    $binaryPath = '"' + $Executable + '"'
    & sc.exe config $serviceName binPath= $binaryPath start= auto | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "Could not update service image path (sc.exe exit $LASTEXITCODE)."
    }
}

& sc.exe failure $serviceName reset= 86400 actions= restart/5000/restart/10000/restart/30000 | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw "Could not configure service recovery (sc.exe exit $LASTEXITCODE)."
}
& sc.exe failureflag $serviceName 1 | Out-Null
Start-Service -Name $serviceName
(Get-Service -Name $serviceName).WaitForStatus('Running', [TimeSpan]::FromSeconds(20))
Write-Output "Installed and started automatic service: $serviceName"
