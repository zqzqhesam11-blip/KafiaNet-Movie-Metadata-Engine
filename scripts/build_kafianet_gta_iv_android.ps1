$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$workRoot = Join-Path $env:RUNNER_TEMP 'kafianet-gta-iv-android-build'
$upstream = Join-Path $workRoot 'LibertyRecompAndroid'
$sdlDir = Join-Path $upstream 'glue\rexglue-sdk-main\thirdparty\sdl3'
$patch = Join-Path $repoRoot 'android\kafianet-gta-iv\patches\kafianet-private-storage.patch'
$baseApk = Join-Path $workRoot 'LibertyRecompAndroid-v0.5.9.3.apk'
$apkUrl = 'https://github.com/vaduur/LibertyRecompAndroid/releases/download/v0.5.9.3/LibertyRecompAndroid-v0.5.9.3.apk'
$expectedBaseSha = '8444098e14fe22bf04e380a10a4e6c3c25bf731fc09c73deeae39dbecb41401d'
$expectedSignerSha = 'a40da80a59d170caa950cf15c18c454d47a39b26989d8b640ecd745ba71bf5dc'
$expectedUpstream = 'e6a8b0a5a0092a94662066941fb1dce76f19cfcb'
$expectedSdl = '0fb1177405bb4c35a6f0b7991744f98293ac27fc'

function Invoke-GitChecked {
    param([string[]]$Arguments, [string]$WorkingDirectory)
    Push-Location $WorkingDirectory
    try {
        & git @Arguments
        if ($LASTEXITCODE -ne 0) {
            throw "Git command failed: git $($Arguments -join ' ')"
        }
    }
    finally {
        Pop-Location
    }
}

New-Item -ItemType Directory -Force -Path $workRoot | Out-Null
if (Test-Path -LiteralPath $upstream) {
    Remove-Item -LiteralPath $upstream -Recurse -Force
}

Write-Host 'Cloning pinned Liberty Recompiled Android source...'
& git clone --depth 1 --branch v0.5.9.3 --filter=blob:none --sparse https://github.com/vaduur/LibertyRecompAndroid.git $upstream
if ($LASTEXITCODE -ne 0) { throw 'Could not clone LibertyRecompAndroid v0.5.9.3.' }
Invoke-GitChecked -Arguments @('sparse-checkout', 'set', 'os/android') -WorkingDirectory $upstream
$upstreamSha = (& git -C $upstream rev-parse HEAD).Trim()
if ($LASTEXITCODE -ne 0 -or $upstreamSha -ne $expectedUpstream) {
    throw "Unexpected Liberty Recompiled source revision: $upstreamSha"
}

Write-Host 'Checking out the exact SDL Android Java source revision...'
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $sdlDir) | Out-Null
& git clone --depth 1 --filter=blob:none --no-checkout https://github.com/libsdl-org/SDL.git $sdlDir
if ($LASTEXITCODE -ne 0) { throw 'Could not clone the pinned SDL source repository.' }
Invoke-GitChecked -Arguments @('fetch', '--depth', '1', 'origin', $expectedSdl) -WorkingDirectory $sdlDir
Invoke-GitChecked -Arguments @('checkout', '--detach', $expectedSdl) -WorkingDirectory $sdlDir
$sdlSha = (& git -C $sdlDir rev-parse HEAD).Trim()
if ($LASTEXITCODE -ne 0 -or $sdlSha -ne $expectedSdl) {
    throw "Unexpected SDL source revision: $sdlSha"
}

Write-Host 'Applying the KafiaNet private-storage patch...'
if (-not (Test-Path -LiteralPath $patch -PathType Leaf)) {
    throw "KafiaNet Android patch is missing: $patch"
}
Invoke-GitChecked -Arguments @('apply', '--check', $patch) -WorkingDirectory $upstream
Invoke-GitChecked -Arguments @('apply', $patch) -WorkingDirectory $upstream

# Compile the shared receiver into the game APK. It runs under this package's
# UID, so only this app writes files beneath its own protected filesDir.
$appDir = Join-Path $upstream 'os\android\app'
$receiverSource = Join-Path $repoRoot 'android\private-game-receiver\src\main\java\com\kafianet\privategame'
$receiverDestination = Join-Path $appDir 'src\main\java\com\kafianet\privategame'
if (-not (Test-Path -LiteralPath $receiverSource -PathType Container)) {
    throw "Shared in-app private receiver sources are missing: $receiverSource"
}
New-Item -ItemType Directory -Force -Path $receiverDestination | Out-Null
Copy-Item -Path (Join-Path $receiverSource '*.java') -Destination $receiverDestination -Force

# Declare only the in-package control Activity and its non-exported receiver service.
$manifestPath = Join-Path $appDir 'src\main\AndroidManifest.xml'
$manifest = New-Object System.Xml.XmlDocument
$manifest.PreserveWhitespace = $true
$manifest.Load($manifestPath)
$androidNs = 'http://schemas.android.com/apk/res/android'
$manifestRoot = $manifest.DocumentElement
$application = $manifestRoot.SelectSingleNode('application')
if ($null -eq $application) { throw 'GTA IV Android manifest has no application node.' }

foreach ($permission in @(
    'android.permission.INTERNET',
    'android.permission.WAKE_LOCK',
    'android.permission.FOREGROUND_SERVICE',
    'android.permission.FOREGROUND_SERVICE_DATA_SYNC'
)) {
    $present = $false
    foreach ($node in $manifestRoot.SelectNodes('uses-permission')) {
        if ($node.GetAttribute('name', $androidNs) -eq $permission) { $present = $true; break }
    }
    if (-not $present) {
        $node = $manifest.CreateElement('uses-permission')
        $node.SetAttribute('name', $androidNs, $permission)
        [void]$manifestRoot.AppendChild($node)
    }
}

$meta = $null
foreach ($node in $application.SelectNodes('meta-data')) {
    if ($node.GetAttribute('name', $androidNs) -eq 'com.kafianet.privategame.ROOT') {
        $meta = $node
        break
    }
}
if ($null -eq $meta) {
    $meta = $manifest.CreateElement('meta-data')
    $meta.SetAttribute('name', $androidNs, 'com.kafianet.privategame.ROOT')
    [void]$application.AppendChild($meta)
}
$meta.SetAttribute('value', $androidNs, 'install')

$activityName = 'com.kafianet.privategame.PrivateGameControlActivity'
$hasActivity = $false
foreach ($node in $application.SelectNodes('activity')) {
    if ($node.GetAttribute('name', $androidNs) -eq $activityName) { $hasActivity = $true; break }
}
if (-not $hasActivity) {
    $control = $manifest.CreateElement('activity')
    $control.SetAttribute('name', $androidNs, $activityName)
    $control.SetAttribute('exported', $androidNs, 'true')
    $control.SetAttribute('permission', $androidNs, 'android.permission.DUMP')
    $control.SetAttribute('excludeFromRecents', $androidNs, 'true')
    $control.SetAttribute('noHistory', $androidNs, 'true')
    $control.SetAttribute('theme', $androidNs, '@android:style/Theme.Translucent.NoTitleBar')
    [void]$application.AppendChild($control)
}

$serviceName = 'com.kafianet.privategame.PrivateGameReceiverService'
$hasService = $false
foreach ($node in $application.SelectNodes('service')) {
    if ($node.GetAttribute('name', $androidNs) -eq $serviceName) { $hasService = $true; break }
}
if (-not $hasService) {
    $service = $manifest.CreateElement('service')
    $service.SetAttribute('name', $androidNs, $serviceName)
    $service.SetAttribute('exported', $androidNs, 'false')
    $service.SetAttribute('stopWithTask', $androidNs, 'false')
    $service.SetAttribute('foregroundServiceType', $androidNs, 'dataSync')
    [void]$application.AppendChild($service)
}
$manifest.Save($manifestPath)
Write-Host 'GTA IV manifest now embeds the protected filesDir receiver (root=install).'

Write-Host 'Downloading and verifying the official upstream APK...'
Invoke-WebRequest -Uri $apkUrl -OutFile $baseApk -TimeoutSec 600 -Headers @{ 'User-Agent' = 'CNPlayHub GTA IV CI' }
$baseSha = (Get-FileHash -LiteralPath $baseApk -Algorithm SHA256).Hash.ToLowerInvariant()
if ($baseSha -ne $expectedBaseSha) {
    throw "Official upstream APK SHA-256 mismatch: $baseSha"
}

$appDir = Join-Path $upstream 'os\android\app'
$libDir = Join-Path $appDir 'src\main\jniLibs\arm64-v8a'
$resourcesDir = Join-Path $appDir 'src\main\assets\Resources'
New-Item -ItemType Directory -Force -Path $libDir | Out-Null
if (Test-Path -LiteralPath $resourcesDir) {
    Remove-Item -LiteralPath $resourcesDir -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $resourcesDir | Out-Null

Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.ZipFile
$archive = [System.IO.Compression.ZipFile]::OpenRead($baseApk)
try {
    $nativeEntries = @($archive.Entries | Where-Object {
        $_.FullName.StartsWith('lib/arm64-v8a/', [StringComparison]::Ordinal) -and
        -not [string]::IsNullOrWhiteSpace($_.Name)
    })
    $resourceEntries = @($archive.Entries | Where-Object {
        $_.FullName.StartsWith('assets/Resources/', [StringComparison]::Ordinal) -and
        -not [string]::IsNullOrWhiteSpace($_.Name)
    })
    if ($nativeEntries.Count -lt 3 -or $resourceEntries.Count -lt 1) {
        throw 'The verified upstream APK does not contain the expected native libraries and Resources.'
    }

    foreach ($entry in $nativeEntries) {
        $destination = Join-Path $libDir $entry.Name
        $input = $entry.Open()
        try {
            $output = [System.IO.File]::Create($destination)
            try { $input.CopyTo($output) } finally { $output.Dispose() }
        }
        finally { $input.Dispose() }
    }

    foreach ($entry in $resourceEntries) {
        $relative = $entry.FullName.Substring('assets/Resources/'.Length).Replace('/', '\')
        if ([string]::IsNullOrWhiteSpace($relative)) { continue }
        $destination = Join-Path $resourcesDir $relative
        $destinationDirectory = Split-Path -Parent $destination
        New-Item -ItemType Directory -Force -Path $destinationDirectory | Out-Null
        $input = $entry.Open()
        try {
            $output = [System.IO.File]::Create($destination)
            try { $input.CopyTo($output) } finally { $output.Dispose() }
        }
        finally { $input.Dispose() }
    }
}
finally {
    $archive.Dispose()
}

foreach ($required in @('libmain.so', 'libliberty_install.so', 'libvulkan.so')) {
    $path = Join-Path $libDir $required
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        throw "Required native library missing after extraction: $required"
    }
}
if (-not (Test-Path -LiteralPath $resourcesDir -PathType Container)) {
    throw 'Upstream Resources extraction failed.'
}

$androidProject = Join-Path $upstream 'os\android'
$localProperties = Join-Path $androidProject 'app\local.properties'
"sdk.dir=$($env:ANDROID_HOME.Replace('\', '\\'))" | Set-Content -LiteralPath $localProperties -Encoding ascii
$gradleWrapper = Join-Path $androidProject 'gradlew.bat'
if (-not (Test-Path -LiteralPath $gradleWrapper -PathType Leaf)) {
    throw 'Android Gradle wrapper is missing from the pinned upstream source.'
}
Push-Location $androidProject
try {
    & $gradleWrapper --no-daemon --stacktrace assembleRelease
    if ($LASTEXITCODE -ne 0) { throw 'KafiaNet GTA IV Android Release build failed.' }
}
finally {
    Pop-Location
}

$builtApk = Join-Path $androidProject 'app\build\outputs\apk\release\app-release-unsigned.apk'
if (-not (Test-Path -LiteralPath $builtApk -PathType Leaf)) {
    $builtApk = Join-Path $androidProject 'app\build\outputs\apk\release\app-release.apk'
}
if (-not (Test-Path -LiteralPath $builtApk -PathType Leaf)) {
    throw 'KafiaNet GTA IV Android APK was not produced.'
}
$aapt = Join-Path $env:ANDROID_HOME 'build-tools\35.0.0\aapt.exe'
$apksigner = Join-Path $env:ANDROID_HOME 'build-tools\35.0.0\apksigner.bat'
$zipalign = Join-Path $env:ANDROID_HOME 'build-tools\35.0.0\zipalign.exe'
$keytool = Join-Path $env:JAVA_HOME 'bin\keytool.exe'
if (-not (Test-Path -LiteralPath $aapt -PathType Leaf)) { throw 'Android aapt tool is missing.' }
if (-not (Test-Path -LiteralPath $apksigner -PathType Leaf)) { throw 'Android apksigner tool is missing.' }
if (-not (Test-Path -LiteralPath $zipalign -PathType Leaf)) { throw 'Android zipalign tool is missing.' }
if (-not (Test-Path -LiteralPath $keytool -PathType Leaf)) { throw 'JDK keytool is missing.' }

$badging = (& $aapt dump badging $builtApk | Out-String)
if ($LASTEXITCODE -ne 0 -or
    $badging -notmatch "package: name='com\.kafianet\.libertyrecomp' versionCode='20' versionName='0\.5\.9\.3-KafiaNet\.2'") {
    throw "KafiaNet GTA IV APK package/version validation failed: $badging"
}
if ($badging -notmatch "application-label:'KafiaNet GTA IV'") {
    throw "KafiaNet GTA IV application label validation failed: $badging"
}
# Build and align an unsigned APK, then sign it with the same pinned
# certificate used by the patched FIFA APK. Future game-app updates therefore
# retain one stable signer instead of depending on ephemeral CI debug keys.
$signingDir = Join-Path $workRoot 'stable-signing'
New-Item -ItemType Directory -Force -Path $signingDir | Out-Null
$privateKey = Join-Path $signingDir 'aosp-testkey.pk8'
$certificate = Join-Path $signingDir 'aosp-testkey.x509.pem'
Invoke-WebRequest -Uri 'https://android.googlesource.com/platform/build/+/refs/heads/main/target/product/security/testkey.pk8?format=TEXT' -OutFile (Join-Path $signingDir 'testkey.pk8.base64') -TimeoutSec 90 -Headers @{ 'User-Agent' = 'CNPlayHub Android Builder' }
Invoke-WebRequest -Uri 'https://android.googlesource.com/platform/build/+/refs/heads/main/target/product/security/testkey.x509.pem?format=TEXT' -OutFile (Join-Path $signingDir 'testkey.x509.pem.base64') -TimeoutSec 90 -Headers @{ 'User-Agent' = 'CNPlayHub Android Builder' }
$keyBytes = [Convert]::FromBase64String((Get-Content -LiteralPath (Join-Path $signingDir 'testkey.pk8.base64') -Raw).Trim())
$certBytes = [Convert]::FromBase64String((Get-Content -LiteralPath (Join-Path $signingDir 'testkey.x509.pem.base64') -Raw).Trim())
[System.IO.File]::WriteAllBytes($privateKey, $keyBytes)
[System.IO.File]::WriteAllBytes($certificate, $certBytes)
$certInfo = (& $keytool -printcert -file $certificate 2>&1 | Out-String)
$normalisedCertificateSha = ($certInfo -replace '[^0-9a-fA-F]', '').ToLowerInvariant()
if ($LASTEXITCODE -ne 0 -or
    -not $normalisedCertificateSha.Contains($expectedSignerSha)) {
    throw "Pinned KafiaNet signing certificate SHA-256 validation failed: $certInfo"
}

$alignedApk = Join-Path $workRoot 'KafiaNetGTAIV.aligned.apk'
$signedApk = Join-Path $workRoot 'KafiaNetGTAIV.signed.apk'
& $zipalign -f -P 16 4 $builtApk $alignedApk
if ($LASTEXITCODE -ne 0) { throw 'KafiaNet GTA IV APK zipalign failed.' }
& $zipalign -c -P 16 4 $alignedApk
if ($LASTEXITCODE -ne 0) { throw 'KafiaNet GTA IV APK zipalign verification failed.' }
& $apksigner sign --key $privateKey --cert $certificate --v1-signing-enabled true --v2-signing-enabled true --v3-signing-enabled true --out $signedApk $alignedApk
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $signedApk -PathType Leaf)) {
    throw 'KafiaNet GTA IV APK signing with the pinned key failed.'
}
$signerInfo = (& $apksigner verify --verbose --print-certs $signedApk 2>&1 | Out-String)
$normalisedApkSignerSha = ($signerInfo -replace '[^0-9a-fA-F]', '').ToLowerInvariant()
if ($LASTEXITCODE -ne 0 -or
    -not $normalisedApkSignerSha.Contains($expectedSignerSha)) {
    throw "KafiaNet GTA IV APK signer did not match the pinned fingerprint: $signerInfo"
}

$finalBadging = (& $aapt dump badging $signedApk | Out-String)
if ($LASTEXITCODE -ne 0 -or
    $finalBadging -notmatch "package: name='com\.kafianet\.libertyrecomp' versionCode='20' versionName='0\.5\.9\.3-KafiaNet\.2'") {
    throw "Final signed KafiaNet GTA IV APK identity validation failed: $finalBadging"
}
$manifestDump = (& $aapt dump xmltree $signedApk AndroidManifest.xml | Out-String)
foreach ($requiredComponent in @(
    'com.kafianet.privategame.PrivateGameControlActivity',
    'com.kafianet.privategame.PrivateGameReceiverService',
    'com.kafianet.privategame.ROOT'
)) {
    if ($manifestDump -notmatch [regex]::Escape($requiredComponent)) {
        throw "Final GTA IV APK is missing private receiver manifest element: $requiredComponent"
    }
}
if ($manifestDump -match 'Android/data') {
    throw 'Final GTA IV manifest unexpectedly refers to external Android/data receiver paths.'
}

$supportDir = Join-Path $repoRoot 'build\android_support'
New-Item -ItemType Directory -Force -Path $supportDir | Out-Null
$bundledApk = Join-Path $supportDir 'KafiaNetGTAIV.apk'
Copy-Item -LiteralPath $signedApk -Destination $bundledApk -Force
$apkHash = (Get-FileHash -LiteralPath $bundledApk -Algorithm SHA256).Hash.ToLowerInvariant()
$apkSize = (Get-Item -LiteralPath $bundledApk).Length
"$apkHash  KafiaNetGTAIV.apk" | Set-Content -LiteralPath ($bundledApk + '.sha256') -Encoding ascii
if ($apkSize -lt 5MB) { throw "Bundled KafiaNet GTA IV APK is unexpectedly small: $apkSize bytes" }
Write-Host "KAFIANET_GTA_IV_APK: $bundledApk"
Write-Host "KAFIANET_GTA_IV_APK_SIZE: $apkSize"
Write-Host "KAFIANET_GTA_IV_APK_SHA256: $apkHash"
Write-Host 'KAFIANET GTA IV ANDROID APK BUILD AND VERIFICATION: PASS' -ForegroundColor Green
