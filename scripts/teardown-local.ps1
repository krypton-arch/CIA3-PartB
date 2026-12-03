param(
    [string]$Context = "docker-desktop"
)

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
$RbacManifest = Join-Path $RepoRoot "monitoring\prometheus\rbac.yaml"

$currentContextRaw = Invoke-Checked -Command "kubectl" -Arguments @("config", "current-context")
$currentContext = if ($null -ne $currentContextRaw) {
    ($currentContextRaw | Out-String).Trim()
}
else {
    ""
}
if ($currentContext -ne $Context) {
    throw "Refusing teardown: current kubectl context '$currentContext' does not match expected '$Context'."
}

Write-Host "==> Uninstalling PulseTask Helm release and deleting namespaces from context '$Context'..."
Get-Command helm -ErrorAction Stop | Out-Null
$previousPreference = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    $helmOutput = & helm uninstall pulsetask -n pulsetask 2>&1
    $helmExit = $LASTEXITCODE
}
finally {
    $ErrorActionPreference = $previousPreference
}

$helmText = ($helmOutput | Out-String).Trim()
if ($helmExit -ne 0) {
    if ($helmText -match "not found|does not exist") {
        Write-Host "Helm release 'pulsetask' not found; continuing teardown."
    }
    else {
        throw "helm uninstall failed with exit code ${helmExit}: $helmText"
    }
}
elseif ($helmText) {
    Write-Host $helmText
}

if (Test-Path $RbacManifest) {
    Invoke-Checked -Command "kubectl" -Arguments @("delete", "-f", $RbacManifest, "--ignore-not-found")
}
Invoke-Checked -Command "kubectl" -Arguments @("delete", "namespace", "pulsetask", "--ignore-not-found")
Invoke-Checked -Command "kubectl" -Arguments @("delete", "namespace", "monitoring", "--ignore-not-found")
Write-Host "==> Teardown complete."
