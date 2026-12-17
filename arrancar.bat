@echo off
setlocal

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"

cd /d "%ROOT%"

echo Activando entorno...
call "%ROOT%\.venv\Scripts\activate.bat"

echo.
echo Configurando entorno...
set "ORS_API_KEY=eyJvcmciOiI1YjNjZTM1OTc4NTExMTAwMDFjZjYyNDgiLCJpZCI6IjJhMDhhNGJmZTBkNDRjMjFhNGFkNTBhNTY0ZjU4NTE1IiwiaCI6Im11cm11cjY0In0="
set "ORS_DEBUG=1"
if exist "%ROOT%\univers_credenciales_local.bat" (
  call "%ROOT%\univers_credenciales_local.bat"
)

if defined PERSY_UNIVERS_USERNAME (
  echo Univers automatizacion: usuario configurado
) else (
  echo Univers automatizacion: sin usuario configurado
)

echo.
python --version
python -c "import sqlalchemy; print('SQLAlchemy OK:', sqlalchemy.__version__)"

echo.
echo Comprobando backup pendiente...
powershell -ExecutionPolicy Bypass -File "%ROOT%\scripts\backup_persy_rutas_if_needed.ps1"
if errorlevel 1 (
  echo.
  echo AVISO: No se pudo completar la comprobacion o copia de backup.
  echo La aplicacion seguira arrancando igualmente.
)

echo.
echo Arrancando servidor...
echo.
echo Acceso local:
echo   http://127.0.0.1:8000/
echo.
echo Acceso desde otros equipos:
echo   http://%COMPUTERNAME%:8000/
echo.
uvicorn app.main:app --reload --app-dir "%ROOT%" --host 0.0.0.0 --port 8000

echo.
echo (Servidor parado) Pulsa una tecla para cerrar...
pause >nul
