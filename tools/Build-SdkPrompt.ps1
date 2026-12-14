param(
    [Parameter(Mandatory=$true)][string]$Task,
    [string]$Role = "coder",
    [string]$TestTarget = "tests/test_ui.py",
    [switch]$IncludeTools,
    [switch]$Mobile
)
$sdk = Get-PSDrive -PSProvider FileSystem | ForEach-Object {
    Join-Path $_.Root "_LOCAL_AI_SDK"
} | Where-Object { Test-Path $_ } | Select-Object -First 1
Set-Location $sdk
$pDir = Join-Path $sdk "prompts"
$b = @(
    (Get-Content "$pDir\roles\$Role.md" -Raw -ErrorAction SilentlyContinue),
    (Get-Content "$pDir\rules\core.md" -Raw -ErrorAction SilentlyContinue)
)
if ($Mobile -or $Role -eq "mobile") {
    $b += (Get-Content "$pDir\rules\mobile.md" -Raw -ErrorAction SilentlyContinue)
}
if ($IncludeTools) { $b += (Get-Content "$pDir\rules\tools.md" -Raw -ErrorAction SilentlyContinue) }
$b += "## VERIFY`nRun run_verify ONLY with test_target='$TestTarget'. Do not run full suite."
$b += "## TASK`n$Task"
$out = ($b | Where-Object { $_ }) -join "`n`n"
$out | Set-Clipboard
Write-Output $out
