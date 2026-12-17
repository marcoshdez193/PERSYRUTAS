# Backup y restauracion de PERSY RUTAS

## Que se respalda
- Base de datos: `T:\data\transporte.db`
- PDFs de trabajo:
  - `T:\pdf_inbox`
  - `T:\pdf_processed`
  - `T:\pdf_error`

Las copias se guardan en:
- `\\persyapp\OFICINA\DATOS\CODEX_BACKUPS\PERSYRUTAS`

## Backup manual
Puedes lanzar el backup manual con:

```powershell
powershell -ExecutionPolicy Bypass -File T:\scripts\backup_persy_rutas.ps1
```

## Restauracion
1. Para la app antes de restaurar.
2. Elige la carpeta de copia que quieras recuperar, por ejemplo:
   - `\\persyapp\OFICINA\DATOS\CODEX_BACKUPS\PERSYRUTAS\2026-04-17_103654`
3. Ejecuta:

```powershell
powershell -ExecutionPolicy Bypass -File T:\scripts\restore_persy_rutas.ps1 -BackupFolder "\\persyapp\OFICINA\DATOS\CODEX_BACKUPS\PERSYRUTAS\2026-04-17_103654"
```

4. Arranca de nuevo la app con [arrancar.bat](T:\arrancar.bat).

## Validacion recomendada
- Script: `T:\scripts\validate_restore_persy_rutas.ps1`
- Carpeta de prueba: `T:\scripts\restore_validation`

## Historial
- Log de backups y restauraciones: `T:\scripts\backup_restore_history.log`
