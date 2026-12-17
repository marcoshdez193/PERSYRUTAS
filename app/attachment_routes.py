from __future__ import annotations

import hashlib
import re
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlencode

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse


router = APIRouter()

_templates = _engine = _Order = _Route = _Session = _attachments_root = _redirect_notice = None

ALLOWED_SUFFIXES = {'.jpg', '.jpeg', '.png', '.webp', '.pdf'}
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_FILES_PER_UPLOAD = 10


def configure(**deps):
    globals().update({f'_{name}': value for name, value in deps.items()})


def _order_dir(order_no: str) -> Path:
    key = hashlib.sha256(order_no.encode('utf-8')).hexdigest()
    return _attachments_root / key


def list_order_attachments(order_no: str) -> list[dict[str, str]]:
    folder = _order_dir(order_no)
    if not folder.is_dir():
        return []
    return [
        {'name': path.name, 'kind': 'image' if path.suffix.lower() != '.pdf' else 'pdf'}
        for path in sorted(folder.iterdir(), key=lambda item: item.stat().st_mtime, reverse=True)
        if path.is_file() and path.suffix.lower() in ALLOWED_SUFFIXES
    ]


def _safe_filename(raw: str) -> str:
    name = Path(raw or '').name.strip()
    stem = re.sub(r'[^\w .()-]+', '_', Path(name).stem, flags=re.UNICODE).strip(' ._') or 'adjunto'
    return f'{stem[:100]}{Path(name).suffix.lower()}'


def _unique_target(folder: Path, filename: str) -> Path:
    target = folder / filename
    counter = 2
    while target.exists():
        target = folder / f'{Path(filename).stem} ({counter}){Path(filename).suffix}'
        counter += 1
    return target


def _attachment_path(order_no: str, filename: str) -> Path | None:
    if not filename or Path(filename).name != filename:
        return None
    path = _order_dir(order_no) / filename
    return path if path.is_file() and path.suffix.lower() in ALLOWED_SUFFIXES else None


def _content_is_valid(suffix: str, data: bytes) -> bool:
    signatures = {
        '.jpg': data.startswith(b'\xff\xd8\xff'),
        '.jpeg': data.startswith(b'\xff\xd8\xff'),
        '.png': data.startswith(b'\x89PNG\r\n\x1a\n'),
        '.webp': len(data) >= 12 and data[:4] == b'RIFF' and data[8:12] == b'WEBP',
        '.pdf': data.startswith(b'%PDF-'),
    }
    return signatures.get(suffix, False)


def _order_exists(order_no: str):
    with _Session(_engine) as session:
        return session.get(_Order, order_no)


def _univers_order(order_no: str):
    with _Session(_engine) as session:
        order = session.get(_Order, order_no)
        if not order or not order.visible_univers or not order.route_id:
            return None
        route = session.get(_Route, order.route_id)
        monday = date.today() - timedelta(days=date.today().weekday())
        sunday = monday + timedelta(days=6)
        return order if route and monday.isoformat() <= route.day <= sunday.isoformat() else None


def _target_url(order_no: str, next_url: str) -> str:
    base = f'/order/{order_no}/attachments'
    return f'{base}?{urlencode({"next": next_url})}' if next_url.startswith('/') and not next_url.startswith('//') else base


def rename_order_attachments(old_order_no: str, new_order_no: str) -> None:
    old_dir = _order_dir(old_order_no)
    new_dir = _order_dir(new_order_no)
    if old_dir.is_dir() and old_dir != new_dir:
        old_dir.rename(new_dir)


def delete_order_attachments(order_no: str) -> None:
    folder = _order_dir(order_no)
    if folder.is_dir():
        for path in folder.iterdir():
            if path.is_file():
                path.unlink()
        folder.rmdir()


@router.get('/order/{order_no}/attachments', response_class=HTMLResponse)
def attachments_page(request: Request, order_no: str, next: str = ''):
    order = _order_exists(order_no)
    if not order:
        return PlainTextResponse('Pedido no encontrado', status_code=404)
    return _templates.TemplateResponse(request, 'attachments.html', {
        'request': request,
        'order': order,
        'attachments': list_order_attachments(order_no),
        'read_only': False,
        'back_url': next if next.startswith('/') and not next.startswith('//') else '/orders',
        'file_base': f'/order/{order_no}/attachments',
    })


@router.post('/order/{order_no}/attachments')
async def upload_attachments(order_no: str, files: list[UploadFile] = File(...), next: str = Form('')):
    target_url = _target_url(order_no, next)
    if not _order_exists(order_no):
        return _redirect_notice('/orders', 'Pedido no encontrado', 'error')
    if not files or len(files) > MAX_FILES_PER_UPLOAD:
        return _redirect_notice(target_url, f'Puedes subir entre 1 y {MAX_FILES_PER_UPLOAD} archivos cada vez', 'error')

    prepared = []
    for upload in files:
        filename = _safe_filename(upload.filename or '')
        if Path(filename).suffix.lower() not in ALLOWED_SUFFIXES:
            return _redirect_notice(target_url, 'Formato no permitido. Usa JPG, JPEG, PNG, WEBP o PDF', 'error')
        data = await upload.read(MAX_FILE_BYTES + 1)
        await upload.close()
        if not data or len(data) > MAX_FILE_BYTES:
            return _redirect_notice(target_url, 'Cada archivo debe ocupar entre 1 byte y 20 MB', 'error')
        if not _content_is_valid(Path(filename).suffix.lower(), data):
            return _redirect_notice(target_url, f'El contenido de {filename} no coincide con su formato', 'error')
        prepared.append((filename, data))

    folder = _order_dir(order_no)
    folder.mkdir(parents=True, exist_ok=True)
    for filename, data in prepared:
        _unique_target(folder, filename).write_bytes(data)
    return _redirect_notice(target_url, f'{len(prepared)} adjunto(s) subido(s)')


@router.get('/order/{order_no}/attachments/{filename}')
def view_attachment(order_no: str, filename: str):
    if not _order_exists(order_no):
        return PlainTextResponse('Pedido no encontrado', status_code=404)
    path = _attachment_path(order_no, filename)
    if not path:
        return PlainTextResponse('Adjunto no encontrado', status_code=404)
    return FileResponse(path, filename=path.name, content_disposition_type='inline')


@router.post('/order/{order_no}/attachments/{filename}/delete')
def delete_attachment(order_no: str, filename: str, next: str = Form('')):
    target_url = _target_url(order_no, next)
    path = _attachment_path(order_no, filename)
    if not path:
        return _redirect_notice(target_url, 'Adjunto no encontrado', 'error')
    path.unlink()
    return _redirect_notice(target_url, 'Adjunto eliminado')


@router.get('/univers/orders/{order_no}/attachments', response_class=HTMLResponse)
def univers_attachments_page(request: Request, order_no: str, route_id: int):
    order = _univers_order(order_no)
    if not order or order.route_id != route_id:
        return PlainTextResponse('Pedido no disponible', status_code=404)
    return _templates.TemplateResponse(request, 'attachments.html', {
        'request': request,
        'order': order,
        'attachments': list_order_attachments(order_no),
        'read_only': True,
        'back_url': f'/univers/routes/{route_id}',
        'file_base': f'/univers/orders/{order_no}/attachments',
        'route_id': route_id,
    })


@router.get('/univers/orders/{order_no}/attachments/{filename}')
def univers_view_attachment(order_no: str, filename: str, route_id: int):
    order = _univers_order(order_no)
    if not order or order.route_id != route_id:
        return PlainTextResponse('Pedido no disponible', status_code=404)
    path = _attachment_path(order_no, filename)
    if not path:
        return PlainTextResponse('Adjunto no encontrado', status_code=404)
    return FileResponse(path, filename=path.name, content_disposition_type='inline')
