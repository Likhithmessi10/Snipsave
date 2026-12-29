<#
  Starts Snipsave on this computer.
    start.ps1           only this computer  (http://localhost:8000)
    start.ps1 -Lan      also phones on the same Wi-Fi
    start.ps1 -Public   also a temporary https:// address through Cloudflare
#>
param([switch]$Public, [switch]$Lan, [int]$Port = 8000, [switch]$SkipUpdate)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$python = Join-Path $root 'server\.venv\Scripts\python.exe'

if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) { throw 'ffmpeg is missing. Install it with: winget install Gyan.FFmpeg' }
if (-not (Test-Path $python)) {
    Write-Host 'First run: setting up Python packages...'
    & python -m venv (Join-Path $root 'server\.venv')
    $SkipUpdate = $false
}
if (-not $SkipUpdate) {
    # Sites change often; an old yt-dlp is the usual reason downloads stop working.
    & $python -m pip install --quiet --disable-pip-version-check --upgrade -r (Join-Path $root 'server\requirements.txt')
    if ($LASTEXITCODE -ne 0) { Write-Warning 'Could not update packages; continuing with the installed ones.' }
}

$bind = '127.0.0.1'
if ($Lan) { $bind = '0.0.0.0' }
$children = @()
$log = Join-Path $env:TEMP "snipsave-tunnel-$PID.log"
try {
    $serverArgs = @('-m', 'uvicorn', 'app.main:app', '--app-dir', "`"$(Join-Path $root 'server')`"", '--host', $bind, '--port', $Port, '--log-level', 'warning')
    $server = Start-Process $python $serverArgs -NoNewWindow -PassThru
    $null = $server.Handle
    $children += $server
    $up = $false
    foreach ($i in 1..60) {
        if ($server.HasExited) { throw "The server stopped. Is port $Port already in use?" }
        try { $null = Invoke-WebRequest "http://127.0.0.1:$Port/api/health" -UseBasicParsing -TimeoutSec 2; $up = $true; break } catch { Start-Sleep -Milliseconds 500 }
    }
    if (-not $up) { throw 'The server did not start.' }

    Write-Host "`n  This computer: http://localhost:$Port"
    if ($Lan) {
        Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway } | ForEach-Object { Write-Host "  Same Wi-Fi:    http://$($_.IPv4Address.IPAddress):$Port" }
    }
    if ($Public) {
        $tunnel = Start-Process cloudflared @('tunnel', '--no-autoupdate', '--url', "http://127.0.0.1:$Port", '--logfile', "`"$log`"") -WindowStyle Hidden -PassThru
        $children += $tunnel
        $address = $null
        foreach ($i in 1..60) {
            if (Test-Path $log) { $address = (Select-String -Path $log -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' | Select-Object -First 1).Matches.Value }
            if ($address -or $tunnel.HasExited) { break }
            Start-Sleep -Milliseconds 500
        }
        if ($address) { Write-Host "  Anywhere:      $address" } else { Write-Warning 'Cloudflare did not give an address. Check your connection and try again.' }
    }
    Write-Host "`n  Press Ctrl+C to stop.`n"
    $server.WaitForExit()
}
finally {
    foreach ($child in $children) { if (-not $child.HasExited) { Stop-Process -Id $child.Id -Force -ErrorAction SilentlyContinue } }
    Remove-Item $log -ErrorAction SilentlyContinue
}
