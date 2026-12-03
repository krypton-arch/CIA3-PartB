$ErrorActionPreference = "Stop"

function Invoke-Checked {
    param(
        [Parameter(Mandatory = $true)][string]$Command,
        [string[]]$Arguments = @()
    )
    Get-Command $Command -ErrorAction Stop | Out-Null
    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $Command @Arguments
    }
    finally {
        $ErrorActionPreference = $previousPreference
    }
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code ${LASTEXITCODE}: $Command $($Arguments -join ' ')"
    }
}

$RepoRoot = Split-Path -Parent $PSScriptRoot
$pushed = $false

try {
    Push-Location $RepoRoot
    $pushed = $true

    Write-Host "==> Checking Docker daemon and Kubernetes context..."
    Invoke-Checked -Command "docker" -Arguments @("info") | Out-Null

    Get-Command kubectl -ErrorAction Stop | Out-Null
    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $currentContextRaw = & kubectl config current-context 2>$null
    }
    finally {
        $ErrorActionPreference = $prevPref
    }
    $currentContext = if ($LASTEXITCODE -eq 0 -and $null -ne $currentContextRaw) {
        ($currentContextRaw | Out-String).Trim()
    }
    else {
        ""
    }
    if (-not $currentContext -or $currentContext -ne "docker-desktop") {
        Invoke-Checked -Command "kubectl" -Arguments @("config", "use-context", "docker-desktop") | Out-Null
    }
    Invoke-Checked -Command "kubectl" -Arguments @("cluster-info") | Out-Null

    Write-Host "==> Building local Docker image pulsetask:local..."
    Invoke-Checked -Command "docker" -Arguments @("build", "-t", "pulsetask:local", "./app")

    Write-Host "==> Deploying PulseTask Helm chart to namespace 'pulsetask'..."
    Invoke-Checked -Command "helm" -Arguments @(
        "upgrade", "--install", "pulsetask", "./helm/pulsetask",
        "--namespace", "pulsetask",
        "--create-namespace",
        "--values", "./helm/pulsetask/values-local.yaml",
        "--wait",
        "--timeout", "180s"
    )

    Write-Host "==> Deploying Prometheus and Grafana to namespace 'monitoring'..."
    Invoke-Checked -Command "kubectl" -Arguments @("apply", "-f", "./monitoring/namespace.yaml")
    Invoke-Checked -Command "kubectl" -Arguments @("apply", "-f", "./monitoring/prometheus/")
    Invoke-Checked -Command "kubectl" -Arguments @("apply", "-f", "./monitoring/grafana/")

    Write-Host "==> Waiting for monitoring rollouts..."
    Invoke-Checked -Command "kubectl" -Arguments @(
        "rollout", "status", "deployment/prometheus", "-n", "monitoring", "--timeout=180s"
    )
    Invoke-Checked -Command "kubectl" -Arguments @(
        "rollout", "status", "deployment/grafana", "-n", "monitoring", "--timeout=180s"
    )

    Write-Host "==> Running Helm connection test..."
    Invoke-Checked -Command "helm" -Arguments @("test", "pulsetask", "-n", "pulsetask")

    Write-Host ""
    Write-Host "Deployment complete!"
    Write-Host "  NodePort URLs (single-node Docker Desktop K8s):"
    Write-Host "    PulseTask API : http://localhost:30180"
    Write-Host "    Prometheus    : http://localhost:30090"
    Write-Host "    Grafana       : http://localhost:30300 (admin / admin)"
    Write-Host "  Or use kubectl port-forward on multi-node clusters:"
    Write-Host "    kubectl port-forward -n pulsetask svc/pulsetask 18000:8000"
    Write-Host "    kubectl port-forward -n monitoring svc/prometheus 19090:9090"
    Write-Host "    kubectl port-forward -n monitoring svc/grafana 13000:3000"
}
finally {
    if ($pushed) {
        Pop-Location
    }
}
