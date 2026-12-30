$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Show-UpdateMessage([string]$Message) {
    Write-Host $Message -ForegroundColor Cyan
}

# Canonicalize install-folder paths so registry values with/without a trailing
# separator resolve to one candidate instead of appearing as separate installs.
function Get-CnPlayHubNormalizedRoot([string]$Path) {
    if ([string]::IsNullOrWhiteSpace($Path)) { return '' }
    $normalized = [System.IO.Path]::GetFullPath($Path.Trim())
    $pathRoot = [System.IO.Path]::GetPathRoot($normalized)
    if ($normalized.Length -gt $pathRoot.Length) {
        $normalized = $normalized.TrimEnd([char[]]@('\', '/'))
    }
    return $normalized
}

# Pass ACL arguments through one explicitly quoted Win32 command line for paths containing spaces.
function Invoke-CnPlayHubIcacls([string]$Executable, [string]$TargetPath, [string]$Operation, [string]$Sid) {
    $normalizedTarget = [string]$TargetPath
    $normalizedTarget = $normalizedTarget.Trim()
    if (($normalizedTarget.StartsWith('"') -and $normalizedTarget.EndsWith('"')) -or
        ($normalizedTarget.StartsWith("'") -and $normalizedTarget.EndsWith("'"))) {
        $normalizedTarget = $normalizedTarget.Substring(1, $normalizedTarget.Length - 2)
    }
    $normalizedTarget = [System.IO.Path]::GetFullPath($normalizedTarget)
    $pathRoot = [System.IO.Path]::GetPathRoot($normalizedTarget)
    if ($normalizedTarget.Length -gt $pathRoot.Length) {
        # A trailing backslash immediately before a closing quote escapes that quote
        # in Windows command-line parsing (e.g. "C:\Program Files\CN PlayHub\").
        $normalizedTarget = $normalizedTarget.TrimEnd([char[]]@('\', '/'))
    }
    if (-not (Test-Path -LiteralPath $normalizedTarget -PathType Container)) {
        throw "CN PlayHub installation directory does not exist: $normalizedTarget"
    }

    # Start-Process receives one explicitly quoted Win32 command-line string.
    # This avoids native-argument parsing differences for Program Files paths.
    $argumentLine = '"{0}" /{1} "{2}" /Q' -f $normalizedTarget, $Operation, $Sid
    $stdoutPath = Join-Path $env:TEMP ('cn-playhub-icacls-' + [Guid]::NewGuid().ToString('N') + '.out')
    $stderrPath = Join-Path $env:TEMP ('cn-playhub-icacls-' + [Guid]::NewGuid().ToString('N') + '.err')
    try {
        $process = Start-Process -FilePath $Executable -ArgumentList $argumentLine -Wait -PassThru -NoNewWindow -RedirectStandardOutput $stdoutPath -RedirectStandardError $stderrPath
        $stdout = ''
        if (Test-Path -LiteralPath $stdoutPath) {
            $stdoutRaw = Get-Content -LiteralPath $stdoutPath -Raw -ErrorAction SilentlyContinue
            if ($null -ne $stdoutRaw) { $stdout = ([string]$stdoutRaw).Trim() }
        }
        $stderr = ''
        if (Test-Path -LiteralPath $stderrPath) {
            $stderrRaw = Get-Content -LiteralPath $stderrPath -Raw -ErrorAction SilentlyContinue
            if ($null -ne $stderrRaw) { $stderr = ([string]$stderrRaw).Trim() }
        }
        if ($process.ExitCode -ne 0) {
            $detail = (@($stdout, $stderr) | Where-Object { -not [string]::IsNullOrWhiteSpace($_) }) -join ' | '
            throw "icacls $Operation failed for [$normalizedTarget] (exit $($process.ExitCode)): $detail"
        }
    }
    finally {
        Remove-Item -LiteralPath $stdoutPath, $stderrPath -Force -ErrorAction SilentlyContinue
    }
}

try {
    $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [System.Security.Principal.WindowsPrincipal]::new($identity)
    $isAdministrator = $principal.IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $isAdministrator) {
        $quotedScript = '"' + $PSCommandPath + '"'
        $elevatedProcess = Start-Process -FilePath 'powershell.exe' -Verb RunAs -Wait -PassThru -ArgumentList @(
            '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $quotedScript
        )
        if (-not $elevatedProcess) {
            throw 'Windows did not start the elevated update process.'
        }
        exit [int]$elevatedProcess.ExitCode
    }

    $manifestPath = Join-Path $PSScriptRoot 'manifest.json'
    $payloadRoot = Join-Path $PSScriptRoot 'payload'
    if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf) -or
        -not (Test-Path -LiteralPath $payloadRoot -PathType Container)) {
        throw 'Update package is incomplete. Extract the entire ZIP before running the updater.'
    }

    $manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
    if ([int]$manifest.schema_version -ne 1 -or
        [string]$manifest.product -ne 'CN PlayHub' -or
        @($manifest.files).Count -lt 1) {
        throw 'Update manifest is invalid or contains no files.'
    }

    # Match the exact executable build; stale folders must never create an ambiguous target.
    $baseExeHash = ([string]$manifest.base_exe_sha256).ToLowerInvariant()
    $targetExeHash = ([string]$manifest.target_exe_sha256).ToLowerInvariant()
    if ($baseExeHash -notmatch '^[a-f0-9]{64}$' -or $targetExeHash -notmatch '^[a-f0-9]{64}$') {
        throw 'Update manifest contains an invalid base or target executable SHA256.'
    }

    # A package may explicitly pin a small set of compatible preceding app-only builds.
    # Every accepted hash is validated; no wildcard or version-range matching is allowed.
    $acceptedBaseExeHashes = [System.Collections.Generic.List[string]]::new()
    $acceptedBaseExeHashes.Add($baseExeHash)
    $compatibleBaseProperty = $manifest.PSObject.Properties['compatible_base_exe_sha256']
    if ($compatibleBaseProperty) {
        foreach ($compatibleHashValue in @($compatibleBaseProperty.Value)) {
            $compatibleHash = ([string]$compatibleHashValue).ToLowerInvariant()
            if ($compatibleHash -notmatch '^[a-f0-9]{64}$' -or
                $compatibleHash -eq $targetExeHash -or
                $acceptedBaseExeHashes.Contains($compatibleHash)) {
                throw "Update manifest contains an invalid or duplicate compatible base executable SHA256: $compatibleHash"
            }
            $acceptedBaseExeHashes.Add($compatibleHash)
        }
    }
    $candidateRoots = [System.Collections.Generic.List[string]]::new()
    $registeredRoots = [System.Collections.Generic.List[string]]::new()
    $uninstallRoots = @(
        'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall',
        'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'
    )
    foreach ($uninstallRoot in $uninstallRoots) {
        if (-not (Test-Path -LiteralPath $uninstallRoot)) { continue }
        foreach ($key in Get-ChildItem -LiteralPath $uninstallRoot -ErrorAction SilentlyContinue) {
            $entry = Get-ItemProperty -LiteralPath $key.PSPath -ErrorAction SilentlyContinue
            if (-not $entry) { continue }
            $displayNameProperty = $entry.PSObject.Properties['DisplayName']
            $installLocationProperty = $entry.PSObject.Properties['InstallLocation']
            $uninstallStringProperty = $entry.PSObject.Properties['UninstallString']
            $displayName = if ($displayNameProperty) { [string]$displayNameProperty.Value } else { '' }
            $installLocation = if ($installLocationProperty) { [string]$installLocationProperty.Value } else { '' }
            $uninstallString = if ($uninstallStringProperty) { [string]$uninstallStringProperty.Value } else { '' }

            $knownAppKey = $key.PSChildName -match '(?i)DCE1D2AB-50A0-49A0-9ED1-8DA445E54C91'
            if ($displayName -eq 'CN PlayHub' -or $knownAppKey) {
                if (-not [string]::IsNullOrWhiteSpace($installLocation)) {
                    $candidateRoots.Add($installLocation)
                    $registeredRoots.Add($installLocation)
                }
                if ($uninstallString -match '(?i)/DIR="([^"]+)"') {
                    $candidateRoots.Add([string]$Matches[1])
                    $registeredRoots.Add([string]$Matches[1])
                }
            }
        }
    }

    $candidateRoots.Add((Join-Path $env:ProgramFiles 'CN PlayHub'))
    $programFilesX86 = [System.Environment]::GetEnvironmentVariable('ProgramFiles(x86)')
    if (-not [string]::IsNullOrWhiteSpace($programFilesX86)) {
        $candidateRoots.Add((Join-Path $programFilesX86 'CN PlayHub'))
    }

    $validRoots = @(
        $candidateRoots.ToArray() |
        Where-Object { -not [string]::IsNullOrWhiteSpace($_) } |
        ForEach-Object { Get-CnPlayHubNormalizedRoot $_ } |
        Select-Object -Unique |
        Where-Object { Test-Path -LiteralPath (Join-Path $_ 'CN_PLAYHUB.exe') -PathType Leaf }
    )
    $registeredFullPaths = @(
        $registeredRoots.ToArray() |
        Where-Object { -not [string]::IsNullOrWhiteSpace($_) } |
        ForEach-Object { Get-CnPlayHubNormalizedRoot $_ } |
        Select-Object -Unique
    )

    $candidateRecords = @(
        foreach ($root in $validRoots) {
            $candidateExe = Join-Path $root 'CN_PLAYHUB.exe'
            $candidateHash = (Get-FileHash -LiteralPath $candidateExe -Algorithm SHA256).Hash.ToLowerInvariant()
            [pscustomobject]@{
                Root = [string]$root
                Sha256 = $candidateHash
                IsRegistered = ($registeredFullPaths -contains [string]$root)
            }
        }
    )
    $registeredMatches = @(
        $candidateRecords |
        Where-Object {
            $_.IsRegistered -and
            ($acceptedBaseExeHashes.Contains($_.Sha256) -or $_.Sha256 -eq $targetExeHash)
        }
    )
    if ($registeredMatches.Count -eq 1) {
        $installRoot = [string]$registeredMatches[0].Root
    }
    elseif ($registeredMatches.Count -gt 1) {
        $paths = @($registeredMatches | ForEach-Object { "$($_.Root) [$($_.Sha256)]" }) -join '; '
        throw "More than one registered CN PlayHub installation matches this update. Refusing to guess: $paths. No files were changed."
    }
    else {
        if ($baseExeHash -eq $targetExeHash) {
            # File-only updates intentionally keep CN_PLAYHUB.exe unchanged.
            $sameBuildMatches = @($candidateRecords | Where-Object { $_.Sha256 -eq $baseExeHash })
            if ($sameBuildMatches.Count -eq 1) {
                $installRoot = [string]$sameBuildMatches[0].Root
            }
            elseif ($sameBuildMatches.Count -eq 0) {
                $details = if ($candidateRecords.Count -gt 0) {
                    @($candidateRecords | ForEach-Object { "$($_.Root) [$($_.Sha256)]" }) -join '; '
                } else {
                    '<no folders containing CN_PLAYHUB.exe were found>'
                }
                throw "No CN PlayHub folder matches this file-only update's executable hash $baseExeHash. Found: $details. No files were changed."
            }
            else {
                $details = @($sameBuildMatches | ForEach-Object { "$($_.Root) [$($_.Sha256)]" }) -join '; '
                throw "More than one CN PlayHub folder matches this file-only update and no unique registered installation identifies the active copy. Refusing to guess: $details. No files were changed."
            }
        }
        else {
            $baseMatches = @($candidateRecords | Where-Object { $acceptedBaseExeHashes.Contains($_.Sha256) })
            $targetMatches = @($candidateRecords | Where-Object { $_.Sha256 -eq $targetExeHash })
            if ($baseMatches.Count -eq 1 -and $targetMatches.Count -eq 0) {
                $installRoot = [string]$baseMatches[0].Root
            }
            elseif ($targetMatches.Count -eq 1 -and $baseMatches.Count -eq 0) {
                $installRoot = [string]$targetMatches[0].Root
            }
            elseif ($baseMatches.Count -eq 0 -and $targetMatches.Count -eq 0) {
                $details = if ($candidateRecords.Count -gt 0) {
                    @($candidateRecords | ForEach-Object { "$($_.Root) [$($_.Sha256)]" }) -join '; '
                } else {
                    '<no folders containing CN_PLAYHUB.exe were found>'
                }
                $expectedBaseList = @($acceptedBaseExeHashes.ToArray()) -join ' or '
                throw "No CN PlayHub folder matches this update's pinned base or target executable hash. Expected base $expectedBaseList or target $targetExeHash. Found: $details. No files were changed."
            }
            else {
                $details = @($candidateRecords | Where-Object {
                    $acceptedBaseExeHashes.Contains($_.Sha256) -or $_.Sha256 -eq $targetExeHash
                } | ForEach-Object { "$($_.Root) [$($_.Sha256)]" }) -join '; '
                throw "More than one CN PlayHub folder matches this update and no unique registered installation identifies the active copy. Refusing to guess: $details. No files were changed."
            }
        }
    }

    # Normalize once so attrib.exe never receives a quoted path ending in a backslash.
    $installRoot = [System.IO.Path]::GetFullPath($installRoot)
    $installRootDrive = [System.IO.Path]::GetPathRoot($installRoot)
    if ($installRoot.Length -gt $installRootDrive.Length) {
        $installRoot = $installRoot.TrimEnd([char[]]@('\', '/'))
    }

    $installedExe = Join-Path $installRoot 'CN_PLAYHUB.exe'
    $currentExeHash = (Get-FileHash -LiteralPath $installedExe -Algorithm SHA256).Hash.ToLowerInvariant()
    if (-not $acceptedBaseExeHashes.Contains($currentExeHash) -and $currentExeHash -ne $targetExeHash) {
        $expectedBaseList = @($acceptedBaseExeHashes.ToArray()) -join ' or '
        throw "Installed CN PlayHub build does not match this update's pinned base or target. Expected EXE SHA256 $expectedBaseList or $targetExeHash but found $currentExeHash. No files were changed."
    }

    $running = @(Get-Process -Name 'CN_PLAYHUB' -ErrorAction SilentlyContinue)
    if ($running.Count -gt 0) {
        throw 'Close CN PlayHub completely before applying the update. The updater will not interrupt an active transfer.'
    }

    $payloadFull = [System.IO.Path]::GetFullPath($payloadRoot).TrimEnd('\') + '\'
    $validatedFiles = [System.Collections.Generic.List[object]]::new()
    foreach ($file in @($manifest.files)) {
        $relative = [string]$file.path
        if ([string]::IsNullOrWhiteSpace($relative) -or
            $relative.StartsWith('/') -or
            $relative -match '^[A-Za-z]:' -or
            ($relative -split '/') -contains '..' -or
            ($relative -split '/') -contains '.' -or
            ($relative -split '/') -contains '') {
            throw "Unsafe update path in manifest: $relative"
        }
        $sourcePath = [System.IO.Path]::GetFullPath((Join-Path $payloadRoot ($relative.Replace('/', [System.IO.Path]::DirectorySeparatorChar))))
        if (-not $sourcePath.StartsWith($payloadFull, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "Update payload path escaped its package: $relative"
        }
        if (-not (Test-Path -LiteralPath $sourcePath -PathType Leaf)) {
            throw "Update payload is missing: $relative"
        }
        $sourceHash = (Get-FileHash -LiteralPath $sourcePath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($sourceHash -ne ([string]$file.sha256).ToLowerInvariant()) {
            throw "Update payload SHA256 mismatch: $relative"
        }
        $destinationPath = [System.IO.Path]::GetFullPath((Join-Path $installRoot ($relative.Replace('/', [System.IO.Path]::DirectorySeparatorChar))))
        $installPrefix = [System.IO.Path]::GetFullPath($installRoot).TrimEnd('\') + '\'
        if (-not $destinationPath.StartsWith($installPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "Update destination escaped the installation folder: $relative"
        }
        $validatedFiles.Add([pscustomobject]@{
            RelativePath = $relative
            SourcePath = $sourcePath
            DestinationPath = $destinationPath
            ExpectedHash = ([string]$file.sha256).ToLowerInvariant()
        })
    }

    # An unchanged executable does not mean a file-only update is already installed.
    # Compare every manifest payload file and apply only files that are actually outdated.
    $filesToApply = [System.Collections.Generic.List[object]]::new()
    foreach ($item in $validatedFiles) {
        if (-not (Test-Path -LiteralPath $item.DestinationPath -PathType Leaf)) {
            [void]$filesToApply.Add($item)
            continue
        }
        $installedFileHash = (Get-FileHash -LiteralPath $item.DestinationPath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($installedFileHash -ne $item.ExpectedHash) {
            [void]$filesToApply.Add($item)
        }
    }
    if ($filesToApply.Count -eq 0) {
        Show-UpdateMessage "CN PlayHub already has all files from this update in: $installRoot"
        Show-UpdateMessage 'No changes are needed.'
        Read-Host 'Press Enter to close'
        exit 0
    }

    $icacls = Join-Path $env:SystemRoot 'System32\icacls.exe'
    $attrib = Join-Path $env:SystemRoot 'System32\attrib.exe'
    if (-not (Test-Path -LiteralPath $icacls -PathType Leaf) -or
        -not (Test-Path -LiteralPath $attrib -PathType Leaf)) {
        throw 'Windows ACL/attribute tools are missing.'
    }

    $backupRoot = Join-Path $env:LOCALAPPDATA ('CN PlayHub\UpdateBackups\' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    $backups = [System.Collections.Generic.List[object]]::new()
    $unlocked = $false

    try {
        Invoke-CnPlayHubIcacls -Executable $icacls -TargetPath $installRoot -Operation 'remove:d' -Sid '*S-1-5-11'
        $unlocked = $true
        & $attrib '-h' '-s' $installRoot
        if ($LASTEXITCODE -ne 0) { throw 'Could not temporarily reveal the CN PlayHub install folder.' }

        foreach ($item in $filesToApply) {
            $destinationParent = Split-Path -Parent $item.DestinationPath
            New-Item -ItemType Directory -Force -Path $destinationParent | Out-Null
            $existed = Test-Path -LiteralPath $item.DestinationPath -PathType Leaf
            $backupPath = $null
            if ($existed) {
                $backupPath = Join-Path $backupRoot ($item.RelativePath.Replace('/', [System.IO.Path]::DirectorySeparatorChar))
                New-Item -ItemType Directory -Force -Path (Split-Path -Parent $backupPath) | Out-Null
                Copy-Item -LiteralPath $item.DestinationPath -Destination $backupPath -Force
            }
            [void]$backups.Add([pscustomobject]@{
                DestinationPath = $item.DestinationPath
                BackupPath = $backupPath
                Existed = $existed
            })
            Copy-Item -LiteralPath $item.SourcePath -Destination $item.DestinationPath -Force
        }

        foreach ($item in $filesToApply) {
            $actualHash = (Get-FileHash -LiteralPath $item.DestinationPath -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($actualHash -ne $item.ExpectedHash) {
                throw "Installed file verification failed after copy: $($item.RelativePath)"
            }
        }
        $finalExeHash = (Get-FileHash -LiteralPath $installedExe -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($finalExeHash -ne $targetExeHash) {
            throw 'Final CN_PLAYHUB.exe verification failed.'
        }
    }
    catch {
        $updateError = $_
        $records = $backups.ToArray()
        for ($i = $records.Length - 1; $i -ge 0; $i--) {
            $record = $records[$i]
            try {
                if ($record.Existed -and $record.BackupPath -and (Test-Path -LiteralPath $record.BackupPath -PathType Leaf)) {
                    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $record.DestinationPath) | Out-Null
                    Copy-Item -LiteralPath $record.BackupPath -Destination $record.DestinationPath -Force
                }
                elseif (-not $record.Existed -and (Test-Path -LiteralPath $record.DestinationPath -PathType Leaf)) {
                    Remove-Item -LiteralPath $record.DestinationPath -Force
                }
            } catch {
                Write-Warning "Rollback could not restore $($record.DestinationPath): $($_.Exception.Message)"
            }
        }
        throw $updateError
    }
    finally {
        if ($unlocked) {
            $aclRestoreError = $null
            try {
                Invoke-CnPlayHubIcacls -Executable $icacls -TargetPath $installRoot -Operation 'deny' -Sid '*S-1-5-11:(RD)'
            } catch {
                $aclRestoreError = $_.Exception.Message
            }
            & $attrib '+h' '+s' $installRoot
            $attribExit = $LASTEXITCODE
            if ($aclRestoreError -or $attribExit -ne 0) {
                $detail = @($aclRestoreError, $(if ($attribExit -ne 0) { "attrib restore exit code: $attribExit" })) |
                    Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_) }
                throw ('The application files were processed, but Windows could not restore the install-folder protection: ' + ($detail -join ' | '))
            }
        }
    }

    Show-UpdateMessage "CN PlayHub updated successfully to commit $($manifest.target_commit)."
    Show-UpdateMessage "Changed files applied: $($filesToApply.Count)"
    if (Test-Path -LiteralPath $backupRoot) {
        Show-UpdateMessage "Previous changed files were backed up to: $backupRoot"
    }
    Show-UpdateMessage 'User settings, transfer history, and game files were not deleted.'
    Read-Host 'Press Enter to close'
}
catch {
    Write-Host ''
    Write-Host 'CN PlayHub update was not completed.' -ForegroundColor Red
    Write-Host $_.Exception.Message -ForegroundColor Red
    Write-Host 'No application files were changed unless the message above explicitly reports a rollback or protection problem.' -ForegroundColor Yellow
    Read-Host 'Press Enter to close'
    exit 1
}
 -or $targetExeHash -notmatch '^[a-f0-9]{64}

    $candidateRoots = [System.Collections.Generic.List[string]]::new()
    $registeredRoots = [System.Collections.Generic.List[string]]::new()
    $uninstallRoots = @(
        'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall',
        'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'
    )
    foreach ($uninstallRoot in $uninstallRoots) {
        if (-not (Test-Path -LiteralPath $uninstallRoot)) { continue }
        foreach ($key in Get-ChildItem -LiteralPath $uninstallRoot -ErrorAction SilentlyContinue) {
            $entry = Get-ItemProperty -LiteralPath $key.PSPath -ErrorAction SilentlyContinue
            if (-not $entry) { continue }
            $displayNameProperty = $entry.PSObject.Properties['DisplayName']
            $installLocationProperty = $entry.PSObject.Properties['InstallLocation']
            $uninstallStringProperty = $entry.PSObject.Properties['UninstallString']
            $displayName = if ($displayNameProperty) { [string]$displayNameProperty.Value } else { '' }
            $installLocation = if ($installLocationProperty) { [string]$installLocationProperty.Value } else { '' }
            $uninstallString = if ($uninstallStringProperty) { [string]$uninstallStringProperty.Value } else { '' }

            $knownAppKey = $key.PSChildName -match '(?i)DCE1D2AB-50A0-49A0-9ED1-8DA445E54C91'
            if ($displayName -eq 'CN PlayHub' -or $knownAppKey) {
                if (-not [string]::IsNullOrWhiteSpace($installLocation)) {
                    $candidateRoots.Add($installLocation)
                    $registeredRoots.Add($installLocation)
                }
                if ($uninstallString -match '(?i)/DIR="([^"]+)"') {
                    $candidateRoots.Add([string]$Matches[1])
                    $registeredRoots.Add([string]$Matches[1])
                }
            }
        }
    }

    $candidateRoots.Add((Join-Path $env:ProgramFiles 'CN PlayHub'))
    $programFilesX86 = [System.Environment]::GetEnvironmentVariable('ProgramFiles(x86)')
    if (-not [string]::IsNullOrWhiteSpace($programFilesX86)) {
        $candidateRoots.Add((Join-Path $programFilesX86 'CN PlayHub'))
    }

    $validRoots = @(
        $candidateRoots.ToArray() |
        Where-Object { -not [string]::IsNullOrWhiteSpace($_) } |
        ForEach-Object { Get-CnPlayHubNormalizedRoot $_ } |
        Select-Object -Unique |
        Where-Object { Test-Path -LiteralPath (Join-Path $_ 'CN_PLAYHUB.exe') -PathType Leaf }
    )
    $registeredFullPaths = @(
        $registeredRoots.ToArray() |
        Where-Object { -not [string]::IsNullOrWhiteSpace($_) } |
        ForEach-Object { Get-CnPlayHubNormalizedRoot $_ } |
        Select-Object -Unique
    )

    $candidateRecords = @(
        foreach ($root in $validRoots) {
            $candidateExe = Join-Path $root 'CN_PLAYHUB.exe'
            $candidateHash = (Get-FileHash -LiteralPath $candidateExe -Algorithm SHA256).Hash.ToLowerInvariant()
            [pscustomobject]@{
                Root = [string]$root
                Sha256 = $candidateHash
                IsRegistered = ($registeredFullPaths -contains [string]$root)
            }
        }
    )
    $registeredMatches = @(
        $candidateRecords |
        Where-Object {
            $_.IsRegistered -and
            ($_.Sha256 -eq $baseExeHash -or $_.Sha256 -eq $targetExeHash)
        }
    )
    if ($registeredMatches.Count -eq 1) {
        $installRoot = [string]$registeredMatches[0].Root
    }
    elseif ($registeredMatches.Count -gt 1) {
        $paths = @($registeredMatches | ForEach-Object { "$($_.Root) [$($_.Sha256)]" }) -join '; '
        throw "More than one registered CN PlayHub installation matches this update. Refusing to guess: $paths. No files were changed."
    }
    else {
        if ($baseExeHash -eq $targetExeHash) {
            # File-only updates intentionally keep CN_PLAYHUB.exe unchanged.
            $sameBuildMatches = @($candidateRecords | Where-Object { $_.Sha256 -eq $baseExeHash })
            if ($sameBuildMatches.Count -eq 1) {
                $installRoot = [string]$sameBuildMatches[0].Root
            }
            elseif ($sameBuildMatches.Count -eq 0) {
                $details = if ($candidateRecords.Count -gt 0) {
                    @($candidateRecords | ForEach-Object { "$($_.Root) [$($_.Sha256)]" }) -join '; '
                } else {
                    '<no folders containing CN_PLAYHUB.exe were found>'
                }
                throw "No CN PlayHub folder matches this file-only update's executable hash $baseExeHash. Found: $details. No files were changed."
            }
            else {
                $details = @($sameBuildMatches | ForEach-Object { "$($_.Root) [$($_.Sha256)]" }) -join '; '
                throw "More than one CN PlayHub folder matches this file-only update and no unique registered installation identifies the active copy. Refusing to guess: $details. No files were changed."
            }
        }
        else {
            $baseMatches = @($candidateRecords | Where-Object { $_.Sha256 -eq $baseExeHash })
            $targetMatches = @($candidateRecords | Where-Object { $_.Sha256 -eq $targetExeHash })
            if ($baseMatches.Count -eq 1 -and $targetMatches.Count -eq 0) {
                $installRoot = [string]$baseMatches[0].Root
            }
            elseif ($targetMatches.Count -eq 1 -and $baseMatches.Count -eq 0) {
                $installRoot = [string]$targetMatches[0].Root
            }
            elseif ($baseMatches.Count -eq 0 -and $targetMatches.Count -eq 0) {
                $details = if ($candidateRecords.Count -gt 0) {
                    @($candidateRecords | ForEach-Object { "$($_.Root) [$($_.Sha256)]" }) -join '; '
                } else {
                    '<no folders containing CN_PLAYHUB.exe were found>'
                }
                throw "No CN PlayHub folder matches this update's base or target executable hash. Expected base $baseExeHash or target $targetExeHash. Found: $details. No files were changed."
            }
            else {
                $details = @($candidateRecords | Where-Object {
                    $_.Sha256 -eq $baseExeHash -or $_.Sha256 -eq $targetExeHash
                } | ForEach-Object { "$($_.Root) [$($_.Sha256)]" }) -join '; '
                throw "More than one CN PlayHub folder matches this update and no unique registered installation identifies the active copy. Refusing to guess: $details. No files were changed."
            }
        }
    }

    # Normalize once so attrib.exe never receives a quoted path ending in a backslash.
    $installRoot = [System.IO.Path]::GetFullPath($installRoot)
    $installRootDrive = [System.IO.Path]::GetPathRoot($installRoot)
    if ($installRoot.Length -gt $installRootDrive.Length) {
        $installRoot = $installRoot.TrimEnd([char[]]@('\', '/'))
    }

    $installedExe = Join-Path $installRoot 'CN_PLAYHUB.exe'
    $currentExeHash = (Get-FileHash -LiteralPath $installedExe -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($currentExeHash -ne $baseExeHash -and $currentExeHash -ne $targetExeHash) {
        throw "Installed CN PlayHub build does not match this update's base or target. Expected EXE SHA256 $baseExeHash or $targetExeHash but found $currentExeHash. No files were changed."
    }

    $running = @(Get-Process -Name 'CN_PLAYHUB' -ErrorAction SilentlyContinue)
    if ($running.Count -gt 0) {
        throw 'Close CN PlayHub completely before applying the update. The updater will not interrupt an active transfer.'
    }

    $payloadFull = [System.IO.Path]::GetFullPath($payloadRoot).TrimEnd('\') + '\'
    $validatedFiles = [System.Collections.Generic.List[object]]::new()
    foreach ($file in @($manifest.files)) {
        $relative = [string]$file.path
        if ([string]::IsNullOrWhiteSpace($relative) -or
            $relative.StartsWith('/') -or
            $relative -match '^[A-Za-z]:' -or
            ($relative -split '/') -contains '..' -or
            ($relative -split '/') -contains '.' -or
            ($relative -split '/') -contains '') {
            throw "Unsafe update path in manifest: $relative"
        }
        $sourcePath = [System.IO.Path]::GetFullPath((Join-Path $payloadRoot ($relative.Replace('/', [System.IO.Path]::DirectorySeparatorChar))))
        if (-not $sourcePath.StartsWith($payloadFull, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "Update payload path escaped its package: $relative"
        }
        if (-not (Test-Path -LiteralPath $sourcePath -PathType Leaf)) {
            throw "Update payload is missing: $relative"
        }
        $sourceHash = (Get-FileHash -LiteralPath $sourcePath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($sourceHash -ne ([string]$file.sha256).ToLowerInvariant()) {
            throw "Update payload SHA256 mismatch: $relative"
        }
        $destinationPath = [System.IO.Path]::GetFullPath((Join-Path $installRoot ($relative.Replace('/', [System.IO.Path]::DirectorySeparatorChar))))
        $installPrefix = [System.IO.Path]::GetFullPath($installRoot).TrimEnd('\') + '\'
        if (-not $destinationPath.StartsWith($installPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "Update destination escaped the installation folder: $relative"
        }
        $validatedFiles.Add([pscustomobject]@{
            RelativePath = $relative
            SourcePath = $sourcePath
            DestinationPath = $destinationPath
            ExpectedHash = ([string]$file.sha256).ToLowerInvariant()
        })
    }

    # An unchanged executable does not mean a file-only update is already installed.
    # Compare every manifest payload file and apply only files that are actually outdated.
    $filesToApply = [System.Collections.Generic.List[object]]::new()
    foreach ($item in $validatedFiles) {
        if (-not (Test-Path -LiteralPath $item.DestinationPath -PathType Leaf)) {
            [void]$filesToApply.Add($item)
            continue
        }
        $installedFileHash = (Get-FileHash -LiteralPath $item.DestinationPath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($installedFileHash -ne $item.ExpectedHash) {
            [void]$filesToApply.Add($item)
        }
    }
    if ($filesToApply.Count -eq 0) {
        Show-UpdateMessage "CN PlayHub already has all files from this update in: $installRoot"
        Show-UpdateMessage 'No changes are needed.'
        Read-Host 'Press Enter to close'
        exit 0
    }

    $icacls = Join-Path $env:SystemRoot 'System32\icacls.exe'
    $attrib = Join-Path $env:SystemRoot 'System32\attrib.exe'
    if (-not (Test-Path -LiteralPath $icacls -PathType Leaf) -or
        -not (Test-Path -LiteralPath $attrib -PathType Leaf)) {
        throw 'Windows ACL/attribute tools are missing.'
    }

    $backupRoot = Join-Path $env:LOCALAPPDATA ('CN PlayHub\UpdateBackups\' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    $backups = [System.Collections.Generic.List[object]]::new()
    $unlocked = $false

    try {
        Invoke-CnPlayHubIcacls -Executable $icacls -TargetPath $installRoot -Operation 'remove:d' -Sid '*S-1-5-11'
        $unlocked = $true
        & $attrib '-h' '-s' $installRoot
        if ($LASTEXITCODE -ne 0) { throw 'Could not temporarily reveal the CN PlayHub install folder.' }

        foreach ($item in $filesToApply) {
            $destinationParent = Split-Path -Parent $item.DestinationPath
            New-Item -ItemType Directory -Force -Path $destinationParent | Out-Null
            $existed = Test-Path -LiteralPath $item.DestinationPath -PathType Leaf
            $backupPath = $null
            if ($existed) {
                $backupPath = Join-Path $backupRoot ($item.RelativePath.Replace('/', [System.IO.Path]::DirectorySeparatorChar))
                New-Item -ItemType Directory -Force -Path (Split-Path -Parent $backupPath) | Out-Null
                Copy-Item -LiteralPath $item.DestinationPath -Destination $backupPath -Force
            }
            [void]$backups.Add([pscustomobject]@{
                DestinationPath = $item.DestinationPath
                BackupPath = $backupPath
                Existed = $existed
            })
            Copy-Item -LiteralPath $item.SourcePath -Destination $item.DestinationPath -Force
        }

        foreach ($item in $filesToApply) {
            $actualHash = (Get-FileHash -LiteralPath $item.DestinationPath -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($actualHash -ne $item.ExpectedHash) {
                throw "Installed file verification failed after copy: $($item.RelativePath)"
            }
        }
        $finalExeHash = (Get-FileHash -LiteralPath $installedExe -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($finalExeHash -ne $targetExeHash) {
            throw 'Final CN_PLAYHUB.exe verification failed.'
        }
    }
    catch {
        $updateError = $_
        $records = $backups.ToArray()
        for ($i = $records.Length - 1; $i -ge 0; $i--) {
            $record = $records[$i]
            try {
                if ($record.Existed -and $record.BackupPath -and (Test-Path -LiteralPath $record.BackupPath -PathType Leaf)) {
                    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $record.DestinationPath) | Out-Null
                    Copy-Item -LiteralPath $record.BackupPath -Destination $record.DestinationPath -Force
                }
                elseif (-not $record.Existed -and (Test-Path -LiteralPath $record.DestinationPath -PathType Leaf)) {
                    Remove-Item -LiteralPath $record.DestinationPath -Force
                }
            } catch {
                Write-Warning "Rollback could not restore $($record.DestinationPath): $($_.Exception.Message)"
            }
        }
        throw $updateError
    }
    finally {
        if ($unlocked) {
            $aclRestoreError = $null
            try {
                Invoke-CnPlayHubIcacls -Executable $icacls -TargetPath $installRoot -Operation 'deny' -Sid '*S-1-5-11:(RD)'
            } catch {
                $aclRestoreError = $_.Exception.Message
            }
            & $attrib '+h' '+s' $installRoot
            $attribExit = $LASTEXITCODE
            if ($aclRestoreError -or $attribExit -ne 0) {
                $detail = @($aclRestoreError, $(if ($attribExit -ne 0) { "attrib restore exit code: $attribExit" })) |
                    Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_) }
                throw ('The application files were processed, but Windows could not restore the install-folder protection: ' + ($detail -join ' | '))
            }
        }
    }

    Show-UpdateMessage "CN PlayHub updated successfully to commit $($manifest.target_commit)."
    Show-UpdateMessage "Changed files applied: $($filesToApply.Count)"
    if (Test-Path -LiteralPath $backupRoot) {
        Show-UpdateMessage "Previous changed files were backed up to: $backupRoot"
    }
    Show-UpdateMessage 'User settings, transfer history, and game files were not deleted.'
    Read-Host 'Press Enter to close'
}
catch {
    Write-Host ''
    Write-Host 'CN PlayHub update was not completed.' -ForegroundColor Red
    Write-Host $_.Exception.Message -ForegroundColor Red
    Write-Host 'No application files were changed unless the message above explicitly reports a rollback or protection problem.' -ForegroundColor Yellow
    Read-Host 'Press Enter to close'
    exit 1
}
) {
        throw 'Update manifest contains an invalid base or target executable SHA256.'
    }

    # A package may explicitly pin a small set of compatible preceding app-only builds.
    # Every accepted hash is validated; no wildcard or version-range matching is allowed.
    $acceptedBaseExeHashes = [System.Collections.Generic.List[string]]::new()
    $acceptedBaseExeHashes.Add($baseExeHash)
    $compatibleBaseProperty = $manifest.PSObject.Properties['compatible_base_exe_sha256']
    if ($compatibleBaseProperty) {
        foreach ($compatibleHashValue in @($compatibleBaseProperty.Value)) {
            $compatibleHash = ([string]$compatibleHashValue).ToLowerInvariant()
            if ($compatibleHash -notmatch '^[a-f0-9]{64}

    $candidateRoots = [System.Collections.Generic.List[string]]::new()
    $registeredRoots = [System.Collections.Generic.List[string]]::new()
    $uninstallRoots = @(
        'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall',
        'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'
    )
    foreach ($uninstallRoot in $uninstallRoots) {
        if (-not (Test-Path -LiteralPath $uninstallRoot)) { continue }
        foreach ($key in Get-ChildItem -LiteralPath $uninstallRoot -ErrorAction SilentlyContinue) {
            $entry = Get-ItemProperty -LiteralPath $key.PSPath -ErrorAction SilentlyContinue
            if (-not $entry) { continue }
            $displayNameProperty = $entry.PSObject.Properties['DisplayName']
            $installLocationProperty = $entry.PSObject.Properties['InstallLocation']
            $uninstallStringProperty = $entry.PSObject.Properties['UninstallString']
            $displayName = if ($displayNameProperty) { [string]$displayNameProperty.Value } else { '' }
            $installLocation = if ($installLocationProperty) { [string]$installLocationProperty.Value } else { '' }
            $uninstallString = if ($uninstallStringProperty) { [string]$uninstallStringProperty.Value } else { '' }

            $knownAppKey = $key.PSChildName -match '(?i)DCE1D2AB-50A0-49A0-9ED1-8DA445E54C91'
            if ($displayName -eq 'CN PlayHub' -or $knownAppKey) {
                if (-not [string]::IsNullOrWhiteSpace($installLocation)) {
                    $candidateRoots.Add($installLocation)
                    $registeredRoots.Add($installLocation)
                }
                if ($uninstallString -match '(?i)/DIR="([^"]+)"') {
                    $candidateRoots.Add([string]$Matches[1])
                    $registeredRoots.Add([string]$Matches[1])
                }
            }
        }
    }

    $candidateRoots.Add((Join-Path $env:ProgramFiles 'CN PlayHub'))
    $programFilesX86 = [System.Environment]::GetEnvironmentVariable('ProgramFiles(x86)')
    if (-not [string]::IsNullOrWhiteSpace($programFilesX86)) {
        $candidateRoots.Add((Join-Path $programFilesX86 'CN PlayHub'))
    }

    $validRoots = @(
        $candidateRoots.ToArray() |
        Where-Object { -not [string]::IsNullOrWhiteSpace($_) } |
        ForEach-Object { Get-CnPlayHubNormalizedRoot $_ } |
        Select-Object -Unique |
        Where-Object { Test-Path -LiteralPath (Join-Path $_ 'CN_PLAYHUB.exe') -PathType Leaf }
    )
    $registeredFullPaths = @(
        $registeredRoots.ToArray() |
        Where-Object { -not [string]::IsNullOrWhiteSpace($_) } |
        ForEach-Object { Get-CnPlayHubNormalizedRoot $_ } |
        Select-Object -Unique
    )

    $candidateRecords = @(
        foreach ($root in $validRoots) {
            $candidateExe = Join-Path $root 'CN_PLAYHUB.exe'
            $candidateHash = (Get-FileHash -LiteralPath $candidateExe -Algorithm SHA256).Hash.ToLowerInvariant()
            [pscustomobject]@{
                Root = [string]$root
                Sha256 = $candidateHash
                IsRegistered = ($registeredFullPaths -contains [string]$root)
            }
        }
    )
    $registeredMatches = @(
        $candidateRecords |
        Where-Object {
            $_.IsRegistered -and
            ($_.Sha256 -eq $baseExeHash -or $_.Sha256 -eq $targetExeHash)
        }
    )
    if ($registeredMatches.Count -eq 1) {
        $installRoot = [string]$registeredMatches[0].Root
    }
    elseif ($registeredMatches.Count -gt 1) {
        $paths = @($registeredMatches | ForEach-Object { "$($_.Root) [$($_.Sha256)]" }) -join '; '
        throw "More than one registered CN PlayHub installation matches this update. Refusing to guess: $paths. No files were changed."
    }
    else {
        if ($baseExeHash -eq $targetExeHash) {
            # File-only updates intentionally keep CN_PLAYHUB.exe unchanged.
            $sameBuildMatches = @($candidateRecords | Where-Object { $_.Sha256 -eq $baseExeHash })
            if ($sameBuildMatches.Count -eq 1) {
                $installRoot = [string]$sameBuildMatches[0].Root
            }
            elseif ($sameBuildMatches.Count -eq 0) {
                $details = if ($candidateRecords.Count -gt 0) {
                    @($candidateRecords | ForEach-Object { "$($_.Root) [$($_.Sha256)]" }) -join '; '
                } else {
                    '<no folders containing CN_PLAYHUB.exe were found>'
                }
                throw "No CN PlayHub folder matches this file-only update's executable hash $baseExeHash. Found: $details. No files were changed."
            }
            else {
                $details = @($sameBuildMatches | ForEach-Object { "$($_.Root) [$($_.Sha256)]" }) -join '; '
                throw "More than one CN PlayHub folder matches this file-only update and no unique registered installation identifies the active copy. Refusing to guess: $details. No files were changed."
            }
        }
        else {
            $baseMatches = @($candidateRecords | Where-Object { $_.Sha256 -eq $baseExeHash })
            $targetMatches = @($candidateRecords | Where-Object { $_.Sha256 -eq $targetExeHash })
            if ($baseMatches.Count -eq 1 -and $targetMatches.Count -eq 0) {
                $installRoot = [string]$baseMatches[0].Root
            }
            elseif ($targetMatches.Count -eq 1 -and $baseMatches.Count -eq 0) {
                $installRoot = [string]$targetMatches[0].Root
            }
            elseif ($baseMatches.Count -eq 0 -and $targetMatches.Count -eq 0) {
                $details = if ($candidateRecords.Count -gt 0) {
                    @($candidateRecords | ForEach-Object { "$($_.Root) [$($_.Sha256)]" }) -join '; '
                } else {
                    '<no folders containing CN_PLAYHUB.exe were found>'
                }
                throw "No CN PlayHub folder matches this update's base or target executable hash. Expected base $baseExeHash or target $targetExeHash. Found: $details. No files were changed."
            }
            else {
                $details = @($candidateRecords | Where-Object {
                    $_.Sha256 -eq $baseExeHash -or $_.Sha256 -eq $targetExeHash
                } | ForEach-Object { "$($_.Root) [$($_.Sha256)]" }) -join '; '
                throw "More than one CN PlayHub folder matches this update and no unique registered installation identifies the active copy. Refusing to guess: $details. No files were changed."
            }
        }
    }

    # Normalize once so attrib.exe never receives a quoted path ending in a backslash.
    $installRoot = [System.IO.Path]::GetFullPath($installRoot)
    $installRootDrive = [System.IO.Path]::GetPathRoot($installRoot)
    if ($installRoot.Length -gt $installRootDrive.Length) {
        $installRoot = $installRoot.TrimEnd([char[]]@('\', '/'))
    }

    $installedExe = Join-Path $installRoot 'CN_PLAYHUB.exe'
    $currentExeHash = (Get-FileHash -LiteralPath $installedExe -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($currentExeHash -ne $baseExeHash -and $currentExeHash -ne $targetExeHash) {
        throw "Installed CN PlayHub build does not match this update's base or target. Expected EXE SHA256 $baseExeHash or $targetExeHash but found $currentExeHash. No files were changed."
    }

    $running = @(Get-Process -Name 'CN_PLAYHUB' -ErrorAction SilentlyContinue)
    if ($running.Count -gt 0) {
        throw 'Close CN PlayHub completely before applying the update. The updater will not interrupt an active transfer.'
    }

    $payloadFull = [System.IO.Path]::GetFullPath($payloadRoot).TrimEnd('\') + '\'
    $validatedFiles = [System.Collections.Generic.List[object]]::new()
    foreach ($file in @($manifest.files)) {
        $relative = [string]$file.path
        if ([string]::IsNullOrWhiteSpace($relative) -or
            $relative.StartsWith('/') -or
            $relative -match '^[A-Za-z]:' -or
            ($relative -split '/') -contains '..' -or
            ($relative -split '/') -contains '.' -or
            ($relative -split '/') -contains '') {
            throw "Unsafe update path in manifest: $relative"
        }
        $sourcePath = [System.IO.Path]::GetFullPath((Join-Path $payloadRoot ($relative.Replace('/', [System.IO.Path]::DirectorySeparatorChar))))
        if (-not $sourcePath.StartsWith($payloadFull, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "Update payload path escaped its package: $relative"
        }
        if (-not (Test-Path -LiteralPath $sourcePath -PathType Leaf)) {
            throw "Update payload is missing: $relative"
        }
        $sourceHash = (Get-FileHash -LiteralPath $sourcePath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($sourceHash -ne ([string]$file.sha256).ToLowerInvariant()) {
            throw "Update payload SHA256 mismatch: $relative"
        }
        $destinationPath = [System.IO.Path]::GetFullPath((Join-Path $installRoot ($relative.Replace('/', [System.IO.Path]::DirectorySeparatorChar))))
        $installPrefix = [System.IO.Path]::GetFullPath($installRoot).TrimEnd('\') + '\'
        if (-not $destinationPath.StartsWith($installPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "Update destination escaped the installation folder: $relative"
        }
        $validatedFiles.Add([pscustomobject]@{
            RelativePath = $relative
            SourcePath = $sourcePath
            DestinationPath = $destinationPath
            ExpectedHash = ([string]$file.sha256).ToLowerInvariant()
        })
    }

    # An unchanged executable does not mean a file-only update is already installed.
    # Compare every manifest payload file and apply only files that are actually outdated.
    $filesToApply = [System.Collections.Generic.List[object]]::new()
    foreach ($item in $validatedFiles) {
        if (-not (Test-Path -LiteralPath $item.DestinationPath -PathType Leaf)) {
            [void]$filesToApply.Add($item)
            continue
        }
        $installedFileHash = (Get-FileHash -LiteralPath $item.DestinationPath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($installedFileHash -ne $item.ExpectedHash) {
            [void]$filesToApply.Add($item)
        }
    }
    if ($filesToApply.Count -eq 0) {
        Show-UpdateMessage "CN PlayHub already has all files from this update in: $installRoot"
        Show-UpdateMessage 'No changes are needed.'
        Read-Host 'Press Enter to close'
        exit 0
    }

    $icacls = Join-Path $env:SystemRoot 'System32\icacls.exe'
    $attrib = Join-Path $env:SystemRoot 'System32\attrib.exe'
    if (-not (Test-Path -LiteralPath $icacls -PathType Leaf) -or
        -not (Test-Path -LiteralPath $attrib -PathType Leaf)) {
        throw 'Windows ACL/attribute tools are missing.'
    }

    $backupRoot = Join-Path $env:LOCALAPPDATA ('CN PlayHub\UpdateBackups\' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    $backups = [System.Collections.Generic.List[object]]::new()
    $unlocked = $false

    try {
        Invoke-CnPlayHubIcacls -Executable $icacls -TargetPath $installRoot -Operation 'remove:d' -Sid '*S-1-5-11'
        $unlocked = $true
        & $attrib '-h' '-s' $installRoot
        if ($LASTEXITCODE -ne 0) { throw 'Could not temporarily reveal the CN PlayHub install folder.' }

        foreach ($item in $filesToApply) {
            $destinationParent = Split-Path -Parent $item.DestinationPath
            New-Item -ItemType Directory -Force -Path $destinationParent | Out-Null
            $existed = Test-Path -LiteralPath $item.DestinationPath -PathType Leaf
            $backupPath = $null
            if ($existed) {
                $backupPath = Join-Path $backupRoot ($item.RelativePath.Replace('/', [System.IO.Path]::DirectorySeparatorChar))
                New-Item -ItemType Directory -Force -Path (Split-Path -Parent $backupPath) | Out-Null
                Copy-Item -LiteralPath $item.DestinationPath -Destination $backupPath -Force
            }
            [void]$backups.Add([pscustomobject]@{
                DestinationPath = $item.DestinationPath
                BackupPath = $backupPath
                Existed = $existed
            })
            Copy-Item -LiteralPath $item.SourcePath -Destination $item.DestinationPath -Force
        }

        foreach ($item in $filesToApply) {
            $actualHash = (Get-FileHash -LiteralPath $item.DestinationPath -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($actualHash -ne $item.ExpectedHash) {
                throw "Installed file verification failed after copy: $($item.RelativePath)"
            }
        }
        $finalExeHash = (Get-FileHash -LiteralPath $installedExe -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($finalExeHash -ne $targetExeHash) {
            throw 'Final CN_PLAYHUB.exe verification failed.'
        }
    }
    catch {
        $updateError = $_
        $records = $backups.ToArray()
        for ($i = $records.Length - 1; $i -ge 0; $i--) {
            $record = $records[$i]
            try {
                if ($record.Existed -and $record.BackupPath -and (Test-Path -LiteralPath $record.BackupPath -PathType Leaf)) {
                    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $record.DestinationPath) | Out-Null
                    Copy-Item -LiteralPath $record.BackupPath -Destination $record.DestinationPath -Force
                }
                elseif (-not $record.Existed -and (Test-Path -LiteralPath $record.DestinationPath -PathType Leaf)) {
                    Remove-Item -LiteralPath $record.DestinationPath -Force
                }
            } catch {
                Write-Warning "Rollback could not restore $($record.DestinationPath): $($_.Exception.Message)"
            }
        }
        throw $updateError
    }
    finally {
        if ($unlocked) {
            $aclRestoreError = $null
            try {
                Invoke-CnPlayHubIcacls -Executable $icacls -TargetPath $installRoot -Operation 'deny' -Sid '*S-1-5-11:(RD)'
            } catch {
                $aclRestoreError = $_.Exception.Message
            }
            & $attrib '+h' '+s' $installRoot
            $attribExit = $LASTEXITCODE
            if ($aclRestoreError -or $attribExit -ne 0) {
                $detail = @($aclRestoreError, $(if ($attribExit -ne 0) { "attrib restore exit code: $attribExit" })) |
                    Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_) }
                throw ('The application files were processed, but Windows could not restore the install-folder protection: ' + ($detail -join ' | '))
            }
        }
    }

    Show-UpdateMessage "CN PlayHub updated successfully to commit $($manifest.target_commit)."
    Show-UpdateMessage "Changed files applied: $($filesToApply.Count)"
    if (Test-Path -LiteralPath $backupRoot) {
        Show-UpdateMessage "Previous changed files were backed up to: $backupRoot"
    }
    Show-UpdateMessage 'User settings, transfer history, and game files were not deleted.'
    Read-Host 'Press Enter to close'
}
catch {
    Write-Host ''
    Write-Host 'CN PlayHub update was not completed.' -ForegroundColor Red
    Write-Host $_.Exception.Message -ForegroundColor Red
    Write-Host 'No application files were changed unless the message above explicitly reports a rollback or protection problem.' -ForegroundColor Yellow
    Read-Host 'Press Enter to close'
    exit 1
}
 -or
                $compatibleHash -eq $targetExeHash -or
                $acceptedBaseExeHashes.Contains($compatibleHash)) {
                throw "Update manifest contains an invalid or duplicate compatible base executable SHA256: $compatibleHash"
            }
            $acceptedBaseExeHashes.Add($compatibleHash)
        }
    }

    $candidateRoots = [System.Collections.Generic.List[string]]::new()
    $registeredRoots = [System.Collections.Generic.List[string]]::new()
    $uninstallRoots = @(
        'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall',
        'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'
    )
    foreach ($uninstallRoot in $uninstallRoots) {
        if (-not (Test-Path -LiteralPath $uninstallRoot)) { continue }
        foreach ($key in Get-ChildItem -LiteralPath $uninstallRoot -ErrorAction SilentlyContinue) {
            $entry = Get-ItemProperty -LiteralPath $key.PSPath -ErrorAction SilentlyContinue
            if (-not $entry) { continue }
            $displayNameProperty = $entry.PSObject.Properties['DisplayName']
            $installLocationProperty = $entry.PSObject.Properties['InstallLocation']
            $uninstallStringProperty = $entry.PSObject.Properties['UninstallString']
            $displayName = if ($displayNameProperty) { [string]$displayNameProperty.Value } else { '' }
            $installLocation = if ($installLocationProperty) { [string]$installLocationProperty.Value } else { '' }
            $uninstallString = if ($uninstallStringProperty) { [string]$uninstallStringProperty.Value } else { '' }

            $knownAppKey = $key.PSChildName -match '(?i)DCE1D2AB-50A0-49A0-9ED1-8DA445E54C91'
            if ($displayName -eq 'CN PlayHub' -or $knownAppKey) {
                if (-not [string]::IsNullOrWhiteSpace($installLocation)) {
                    $candidateRoots.Add($installLocation)
                    $registeredRoots.Add($installLocation)
                }
                if ($uninstallString -match '(?i)/DIR="([^"]+)"') {
                    $candidateRoots.Add([string]$Matches[1])
                    $registeredRoots.Add([string]$Matches[1])
                }
            }
        }
    }

    $candidateRoots.Add((Join-Path $env:ProgramFiles 'CN PlayHub'))
    $programFilesX86 = [System.Environment]::GetEnvironmentVariable('ProgramFiles(x86)')
    if (-not [string]::IsNullOrWhiteSpace($programFilesX86)) {
        $candidateRoots.Add((Join-Path $programFilesX86 'CN PlayHub'))
    }

    $validRoots = @(
        $candidateRoots.ToArray() |
        Where-Object { -not [string]::IsNullOrWhiteSpace($_) } |
        ForEach-Object { Get-CnPlayHubNormalizedRoot $_ } |
        Select-Object -Unique |
        Where-Object { Test-Path -LiteralPath (Join-Path $_ 'CN_PLAYHUB.exe') -PathType Leaf }
    )
    $registeredFullPaths = @(
        $registeredRoots.ToArray() |
        Where-Object { -not [string]::IsNullOrWhiteSpace($_) } |
        ForEach-Object { Get-CnPlayHubNormalizedRoot $_ } |
        Select-Object -Unique
    )

    $candidateRecords = @(
        foreach ($root in $validRoots) {
            $candidateExe = Join-Path $root 'CN_PLAYHUB.exe'
            $candidateHash = (Get-FileHash -LiteralPath $candidateExe -Algorithm SHA256).Hash.ToLowerInvariant()
            [pscustomobject]@{
                Root = [string]$root
                Sha256 = $candidateHash
                IsRegistered = ($registeredFullPaths -contains [string]$root)
            }
        }
    )
    $registeredMatches = @(
        $candidateRecords |
        Where-Object {
            $_.IsRegistered -and
            ($_.Sha256 -eq $baseExeHash -or $_.Sha256 -eq $targetExeHash)
        }
    )
    if ($registeredMatches.Count -eq 1) {
        $installRoot = [string]$registeredMatches[0].Root
    }
    elseif ($registeredMatches.Count -gt 1) {
        $paths = @($registeredMatches | ForEach-Object { "$($_.Root) [$($_.Sha256)]" }) -join '; '
        throw "More than one registered CN PlayHub installation matches this update. Refusing to guess: $paths. No files were changed."
    }
    else {
        if ($baseExeHash -eq $targetExeHash) {
            # File-only updates intentionally keep CN_PLAYHUB.exe unchanged.
            $sameBuildMatches = @($candidateRecords | Where-Object { $_.Sha256 -eq $baseExeHash })
            if ($sameBuildMatches.Count -eq 1) {
                $installRoot = [string]$sameBuildMatches[0].Root
            }
            elseif ($sameBuildMatches.Count -eq 0) {
                $details = if ($candidateRecords.Count -gt 0) {
                    @($candidateRecords | ForEach-Object { "$($_.Root) [$($_.Sha256)]" }) -join '; '
                } else {
                    '<no folders containing CN_PLAYHUB.exe were found>'
                }
                throw "No CN PlayHub folder matches this file-only update's executable hash $baseExeHash. Found: $details. No files were changed."
            }
            else {
                $details = @($sameBuildMatches | ForEach-Object { "$($_.Root) [$($_.Sha256)]" }) -join '; '
                throw "More than one CN PlayHub folder matches this file-only update and no unique registered installation identifies the active copy. Refusing to guess: $details. No files were changed."
            }
        }
        else {
            $baseMatches = @($candidateRecords | Where-Object { $_.Sha256 -eq $baseExeHash })
            $targetMatches = @($candidateRecords | Where-Object { $_.Sha256 -eq $targetExeHash })
            if ($baseMatches.Count -eq 1 -and $targetMatches.Count -eq 0) {
                $installRoot = [string]$baseMatches[0].Root
            }
            elseif ($targetMatches.Count -eq 1 -and $baseMatches.Count -eq 0) {
                $installRoot = [string]$targetMatches[0].Root
            }
            elseif ($baseMatches.Count -eq 0 -and $targetMatches.Count -eq 0) {
                $details = if ($candidateRecords.Count -gt 0) {
                    @($candidateRecords | ForEach-Object { "$($_.Root) [$($_.Sha256)]" }) -join '; '
                } else {
                    '<no folders containing CN_PLAYHUB.exe were found>'
                }
                throw "No CN PlayHub folder matches this update's base or target executable hash. Expected base $baseExeHash or target $targetExeHash. Found: $details. No files were changed."
            }
            else {
                $details = @($candidateRecords | Where-Object {
                    $_.Sha256 -eq $baseExeHash -or $_.Sha256 -eq $targetExeHash
                } | ForEach-Object { "$($_.Root) [$($_.Sha256)]" }) -join '; '
                throw "More than one CN PlayHub folder matches this update and no unique registered installation identifies the active copy. Refusing to guess: $details. No files were changed."
            }
        }
    }

    # Normalize once so attrib.exe never receives a quoted path ending in a backslash.
    $installRoot = [System.IO.Path]::GetFullPath($installRoot)
    $installRootDrive = [System.IO.Path]::GetPathRoot($installRoot)
    if ($installRoot.Length -gt $installRootDrive.Length) {
        $installRoot = $installRoot.TrimEnd([char[]]@('\', '/'))
    }

    $installedExe = Join-Path $installRoot 'CN_PLAYHUB.exe'
    $currentExeHash = (Get-FileHash -LiteralPath $installedExe -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($currentExeHash -ne $baseExeHash -and $currentExeHash -ne $targetExeHash) {
        throw "Installed CN PlayHub build does not match this update's base or target. Expected EXE SHA256 $baseExeHash or $targetExeHash but found $currentExeHash. No files were changed."
    }

    $running = @(Get-Process -Name 'CN_PLAYHUB' -ErrorAction SilentlyContinue)
    if ($running.Count -gt 0) {
        throw 'Close CN PlayHub completely before applying the update. The updater will not interrupt an active transfer.'
    }

    $payloadFull = [System.IO.Path]::GetFullPath($payloadRoot).TrimEnd('\') + '\'
    $validatedFiles = [System.Collections.Generic.List[object]]::new()
    foreach ($file in @($manifest.files)) {
        $relative = [string]$file.path
        if ([string]::IsNullOrWhiteSpace($relative) -or
            $relative.StartsWith('/') -or
            $relative -match '^[A-Za-z]:' -or
            ($relative -split '/') -contains '..' -or
            ($relative -split '/') -contains '.' -or
            ($relative -split '/') -contains '') {
            throw "Unsafe update path in manifest: $relative"
        }
        $sourcePath = [System.IO.Path]::GetFullPath((Join-Path $payloadRoot ($relative.Replace('/', [System.IO.Path]::DirectorySeparatorChar))))
        if (-not $sourcePath.StartsWith($payloadFull, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "Update payload path escaped its package: $relative"
        }
        if (-not (Test-Path -LiteralPath $sourcePath -PathType Leaf)) {
            throw "Update payload is missing: $relative"
        }
        $sourceHash = (Get-FileHash -LiteralPath $sourcePath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($sourceHash -ne ([string]$file.sha256).ToLowerInvariant()) {
            throw "Update payload SHA256 mismatch: $relative"
        }
        $destinationPath = [System.IO.Path]::GetFullPath((Join-Path $installRoot ($relative.Replace('/', [System.IO.Path]::DirectorySeparatorChar))))
        $installPrefix = [System.IO.Path]::GetFullPath($installRoot).TrimEnd('\') + '\'
        if (-not $destinationPath.StartsWith($installPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "Update destination escaped the installation folder: $relative"
        }
        $validatedFiles.Add([pscustomobject]@{
            RelativePath = $relative
            SourcePath = $sourcePath
            DestinationPath = $destinationPath
            ExpectedHash = ([string]$file.sha256).ToLowerInvariant()
        })
    }

    # An unchanged executable does not mean a file-only update is already installed.
    # Compare every manifest payload file and apply only files that are actually outdated.
    $filesToApply = [System.Collections.Generic.List[object]]::new()
    foreach ($item in $validatedFiles) {
        if (-not (Test-Path -LiteralPath $item.DestinationPath -PathType Leaf)) {
            [void]$filesToApply.Add($item)
            continue
        }
        $installedFileHash = (Get-FileHash -LiteralPath $item.DestinationPath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($installedFileHash -ne $item.ExpectedHash) {
            [void]$filesToApply.Add($item)
        }
    }
    if ($filesToApply.Count -eq 0) {
        Show-UpdateMessage "CN PlayHub already has all files from this update in: $installRoot"
        Show-UpdateMessage 'No changes are needed.'
        Read-Host 'Press Enter to close'
        exit 0
    }

    $icacls = Join-Path $env:SystemRoot 'System32\icacls.exe'
    $attrib = Join-Path $env:SystemRoot 'System32\attrib.exe'
    if (-not (Test-Path -LiteralPath $icacls -PathType Leaf) -or
        -not (Test-Path -LiteralPath $attrib -PathType Leaf)) {
        throw 'Windows ACL/attribute tools are missing.'
    }

    $backupRoot = Join-Path $env:LOCALAPPDATA ('CN PlayHub\UpdateBackups\' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    $backups = [System.Collections.Generic.List[object]]::new()
    $unlocked = $false

    try {
        Invoke-CnPlayHubIcacls -Executable $icacls -TargetPath $installRoot -Operation 'remove:d' -Sid '*S-1-5-11'
        $unlocked = $true
        & $attrib '-h' '-s' $installRoot
        if ($LASTEXITCODE -ne 0) { throw 'Could not temporarily reveal the CN PlayHub install folder.' }

        foreach ($item in $filesToApply) {
            $destinationParent = Split-Path -Parent $item.DestinationPath
            New-Item -ItemType Directory -Force -Path $destinationParent | Out-Null
            $existed = Test-Path -LiteralPath $item.DestinationPath -PathType Leaf
            $backupPath = $null
            if ($existed) {
                $backupPath = Join-Path $backupRoot ($item.RelativePath.Replace('/', [System.IO.Path]::DirectorySeparatorChar))
                New-Item -ItemType Directory -Force -Path (Split-Path -Parent $backupPath) | Out-Null
                Copy-Item -LiteralPath $item.DestinationPath -Destination $backupPath -Force
            }
            [void]$backups.Add([pscustomobject]@{
                DestinationPath = $item.DestinationPath
                BackupPath = $backupPath
                Existed = $existed
            })
            Copy-Item -LiteralPath $item.SourcePath -Destination $item.DestinationPath -Force
        }

        foreach ($item in $filesToApply) {
            $actualHash = (Get-FileHash -LiteralPath $item.DestinationPath -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($actualHash -ne $item.ExpectedHash) {
                throw "Installed file verification failed after copy: $($item.RelativePath)"
            }
        }
        $finalExeHash = (Get-FileHash -LiteralPath $installedExe -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($finalExeHash -ne $targetExeHash) {
            throw 'Final CN_PLAYHUB.exe verification failed.'
        }
    }
    catch {
        $updateError = $_
        $records = $backups.ToArray()
        for ($i = $records.Length - 1; $i -ge 0; $i--) {
            $record = $records[$i]
            try {
                if ($record.Existed -and $record.BackupPath -and (Test-Path -LiteralPath $record.BackupPath -PathType Leaf)) {
                    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $record.DestinationPath) | Out-Null
                    Copy-Item -LiteralPath $record.BackupPath -Destination $record.DestinationPath -Force
                }
                elseif (-not $record.Existed -and (Test-Path -LiteralPath $record.DestinationPath -PathType Leaf)) {
                    Remove-Item -LiteralPath $record.DestinationPath -Force
                }
            } catch {
                Write-Warning "Rollback could not restore $($record.DestinationPath): $($_.Exception.Message)"
            }
        }
        throw $updateError
    }
    finally {
        if ($unlocked) {
            $aclRestoreError = $null
            try {
                Invoke-CnPlayHubIcacls -Executable $icacls -TargetPath $installRoot -Operation 'deny' -Sid '*S-1-5-11:(RD)'
            } catch {
                $aclRestoreError = $_.Exception.Message
            }
            & $attrib '+h' '+s' $installRoot
            $attribExit = $LASTEXITCODE
            if ($aclRestoreError -or $attribExit -ne 0) {
                $detail = @($aclRestoreError, $(if ($attribExit -ne 0) { "attrib restore exit code: $attribExit" })) |
                    Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_) }
                throw ('The application files were processed, but Windows could not restore the install-folder protection: ' + ($detail -join ' | '))
            }
        }
    }

    Show-UpdateMessage "CN PlayHub updated successfully to commit $($manifest.target_commit)."
    Show-UpdateMessage "Changed files applied: $($filesToApply.Count)"
    if (Test-Path -LiteralPath $backupRoot) {
        Show-UpdateMessage "Previous changed files were backed up to: $backupRoot"
    }
    Show-UpdateMessage 'User settings, transfer history, and game files were not deleted.'
    Read-Host 'Press Enter to close'
}
catch {
    Write-Host ''
    Write-Host 'CN PlayHub update was not completed.' -ForegroundColor Red
    Write-Host $_.Exception.Message -ForegroundColor Red
    Write-Host 'No application files were changed unless the message above explicitly reports a rollback or protection problem.' -ForegroundColor Yellow
    Read-Host 'Press Enter to close'
    exit 1
}
