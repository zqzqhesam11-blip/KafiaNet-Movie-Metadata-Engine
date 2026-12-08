$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$gradleVersion = "8.13"
$expectedGradleSha256 = "20f1b1176237254a6fc204d8434196fa11a4cfb387567519c61556e8710aed78"
$toolsRoot = Join-Path $env:LOCALAPPDATA "CNPlayHubBuildTools"
$gradleHome = Join-Path $toolsRoot "gradle-$gradleVersion"
$gradleExe = Join-Path $gradleHome "bin\gradle.bat"
$gradleZip = Join-Path $toolsRoot "gradle-$gradleVersion-bin.zip"
$partialZip = "$gradleZip.download"

if (-not $env:JAVA_HOME -or -not (Test-Path (Join-Path $env:JAVA_HOME "bin\java.exe"))) {
    $androidStudioJbr = Join-Path $env:ProgramFiles "Android\Android Studio\jbr"
    if (Test-Path (Join-Path $androidStudioJbr "bin\java.exe")) {
        $env:JAVA_HOME = $androidStudioJbr
    } else {
        throw "JDK 17 or newer was not found. Install Android Studio or set JAVA_HOME."
    }
}

$env:PATH = (Join-Path $env:JAVA_HOME "bin") + ";" + $env:PATH

if (-not $env:ANDROID_HOME) {
    $env:ANDROID_HOME = Join-Path $env:LOCALAPPDATA "Android\Sdk"
}
$env:ANDROID_SDK_ROOT = $env:ANDROID_HOME

$androidJar = Join-Path $env:ANDROID_HOME "platforms\android-36\android.jar"
if (-not (Test-Path $androidJar)) {
    throw "Android SDK platform 36 is missing: $androidJar"
}

New-Item -ItemType Directory -Force -Path $toolsRoot | Out-Null

if (-not (Test-Path $gradleExe)) {
    $downloadRequired = $true
    if (Test-Path $gradleZip) {
        $existingHash = (Get-FileHash -Algorithm SHA256 $gradleZip).Hash.ToLowerInvariant()
        if ($existingHash -eq $expectedGradleSha256) {
            $downloadRequired = $false
            Write-Host "Verified cached Gradle distribution SHA-256."
        } else {
            Remove-Item -LiteralPath $gradleZip -Force
            Write-Warning "Removed an incomplete or invalid cached Gradle ZIP."
        }
    }

    if ($downloadRequired) {
        $downloadUrls = @(
            "https://mirrors.huaweicloud.com/gradle/gradle-$gradleVersion-bin.zip",
            "https://services.gradle.org/distributions/gradle-$gradleVersion-bin.zip"
        )
        $downloaded = $false

        foreach ($downloadUrl in $downloadUrls) {
            Remove-Item -LiteralPath $partialZip -Force -ErrorAction SilentlyContinue
            Write-Host "Downloading Gradle $gradleVersion from $downloadUrl ..."
            & curl.exe --fail --location --silent --show-error --retry 2 --retry-all-errors --connect-timeout 20 --max-time 1200 --output $partialZip $downloadUrl

            if ($LASTEXITCODE -ne 0 -or -not (Test-Path $partialZip)) {
                Write-Warning "Download failed from $downloadUrl."
                continue
            }

            $downloadHash = (Get-FileHash -Algorithm SHA256 $partialZip).Hash.ToLowerInvariant()
            if ($downloadHash -ne $expectedGradleSha256) {
                Remove-Item -LiteralPath $partialZip -Force
                Write-Warning "SHA-256 mismatch from $downloadUrl; trying the next source."
                continue
            }

            Move-Item -LiteralPath $partialZip -Destination $gradleZip -Force
            $downloaded = $true
            Write-Host "Gradle distribution SHA-256 verified."
            break
        }

        if (-not $downloaded) {
            throw "Could not download a verified Gradle $gradleVersion distribution from any configured source."
        }
    }

    Write-Host "Extracting Gradle $gradleVersion..."
    Expand-Archive -LiteralPath $gradleZip -DestinationPath $toolsRoot -Force
}

if (-not (Test-Path $gradleExe)) {
    throw "Gradle executable was not found after extraction: $gradleExe"
}

Push-Location $projectRoot
try {
    Write-Host "Building CN PlayHub WiFi Receiver (debug APK)..."
    & $gradleExe --no-daemon --stacktrace --project-dir $projectRoot :app:assembleDebug
    if ($LASTEXITCODE -ne 0) {
        throw "Gradle build failed with exit code $LASTEXITCODE"
    }

    $apk = Join-Path $projectRoot "app\build\outputs\apk\debug\app-debug.apk"
    if (-not (Test-Path $apk)) {
        throw "Gradle reported success but APK was not created: $apk"
    }

    Write-Host ""
    Write-Host "BUILD SUCCESS"
    Get-Item $apk | Select-Object FullName, Length, LastWriteTime
    Get-FileHash -Algorithm SHA256 $apk | Format-List
    Write-Host "Install command:"
    Write-Host ('& "' + (Join-Path $env:ANDROID_HOME "platform-tools\adb.exe") + '" install -r "' + $apk + '"')
} finally {
    Pop-Location
}
