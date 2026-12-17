from __future__ import annotations

import os
import re
import tempfile
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import FileResponse, HTMLResponse
from starlette.background import BackgroundTask

router = APIRouter(prefix="/admin/storage")
_templates = _folders = _redirect_notice = _engine = _Session = _select = _Order = None


def configure(**kwargs):
    globals().update({f"_{key[:-1] if key.endswith('_') else key}": value for key, value in kwargs.items()})


def _safe_days(value: int) -> int:
    return value if value in {30, 60, 90, 180, 365} else 90


def _all_files():
    for folder_name, raw_folder in dict(_folders or {}).items():
        folder = Path(raw_folder)
        if folder.exists():
            for path in folder.iterdir():
                if path.is_file():
                    yield folder_name, path


def _order_indexes():
    with _Session(_engine) as session:
        orders = session.execute(_select(_Order)).scalars().all()
        session.expunge_all()
    exact = {str(order.order_no).casefold(): order for order in orders}
    numeric, duplicates = {}, set()
    for order in orders:
        digits = "".join(re.findall(r"\d+", str(order.order_no)))
        if not digits:
            continue
        if digits in numeric:
            duplicates.add(digits)
        else:
            numeric[digits] = order
    for digits in duplicates:
        numeric.pop(digits, None)
    return exact, numeric


def _linked_order(path: Path, exact, numeric):
    stem = path.stem.casefold()
    for order_no, order in exact.items():
        if order_no and order_no in stem:
            return order
    match = re.search(r"(\d{4,})", stem)
    return numeric.get(match.group(1)) if match else None


def _inventory(days: int):
    cutoff = datetime.now() - timedelta(days=_safe_days(days))
    exact, numeric = _order_indexes()
    rows = []
    for folder_name, path in _all_files():
        order = _linked_order(path, exact, numeric) if folder_name == "Procesados" else None
        if folder_name != "Procesados":
            status = "operational"
        elif order is None:
            status = "unlinked"
        elif order.delivery_date is None:
            status = "pending"
        elif order.delivery_date >= cutoff:
            status = "recent"
        else:
            status = "eligible"
        rows.append({"folder": folder_name, "path": path, "size": path.stat().st_size, "status": status})
    return rows


def _summary(days: int):
    inventory = _inventory(days)
    labels = {
        "eligible": "Se pueden archivar",
        "pending": "Pedidos pendientes o en curso",
        "recent": "Entregados recientemente",
        "operational": "Pendientes o errores de importación",
        "unlinked": "Sin pedido identificado",
    }
    result = []
    for status, label in labels.items():
        files = [row for row in inventory if row["status"] == status]
        result.append({"status": status, "label": label, "count": len(files), "size_mb": sum(row["size"] for row in files) / 1024 / 1024})
    return result


def _eligible_files(days: int):
    return [row for row in _inventory(days) if row["status"] == "eligible"]


@router.get("", response_class=HTMLResponse)
def storage_page(request: Request, days: int = 90):
    days = _safe_days(days)
    return _templates.TemplateResponse(request, "storage.html", {"request": request, "summary": _summary(days), "days": days, "now": datetime.now().strftime("%d/%m/%Y %H:%M")})


@router.post("/export")
def storage_export(days: int = Form(90)):
    files = _eligible_files(days)
    if not files:
        return _redirect_notice(f"/admin/storage?days={_safe_days(days)}", "No hay documentos seguros para archivar", "info")
    temp = tempfile.NamedTemporaryFile(prefix="persyrutas-documentos-", suffix=".zip", delete=False)
    temp.close()
    with zipfile.ZipFile(temp.name, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for row in files:
            archive.write(row["path"], f"{row['folder']}/{row['path'].name}")
    filename = f"persyrutas-entregados-{datetime.now():%Y%m%d-%H%M}.zip"
    return FileResponse(temp.name, filename=filename, media_type="application/zip", background=BackgroundTask(os.unlink, temp.name))


@router.post("/delete")
def storage_delete(days: int = Form(90), confirmation: str = Form("")):
    days = _safe_days(days)
    if confirmation.strip().upper() != "ELIMINAR":
        return _redirect_notice(f"/admin/storage?days={days}", "Escribe ELIMINAR para confirmar", "error")
    deleted = 0
    for row in _eligible_files(days):
        try:
            row["path"].unlink()
            deleted += 1
        except OSError:
            pass
    return _redirect_notice(f"/admin/storage?days={days}", f"Se han eliminado {deleted} documentos de pedidos entregados", "success")
