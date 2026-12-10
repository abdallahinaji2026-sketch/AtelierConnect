$ErrorActionPreference = 'Stop'

$projectRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $projectRoot '.venv\Scripts\python.exe'
$mutex = New-Object System.Threading.Mutex($false, 'Local\AtelierConnectDemo')
$ownsMutex = $false
$exitCode = 1

try {
    $ownsMutex = $mutex.WaitOne(0)
}
catch [System.Threading.AbandonedMutexException] {
    $ownsMutex = $true
}

if (-not $ownsMutex) {
    Write-Host 'AtelierConnect demo already running.'
    Write-Host 'Dashboard: http://localhost:8501'
    $mutex.Dispose()
    exit 0
}

Push-Location $projectRoot
try {
    $service = Get-Service -Name 'mosquitto' -ErrorAction Stop
    if ($service.Status -ne 'Running') {
        Start-Service -Name 'mosquitto' -ErrorAction Stop
        $service.WaitForStatus('Running', [TimeSpan]::FromSeconds(15))
    }

    if (-not (Test-Path -LiteralPath $python)) {
        throw "Project Python environment not found: $python"
    }

    Write-Host 'Dashboard: http://localhost:8501'
    & $python .\run_demo.py
    $exitCode = $LASTEXITCODE
}
finally {
    Pop-Location
    $mutex.ReleaseMutex()
    $mutex.Dispose()
}

exit $exitCode
