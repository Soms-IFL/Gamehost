# Removes the Docker version of IFL Gamehost on Windows. Started by "Docker Uninstall.bat".
# Offers a backup of your leagues, and deletes nothing until you type "delete".
$dir = $PSScriptRoot
Set-Location -LiteralPath $dir

function Stop-Uninstall($message) { Write-Host "`n$message" -ForegroundColor Yellow; exit 1 }
# through cmd, because Windows PowerShell turns a program's stderr into errors
function Test-Docker($arguments) { & $env:ComSpec /c "docker $arguments >nul 2>nul"; return $LASTEXITCODE -eq 0 }
function Read-Quiet($command) { return (& $env:ComSpec /c "$command 2>nul") }

# Gamehost's own files. Anything else in the folder is yours and stays.
$files = '.dockerignore', '.env', '.env.new', '.gitattributes', '.gitignore', 'Docker Setup.bat', 'Docker Uninstall.bat',
    'Dockerfile', 'IFL Gamehost.bat', 'LICENSE', 'README.md', 'compose.yaml', 'docker-helper.sh', 'docker-setup.ps1',
    'docker-setup.sh', 'docker-uninstall.ps1', 'docker-uninstall.sh', 'gamehost.pyw', 'gamehost.sh', 'gamehost_core.py',
    'gamehost_shim.js', 'gamehost_web.py'
$folders = 'assets', 'web', '__pycache__', '.git'

if (-not ((Test-Path compose.yaml) -and (Test-Path gamehost_web.py))) {
    Stop-Uninstall 'Run this from the Gamehost folder (compose.yaml is missing).'
}
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Stop-Uninstall 'Docker is not installed, so there is nothing to uninstall. You can delete this folder.'
}
if (-not (Test-Docker 'info')) { Stop-Uninstall "Docker isn't running. Open Docker Desktop, wait until it says it's running, then run this again." }

$keep = ''           # why the Gamehost folder should stay, if it should
if ((Test-Path gamehost.json) -or (Test-Path servers)) { $keep = 'the desktop app keeps its leagues or settings there' }
elseif (Test-Path .git) {
    $changes = $null
    if (Get-Command git -ErrorAction SilentlyContinue) { $changes = Read-Quiet 'git status --porcelain'; $checked = $LASTEXITCODE -eq 0 }
    if (-not $checked) { $keep = "git can't check it for your own changes" }
    elseif ($changes -or (Read-Quiet 'git stash list') -or (Read-Quiet 'git log --oneline --branches --not --remotes')) {
        $keep = "it has changes that aren't on GitHub"
    }
}

Write-Host "IFL Gamehost - uninstall the Docker version`n"
Write-Host 'This permanently deletes:' -ForegroundColor Yellow
Write-Host '  - the Gamehost containers, and every league, setting, video and log in them'
Write-Host '  - the Docker images Gamehost uses, unless something else uses them'
if ($keep) { Write-Host "  - .env. The rest of $dir stays, because $keep." }
else { Write-Host "  - Gamehost's files in $dir" }
Write-Host "Docker itself, and leagues in the desktop app, stay.`n"

$backup = ''
if ((Read-Host 'Save a copy of your leagues first? [Y/n]') -notmatch '^[Nn]') {
    $backup = Join-Path (Split-Path $dir) ('gamehost-backup-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
}
if ((Read-Host 'Type delete to uninstall') -cne 'delete') { Stop-Uninstall 'Nothing was changed.' }

if ($backup) {
    Write-Host "`nStopping Gamehost and saving a copy. Each league is saved first..."
    docker compose stop
    if ($LASTEXITCODE -ne 0) { Stop-Uninstall 'Docker could not stop Gamehost. Nothing was deleted.' }
    $cid = Read-Quiet 'docker compose ps -aq gamehost'
    if (-not $cid) {
        docker compose up --no-start --no-deps --no-build gamehost
        $cid = Read-Quiet 'docker compose ps -aq gamehost'
    }
    $copied = $false
    if ($cid -and (New-Item -ItemType Directory -Path $backup)) {
        docker cp "${cid}:/data" "$backup"
        $copied = $LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath (Join-Path $backup 'data'))
    }
    if (-not $copied) { Stop-Uninstall 'The copy could not be made, so nothing was deleted. Gamehost is stopped; start it with: docker compose up -d' }
    Write-Host "Saved in $backup"
}

$images = @('ifl-gamehost')
$images += @(Get-Content Dockerfile | Where-Object { $_ -match '^FROM \S+' } | ForEach-Object { $_ -replace '^FROM (\S+).*', '$1' } | Select-Object -First 1)
$images += @(Get-Content compose.yaml | Where-Object { $_ -match '^\s*image:\s*docker:' } | ForEach-Object { ($_ -replace '^\s*image:\s*', '').Trim() } | Select-Object -First 1)
Write-Host "`nRemoving Gamehost from Docker..."
docker compose down --volumes
if ($LASTEXITCODE -ne 0) { Stop-Uninstall 'Docker could not remove everything. The messages above say why. No files were deleted.' }
foreach ($image in $images) {          # without force, so images in use elsewhere stay
    if (-not (Test-Docker "image inspect $image")) { continue }
    if (Test-Docker "image rm $image") { Write-Host "Removed image $image" }
    else { Write-Host "Kept image ${image}: something else uses it" }
}

if ($keep) { $files = '.env', '.env.new'; $folders = @() }
foreach ($name in $files) {
    $path = Join-Path $dir $name
    if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force }
}
foreach ($name in $folders) {
    $path = Join-Path $dir $name
    if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Recurse -Force }
}
if (-not $keep) {
    Set-Location -LiteralPath (Split-Path $dir)
    $left = @(Get-ChildItem -LiteralPath $dir -Force | Select-Object -First 10)
    if ($left) { Write-Host "Kept $dir, because it has other files in it: $($left.Name -join ', ')" }
    else { try { [IO.Directory]::Delete($dir) } catch { Write-Host "$dir is empty but in use. You can delete it." } }
}

Write-Host "`nGamehost is uninstalled." -ForegroundColor Green
if ($backup) { Write-Host "Your leagues are in $backup" }
$others = @(Read-Quiet 'docker volume ls -q' | Where-Object { $_ -match '_gamehost-data$' })
if ($others) { Write-Host "Leagues from other copies of Gamehost are still in these Docker volumes:"; $others | ForEach-Object { Write-Host "  $_" } }
exit 0
