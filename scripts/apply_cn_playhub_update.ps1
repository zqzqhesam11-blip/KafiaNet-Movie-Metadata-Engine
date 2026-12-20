$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Show-UpdateMessage([string]$Message) {
    Write-Host $Message -ForegroundColor Cyan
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

    $baseExeHash = ([string]$manifest.base_exe_sha256).ToLowerInvariant()
    $targetExeHash = ([string]$manifest.target_exe_sha256).ToLowerInvariant()
    if ($baseExeHash -notmatch '^[a-f0-9]{64}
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
        & $icacls $installRoot '/remove:d' '*S-1-5-11' '/Q' | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'Could not temporarily release the CN PlayHub install-folder access restriction.' }
        $unlocked = $true
        & $attrib '-h' '-s' $installRoot
        if ($LASTEXITCODE -ne 0) { throw 'Could not temporarily reveal the CN PlayHub install folder.' }

        foreach ($item in $validatedFiles) {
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

        foreach ($item in $validatedFiles) {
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
            & $icacls $installRoot '/deny' '*S-1-5-11:(RD)' '/Q' | Out-Null
            $aclExit = $LASTEXITCODE
            & $attrib '+h' '+s' $installRoot
            $attribExit = $LASTEXITCODE
            if ($aclExit -ne 0 -or $attribExit -ne 0) {
                throw 'The application files were processed, but Windows could not restore the install-folder protection. Check folder attributes and ACL before launching CN PlayHub.'
            }
        }
    }

    Show-UpdateMessage "CN PlayHub updated successfully to commit $($manifest.target_commit)."
    Show-UpdateMessage "Changed files applied: $($validatedFiles.Count)"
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
        & $icacls $installRoot '/remove:d' '*S-1-5-11' '/Q' | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'Could not temporarily release the CN PlayHub install-folder access restriction.' }
        $unlocked = $true
        & $attrib '-h' '-s' $installRoot
        if ($LASTEXITCODE -ne 0) { throw 'Could not temporarily reveal the CN PlayHub install folder.' }

        foreach ($item in $validatedFiles) {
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

        foreach ($item in $validatedFiles) {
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
            & $icacls $installRoot '/deny' '*S-1-5-11:(RD)' '/Q' | Out-Null
            $aclExit = $LASTEXITCODE
            & $attrib '+h' '+s' $installRoot
            $attribExit = $LASTEXITCODE
            if ($aclExit -ne 0 -or $attribExit -ne 0) {
                throw 'The application files were processed, but Windows could not restore the install-folder protection. Check folder attributes and ACL before launching CN PlayHub.'
            }
        }
    }

    Show-UpdateMessage "CN PlayHub updated successfully to commit $($manifest.target_commit)."
    Show-UpdateMessage "Changed files applied: $($validatedFiles.Count)"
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

            # Uninstall entries do not all expose every optional property.
            # Read property metadata so StrictMode remains safe for unrelated apps.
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

    # Common install paths are fallbacks, not proof that a folder is the active install.
    $candidateRoots.Add((Join-Path $env:ProgramFiles 'CN PlayHub'))
    $programFilesX86 = [System.Environment]::GetEnvironmentVariable('ProgramFiles(x86)')
    if (-not [string]::IsNullOrWhiteSpace($programFilesX86)) {
        $candidateRoots.Add((Join-Path $programFilesX86 'CN PlayHub'))
    }

    $validRoots = @(
        $candidateRoots.ToArray() |
        Where-Object { -not [string]::IsNullOrWhiteSpace($_) } |
        ForEach-Object { [System.IO.Path]::GetFullPath($_) } |
        Select-Object -Unique |
        Where-Object { Test-Path -LiteralPath (Join-Path $_ 'CN_PLAYHUB.exe') -PathType Leaf }
    )
    $registeredFullPaths = @(
        $registeredRoots.ToArray() |
        Where-Object { -not [string]::IsNullOrWhiteSpace($_) } |
        ForEach-Object { [System.IO.Path]::GetFullPath($_) } |
        Select-Object -Unique
    )

    # Identify the installation by the exact executable hash expected by this update.
    # This ignores stale folders that merely contain a file with the same application name.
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

    $installedExe = Join-Path $installRoot 'CN_PLAYHUB.exe'
    $currentExeHash = (Get-FileHash -LiteralPath $installedExe -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($currentExeHash -eq $targetExeHash) {
        Show-UpdateMessage "CN PlayHub already has the target build in: $installRoot"
        Show-UpdateMessage 'No changes are needed.'
        Read-Host 'Press Enter to close'
        exit 0
    }
    if ($currentExeHash -ne $baseExeHash) {
        throw "Installed CN PlayHub build does not match this update base. Expected EXE SHA256 $baseExeHash but found $currentExeHash. No files were changed."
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
        & $icacls $installRoot '/remove:d' '*S-1-5-11' '/Q' | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'Could not temporarily release the CN PlayHub install-folder access restriction.' }
        $unlocked = $true
        & $attrib '-h' '-s' $installRoot
        if ($LASTEXITCODE -ne 0) { throw 'Could not temporarily reveal the CN PlayHub install folder.' }

        foreach ($item in $validatedFiles) {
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

        foreach ($item in $validatedFiles) {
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
            & $icacls $installRoot '/deny' '*S-1-5-11:(RD)' '/Q' | Out-Null
            $aclExit = $LASTEXITCODE
            & $attrib '+h' '+s' $installRoot
            $attribExit = $LASTEXITCODE
            if ($aclExit -ne 0 -or $attribExit -ne 0) {
                throw 'The application files were processed, but Windows could not restore the install-folder protection. Check folder attributes and ACL before launching CN PlayHub.'
            }
        }
    }

    Show-UpdateMessage "CN PlayHub updated successfully to commit $($manifest.target_commit)."
    Show-UpdateMessage "Changed files applied: $($validatedFiles.Count)"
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
