param(
    [Parameter(Mandatory = $true)]
    [string]$BackupFolder
)

$ErrorActionPreference = 'Stop'

$root = 'T:\'
$dbPath = Join-Path $root 'data\transporte.db'
$python = Join-Path $root '.venv\Scripts\python.exe'
$logPath = Join-Path $root 'scripts\backup_restore_history.log'

function Write-Log([string]$Message) {
    $line = ('{0} [RESTORE] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message)
    Add-Content -Path $logPath -Value $line -Encoding UTF8
    Write-Host $Message
}

try {
    if (-not (Test-Path $BackupFolder)) {
        throw "No existe la copia indicada: $BackupFolder"
    }
    if (-not (Test-Path (Join-Path $BackupFolder 'transporte.db'))) {
        throw 'La copia no contiene transporte.db'
    }

    $restoreStamp = Get-Date -Format 'yyyy-MM-dd_HHmmss'
    $preRestore = Join-Path (Split-Path $BackupFolder -Parent) ("pre_restore_" + $restoreStamp)
    New-Item -ItemType Directory -Path $preRestore -Force | Out-Null

    & $python -c "import sqlite3, sys; src, dst = sys.argv[1:3]; con = sqlite3.connect(src); bak = sqlite3.connect(dst); con.backup(bak); bak.close(); con.close()" $dbPath (Join-Path $preRestore 'transporte.db')
    if ($LASTEXITCODE -ne 0) {
        throw 'No se pudo crear la copia de seguridad previa a la restauracion'
    }

    foreach ($name in @('pdf_processed', 'pdf_error', 'pdf_inbox')) {
        $source = Join-Path $root $name
        $snapshot = Join-Path $preRestore $name
        New-Item -ItemType Directory -Path $snapshot -Force | Out-Null
        & robocopy $source $snapshot /E /R:1 /W:1 /NFL /NDL /NJH /NJS /NC /NS | Out-Null
        if ($LASTEXITCODE -ge 8) {
            throw "No se pudo salvar la carpeta previa: $source"
        }
    }

    Copy-Item -LiteralPath (Join-Path $BackupFolder 'transporte.db') -Destination $dbPath -Force
    foreach ($name in @('pdf_processed', 'pdf_error', 'pdf_inbox')) {
        $target = Join-Path $root $name
        $source = Join-Path $BackupFolder $name
        if (Test-Path $source) {
            & robocopy $source $target /MIR /R:1 /W:1 /NFL /NDL /NJH /NJS /NC /NS | Out-Null
            if ($LASTEXITCODE -ge 8) {
                throw "No se pudo restaurar la carpeta: $name"
            }
        }
    }

    Write-Log "Restauracion completada desde: $BackupFolder"
    Write-Log "Copia previa guardada en: $preRestore"
}
catch {
    Write-Log ("ERROR: " + $_.Exception.Message)
    throw
}
