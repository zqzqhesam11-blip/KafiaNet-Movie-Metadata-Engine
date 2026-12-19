$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if ([string]::IsNullOrWhiteSpace($env:ANDROID_HOME)) {
    throw 'ANDROID_HOME is required to compile the in-app private game receiver.'
}
if ([string]::IsNullOrWhiteSpace($env:JAVA_HOME)) {
    throw 'JAVA_HOME is required to compile the in-app private game receiver.'
}

$buildTools = Join-Path $env:ANDROID_HOME 'build-tools\35.0.0'
$androidJar = Join-Path $env:ANDROID_HOME 'platforms\android-35\android.jar'
$javac = Join-Path $env:JAVA_HOME 'bin\javac.exe'
$jar = Join-Path $env:JAVA_HOME 'bin\jar.exe'
$d8 = Join-Path $buildTools 'd8.bat'
$sourceDir = Join-Path $repoRoot 'android\private-game-receiver\src\main\java\com\kafianet\privategame'
$workDir = Join-Path $env:RUNNER_TEMP 'cnplayhub-private-game-receiver'
$classDir = Join-Path $workDir 'classes'
$dexDir = Join-Path $workDir 'dex'
$classJar = Join-Path $workDir 'private-game-receiver.jar'
$outputDir = Join-Path $repoRoot 'build\android_support\private_game_receiver'
$outputDex = Join-Path $outputDir 'classes.dex'

foreach ($required in @($androidJar, $javac, $jar, $d8)) {
    if (-not (Test-Path -LiteralPath $required -PathType Leaf)) {
        throw "Private game receiver build dependency is missing: $required"
    }
}
$javaSources = @(
    (Join-Path $sourceDir 'PrivateGameReceiverService.java'),
    (Join-Path $sourceDir 'PrivateGameControlActivity.java')
)
foreach ($source in $javaSources) {
    if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
        throw "Private game receiver Java source is missing: $source"
    }
}

if (Test-Path -LiteralPath $workDir) {
    Remove-Item -LiteralPath $workDir -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $classDir, $dexDir, $outputDir | Out-Null

Write-Host 'Compiling target-app private receiver Java sources against Android API 35...'
& $javac -encoding UTF-8 -source 8 -target 8 -Xlint:-options -bootclasspath $androidJar -d $classDir @javaSources
if ($LASTEXITCODE -ne 0) {
    throw 'Private game receiver javac compilation failed.'
}

Write-Host 'Packaging receiver classes for D8...'
& $jar cf $classJar -C $classDir .
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $classJar -PathType Leaf)) {
    throw 'Private game receiver class JAR creation failed.'
}

Write-Host 'Converting receiver classes into a standalone secondary DEX...'
& $d8 --min-api 19 --lib $androidJar --output $dexDir $classJar
if ($LASTEXITCODE -ne 0) {
    throw 'Private game receiver D8 conversion failed.'
}
$compiledDex = Join-Path $dexDir 'classes.dex'
if (-not (Test-Path -LiteralPath $compiledDex -PathType Leaf)) {
    throw 'Private game receiver classes.dex was not produced.'
}
$dexBytes = [System.IO.File]::ReadAllBytes($compiledDex)
if ($dexBytes.Length -lt 4096 -or
    [System.Text.Encoding]::ASCII.GetString($dexBytes, 0, 4) -cne ('dex' + [char]10) -or
    $dexBytes[4] -ne 48 -or $dexBytes[7] -ne 0) {
    throw "Private game receiver DEX is invalid or unexpectedly small: $($dexBytes.Length) bytes"
}
Copy-Item -LiteralPath $compiledDex -Destination $outputDex -Force

$hash = (Get-FileHash -LiteralPath $outputDex -Algorithm SHA256).Hash.ToLowerInvariant()
$size = (Get-Item -LiteralPath $outputDex).Length
Write-Host "PRIVATE_GAME_RECEIVER_DEX: $outputDex"
Write-Host "PRIVATE_GAME_RECEIVER_DEX_SIZE: $size"
Write-Host "PRIVATE_GAME_RECEIVER_DEX_SHA256: $hash"
Write-Host 'IN-APP PRIVATE GAME RECEIVER DEX BUILD: PASS' -ForegroundColor Green
