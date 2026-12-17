param(
    [string]$BackupRoot = '\\persyapp\OFICINA\DATOS\CODEX_BACKUPS\PERSYRUTAS'
)

$ErrorActionPreference = 'Stop'

$logPath = 'T:\scripts\backup_restore_history.log'
$python = 'T:\.venv\Scripts\python.exe'
$validationRoot = 'T:\scripts\restore_validation'

function Write-Log([string]$Message) {
    $line = ('{0} [VALIDATE] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message)
    Add-Content -Path $logPath -Value $line -Encoding UTF8
    Write-Host $Message
}

$latest = Get-ChildItem -Path $BackupRoot -Directory |
    Where-Object { $_.Name -match '^\d{4}-\d{2}-\d{2}_\d{6}$' } |
    Sort-Object Name -Descending |
    Select-Object -First 1

if (-not $latest) {
    throw 'No hay backups para validar.'
}

$stamp = Get-Date -Format 'yyyy-MM-dd_HHmmss'
$target = Join-Path $validationRoot $stamp
New-Item -ItemType Directory -Path $target -Force | Out-Null

Copy-Item -LiteralPath (Join-Path $latest.FullName 'transporte.db') -Destination (Join-Path $target 'transporte.db') -Force
foreach ($name in @('pdf_processed','pdf_error','pdf_inbox')) {
    $src = Join-Path $latest.FullName $name
    $dst = Join-Path $target $name
    if (Test-Path $src) {
        New-Item -ItemType Directory -Path $dst -Force | Out-Null
        & robocopy $src $dst /E /R:1 /W:1 /NFL /NDL /NJH /NJS /NC /NS | Out-Null
        if ($LASTEXITCODE -ge 8) {
            throw "Fallo validando la copia de $name"
        }
    }
}

$integrity = & $python -c "import sqlite3, sys; con = sqlite3.connect(sys.argv[1]); row = con.execute('PRAGMA integrity_check').fetchone(); print(row[0] if row else 'unknown'); con.close()" (Join-Path $target 'transporte.db')
if ($LASTEXITCODE -ne 0) {
    throw 'No se pudo ejecutar PRAGMA integrity_check sobre la copia validada'
}
if (($integrity | Out-String).Trim().ToLower() -ne 'ok') {
    throw "Integrity check fallido: $integrity"
}

Write-Log ("Validacion de restauracion correcta desde: {0} hacia: {1}" -f $latest.FullName, $target)
Write-Host "VALIDATION_TARGET=$target"
