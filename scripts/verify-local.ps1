$ErrorActionPreference = "Stop"

function Get-PortForwardErrors {
    param([string[]]$LogPaths)
    $messages = @()
    foreach ($path in $LogPaths) {
        if ($path -and (Test-Path $path)) {
            $content = Get-Content -Path $path -Raw -ErrorAction SilentlyContinue
            if ($content -and $content.Trim()) {
                $messages += $content.Trim()
            }
        }
    }
    return ($messages -join [Environment]::NewLine)
}

$RepoRoot = Split-Path -Parent $PSScriptRoot
$SmokeScript = Join-Path $RepoRoot "scripts\smoke_test.py"
$VenvPython = Join-Path $RepoRoot "app\.venv\Scripts\python.exe"

$portForwards = @(
    @{ Namespace = "pulsetask"; Service = "svc/pulsetask"; Mapping = "18000:8000" },
    @{ Namespace = "monitoring"; Service = "svc/prometheus"; Mapping = "19090:9090" },
    @{ Namespace = "monitoring"; Service = "svc/grafana"; Mapping = "13000:3000" }
)

$processes = @()
$stderrLogs = @()
try {
    Write-Host "==> Opening temporary kubectl port-forwards..."
    foreach ($pf in $portForwards) {
        $stderrLog = [System.IO.Path]::GetTempFileName()
        $stderrLogs += $stderrLog
        $processes += Start-Process -FilePath "kubectl" `
            -ArgumentList @("port-forward", "-n", $pf.Namespace, $pf.Service, $pf.Mapping) `
            -RedirectStandardError $stderrLog `
            -PassThru -WindowStyle Hidden
    }

    foreach ($port in @(18000, 19090, 13000)) {
        $ready = $false
        for ($i = 0; $i -lt 30; $i++) {
            $exited = @($processes | Where-Object { $_.HasExited })
            if ($exited.Count -gt 0) {
                $errDetails = Get-PortForwardErrors -LogPaths $stderrLogs
                throw "kubectl port-forward process exited unexpectedly (exit code $($exited[0].ExitCode)): $errDetails"
            }
            $client = New-Object System.Net.Sockets.TcpClient
            try {
                $client.Connect("127.0.0.1", $port)
                $ready = $true
                break
            }
            catch {
                Start-Sleep -Milliseconds 300
            }
            finally {
                $client.Dispose()
            }
        }
        if (-not $ready) {
            $errDetails = Get-PortForwardErrors -LogPaths $stderrLogs
            throw "Timed out waiting for port-forward on port $port. $errDetails"
        }
    }

    Start-Sleep -Milliseconds 200
    $exited = @($processes | Where-Object { $_.HasExited })
    if ($exited.Count -gt 0) {
        $errDetails = Get-PortForwardErrors -LogPaths $stderrLogs
        throw "kubectl port-forward exited right after port checks (exit code $($exited[0].ExitCode)): $errDetails"
    }

    $pythonExe = $null
    if (Test-Path $VenvPython) {
        $pythonExe = $VenvPython
    }
    else {
        $pythonCmd = Get-Command python -All -ErrorAction SilentlyContinue |
            Where-Object { $_.Source -and ($_.Source -notlike "*\WindowsApps\python.exe") } |
            Select-Object -First 1
        if ($pythonCmd) {
            $pythonExe = $pythonCmd.Source
        }
    }
    if (-not $pythonExe) {
        throw "Could not locate a Python interpreter (checked '$VenvPython' and PATH)."
    }

    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $pythonExe $SmokeScript `
            --app-url http://127.0.0.1:18000 `
            --prom-url http://127.0.0.1:19090 `
            --grafana-url http://127.0.0.1:13000 `
            --timeout 90
    }
    finally {
        $ErrorActionPreference = $previousPreference
    }
    if ($LASTEXITCODE -ne 0) {
        $errDetails = Get-PortForwardErrors -LogPaths $stderrLogs
        if ($errDetails) {
            Write-Warning "kubectl port-forward stderr:`n$errDetails"
        }
        throw "Smoke verification failed with exit code $LASTEXITCODE"
    }
}
finally {
    if ($processes.Count -gt 0) {
        Write-Host "==> Closing port-forward processes..."
        foreach ($proc in $processes) {
            if ($proc) {
                if (-not $proc.HasExited) {
                    Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
                    $null = $proc.WaitForExit(2000)
                }
                $proc.Dispose()
            }
        }
    }
    foreach ($logPath in $stderrLogs) {
        if ($logPath -and (Test-Path $logPath)) {
            Remove-Item -Path $logPath -Force -ErrorAction SilentlyContinue
        }
    }
}
