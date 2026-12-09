param(
    [Parameter(Mandatory = $true)]
    [string]$PhoneIp,
    [string]$FilePath
)

$ErrorActionPreference = "Stop"
$baseUrl = "http://{0}:43861" -f $PhoneIp
$control = New-Object System.Net.Sockets.UdpClient
$phoneEndpoint = New-Object System.Net.IPEndPoint([System.Net.IPAddress]::Parse($PhoneIp), 43860)
$startCommand = [System.Text.Encoding]::ASCII.GetBytes("CNPH/1 START")
[void]$control.Send($startCommand, $startCommand.Length, $phoneEndpoint)
Start-Sleep -Seconds 2

if (-not $FilePath) {
    $FilePath = Join-Path $env:TEMP "CNPlayHub-WiFi-Receiver-Test.txt"
    $testText = "CN PlayHub WiFi Receiver test" + [Environment]::NewLine +
        "Created: " + (Get-Date -Format o) + [Environment]::NewLine
    [System.IO.File]::WriteAllText($FilePath, $testText, [System.Text.Encoding]::UTF8)
}

if (-not (Test-Path -LiteralPath $FilePath -PathType Leaf)) {
    throw "Test file does not exist: $FilePath"
}

$file = Get-Item -LiteralPath $FilePath
Write-Host "Checking phone receiver at $baseUrl ..."
$health = Invoke-RestMethod -Uri "$baseUrl/health" -Method Get -TimeoutSec 15
$health | Format-List

if (-not $health.ok) {
    throw "Phone receiver health check failed."
}
if (-not $health.storage_ready) {
    throw "Phone storage permission is not ready. Allow CN PlayHub WiFi Receiver to manage all files, then retry."
}

$escapedName = [Uri]::EscapeDataString($file.Name)
$folderName = "اختبار الاستقبال"
$escapedFolder = [Uri]::EscapeDataString($folderName)
$uploadUrl = "$baseUrl/upload?folder=$escapedFolder&name=$escapedName"
$request = [System.Net.HttpWebRequest]::Create($uploadUrl)
$request.Method = "POST"
$request.ContentType = "application/octet-stream"
$request.ContentLength = $file.Length
$request.Timeout = 300000
$request.ReadWriteTimeout = 300000

$inputStream = $null
$outputStream = $null
$response = $null
try {
    $inputStream = [System.IO.File]::OpenRead($file.FullName)
    $outputStream = $request.GetRequestStream()
    $buffer = New-Object byte[] (1024 * 1024)
    $lastHeartbeat = Get-Date
    while (($read = $inputStream.Read($buffer, 0, $buffer.Length)) -gt 0) {
        $outputStream.Write($buffer, 0, $read)
        if (((Get-Date) - $lastHeartbeat).TotalSeconds -ge 5) {
            $heartbeat = [System.Text.Encoding]::ASCII.GetBytes("CNPH/1 HEARTBEAT")
            [void]$control.Send($heartbeat, $heartbeat.Length, $phoneEndpoint)
            $lastHeartbeat = Get-Date
        }
    }
    $outputStream.Flush()
    $outputStream.Close()
    $outputStream = $null

    $response = $request.GetResponse()
    $reader = New-Object System.IO.StreamReader($response.GetResponseStream())
    try {
        $result = $reader.ReadToEnd() | ConvertFrom-Json
        $result | Format-List
        if (-not $result.ok -or [long]$result.bytes -ne [long]$file.Length) {
            throw "Phone reported an incomplete or failed upload."
        }
        if ($result.folder -ne $folderName -or $result.path -notlike "*/كافية نت/*") {
            throw "Phone did not save into the shared KafiaNet folder: $($result.path)"
        }
    } finally {
        $reader.Dispose()
    }
} finally {
    if ($inputStream) { $inputStream.Dispose() }
    if ($outputStream) { $outputStream.Dispose() }
    if ($response) { $response.Dispose() }
}

Write-Host "UPLOAD TEST PASSED"
$stopCommand = [System.Text.Encoding]::ASCII.GetBytes("CNPH/1 STOP")
[void]$control.Send($stopCommand, $stopCommand.Length, $phoneEndpoint)
$control.Dispose()
