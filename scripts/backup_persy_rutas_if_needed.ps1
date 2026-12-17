param(
    [string]$DestinationRoot = '\\persyapp\OFICINA\DATOS\CODEX_BACKUPS\PERSYRUTAS',
    [int]$WaitAttempts = 10,
    [int]$WaitSeconds = 30
)

$ErrorActionPreference = 'Stop'

$todayPrefix = Get-Date -Format 'yyyy-MM-dd'
$backupScript = 'T:\scripts\backup_persy_rutas.ps1'
$logPath = 'T:\scripts\backup_restore_history.log'

function Write-Log([string]$Message) {
    $line = ('{0} [CHECK] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message)
    Add-Content -Path $logPath -Value $line -Encoding UTF8
    Write-Host $Message
}

try {
    for ($i = 1; $i -le $WaitAttempts; $i++) {
        if (Test-Path $DestinationRoot) {
            break
        }
        Start-Sleep -Seconds $WaitSeconds
    }

    if (-not (Test-Path $DestinationRoot)) {
        throw "No se pudo acceder a la carpeta de backups: $DestinationRoot"
    }

    $todayBackup = Get-ChildItem -Path $DestinationRoot -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -like "$todayPrefix*" } |
        Sort-Object Name -Descending |
        Select-Object -First 1

    if ($todayBackup) {
        Write-Log "Ya existe backup de hoy: $($todayBackup.FullName)"
        exit 0
    }

    Write-Log 'No existe backup de hoy. Se lanza copia de recuperacion.'
    powershell -ExecutionPolicy Bypass -File $backupScript -DestinationRoot $DestinationRoot
    exit $LASTEXITCODE
}
catch {
    Write-Log ("ERROR: " + $_.Exception.Message)
    throw
}
