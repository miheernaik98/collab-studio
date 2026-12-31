$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $Root

& (Join-Path $Root "build_desktop.ps1")

$SrcDir = Join-Path $Root "dist\desktop\CollabStudio"
$ReleaseDir = Join-Path $Root "dist\release"
New-Item -ItemType Directory -Force -Path $ReleaseDir | Out-Null

$ZipPath = Join-Path $ReleaseDir "CollabStudio-win64.zip"
if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
Write-Host "Zipping $SrcDir -> $ZipPath ..."
Compress-Archive -Path (Join-Path $SrcDir "*") -DestinationPath $ZipPath -Force

$Hash = (Get-FileHash -Path $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
$SumPath = Join-Path $ReleaseDir "SHA256SUMS.txt"
"$Hash  CollabStudio-win64.zip" | Set-Content -Path $SumPath -Encoding ascii

Write-Host ""
Write-Host "Release bundle ready!" -ForegroundColor Green
Write-Host "  Archive  : $ZipPath"
Write-Host "  Checksum : $SumPath ($Hash)"
Write-Host ""
Write-Host "Once uploaded to GitHub Releases (<owner>/<repo>), anyone can install via:"
Write-Host '  iex "& { $(irm https://raw.githubusercontent.com/<owner>/<repo>/main/install.ps1) } -Repo <owner>/<repo>"' -ForegroundColor Yellow
