param(
    [string]$DestinationRoot = '\\persyapp\OFICINA\DATOS\CODEX_BACKUPS\PERSYRUTAS',
    [int]$KeepCount = 30
)

$ErrorActionPreference = 'Stop'

$root = 'T:\'
$dbPath = Join-Path $root 'data\transporte.db'
$pdfDirs = @(
    @{ Name = 'pdf_processed'; Path = (Join-Path $root 'pdf_processed') },
    @{ Name = 'pdf_error'; Path = (Join-Path $root 'pdf_error') },
    @{ Name = 'pdf_inbox'; Path = (Join-Path $root 'pdf_inbox') }
)
$python = Join-Path $root '.venv\Scripts\python.exe'
$logPath = Join-Path $root 'scripts\backup_restore_history.log'

function Write-Log([string]$Message) {
    $line = ('{0} [BACKUP] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message)
    Add-Content -Path $logPath -Value $line -Encoding UTF8
    Write-Host $Message
}

try {
    if (-not (Test-Path $DestinationRoot)) {
        throw "La carpeta de destino no existe: $DestinationRoot"
    }
    if (-not (Test-Path $dbPath)) {
        throw "No se encuentra la base de datos: $dbPath"
    }
    if (-not (Test-Path $python)) {
        throw "No se encuentra Python del entorno virtual: $python"
    }

    $stamp = Get-Date -Format 'yyyy-MM-dd_HHmmss'
    $backupDir = Join-Path $DestinationRoot $stamp
    $dbBackupPath = Join-Path $backupDir 'transporte.db'

    New-Item -ItemType Directory -Path $backupDir -Force | Out-Null

    & $python -c "import sqlite3, sys; src, dst = sys.argv[1:3]; con = sqlite3.connect(src); bak = sqlite3.connect(dst); con.backup(bak); bak.close(); con.close()" $dbPath $dbBackupPath
    if ($LASTEXITCODE -ne 0) {
        throw 'No se pudo generar el backup consistente de SQLite'
    }

    foreach ($dir in $pdfDirs) {
        $target = Join-Path $backupDir $dir.Name
        New-Item -ItemType Directory -Path $target -Force | Out-Null
        & robocopy $dir.Path $target /E /R:1 /W:1 /NFL /NDL /NJH /NJS /NC /NS | Out-Null
        if ($LASTEXITCODE -ge 8) {
            throw "Robocopy fallo al copiar $($dir.Path)"
        }
    }

    $info = [ordered]@{
        created_at = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
        machine = $env:COMPUTERNAME
        source_root = $root
        database = $dbPath
        destination = $backupDir
        included_folders = $pdfDirs.Path
    }
    $info | ConvertTo-Json -Depth 3 | Set-Content -Path (Join-Path $backupDir 'backup_info.json') -Encoding UTF8

    $history = Get-ChildItem -Path $DestinationRoot -Directory |
        Where-Object { $_.Name -match '^\d{4}-\d{2}-\d{2}_\d{6}$' } |
        Sort-Object Name -Descending

    $removed = @()
    $history | Select-Object -Skip $KeepCount | ForEach-Object {
        $removed += $_.FullName
        Remove-Item -LiteralPath $_.FullName -Recurse -Force
    }

    Write-Log "Backup completado: $backupDir"
    if ($removed.Count -gt 0) {
        Write-Log ("Copias antiguas eliminadas: {0}" -f ($removed -join ' | '))
    }
}
catch {
    Write-Log ("ERROR: " + $_.Exception.Message)
    throw
}
