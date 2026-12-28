[CmdletBinding()]
param(
    [Parameter()]
    [string]$OutputDirectory = (Join-Path $env:TEMP "UnrealReZen-win-x64"),

    [Parameter()]
    [string]$OodleDllPath = ""
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$ExpectedReZenCommit = "bf9e8de4abb63b80267f3895bbb83e8b86f53df5"
$ExpectedCue4ParseCommit = "9539d4d86aef568f27957796249891d125d2c223"

$repositoryRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\.."))
$sourceRoot = Join-Path $repositoryRoot "tools\vendor\UnrealReZen"
$cue4ParseRoot = Join-Path $sourceRoot "external\CUE4Parse"
$project = Join-Path $sourceRoot "UnrealReZen\UnrealReZen.csproj"

if (!(Test-Path $project)) {
    throw "UnrealReZen source submodule is missing. Run: git submodule update --init --depth 1 tools/vendor/UnrealReZen"
}
if (!(Test-Path (Join-Path $cue4ParseRoot "CUE4Parse\CUE4Parse.csproj"))) {
    throw "CUE4Parse source submodule is missing. Initialize external/CUE4Parse inside tools/vendor/UnrealReZen."
}

$rezenCommit = (& git -C $sourceRoot rev-parse HEAD).Trim()
if ($LASTEXITCODE -ne 0 -or $rezenCommit -ne $ExpectedReZenCommit) {
    throw "Unexpected UnrealReZen source revision: $rezenCommit"
}

$cueCommit = (& git -C $cue4ParseRoot rev-parse HEAD).Trim()
if ($LASTEXITCODE -ne 0 -or $cueCommit -ne $ExpectedCue4ParseCommit) {
    throw "Unexpected CUE4Parse source revision: $cueCommit"
}

$programFile = Join-Path $sourceRoot "UnrealReZen\\Program.cs"
$programText = Get-Content -LiteralPath $programFile -Raw
$localizationCall = "provider.LoadLocalization(ELanguage.English);"
$localizationMatches = [regex]::Matches($programText, [regex]::Escape($localizationCall))
if ($localizationMatches.Count -ne 1) {
    throw "Expected exactly one English localization call in the pinned Program.cs; found $($localizationMatches.Count)"
}
$localizationFallback = @'
try
            {
                provider.LoadLocalization(ELanguage.English);
            }
            catch (System.Collections.Generic.KeyNotFoundException)
            {
                Log.Warning("English localization data is not present in the mounted archives; continuing without localization.");
            }
'@
$programText = $programText.Replace($localizationCall, $localizationFallback.TrimEnd())
Set-Content -LiteralPath $programFile -Value $programText -Encoding UTF8
Write-Host "Applied narrowly-scoped optional English-localization compatibility patch."

if (!(Get-Command dotnet -ErrorAction SilentlyContinue)) {
    throw ".NET 8 SDK is required. GitHub Actions installs it automatically; locally install the .NET 8 SDK first."
}

$outputPath = [System.IO.Path]::GetFullPath($OutputDirectory)
if (Test-Path $outputPath) {
    Remove-Item -LiteralPath $outputPath -Recurse -Force
}
New-Item -ItemType Directory -Path $outputPath -Force | Out-Null

Write-Host "UnrealReZen source: $rezenCommit"
Write-Host "CUE4Parse source:   $cueCommit"
Write-Host "Output:             $outputPath"

& dotnet restore $project --runtime win-x64
if ($LASTEXITCODE -ne 0) {
    throw "dotnet restore failed with exit code $LASTEXITCODE"
}

$publishArgs = @(
    "publish", $project,
    "--configuration", "Release",
    "--runtime", "win-x64",
    "--self-contained", "true",
    "--no-restore",
    "--output", $outputPath,
    "-p:PublishSingleFile=false",
    "-p:PublishTrimmed=false"
)
& dotnet @publishArgs
if ($LASTEXITCODE -ne 0) {
    throw "dotnet publish failed with exit code $LASTEXITCODE"
}

$executable = Join-Path $outputPath "UnrealReZen.exe"
if (!(Test-Path $executable)) {
    throw "Published executable was not created: $executable"
}

# CommandLineParser prints the requested help page but this pinned Program.Main
# leaves its default ExitError (1) unchanged when --help is handled as NotParsed.
# Therefore validate the actual help output and required options, not exit code 1.
$helpText = (& $executable --help 2>&1 | Out-String)
$helpExitCode = $LASTEXITCODE
if ($helpExitCode -notin @(0, 1) -or [string]::IsNullOrWhiteSpace($helpText)) {
    Write-Host $helpText
    throw "The published executable did not produce a valid --help response (exit code $helpExitCode)"
}
if ($helpText -notmatch "(?im)^\s*USAGE:") {
    Write-Host $helpText
    throw "The published executable did not display its CLI usage page"
}
$requiredOptions = @("--encrypt-output", "--container-id", "--game-dir-top-only")
foreach ($requiredOption in $requiredOptions) {
    if ($helpText -notmatch [regex]::Escape($requiredOption)) {
        Write-Host $helpText
        throw "The published executable is missing CLI option $requiredOption"
    }
}

$rezenLicense = Join-Path $sourceRoot "LICENSE"
if (Test-Path $rezenLicense) {
    Copy-Item -LiteralPath $rezenLicense -Destination (Join-Path $outputPath "LICENSE-GPL-3.0.txt") -Force
}
$cueLicense = Join-Path $cue4ParseRoot "LICENSE"
if (Test-Path $cueLicense) {
    Copy-Item -LiteralPath $cueLicense -Destination (Join-Path $outputPath "LICENSE-CUE4Parse.txt") -Force
}

$sourceInfo = @(
    "UnrealReZen source repository: https://github.com/rm-NoobInCoding/UnrealReZen"
    "UnrealReZen commit: $rezenCommit"
    "CUE4Parse source repository: https://github.com/FabianFG/CUE4Parse"
    "CUE4Parse commit: $cueCommit"
    "License: UnrealReZen is GPL-3.0; see LICENSE-GPL-3.0.txt."
    "Build: Windows x64, .NET 8, self-contained."
    "CLI smoke test: --help output; required options checked: $($requiredOptions -join ', ')."
    "The pinned CLI returns exit code 1 for --help after printing usage; output content is validated."
    "Build-time compatibility patch: missing English localization table is treated as optional; archive read and pack errors remain fatal."
    "The CUE4Parse native acceleration submodules are intentionally not cloned; the CUE4Parse project treats that native build as optional."
    "The game-specific oo2core_9_win64.dll is not redistributed in this package."
)
$sourceInfo | Set-Content -LiteralPath (Join-Path $outputPath "SOURCE_INFO.txt") -Encoding UTF8

if (![string]::IsNullOrWhiteSpace($OodleDllPath)) {
    if (!(Test-Path -LiteralPath $OodleDllPath -PathType Leaf)) {
        throw "Oodle DLL not found: $OodleDllPath"
    }
    Copy-Item -LiteralPath $OodleDllPath -Destination (Join-Path $outputPath "oo2core_9_win64.dll") -Force
    Write-Host "Copied local Oodle DLL into the build package."
}

$exeHash = (Get-FileHash -LiteralPath $executable -Algorithm SHA256).Hash
Write-Host "BUILD_OK"
Write-Host "EXE=$executable"
Write-Host "EXE_SHA256=$exeHash"
Write-Host "HELP_OPTIONS_VERIFIED=$($requiredOptions -join ', ')"

# Clear the expected --help parser exit code so the calling GitHub Actions shell sees this successful script as exit 0.
$global:LASTEXITCODE = 0
