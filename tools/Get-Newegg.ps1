$sdk = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root "_LOCAL_AI_SDK" } | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $sdk) { Write-Warning "_LOCAL_AI_SDK not found"; return }
Set-Location $sdk
$py = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root "_ENGINES\ComfyUI\venv\Scripts\python.exe" } | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $py) { $py = "python" }

# Kill any existing scraper, pre-baker, or duplicate Get-Newegg.ps1 instance before respawning
Get-CimInstance Win32_Process | Where-Object {
    $_.ProcessId -ne $PID -and (
        $_.CommandLine -match 'newegg_scraper\.py' -or
        $_.CommandLine -match 'prebake_newegg_voice\.py' -or
        $_.CommandLine -match 'Get-Newegg\.ps1'
    )
} | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

if (-not (Test-NetConnection 127.0.0.1 -Port 8090 -InformationLevel Quiet)) {
    Start-Process $py -WorkingDirectory $sdk -ArgumentList "-m","local_sdk","ui","--port","8090","--no-browser" -WindowStyle Hidden
    Start-Sleep -Seconds 2
}

$jsonOut = Join-Path $sdk "tools\dashboards\newegg_ram.json"
& $py (Join-Path $sdk "tools\scrapers\newegg_scraper.py") $jsonOut
$tpl = Get-Content (Join-Path $sdk "tools\dashboards\newegg_ram.html") -Raw -Encoding UTF8
$htmlOut = Join-Path $sdk "tools\dashboards\newegg_ram_live.html"
$tpl.Replace("__DATA_JSON__", (Get-Content $jsonOut -Raw -Encoding UTF8)) | Set-Content $htmlOut -Encoding UTF8

# Run pre-baker completely hidden (never pops up a console window)
Start-Process $py -WorkingDirectory $sdk -ArgumentList (Join-Path $sdk "tools\scrapers\prebake_newegg_voice.py") -WindowStyle Hidden
