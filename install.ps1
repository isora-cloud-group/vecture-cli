<#
.SYNOPSIS
    Vecture CLI Installer for Windows with versioned upgrade backups and rollback.
.DESCRIPTION
    Installs vecture-cli into an isolated versioned virtual environment under
    $env:LOCALAPPDATA\Vecture\cli (or $env:VECTURE_HOME), creates a wrapper shim
    in $env:LOCALAPPDATA\Vecture\bin, automatically backs up the previous version
    (including catalog.db) on upgrades—especially major version bumps—and supports
    one-command rollback.
.EXAMPLE
    .\install.ps1
.EXAMPLE
    .\install.ps1 -ListBackups
.EXAMPLE
    .\install.ps1 -Rollback
.EXAMPLE
    .\install.ps1 -Rollback -TargetVersion 1.0.0
#>
[CmdletBinding(PositionalBinding = $false)]
param(
    [string]$SourcePath = $PSScriptRoot,
    [switch]$Rollback,
    [string]$TargetVersion = "",
    [switch]$ListBackups,
    [switch]$Force,
    [switch]$SkipPathUpdate,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$CliArgs = @()
)

$ErrorActionPreference = "Stop"

# Support GNU/POSIX double-dash aliases (--force, --rollback, --list-backups, etc.)
$i = 0
while ($i -lt $CliArgs.Count) {
    $arg = $CliArgs[$i]
    switch -Regex ($arg) {
        "^--?[fF]orce$" { $Force = $true; $i++; continue }
        "^--?[lL]ist-?[bB]ackups$" { $ListBackups = $true; $i++; continue }
        "^--?[sS]kip-?[pP]ath-?[uU]pdate$" { $SkipPathUpdate = $true; $i++; continue }
        "^--?[rR]ollback$" {
            $Rollback = $true
            if (($i + 1 -lt $CliArgs.Count) -and (-not $CliArgs[$i + 1].StartsWith("-"))) {
                $TargetVersion = $CliArgs[$i + 1]
                $i += 2
            } else {
                $i++
            }
            continue
        }
        "^--?[sS]ource$" {
            if ($i + 1 -ge $CliArgs.Count) { throw "--source requires a path." }
            $SourcePath = $CliArgs[$i + 1]
            $i += 2
            continue
        }
        default { throw "Unknown option: '$arg'. Use -Force, -Rollback, -ListBackups, or -SourcePath <path>." }
    }
}

$VectureHome = if ($env:VECTURE_HOME) { $env:VECTURE_HOME } else { Join-Path $env:LOCALAPPDATA "Vecture\cli" }
$BinDir = if ($env:VECTURE_BIN_DIR) { $env:VECTURE_BIN_DIR } else { Join-Path $env:LOCALAPPDATA "Vecture\bin" }
$CatalogDb = if ($env:VECTURE_CATALOG_DB) { $env:VECTURE_CATALOG_DB } else { Join-Path $HOME ".local\share\vecture\catalog.db" }

$ReleasesDir = Join-Path $VectureHome "releases"
$BackupsDir = Join-Path $VectureHome "backups"
$ActiveVerFile = Join-Path $VectureHome "active_version.txt"
$PrevVerFile = Join-Path $VectureHome "previous_version.txt"
$CurrentDir = Join-Path $VectureHome "current"

function Remove-DirectorySafe([string]$TargetDir) {
    if (-not (Test-Path $TargetDir)) { return }
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        try {
            Remove-Item -LiteralPath $TargetDir -Recurse -Force -ErrorAction Stop
        } catch {
            Start-Sleep -Milliseconds 300
        }
        if (-not (Test-Path $TargetDir)) { return }
        & cmd.exe /c "rd /s /q `"$TargetDir`"" 2>$null | Out-Null
        if (-not (Test-Path $TargetDir)) { return }
        Start-Sleep -Milliseconds 400
    }
    if (Test-Path $TargetDir) {
        throw "Failed to remove directory '$TargetDir'. Close any processes using files inside it and retry."
    }
}

function Find-Python {
    foreach ($cand in @("python", "python3", "py")) {
        $cmd = Get-Command $cand -ErrorAction SilentlyContinue
        if ($null -eq $cmd) { continue }
        try {
            & $cand -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" 2>$null
            if ($LASTEXITCODE -eq 0) {
                return $cand
            }
        } catch {
            continue
        }
    }
    throw "Python 3.11 or higher is required and was not found on PATH."
}

function Get-SourceVersion([string]$PythonExe, [string]$PkgPath) {
    $pyproject = Join-Path $PkgPath "pyproject.toml"
    if (-not (Test-Path $pyproject)) {
        throw "pyproject.toml not found at '$PkgPath'."
    }
    $ver = & $PythonExe -c "import tomllib, sys; print(tomllib.load(open(sys.argv[1], 'rb'))['project']['version'])" $pyproject
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($ver)) {
        throw "Failed to read project.version from '$pyproject'."
    }
    return $ver.Trim()
}

function Get-MajorVersion([string]$Ver) {
    return ($Ver.Split(".")[0])
}

function Write-Shims([string]$TargetReleaseDir) {
    New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
    $venvPython = Join-Path $TargetReleaseDir "venv\Scripts\python.exe"

    $cmdShim = "@echo off`r`n`"$venvPython`" -m vecture_tui.main %*`r`n"
    Set-Content -Path (Join-Path $BinDir "vecture.cmd") -Value $cmdShim -Encoding ASCII

    $psShim = "& `"$venvPython`" -m vecture_tui.main @args`r`nexit `$LASTEXITCODE`r`n"
    Set-Content -Path (Join-Path $BinDir "vecture.ps1") -Value $psShim -Encoding UTF8

    Set-Content -Path (Join-Path $VectureHome "current_path.txt") -Value $TargetReleaseDir -Encoding UTF8
}

function Ensure-UserPath {
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if ([string]::IsNullOrEmpty($userPath)) {
        [Environment]::SetEnvironmentVariable("Path", $BinDir, "User")
        return
    }
    $parts = $userPath.Split(";") | ForEach-Object { $_.TrimEnd("\") }
    if ($parts -notcontains $BinDir.TrimEnd("\")) {
        [Environment]::SetEnvironmentVariable("Path", "$userPath;$BinDir", "User")
        Write-Host "[PATH] Added '$BinDir' to User PATH. Open a new shell to use 'vecture' globally." -ForegroundColor Yellow
    }
}

function Backup-PreviousVersion([string]$PrevVer, [string]$NewVer) {
    $prevRelease = Join-Path $ReleasesDir $PrevVer
    if (-not (Test-Path $prevRelease)) {
        return
    }
    $backupDir = Join-Path $BackupsDir $PrevVer
    $backupRelease = Join-Path $backupDir "release"
    if (Test-Path $backupRelease) {
        Remove-DirectorySafe $backupRelease
    }
    New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
    Copy-Item -Recurse -Force $prevRelease $backupRelease

    if (Test-Path $CatalogDb) {
        Copy-Item -Force $CatalogDb (Join-Path $backupDir "catalog.db.bak")
    }

    $meta = @{
        backed_up_version   = $PrevVer
        replaced_by_version = $NewVer
        timestamp_utc       = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    } | ConvertTo-Json
    Set-Content -Path (Join-Path $backupDir "metadata.json") -Value $meta -Encoding UTF8

    $prevMajor = Get-MajorVersion $PrevVer
    $newMajor = Get-MajorVersion $NewVer
    if ($newMajor -ne $prevMajor) {
        Write-Host "[BACKUP] Major version upgrade ($PrevVer -> $NewVer): saved backup to $backupDir" -ForegroundColor Cyan
    } else {
        Write-Host "[BACKUP] Upgrade ($PrevVer -> $NewVer): saved backup to $backupDir" -ForegroundColor Cyan
    }
}

function Show-Backups {
    Write-Host "Vecture CLI Home: $VectureHome"
    $active = if (Test-Path $ActiveVerFile) { (Get-Content $ActiveVerFile -Raw).Trim() } else { "(none)" }
    Write-Host "Active version:   $active"
    Write-Host "Available backups:"
    if (-not (Test-Path $BackupsDir)) {
        Write-Host "  (none)"
        return
    }
    $dirs = Get-ChildItem -Path $BackupsDir -Directory -ErrorAction SilentlyContinue
    if (-not $dirs) {
        Write-Host "  (none)"
        return
    }
    foreach ($d in $dirs) {
        Write-Host "  - $($d.Name) ($($d.FullName))"
    }
}

function Invoke-Rollback([string]$VersionToRestore) {
    $target = $VersionToRestore.Trim()
    if ([string]::IsNullOrEmpty($target)) {
        if (Test-Path $PrevVerFile) {
            $target = (Get-Content $PrevVerFile -Raw).Trim()
        } else {
            Show-Backups
            throw "No previous_version recorded. Pass -TargetVersion <version> explicitly."
        }
    }

    $backupDir = Join-Path $BackupsDir $target
    $backupRelease = Join-Path $backupDir "release"
    if (-not (Test-Path $backupRelease)) {
        Show-Backups
        throw "Backup for version '$target' was not found under '$BackupsDir'."
    }

    $currentVer = if (Test-Path $ActiveVerFile) { (Get-Content $ActiveVerFile -Raw).Trim() } else { "" }

    New-Item -ItemType Directory -Force -Path $ReleasesDir | Out-Null
    $targetRelease = Join-Path $ReleasesDir $target
    if (Test-Path $targetRelease) {
        Remove-DirectorySafe $targetRelease
    }
    Copy-Item -Recurse -Force $backupRelease $targetRelease
    Write-Shims $targetRelease

    $dbBackup = Join-Path $backupDir "catalog.db.bak"
    if (Test-Path $dbBackup) {
        New-Item -ItemType Directory -Force -Path (Split-Path $CatalogDb -Parent) | Out-Null
        if (Test-Path $CatalogDb) {
            $stamp = (Get-Date).ToUniversalTime().ToString("yyyyMMddHHmmss")
            Copy-Item -Force $CatalogDb "$CatalogDb.pre-rollback.$stamp.bak"
        }
        Copy-Item -Force $dbBackup $CatalogDb
    }

    if (-not [string]::IsNullOrEmpty($currentVer) -and ($currentVer -ne $target)) {
        Set-Content -Path $PrevVerFile -Value $currentVer -Encoding UTF8
    }
    Set-Content -Path $ActiveVerFile -Value $target -Encoding UTF8

    Write-Host "[ROLLBACK] Restored vecture-cli $target successfully." -ForegroundColor Green
    & (Join-Path $BinDir "vecture.cmd") --version
}

function Invoke-Install {
    $py = Find-Python
    $targetVer = Get-SourceVersion $py $SourcePath

    New-Item -ItemType Directory -Force -Path $ReleasesDir, $BackupsDir | Out-Null

    $activeVer = if (Test-Path $ActiveVerFile) { (Get-Content $ActiveVerFile -Raw).Trim() } else { "" }
    if (($activeVer -eq $targetVer) -and (-not $Force)) {
        Write-Host "vecture-cli $targetVer is already active. Pass -Force to reinstall."
        return
    }

    if (-not [string]::IsNullOrEmpty($activeVer) -and ($activeVer -ne $targetVer)) {
        Backup-PreviousVersion $activeVer $targetVer
        Set-Content -Path $PrevVerFile -Value $activeVer -Encoding UTF8
    }

    $releaseDir = Join-Path $ReleasesDir $targetVer
    $venvDir = Join-Path $releaseDir "venv"
    $venvPython = Join-Path $venvDir "Scripts\python.exe"
    $venvCfg = Join-Path $venvDir "pyvenv.cfg"

    if (($activeVer -eq $targetVer) -and $Force -and (Test-Path $venvPython) -and (Test-Path $venvCfg)) {
        Write-Host "[REINSTALL] Updating vecture-cli $targetVer in existing isolated venv..." -ForegroundColor Cyan
        & $venvPython -c "import rich, questionary, docker" 2>$null
        if ($LASTEXITCODE -ne 0) {
            & $venvPython -m pip install --no-warn-script-location $SourcePath
            if ($LASTEXITCODE -ne 0) { throw "pip dependency repair failed." }
        }
        & $venvPython -m pip install --no-deps --force-reinstall --no-warn-script-location $SourcePath
        if ($LASTEXITCODE -ne 0) { throw "pip reinstall failed." }
    } else {
        if (Test-Path $releaseDir) {
            try {
                Remove-DirectorySafe $releaseDir
            } catch {
                Write-Host "[WARN] Existing venv has locked files; repairing in place." -ForegroundColor Yellow
            }
        }
        New-Item -ItemType Directory -Force -Path $releaseDir | Out-Null
        Write-Host "[INSTALL] Creating isolated venv for vecture-cli $targetVer..." -ForegroundColor Cyan
        & $py -m venv $venvDir
        if ($LASTEXITCODE -ne 0) { throw "Failed to create virtual environment." }

        & $venvPython -m pip install --no-warn-script-location $SourcePath
        if ($LASTEXITCODE -ne 0) { throw "pip install failed." }
    }

    Write-Shims $releaseDir
    if (-not $SkipPathUpdate) {
        Ensure-UserPath
    }
    Set-Content -Path $ActiveVerFile -Value $targetVer -Encoding UTF8

    Write-Host "[OK] Installed vecture-cli $targetVer -> $(Join-Path $BinDir 'vecture.cmd')" -ForegroundColor Green
    & (Join-Path $BinDir "vecture.cmd") --version
}

if ($ListBackups) {
    Show-Backups
} elseif ($Rollback) {
    Invoke-Rollback $TargetVersion
} else {
    Invoke-Install
}
