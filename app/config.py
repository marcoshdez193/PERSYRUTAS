from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
APP_DIR = PROJECT_ROOT / "app"
STATIC_DIR = APP_DIR / "static"
TEMPLATE_DIR = APP_DIR / "templates"
LOCAL_PRIVATE_BATCH = PROJECT_ROOT / "univers_credenciales_local.bat"


def _path_from_env(name: str, default: Path | str) -> Path:
    raw = (os.getenv(name) or "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path(default)


def _bool_from_env(name: str, default: bool = False) -> bool:
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on", "si", "sí"}


def _int_from_env(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    return int(raw) if raw else default


def _batch_private_value(name: str) -> str:
    if not LOCAL_PRIVATE_BATCH.exists():
        return ""
    prefix = f"set {name}="
    try:
        for raw_line in LOCAL_PRIVATE_BATCH.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line.lower().startswith(prefix.lower()):
                continue
            return line[len(prefix):].strip()
    except Exception:
        return ""
    return ""


def _env_or_private_batch(name: str, default: str = "") -> str:
    raw = (os.getenv(name) or "").strip()
    if raw:
        return raw
    from_batch = _batch_private_value(name)
    if from_batch:
        return from_batch
    return default


APP_TITLE = (os.getenv("PERSY_APP_TITLE") or "PERSY RUTAS").strip() or "PERSY RUTAS"
APP_ENV = (os.getenv("PERSY_APP_ENV") or "local").strip() or "local"
AUTH_ENABLED = _bool_from_env("PERSY_AUTH_ENABLED", APP_ENV.lower() == "production")
AUTH_USERNAME = (os.getenv("PERSY_AUTH_USERNAME") or "").strip()
AUTH_PASSWORD = os.getenv("PERSY_AUTH_PASSWORD") or ""
SESSION_SECRET = os.getenv("PERSY_SESSION_SECRET") or ""
SESSION_HOURS = _int_from_env("PERSY_SESSION_HOURS", 12)

DATA_DIR = _path_from_env("PERSY_DATA_DIR", PROJECT_ROOT / "data")
PDF_INBOX = _path_from_env("PERSY_PDF_INBOX_DIR", PROJECT_ROOT / "pdf_inbox")
PDF_PROCESSED = _path_from_env("PERSY_PDF_PROCESSED_DIR", PROJECT_ROOT / "pdf_processed")
PDF_ERROR = _path_from_env("PERSY_PDF_ERROR_DIR", PROJECT_ROOT / "pdf_error")
ORDER_ATTACHMENTS = _path_from_env("PERSY_ORDER_ATTACHMENTS_DIR", PROJECT_ROOT / "order_attachments")
DB_PATH = _path_from_env("PERSY_DB_PATH", DATA_DIR / "transporte.db")
BACKUP_ROOT = _path_from_env("PERSY_BACKUP_ROOT", r"\\persyapp\OFICINA\DATOS\CODEX_BACKUPS\PERSYRUTAS")
UNIVERS_BASE_URL = _env_or_private_batch("PERSY_UNIVERS_BASE_URL", "http://comunicacion.univers-home.com/").strip()
UNIVERS_USERNAME = _env_or_private_batch("PERSY_UNIVERS_USERNAME", "").strip()
UNIVERS_PASSWORD = _env_or_private_batch("PERSY_UNIVERS_PASSWORD", "").strip()
UNIVERS_ENABLED = _bool_from_env("PERSY_UNIVERS_ENABLED", True)
UNIVERS_START_TIME = _env_or_private_batch("PERSY_UNIVERS_START_TIME", "06:30").strip()
UNIVERS_END_TIME = _env_or_private_batch("PERSY_UNIVERS_END_TIME", "20:00").strip()
UNIVERS_INTERVAL_MINUTES = int((_env_or_private_batch("PERSY_UNIVERS_INTERVAL_MINUTES", "30")).strip() or "30")


def ensure_runtime_dirs() -> None:
    PDF_INBOX.mkdir(parents=True, exist_ok=True)
    PDF_PROCESSED.mkdir(parents=True, exist_ok=True)
    PDF_ERROR.mkdir(parents=True, exist_ok=True)
    ORDER_ATTACHMENTS.mkdir(parents=True, exist_ok=True)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
