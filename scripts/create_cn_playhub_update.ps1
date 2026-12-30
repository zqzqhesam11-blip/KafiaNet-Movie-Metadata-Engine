[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$BaseZip,
    [Parameter(Mandatory = $true)][string]$CurrentBundleDir,
    [Parameter(Mandatory = $true)][string]$ApplyScript,
    [Parameter(Mandatory = $true)][string]$BaseTag,
    [Parameter(Mandatory = $true)][string]$TargetCommit,
    [Parameter(Mandatory = $true)][string]$OutputZip,
    [Parameter(Mandatory = $true)][string]$ChecksumPath,
    [string[]]$CompatibleBaseExeHashes = @()
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Get-RelativeBundlePath([string]$Root, [string]$FilePath) {
    $rootFull = [System.IO.Path]::GetFullPath($Root).TrimEnd('\', '/') + [System.IO.Path]::DirectorySeparatorChar
    $fileFull = [System.IO.Path]::GetFullPath($FilePath)
    if (-not $fileFull.StartsWith($rootFull, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "A bundle file escaped its root: $FilePath"
    }
    return $fileFull.Substring($rootFull.Length).Replace('\', '/')
}

foreach ($required in @($BaseZip, (Join-Path $CurrentBundleDir 'CN_PLAYHUB.exe'), $ApplyScript)) {
    if (-not (Test-Path -LiteralPath $required -PathType Leaf)) {
        throw "Required update input is missing: $required"
    }
}

$workRoot = Join-Path $env:RUNNER_TEMP ('cn-playhub-update-' + [Guid]::NewGuid().ToString('N'))
$baseRoot = Join-Path $workRoot 'base'
$packageRoot = Join-Path $workRoot 'package'
$payloadRoot = Join-Path $packageRoot 'payload'
New-Item -ItemType Directory -Force -Path $baseRoot, $payloadRoot | Out-Null

try {
    Expand-Archive -LiteralPath $BaseZip -DestinationPath $baseRoot -Force
    $baseExe = Join-Path $baseRoot 'CN_PLAYHUB.exe'
    if (-not (Test-Path -LiteralPath $baseExe -PathType Leaf)) {
        throw 'The previous portable package does not contain CN_PLAYHUB.exe at its root.'
    }

    $baseExeHash = (Get-FileHash -LiteralPath $baseExe -Algorithm SHA256).Hash.ToLowerInvariant()
    $baseRuntimeLibrary = Join-Path $baseRoot '_internal/base_library.zip'
    $targetRuntimeLibrary = Join-Path $CurrentBundleDir '_internal/base_library.zip'
    if (-not (Test-Path -LiteralPath $baseRuntimeLibrary -PathType Leaf) -or -not (Test-Path -LiteralPath $targetRuntimeLibrary -PathType Leaf)) {
        throw 'The exact base or newly built Python runtime library (_internal/base_library.zip) is missing.'
    }
    $baseRuntimeHash = (Get-FileHash -LiteralPath $baseRuntimeLibrary -Algorithm SHA256).Hash.ToLowerInvariant()
    $targetRuntimeHash = (Get-FileHash -LiteralPath $targetRuntimeLibrary -Algorithm SHA256).Hash.ToLowerInvariant()
    Write-Host "BASE PYTHON RUNTIME LIBRARY SHA256: $baseRuntimeHash"
    Write-Host "TARGET PYTHON RUNTIME LIBRARY SHA256: $targetRuntimeHash"
    $targetExe = Join-Path $CurrentBundleDir 'CN_PLAYHUB.exe'
    $targetExeHash = (Get-FileHash -LiteralPath $targetExe -Algorithm SHA256).Hash.ToLowerInvariant()
    $compatibleBaseHashes = @(
        $CompatibleBaseExeHashes |
        ForEach-Object { ([string]$_).Trim().ToLowerInvariant() } |
        Where-Object { -not [string]::IsNullOrWhiteSpace($_) } |
        Select-Object -Unique
    )
    foreach ($compatibleHash in $compatibleBaseHashes) {
        if ($compatibleHash -notmatch '^[a-f0-9]{64}
    foreach ($file in Get-ChildItem -LiteralPath $baseRoot -Recurse -File) {
        $relative = Get-RelativeBundlePath -Root $baseRoot -FilePath $file.FullName
        $baseMap[$relative] = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    }

    $changes = [System.Collections.Generic.List[object]]::new()
    foreach ($file in Get-ChildItem -LiteralPath $CurrentBundleDir -Recurse -File) {
        $relative = Get-RelativeBundlePath -Root $CurrentBundleDir -FilePath $file.FullName
        $digest = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        $isChanged = (-not $baseMap.ContainsKey($relative)) -or ($baseMap[$relative] -ne $digest)
        if (-not $isChanged) { continue }

        # Pip-generated RECORD/REQUESTED files are install bookkeeping, not runtime resources.
        # Exclude only these metadata files; retain all changed runtime dependencies.
        if ($relative -match '(?i)\.dist-info/(RECORD|REQUESTED)$') {
            Write-Host "IGNORED PACKAGE-MANAGER METADATA: $relative"
            continue
        }

        $segments = $relative.Split('/')
        if ($relative.StartsWith('/') -or $segments -contains '..' -or $segments -contains '.' -or $segments -contains '') {
            throw "Unsafe bundle-relative path: $relative"
        }

        $payloadFile = Join-Path $payloadRoot ($relative.Replace('/', [System.IO.Path]::DirectorySeparatorChar))
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $payloadFile) | Out-Null
        Copy-Item -LiteralPath $file.FullName -Destination $payloadFile -Force

        $baseDigest = if ($baseMap.ContainsKey($relative)) { $baseMap[$relative] } else { '<missing>' }
        Write-Host "DIFF FILE: $relative | BASE SHA256: $baseDigest | TARGET SHA256: $digest | SIZE: $($file.Length)"

        [void]$changes.Add([ordered]@{
            path = $relative
            sha256 = $digest
            length = [int64]$file.Length
        })
    }

    if ($changes.Count -eq 0) {
        throw 'The new CN PlayHub bundle contains no changed files compared with the selected base release.'
    }

    Copy-Item -LiteralPath $ApplyScript -Destination (Join-Path $packageRoot 'Apply_Update.ps1') -Force
    @'
@echo off
setlocal
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Apply_Update.ps1"
set "UPDATE_EXIT=%ERRORLEVEL%"
if not "%UPDATE_EXIT%"=="0" pause
exit /b %UPDATE_EXIT%
'@ | Set-Content -LiteralPath (Join-Path $packageRoot 'Update_CN_PLAYHUB.cmd') -Encoding ascii

    @"
تحديث CN PlayHub التفاضلي

1) أغلق CN PlayHub بالكامل قبل تشغيل التحديث.
2) فك ضغط هذا الملف كاملًا في مجلد عادي.
3) شغّل Update_CN_PLAYHUB.cmd.
4) وافق على نافذة صلاحيات مسؤول Windows عند ظهورها.
5) انتظر رسالة نجاح التحديث.

هذا التحديث ينسخ الملفات التي تغيرت فقط من الإصدار الأساسي المحدد داخل manifest.json.
يتحقق من بصمة CN_PLAYHUB.exe قبل التعديل، ويرفض الإصدار غير المطابق.
لا يحذف ملفات من مجلد التطبيق، ولا يحذف اللعبة أو إعدادات المستخدم أو سجلاته.
تُحفظ نسخ الملفات المستبدلة في LocalAppData\CN PlayHub\UpdateBackups.
إذا كانت نسخة البرنامج المثبتة أقدم أو مختلفة، لا تفرض التحديث؛ استخدم المثبت الكامل مرة واحدة.
"@ | Set-Content -LiteralPath (Join-Path $packageRoot 'README_AR.txt') -Encoding utf8

    $manifest = [ordered]@{
        schema_version = 1
        product = 'CN PlayHub'
        base_release_tag = $BaseTag
        base_exe_sha256 = $baseExeHash
        target_commit = $TargetCommit
        target_exe_sha256 = $targetExeHash
        changed_file_count = $changes.Count
        files = @($changes.ToArray())
    }
    if ($compatibleBaseHashes.Count -gt 0) {
        $manifest.compatible_base_exe_sha256 = @($compatibleBaseHashes)
    }
    [System.IO.File]::WriteAllText(
        (Join-Path $packageRoot 'manifest.json'),
        ($manifest | ConvertTo-Json -Depth 8),
        [System.Text.UTF8Encoding]::new($false)
    )

    $outputParent = Split-Path -Parent $OutputZip
    if ($outputParent) { New-Item -ItemType Directory -Force -Path $outputParent | Out-Null }
    if (Test-Path -LiteralPath $OutputZip) { Remove-Item -LiteralPath $OutputZip -Force }
    Compress-Archive -Path (Join-Path $packageRoot '*') -DestinationPath $OutputZip -CompressionLevel Optimal

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [System.IO.Compression.ZipFile]::OpenRead($OutputZip)
    try {
        $names = @($archive.Entries | ForEach-Object { $_.FullName.Replace('\', '/') })
        foreach ($requiredEntry in @('Apply_Update.ps1', 'Update_CN_PLAYHUB.cmd', 'README_AR.txt', 'manifest.json')) {
            if ($names -notcontains $requiredEntry) {
                throw "Update archive is missing required entry: $requiredEntry"
            }
        }
        $payloadEntries = @($archive.Entries | Where-Object {
            $entryPath = $_.FullName.Replace('\', '/')
            $entryPath.StartsWith('payload/', [System.StringComparison]::OrdinalIgnoreCase) -and -not $entryPath.EndsWith('/')
        })
        Write-Host "UPDATE ARCHIVE PAYLOAD FILE ENTRIES: $($payloadEntries.Count)"
        if ($payloadEntries.Count -ne $changes.Count) {
            throw "Update archive payload count mismatch. Expected $($changes.Count), got $($payloadEntries.Count)."
        }
        foreach ($change in $changes) {
            $entryName = 'payload/' + [string]$change.path
            if ($names -notcontains $entryName) {
                throw "Update archive is missing changed file: $entryName"
            }
        }
    } finally {
        $archive.Dispose()
    }

    $updateSize = (Get-Item -LiteralPath $OutputZip).Length
    $portableSize = (Get-Item -LiteralPath $BaseZip).Length
    $updateHash = (Get-FileHash -LiteralPath $OutputZip -Algorithm SHA256).Hash.ToLowerInvariant()
    "SHA256  CN_PLAYHUB_Update.zip  $updateHash" |
        Set-Content -LiteralPath $ChecksumPath -Encoding ascii

    Write-Host "BASE RELEASE: $BaseTag"
    Write-Host "BASE EXE SHA256: $baseExeHash"
    Write-Host "TARGET EXE SHA256: $targetExeHash"
    foreach ($compatibleHash in $compatibleBaseHashes) {
        Write-Host "ADDITIONAL ACCEPTED BASE EXE SHA256: $compatibleHash"
    }
    Write-Host "CHANGED FILES: $($changes.Count)"
    Write-Host ("UPDATE ZIP SIZE: {0:N2} MB" -f ($updateSize / 1MB))
    Write-Host ("BASE PORTABLE ZIP SIZE: {0:N2} MB" -f ($portableSize / 1MB))
    Write-Host "UPDATE ZIP SHA256: $updateHash"
    Write-Host 'DIFFERENTIAL UPDATE PACKAGE: PASS' -ForegroundColor Green
}
finally {
    if (Test-Path -LiteralPath $workRoot) {
        Remove-Item -LiteralPath $workRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
 -or $compatibleHash -eq $baseExeHash -or $compatibleHash -eq $targetExeHash) {
            throw "Invalid or redundant compatible base executable SHA256: $compatibleHash"
        }
    }

    $baseMap = @{}
    foreach ($file in Get-ChildItem -LiteralPath $baseRoot -Recurse -File) {
        $relative = Get-RelativeBundlePath -Root $baseRoot -FilePath $file.FullName
        $baseMap[$relative] = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    }

    $changes = [System.Collections.Generic.List[object]]::new()
    foreach ($file in Get-ChildItem -LiteralPath $CurrentBundleDir -Recurse -File) {
        $relative = Get-RelativeBundlePath -Root $CurrentBundleDir -FilePath $file.FullName
        $digest = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        $isChanged = (-not $baseMap.ContainsKey($relative)) -or ($baseMap[$relative] -ne $digest)
        if (-not $isChanged) { continue }

        # Pip-generated RECORD/REQUESTED files are install bookkeeping, not runtime resources.
        # Exclude only these metadata files; retain all changed runtime dependencies.
        if ($relative -match '(?i)\.dist-info/(RECORD|REQUESTED)$') {
            Write-Host "IGNORED PACKAGE-MANAGER METADATA: $relative"
            continue
        }

        $segments = $relative.Split('/')
        if ($relative.StartsWith('/') -or $segments -contains '..' -or $segments -contains '.' -or $segments -contains '') {
            throw "Unsafe bundle-relative path: $relative"
        }

        $payloadFile = Join-Path $payloadRoot ($relative.Replace('/', [System.IO.Path]::DirectorySeparatorChar))
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $payloadFile) | Out-Null
        Copy-Item -LiteralPath $file.FullName -Destination $payloadFile -Force

        $baseDigest = if ($baseMap.ContainsKey($relative)) { $baseMap[$relative] } else { '<missing>' }
        Write-Host "DIFF FILE: $relative | BASE SHA256: $baseDigest | TARGET SHA256: $digest | SIZE: $($file.Length)"

        [void]$changes.Add([ordered]@{
            path = $relative
            sha256 = $digest
            length = [int64]$file.Length
        })
    }

    if ($changes.Count -eq 0) {
        throw 'The new CN PlayHub bundle contains no changed files compared with the selected base release.'
    }

    Copy-Item -LiteralPath $ApplyScript -Destination (Join-Path $packageRoot 'Apply_Update.ps1') -Force
    @'
@echo off
setlocal
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Apply_Update.ps1"
set "UPDATE_EXIT=%ERRORLEVEL%"
if not "%UPDATE_EXIT%"=="0" pause
exit /b %UPDATE_EXIT%
'@ | Set-Content -LiteralPath (Join-Path $packageRoot 'Update_CN_PLAYHUB.cmd') -Encoding ascii

    @"
تحديث CN PlayHub التفاضلي

1) أغلق CN PlayHub بالكامل قبل تشغيل التحديث.
2) فك ضغط هذا الملف كاملًا في مجلد عادي.
3) شغّل Update_CN_PLAYHUB.cmd.
4) وافق على نافذة صلاحيات مسؤول Windows عند ظهورها.
5) انتظر رسالة نجاح التحديث.

هذا التحديث ينسخ الملفات التي تغيرت فقط من الإصدار الأساسي المحدد داخل manifest.json.
يتحقق من بصمة CN_PLAYHUB.exe قبل التعديل، ويرفض الإصدار غير المطابق.
لا يحذف ملفات من مجلد التطبيق، ولا يحذف اللعبة أو إعدادات المستخدم أو سجلاته.
تُحفظ نسخ الملفات المستبدلة في LocalAppData\CN PlayHub\UpdateBackups.
إذا كانت نسخة البرنامج المثبتة أقدم أو مختلفة، لا تفرض التحديث؛ استخدم المثبت الكامل مرة واحدة.
"@ | Set-Content -LiteralPath (Join-Path $packageRoot 'README_AR.txt') -Encoding utf8

    $manifest = [ordered]@{
        schema_version = 1
        product = 'CN PlayHub'
        base_release_tag = $BaseTag
        base_exe_sha256 = $baseExeHash
        target_commit = $TargetCommit
        target_exe_sha256 = $targetExeHash
        changed_file_count = $changes.Count
        files = @($changes.ToArray())
    }
    [System.IO.File]::WriteAllText(
        (Join-Path $packageRoot 'manifest.json'),
        ($manifest | ConvertTo-Json -Depth 8),
        [System.Text.UTF8Encoding]::new($false)
    )

    $outputParent = Split-Path -Parent $OutputZip
    if ($outputParent) { New-Item -ItemType Directory -Force -Path $outputParent | Out-Null }
    if (Test-Path -LiteralPath $OutputZip) { Remove-Item -LiteralPath $OutputZip -Force }
    Compress-Archive -Path (Join-Path $packageRoot '*') -DestinationPath $OutputZip -CompressionLevel Optimal

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [System.IO.Compression.ZipFile]::OpenRead($OutputZip)
    try {
        $names = @($archive.Entries | ForEach-Object { $_.FullName.Replace('\', '/') })
        foreach ($requiredEntry in @('Apply_Update.ps1', 'Update_CN_PLAYHUB.cmd', 'README_AR.txt', 'manifest.json')) {
            if ($names -notcontains $requiredEntry) {
                throw "Update archive is missing required entry: $requiredEntry"
            }
        }
        $payloadEntries = @($archive.Entries | Where-Object {
            $entryPath = $_.FullName.Replace('\', '/')
            $entryPath.StartsWith('payload/', [System.StringComparison]::OrdinalIgnoreCase) -and -not $entryPath.EndsWith('/')
        })
        Write-Host "UPDATE ARCHIVE PAYLOAD FILE ENTRIES: $($payloadEntries.Count)"
        if ($payloadEntries.Count -ne $changes.Count) {
            throw "Update archive payload count mismatch. Expected $($changes.Count), got $($payloadEntries.Count)."
        }
        foreach ($change in $changes) {
            $entryName = 'payload/' + [string]$change.path
            if ($names -notcontains $entryName) {
                throw "Update archive is missing changed file: $entryName"
            }
        }
    } finally {
        $archive.Dispose()
    }

    $updateSize = (Get-Item -LiteralPath $OutputZip).Length
    $portableSize = (Get-Item -LiteralPath $BaseZip).Length
    $updateHash = (Get-FileHash -LiteralPath $OutputZip -Algorithm SHA256).Hash.ToLowerInvariant()
    "SHA256  CN_PLAYHUB_Update.zip  $updateHash" |
        Set-Content -LiteralPath $ChecksumPath -Encoding ascii

    Write-Host "BASE RELEASE: $BaseTag"
    Write-Host "BASE EXE SHA256: $baseExeHash"
    Write-Host "TARGET EXE SHA256: $targetExeHash"
    Write-Host "CHANGED FILES: $($changes.Count)"
    Write-Host ("UPDATE ZIP SIZE: {0:N2} MB" -f ($updateSize / 1MB))
    Write-Host ("BASE PORTABLE ZIP SIZE: {0:N2} MB" -f ($portableSize / 1MB))
    Write-Host "UPDATE ZIP SHA256: $updateHash"
    Write-Host 'DIFFERENTIAL UPDATE PACKAGE: PASS' -ForegroundColor Green
}
finally {
    if (Test-Path -LiteralPath $workRoot) {
        Remove-Item -LiteralPath $workRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
