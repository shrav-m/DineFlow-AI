[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$projectRoot = $PSScriptRoot
$runtimeDirectory = Join-Path $projectRoot ".dineflow-runtime"
$logDirectory = Join-Path $runtimeDirectory "logs"
$statePath = Join-Path $runtimeDirectory "processes.json"
$appPython = Join-Path $projectRoot ".venv\Scripts\python.exe"
$langflowPython = Join-Path $projectRoot ".venv-langflow\Scripts\python.exe"
$langflowDatabase = Join-Path $projectRoot ".venv-langflow\Lib\site-packages\langflow\langflow.db"

function Test-TcpPort {
    param([int]$Port)

    $client = [System.Net.Sockets.TcpClient]::new()
    try {
        $connection = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
        if (-not $connection.AsyncWaitHandle.WaitOne(1000)) {
            return $false
        }
        $client.EndConnect($connection)
        return $true
    }
    catch {
        return $false
    }
    finally {
        $client.Dispose()
    }
}

function Assert-PortAvailable {
    param([string]$Service, [int]$Port)

    if (Test-TcpPort -Port $Port) {
        throw "$Service cannot start because port $Port is already in use. The script will not take over an existing process."
    }
}

function Get-ProjectEnvironment {
    $environment = @{}
    $envFile = Join-Path $projectRoot ".env"
    if (-not (Test-Path -LiteralPath $envFile)) {
        return $environment
    }

    foreach ($line in Get-Content -LiteralPath $envFile) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith("#") -or $trimmed -notmatch "^([A-Za-z_][A-Za-z0-9_]*)=(.*)$") {
            continue
        }
        $name = $matches[1]
        $value = $matches[2].Trim()
        if ($value.Length -ge 2 -and (($value.StartsWith('"') -and $value.EndsWith('"')) -or ($value.StartsWith("'") -and $value.EndsWith("'")))) {
            $value = $value.Substring(1, $value.Length - 2)
        }
        $environment[$name] = $value
    }
    return $environment
}

function Start-TrackedProcess {
    param(
        [string]$Service,
        [string]$Python,
        [string[]]$Arguments,
        [hashtable]$Environment
    )

    $savedEnvironment = @{}
    try {
        foreach ($entry in $Environment.GetEnumerator()) {
            $environmentPath = "Env:$($entry.Key)"
            $savedEnvironment[$entry.Key] = if (Test-Path $environmentPath) { [Environment]::GetEnvironmentVariable($entry.Key, "Process") } else { $null }
            [Environment]::SetEnvironmentVariable($entry.Key, [string]$entry.Value, "Process")
        }
        $process = Start-Process -FilePath $Python -ArgumentList $Arguments -WorkingDirectory $projectRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logDirectory "$Service.out.log") -RedirectStandardError (Join-Path $logDirectory "$Service.err.log") -PassThru
    }
    finally {
        foreach ($entry in $savedEnvironment.GetEnumerator()) {
            [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value, "Process")
        }
    }

    return [pscustomobject]@{
        service = $Service
        pid = $process.Id
        startedAt = $process.StartTime.ToUniversalTime().ToString("o")
    }
}

function Wait-ForHealth {
    param([string]$Service, [string]$Uri, [int]$TimeoutSeconds = 90)

    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    do {
        try {
            $response = Invoke-WebRequest -Uri $Uri -UseBasicParsing -TimeoutSec 3
            if ($response.StatusCode -eq 200) {
                return
            }
        }
        catch {
            # The service may still be initializing; detailed output stays in its local log.
        }
        Start-Sleep -Seconds 1
    } while ((Get-Date) -lt $deadline)

    throw "$Service did not become healthy within $TimeoutSeconds seconds. Review the local service logs and configuration."
}

function Save-State {
    param([object[]]$Processes)

    [pscustomobject]@{ processes = @($Processes) } | ConvertTo-Json | Set-Content -LiteralPath $statePath -Encoding utf8
}

if (-not (Test-Path -LiteralPath $appPython)) {
    throw "Missing application Python executable: $appPython"
}
if (-not (Test-Path -LiteralPath $langflowPython)) {
    throw "Missing LangFlow Python executable: $langflowPython"
}
if (-not (Test-Path -LiteralPath $langflowDatabase)) {
    throw "Expected LangFlow database was not found: $langflowDatabase. The script will not create or replace it."
}
if (Test-TcpPort -Port 11434) {
    Write-Host "Ollama is reachable on port 11434."
}
else {
    throw "Ollama is not reachable on port 11434. Start Ollama and retry."
}
if (Test-Path -LiteralPath $statePath) {
    throw "A DineFlow runtime state file already exists at $statePath. Run .\stop.ps1 first; it only stops processes recorded by start.ps1."
}

foreach ($service in @(
    @{ Name = "FastAPI"; Port = 8000 },
    @{ Name = "LangFlow"; Port = 7860 },
    @{ Name = "Streamlit"; Port = 8501 }
)) {
    Assert-PortAvailable -Service $service.Name -Port $service.Port
}

New-Item -ItemType Directory -Force -Path $logDirectory | Out-Null
$environment = Get-ProjectEnvironment
$environment["PYTHONPATH"] = "src"
$environment["LANGFLOW_DATABASE_URL"] = "sqlite:///" + ($langflowDatabase -replace "\\", "/")
$environment["LANGFLOW_SSRF_ALLOWED_HOSTS"] = "localhost,127.0.0.1"

# Never turn auto-login on. If no explicit setting exists, require normal credentials.
if ($environment.ContainsKey("LANGFLOW_AUTO_LOGIN")) {
    $effectiveAutoLogin = $environment["LANGFLOW_AUTO_LOGIN"]
}
else {
    $effectiveAutoLogin = [Environment]::GetEnvironmentVariable("LANGFLOW_AUTO_LOGIN", "Process")
}
if (-not $effectiveAutoLogin) {
    $environment["LANGFLOW_AUTO_LOGIN"] = "false"
    $effectiveAutoLogin = "false"
}
if ($effectiveAutoLogin -ne "true" -and -not $environment.ContainsKey("LANGFLOW_SUPERUSER_PASSWORD") -and -not [Environment]::GetEnvironmentVariable("LANGFLOW_SUPERUSER_PASSWORD", "Process")) {
    $securePassword = Read-Host "LangFlow admin password" -AsSecureString
    $passwordPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($securePassword)
    try {
        $environment["LANGFLOW_SUPERUSER_PASSWORD"] = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($passwordPointer)
        if ([string]::IsNullOrWhiteSpace($environment["LANGFLOW_SUPERUSER_PASSWORD"])) {
            throw "LangFlow admin password cannot be empty."
        }
    }
    finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($passwordPointer)
    }
}

$started = @()
try {
    $started += Start-TrackedProcess -Service "fastapi" -Python $appPython -Arguments @("-m", "uvicorn", "dineflow.api:app", "--host", "127.0.0.1", "--port", "8000") -Environment $environment
    Save-State -Processes $started
    $started += Start-TrackedProcess -Service "langflow" -Python $langflowPython -Arguments @("-m", "langflow", "run", "--host", "127.0.0.1", "--port", "7860") -Environment $environment
    Save-State -Processes $started
    $started += Start-TrackedProcess -Service "streamlit" -Python $appPython -Arguments @("-m", "streamlit", "run", "src/dineflow/streamlit_app.py", "--server.address", "127.0.0.1", "--server.port", "8501") -Environment $environment
    Save-State -Processes $started

    Wait-ForHealth -Service "FastAPI" -Uri "http://127.0.0.1:8000/health"
    Wait-ForHealth -Service "LangFlow" -Uri "http://127.0.0.1:7860/health_check" -TimeoutSeconds 120
    Wait-ForHealth -Service "Streamlit" -Uri "http://127.0.0.1:8501/"
    Write-Host "DineFlow services are healthy: FastAPI 8000, LangFlow 7860, Streamlit 8501."
}
catch {
    $message = $_.Exception.Message
    if (Test-Path -LiteralPath $statePath) {
        & (Join-Path $projectRoot "stop.ps1") -Quiet
    }
    throw $message
}
