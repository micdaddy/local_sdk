$drives = Get-PSDrive -PSProvider FileSystem | ForEach-Object { "$($_.Name):" }
$cfg = $drives | ForEach-Object { Join-Path "$_\" "_MODELS\llm\llama-swap-orchestra.yaml" } | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $cfg) { Write-Warning "llama-swap-orchestra.yaml not found"; return }
$kvDir = (Join-Path (Split-Path (Split-Path $cfg)) "kv_cache") -replace '\\', '/'
New-Item -ItemType Directory -Path $kvDir -Force | Out-Null
$lines = Get-Content $cfg | ForEach-Object {
  if ($_ -match '-c 16384') { $_ = $_ -replace '-c 16384', '-c 65536' }
  if ($_ -match '--reasoning (off|on)' -and $_ -notmatch '--slot-save-path') { $_ = $_ -replace "'$", " --slot-save-path `"$kvDir`"'" }
  if ($_ -match '[A-Z]:(/(_MODELS|_ENGINES)/[^"'' ]+)') {
    $rel = $Matches[1]; $hit = $drives | Where-Object { Test-Path "$_$rel" } | Select-Object -First 1
    if ($hit) { $_ = $_ -replace "[A-Z]:$([regex]::Escape($rel))", "$hit$rel" }
  }
  $_
}
Set-Content $cfg $lines
Write-Host "[Sync-LlamaConfig] Updated $cfg (65536 ctx + $kvDir)" -ForegroundColor Green
