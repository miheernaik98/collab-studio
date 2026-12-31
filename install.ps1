param(
    [string]$LocalSource = "",
    [string]$Repo = "",
    [string]$InstallDir = "",
    [string]$DataSource = "",
    [switch]$NoShortcut,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

if (-not $InstallDir) {
    $InstallDir = Join-Path $env:LOCALAPPDATA "Programs\CollabStudio"
}
$PersistentDataDir = Join-Path $env:LOCALAPPDATA "CollabStudio\data"

if (-not $LocalSource -and -not $Repo) {
    $ScriptDir = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }
    $Sibling = Join-Path $ScriptDir "dist\desktop\CollabStudio"
    if (Test-Path (Join-Path $Sibling "CollabStudio.exe")) {
        $LocalSource = $Sibling
    }
}

Write-Host "=== Collab Studio Installer ===" -ForegroundColor Cyan
Write-Host "Target binaries : $InstallDir"
Write-Host "Persistent data : $PersistentDataDir"

if ($DryRun) {
    if ($LocalSource) {
        Write-Host "[DryRun] Mode: Local copy from $LocalSource"
    } elseif ($Repo) {
        Write-Host "[DryRun] Mode: GitHub Release download from $Repo"
    } else {
        Write-Host "[DryRun] Neither -LocalSource nor -Repo specified."
    }
    exit 0
}

# Stop any running Collab Studio instances so DLLs/EXEs are unlocked before updating
$Running = Get-Process -Name "CollabStudio" -ErrorAction SilentlyContinue
if ($Running) {
    Write-Host "Stopping running Collab Studio process(es)..." -ForegroundColor Yellow
    $Running | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 900
}

if ($LocalSource) {
    if (-not (Test-Path (Join-Path $LocalSource "CollabStudio.exe"))) {
        throw "CollabStudio.exe not found in '$LocalSource'. Run build_desktop.ps1 first."
    }
    New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
    Write-Host "Copying binaries from $LocalSource ..."
    Copy-Item -Path (Join-Path $LocalSource "*") -Destination $InstallDir -Recurse -Force
} elseif ($Repo) {
    Write-Host "Querying latest release from GitHub repo '$Repo'..."
    $ApiUrl = "https://api.github.com/repos/$Repo/releases/latest"
    $Release = Invoke-RestMethod -Uri $ApiUrl -Headers @{ "User-Agent" = "CollabStudioInstaller" }
    $Asset = $Release.assets | Where-Object { $_.name -eq "CollabStudio-win64.zip" } | Select-Object -First 1
    if (-not $Asset) {
        throw "Release asset 'CollabStudio-win64.zip' not found in latest release of $Repo."
    }
    $TmpZip = Join-Path $env:TEMP "CollabStudio-win64.zip"
    Write-Host "Downloading $($Asset.browser_download_url) ..."
    Invoke-WebRequest -Uri $Asset.browser_download_url -OutFile $TmpZip -UseBasicParsing

    $SumAsset = $Release.assets | Where-Object { $_.name -eq "SHA256SUMS.txt" } | Select-Object -First 1
    if ($SumAsset) {
        $SumText = (Invoke-WebRequest -Uri $SumAsset.browser_download_url -UseBasicParsing).Content
        $Expected = ($SumText -split "`n" | Where-Object { $_ -match "CollabStudio-win64.zip" } | Select-Object -First 1)
        if ($Expected) {
            $ExpectedHash = ($Expected.Trim() -split "\s+")[0].ToUpperInvariant()
            $ActualHash = (Get-FileHash -Path $TmpZip -Algorithm SHA256).Hash.ToUpperInvariant()
            if ($ActualHash -ne $ExpectedHash) {
                throw "SHA256 verification failed! Expected $ExpectedHash, got $ActualHash."
            }
            Write-Host "SHA256 verified." -ForegroundColor Green
        }
    }

    if (Test-Path $InstallDir) {
        Remove-Item -Path $InstallDir -Recurse -Force
    }
    New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
    Write-Host "Extracting to $InstallDir ..."
    Expand-Archive -Path $TmpZip -DestinationPath $InstallDir -Force
    Remove-Item $TmpZip -Force

    # Handle zip that wraps files inside a CollabStudio subfolder
    $NestedExe = Join-Path $InstallDir "CollabStudio\CollabStudio.exe"
    if (-not (Test-Path (Join-Path $InstallDir "CollabStudio.exe")) -and (Test-Path $NestedExe)) {
        Copy-Item -Path (Join-Path $InstallDir "CollabStudio\*") -Destination $InstallDir -Recurse -Force
        Remove-Item -Path (Join-Path $InstallDir "CollabStudio") -Recurse -Force
    }
} else {
    throw "Specify -LocalSource <dist folder> or -Repo <owner/repo> to install Collab Studio."
}

New-Item -ItemType Directory -Force -Path $PersistentDataDir | Out-Null
if ($DataSource) {
    if (-not (Test-Path $DataSource)) {
        throw "DataSource directory not found: $DataSource"
    }
    Write-Host "Migrating user data (excluding webview_storage) from $DataSource ..."
    Get-ChildItem -Path $DataSource -Exclude "webview_storage" | ForEach-Object {
        Copy-Item -Path $_.FullName -Destination $PersistentDataDir -Recurse -Force
    }
}

$ExePath = Join-Path $InstallDir "CollabStudio.exe"
if (-not $NoShortcut) {
    $Shell = New-Object -ComObject WScript.Shell
    $DesktopDir = [Environment]::GetFolderPath("Desktop")
    $StartMenuDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
    foreach ($LinkPath in @(
        (Join-Path $DesktopDir "Collab Studio.lnk"),
        (Join-Path $StartMenuDir "Collab Studio.lnk")
    )) {
        $Shortcut = $Shell.CreateShortcut($LinkPath)
        $Shortcut.TargetPath = $ExePath
        $Shortcut.WorkingDirectory = $InstallDir
        $Shortcut.IconLocation = "$ExePath,0"
        $Shortcut.Description = "Collab Studio — Mission Desk Multi-Agent AI"
        $Shortcut.Save()
        Write-Host "Shortcut created: $LinkPath"
    }
}

Write-Host ""
Write-Host "Collab Studio installed successfully!" -ForegroundColor Green
Write-Host "Launch with: Start-Process `"$ExePath`""
