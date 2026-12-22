# Sets up IFL Gamehost's web panel in Docker on Windows. Started by "Docker Setup.bat".
# Safe to run again: it keeps your answers in .env and your leagues in Docker's gamehost-data volume.
Set-Location -LiteralPath $PSScriptRoot
$envFile = Join-Path $PSScriptRoot '.env'

function Stop-Setup($message) { Write-Host "`n$message" -ForegroundColor Yellow; exit 1 }
# through cmd, because Windows PowerShell turns a program's stderr into errors
function Test-Docker($arguments) { & $env:ComSpec /c "docker $arguments >nul 2>nul"; return $LASTEXITCODE -eq 0 }

# .env values are written in single quotes, which Compose reads literally
function Get-Setting($name) {
    if (-not (Test-Path -LiteralPath $envFile)) { return '' }
    $line = [IO.File]::ReadAllLines($envFile) | Where-Object { $_.StartsWith("$name=") } | Select-Object -Last 1
    if (-not $line) { return '' }
    return ($line.Substring($name.Length + 1) -replace "^'(.*)'$", '$1')
}
function Set-Setting($name, $value) {
    $lines = @()
    if (Test-Path -LiteralPath $envFile) {
        $lines = @([IO.File]::ReadAllLines($envFile) | Where-Object { -not $_.StartsWith("$name=") })
    }
    $lines += "$name='$value'"
    try { [IO.File]::WriteAllText($envFile, ($lines -join "`n") + "`n") }      # UTF-8 without a BOM
    catch { Stop-Setup "Could not write .env: $_" }
}
function Test-PortUsed($port) {
    return [bool]([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() |
        Where-Object { $_.Port -eq $port })
}

Write-Host 'IFL Gamehost - Docker setup'
if (-not ((Test-Path compose.yaml) -and (Test-Path Dockerfile))) {
    Stop-Setup 'Run this from the Gamehost folder (compose.yaml is missing).'
}

# --- Docker
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Host 'Docker is not installed. Docker Desktop can be installed with winget.'
    $site = 'https://www.docker.com/products/docker-desktop/'
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) { Stop-Setup "Install it from $site and run this again." }
    if ((Read-Host 'Install it now? [y/N]') -notmatch '^[Yy]') { Stop-Setup "Install it from $site and run this again." }
    winget install --exact --id Docker.DockerDesktop
    if ($LASTEXITCODE -ne 0) { Stop-Setup "Docker Desktop was not installed. You can get it from $site" }
    Stop-Setup 'Docker Desktop is installed. Restart Windows, open Docker Desktop once to finish its setup, then run this again.'
}
if (-not (Test-Docker 'info')) {
    $desktop = Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe'
    if (Test-Path -LiteralPath $desktop) {
        Write-Host 'Starting Docker Desktop (up to 3 minutes)...'
        Start-Process -FilePath $desktop
        $until = (Get-Date).AddMinutes(3)
        while ((Get-Date) -lt $until -and -not (Test-Docker 'info')) { Start-Sleep -Seconds 3 }
    }
    if (-not (Test-Docker 'info')) { Stop-Setup "Docker isn't running. Open Docker Desktop, wait until it says it's running, then run this again." }
}
if (-not ((Test-Docker 'compose version') -and (Test-Docker 'buildx version'))) { Stop-Setup 'Docker Compose or Buildx is missing. Update Docker Desktop, then run this again.' }

# --- Settings
$running = & $env:ComSpec /c 'docker compose ps -q gamehost 2>nul'
Write-Host ''
$hint = if (Get-Setting 'GAMEHOST_PASSWORD') { 'Enter keeps the current one' } else { 'Enter to have one made for you' }
while ($true) {
    $secure = Read-Host "Panel password ($hint)" -AsSecureString
    $password = (New-Object Net.NetworkCredential('', $secure)).Password
    if ($password -notmatch "['\\]") { break }
    Write-Host "Leave out ' and \ please."
}
if ($password) { Set-Setting 'GAMEHOST_PASSWORD' $password }

$zone = Get-Setting 'TZ'
if (-not $zone) {
    try { $zone = ([Windows.Globalization.Calendar, Windows.Globalization, ContentType = WindowsRuntime]::new()).GetTimeZone() }
    catch { $zone = 'UTC' }
}
while ($true) {
    $answer = Read-Host "Time zone for game times [$zone]"
    if ($answer -notmatch '[^A-Za-z0-9_+/-]') { break }
    Write-Host 'Use a name like America/New_York.'
}
if ($answer) { $zone = $answer }
Set-Setting 'TZ' $zone

$leagues = Get-Setting 'LEAGUE_PORTS'      # chosen in the panel
if ($leagues -notmatch '^\d+-\d+$') { $leagues = '3000-3009' }
[int]$leagueFrom, [int]$leagueTo = $leagues -split '-'
$port = Get-Setting 'PANEL_PORT'
if (-not $port) { $port = '8080' }
function Get-BusyPort($from, $to) {     # the first port in use, if any
    $used = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port
    return $from..$to | Where-Object { $used -contains $_ } | Select-Object -First 1
}
if (-not $running) {
    $busy = Get-BusyPort $leagueFrom $leagueTo
    if ($busy) {       # move the leagues to the next free thousand: 4000-4009, 5000-5009...
        $size = $leagueTo - $leagueFrom
        $from = 4000, 5000, 6000, 7000, 9000, 10000, 11000, 12000 | Where-Object {
            $range = $_..($_ + $size)
            # 8080 is the panel's, inside the container
            $range -notcontains 8080 -and $range -notcontains [int]$port -and -not (Get-BusyPort $_ ($_ + $size))
        } | Select-Object -First 1
        if (-not $from) { Stop-Setup "Port $busy is in use, and no other free ports were found for the leagues. Set LEAGUE_PORTS in .env, then run this again." }
        $old = $leagues
        $leagueFrom = $from; $leagueTo = $from + $size; $leagues = "$leagueFrom-$leagueTo"
        Write-Host "Port $busy is in use, so the leagues will use $leagues instead of $old."
        Set-Setting 'LEAGUE_PORTS' $leagues
    }
}
if (-not $running) { while (Test-PortUsed ([int]$port)) { $port = [string]([int]$port + 1) } }
while ($true) {
    $answer = Read-Host "Port for the panel [$port]"
    if (-not $answer) { $answer = $port }
    if ($answer -match '^[1-9][0-9]{0,4}$' -and [int]$answer -le 65535 -and ([int]$answer -lt $leagueFrom -or [int]$answer -gt $leagueTo)) { break }
    Write-Host "Use a number from 1 to 65535 that isn't $leagues (the leagues use those)."
}
$port = $answer
Set-Setting 'PANEL_PORT' $port

# --- Build and start
Write-Host "`nBuilding and starting Gamehost. The first time takes a few minutes..."
# Docker itself downloads the images, and its built-in builder (named after the context) builds. A
# separate builder container, if one is selected, has its own DNS, which doesn't work on every computer.
$images = @(Get-Content Dockerfile | Where-Object { $_ -match '^FROM (\S+)' } | ForEach-Object { $_ -replace '^FROM (\S+).*', '$1' } | Select-Object -First 1)
$images += @(Get-Content compose.yaml | Where-Object { $_ -match '^\s*image:\s*docker:' } | ForEach-Object { ($_ -replace '^\s*image:\s*', '').Trim() } | Select-Object -First 1)
foreach ($image in $images) {
    foreach ($try in 1..3) {
        docker pull $image
        if ($LASTEXITCODE -eq 0) { break }
        if ($try -lt 3) { Write-Host 'Trying again...'; Start-Sleep -Seconds 3 }
        elseif (-not (Test-Docker "image inspect $image")) {
            Stop-Setup "Docker could not download $image. Check this computer's internet connection and DNS, then run this again."
        }
    }
}
$env:BUILDX_BUILDER = & $env:ComSpec /c 'docker context show 2>nul'
if (-not $env:BUILDX_BUILDER) { $env:BUILDX_BUILDER = 'default' }
docker compose build gamehost
if ($LASTEXITCODE -ne 0) {
    Write-Host "`nThat didn't work. Trying again with this computer's own network..."
    docker build --network host -t ifl-gamehost .
    if ($LASTEXITCODE -ne 0) { Stop-Setup 'Docker could not build Gamehost. The messages above say why.' }
}
docker compose up -d --no-build
if ($LASTEXITCODE -ne 0) { Stop-Setup 'Docker could not start Gamehost. The messages above say why.' }
$ready = $false
foreach ($try in 1..60) {
    try { $ready = (Invoke-WebRequest "http://127.0.0.1:$port/healthz" -UseBasicParsing -TimeoutSec 3).StatusCode -eq 200 } catch { }
    if ($ready) { break }
    Start-Sleep -Seconds 1
}
if (-not $ready) {
    docker compose logs --tail 30 gamehost
    Stop-Setup "Gamehost started but isn't answering. Its log is above."
}

$ip = Get-NetIPConfiguration -ErrorAction SilentlyContinue | Where-Object { $_.IPv4DefaultGateway } |
    ForEach-Object { $_.IPv4Address.IPAddress } | Select-Object -First 1
Write-Host "`nGamehost is running." -ForegroundColor Green
Write-Host "  On this computer:  http://localhost:$port"
if ($ip) { Write-Host "  On your network:   http://${ip}:$port" }
if (Get-Setting 'GAMEHOST_PASSWORD') { Write-Host '  Password:          the one you chose' }
else { Write-Host "  Password:          $(docker compose exec -T gamehost cat /data/web-password.txt)" }
Write-Host "  Leagues:           ports $leagues"
Write-Host "`nSign in and choose Add server. Before opening the panel to the internet, read `"On the internet`" in README.md."
Start-Process "http://localhost:$port"
exit 0
