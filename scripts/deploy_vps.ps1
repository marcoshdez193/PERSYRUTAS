param(
    [string]$Message = ""
)

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$KeyPath = Join-Path $env:USERPROFILE ".ssh\id_ed25519_persytools_deploy"
$VpsHost = "ubuntu@51.254.217.52"

# 1. Commit & push to GitHub if there are changes
$dirty = git status --porcelain
if ($dirty) {
    if (-not $Message) {
        $stamp = Get-Date -Format "yyyy-MM-dd HH:mm"
        $Message = "deploy: update persyrutas ($stamp)"
    }
    Write-Host "Registrando cambios en GitHub..." -ForegroundColor Cyan
    git add -A
    git commit -m $Message
    git push origin main
} else {
    Write-Host "Sin cambios locales pendientes; sincronizando GitHub..." -ForegroundColor Cyan
    git push origin main
}

$CommitHash = (git rev-parse --short HEAD).Trim()
Write-Host "Version actual en GitHub: $CommitHash" -ForegroundColor Green

# 2. Empaquetar y subir codigo fuente a la VPS (sin __pycache__ ni datos)
$Archive = Join-Path $env:TEMP "persyrutas-deploy-$CommitHash.tgz"
if (Test-Path $Archive) { Remove-Item $Archive -Force }

tar -czf $Archive --exclude="__pycache__" --exclude="*.pyc" app requirements.txt Dockerfile docker-compose.yml clients_seed.json

Write-Host "Subiendo paquete a la VPS ($VpsHost)..." -ForegroundColor Cyan
scp -i $KeyPath $Archive "${VpsHost}:/tmp/persyrutas-deploy.tgz"
Remove-Item $Archive -Force -ErrorAction SilentlyContinue

# 3. Desplegar y comprobar healthcheck en la VPS
$RemoteCmd = @"
sudo tar -xzf /tmp/persyrutas-deploy.tgz -C /opt/persyrutas && \
sudo chown -R ubuntu:ubuntu /opt/persyrutas/app && \
rm -f /tmp/persyrutas-deploy.tgz && \
cd /opt/persyrutas && \
sudo docker compose up -d --build persyrutas && \
sudo docker compose ps && \
sleep 3 && \
curl -fsS http://127.0.0.1:8001/health
"@

ssh -i $KeyPath $VpsHost $RemoteCmd
Write-Host ""
Write-Host "Despliegue completado y version $CommitHash registrada en GitHub." -ForegroundColor Green
