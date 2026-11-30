[CmdletBinding()]
param(
    [switch]$Quiet
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$runtimeDirectory = Join-Path $PSScriptRoot ".dineflow-runtime"
$statePath = Join-Path $runtimeDirectory "processes.json"

if (-not (Test-Path -LiteralPath $statePath)) {
    if (-not $Quiet) {
        Write-Host "No DineFlow processes are tracked by start.ps1. Nothing was stopped."
    }
    exit 0
}

$state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
foreach ($entry in @($state.processes)) {
    $process = Get-Process -Id $entry.pid -ErrorAction SilentlyContinue
    if ($null -eq $process) {
        continue
    }

    $expectedStart = [DateTime]::Parse($entry.startedAt).ToUniversalTime()
    $actualStart = $process.StartTime.ToUniversalTime()
    if ([Math]::Abs(($actualStart - $expectedStart).TotalSeconds) -gt 1) {
        Write-Warning "Not stopping PID $($entry.pid) for $($entry.service): it does not match the process start time recorded by start.ps1."
        continue
    }

    Stop-Process -Id $entry.pid -ErrorAction Stop
    if (-not $Quiet) {
        Write-Host "Stopped $($entry.service) (PID $($entry.pid))."
    }
}

Remove-Item -LiteralPath $statePath -Force
if (-not $Quiet) {
    Write-Host "DineFlow shutdown complete. Logs remain in $runtimeDirectory\logs."
}
