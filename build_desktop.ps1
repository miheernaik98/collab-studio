$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) {
    Write-Error "Virtual environment not found at $Py"
    exit 1
}

Write-Host "Building Collab Studio Desktop App..."
$DistDir = Join-Path $Root "dist\desktop"
& $Py -m PyInstaller `
    --noconfirm `
    --clean `
    --onedir `
    --windowed `
    --distpath $DistDir `
    --name "CollabStudio" `
    --icon (Join-Path $Root "app\static\app.ico") `
    --add-data "app\static;app\static" `
    --collect-all "webview" `
    --collect-submodules "app" `
    --hidden-import "uvicorn.logging" `
    --hidden-import "uvicorn.loops.auto" `
    --hidden-import "uvicorn.protocols.http.auto" `
    --hidden-import "uvicorn.protocols.websockets.auto" `
    --hidden-import "uvicorn.lifespan.on" `
    --hidden-import "clr_loader" `
    --hidden-import "pythonnet" `
    --hidden-import "webview.platforms.edgechromium" `
    --hidden-import "webview.platforms.winforms" `
    main.py

if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

$ExePath = Join-Path $DistDir "CollabStudio\CollabStudio.exe"
if (-not (Test-Path $ExePath)) {
    Write-Error "Expected executable not found at $ExePath"
    exit 1
}

$DesktopDir = [Environment]::GetFolderPath("Desktop")
$ShortcutPath = Join-Path $DesktopDir "Collab Studio.lnk"
$Shell = New-Object -ComObject WScript.Shell
$Shortcut = $Shell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $ExePath
$Shortcut.WorkingDirectory = Split-Path $ExePath -Parent
$Shortcut.IconLocation = (Join-Path $Root "app\static\app.ico")
$Shortcut.Description = "Collab Studio — Multi-Agent AI Desktop"
$Shortcut.Save()

Write-Host "Desktop app ready: $ExePath"
Write-Host "Desktop shortcut created: $ShortcutPath"
