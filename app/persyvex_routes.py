from __future__ import annotations

from datetime import date, datetime
from io import BytesIO
import unicodedata
from urllib.parse import urlencode

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import HTMLResponse
from openpyxl import load_workbook

router = APIRouter()

_engine = None
_templates = None
_PersyvexRow = None
_Session = None
_select = None
_norm = None
_redirect_notice = None
_logger = None
_Client = None
_find_client_by_code_or_name = None
_PERSYVEX_STATUS_OPTIONS = ('Recibido', 'Procesado', 'En produccion')


def configure(**kwargs):
    bindings = {}
    for k, v in kwargs.items():
        name = k[:-1] if k.endswith('_') else k
        bindings[f'_{name}'] = v
    globals().update(bindings)


def _fmt_excel_cell(value) -> str:
    if value is None:
        return ''
    if isinstance(value, datetime):
        return value.strftime('%d/%m/%Y')
    if isinstance(value, date):
        return value.strftime('%d/%m/%Y')
    return _norm(value)


def _header_key(value) -> str:
    text = _norm(value).strip().lower()
    text = unicodedata.normalize('NFKD', text)
    text = ''.join(ch for ch in text if not unicodedata.combining(ch))
    return ''.join(ch for ch in text if ch.isalnum())


def _normalize_date_input(value) -> str | None:
    text = _norm(value)
    if not text:
        return None
    for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y'):
        try:
            return datetime.strptime(text, fmt).strftime('%Y-%m-%d')
        except Exception:
            continue
    return None


def _normalize_status(value) -> str:
    text = _norm(value)
    if not text:
        return 'Recibido'
    lowered = text.lower()
    if lowered == 'recibido':
        return 'Recibido'
    if lowered == 'procesado':
        return 'Procesado'
    if lowered in ('en produccion', 'en producción'):
        return 'En produccion'
    return 'Recibido'


def _normalize_status_filter(value) -> str:
    status = _normalize_status(value)
    raw = _norm(value).lower()
    if raw in ('', 'all', 'todos'):
        return 'all'
    return status


def _persyvex_redirect_url(status_filter: str = 'all') -> str:
    normalized = _normalize_status_filter(status_filter)
    if normalized == 'all':
        return '/persyvex'
    return f'/persyvex?status_filter={normalized.replace(" ", "+")}'


@router.get('/persyvex', response_class=HTMLResponse)
def persyvex_page(request: Request, status_filter: str = 'all'):
    current_filter = _normalize_status_filter(status_filter)
    with _Session(_engine) as s:
        rows = s.execute(_select(_PersyvexRow)).scalars().all()
        for row in rows:
            setattr(row, 'prevision_input', _normalize_date_input(getattr(row, 'prevision', None)) or '')
            setattr(row, 'estado_value', _normalize_status(getattr(row, 'estado', None)))
        rows.sort(
            key=lambda row: (
                1 if not _normalize_date_input(getattr(row, 'prevision', None)) else 0,
                _normalize_date_input(getattr(row, 'prevision', None)) or '9999-12-31',
                int(getattr(row, 'sort_index', 0) or 0),
                int(getattr(row, 'id', 0) or 0),
            )
        )
        if current_filter != 'all':
            rows = [row for row in rows if getattr(row, 'estado_value', 'Recibido') == current_filter]

    return _templates.TemplateResponse(
        request,
        'persyvex.html',
        {
            'request': request,
            'title': 'PERSYVEX',
            'rows': rows,
            'total_rows': len(rows),
            'status_options': list(_PERSYVEX_STATUS_OPTIONS),
            'status_filter': current_filter,
            'status_filter_options': [{'value': 'all', 'label': 'Todos'}] + [
                {'value': status, 'label': status} for status in _PERSYVEX_STATUS_OPTIONS
            ],
            'now': datetime.now().strftime('%d/%m/%Y %H:%M'),
        },
    )


@router.post('/persyvex/update')
async def persyvex_update(file: UploadFile = File(...), status_filter: str = 'all'):
    filename = _norm(getattr(file, 'filename', None))
    if not filename.lower().endswith('.xlsx'):
        return _redirect_notice(_persyvex_redirect_url(status_filter), 'Selecciona un archivo .xlsx valido', 'error')

    try:
        payload = await file.read()
        wb = load_workbook(BytesIO(payload), data_only=True)
        ws = wb.active
    except Exception as exc:
        if _logger:
            _logger.exception('No se pudo leer el Excel de PERSYVEX', exc_info=exc)
        return _redirect_notice(_persyvex_redirect_url(status_filter), 'No se pudo leer el Excel de PERSYVEX', 'error')
    finally:
        try:
            await file.close()
        except Exception:
            pass

    parsed_rows: list[dict[str, str | int]] = []
    header_values = [cell for cell in next(ws.iter_rows(min_row=1, max_row=1, values_only=True), ())]
    header_index = {_header_key(value): idx for idx, value in enumerate(header_values)}
    required_headers = {
        'pedido': 'numero',
        'referencia': 'obra',
        'fecha': 'fecha',
        'notas': 'pedidoscompras',
        'cliente': 'clinombre',
        'prevision': 'fechaentrega',
    }
    missing = [source for source in required_headers.values() if source not in header_index]
    if missing:
        return _redirect_notice(_persyvex_redirect_url(status_filter), 'El Excel de PERSYVEX no tiene las columnas esperadas', 'error')

    seen_pedidos: set[str] = set()
    for idx, values in enumerate(ws.iter_rows(min_row=2, values_only=True), start=1):
        raw_pedido = values[header_index[required_headers['pedido']]] if len(values) > header_index[required_headers['pedido']] else None
        raw_referencia = values[header_index[required_headers['referencia']]] if len(values) > header_index[required_headers['referencia']] else None
        raw_fecha = values[header_index[required_headers['fecha']]] if len(values) > header_index[required_headers['fecha']] else None
        raw_cliente = values[header_index[required_headers['cliente']]] if len(values) > header_index[required_headers['cliente']] else None
        raw_prevision = values[header_index[required_headers['prevision']]] if len(values) > header_index[required_headers['prevision']] else None
        raw_notas = values[header_index[required_headers['notas']]] if len(values) > header_index[required_headers['notas']] else None

        pedido = _norm(raw_pedido)
        referencia = _norm(raw_referencia)
        cliente = _norm(raw_cliente)
        fecha = _fmt_excel_cell(raw_fecha)
        prevision = _normalize_date_input(_fmt_excel_cell(raw_prevision))
        notas = _norm(raw_notas)

        if not pedido and not referencia and not cliente and not fecha and not prevision and not notas:
            continue
        if not pedido:
            continue
        if pedido in seen_pedidos:
            return _redirect_notice(_persyvex_redirect_url(status_filter), f'El Excel contiene el pedido repetido {pedido}', 'error')
        seen_pedidos.add(pedido)
        parsed_rows.append(
            {
                'sort_index': idx,
                'pedido': pedido,
                'referencia': referencia,
                'cliente': cliente,
                'fecha': fecha,
                'prevision': prevision,
                'notas': notas,
            }
        )

    with _Session(_engine) as s:
        existing_rows = s.execute(_select(_PersyvexRow)).scalars().all()
        existing_by_pedido = {row.pedido: row for row in existing_rows}
        incoming_pedidos = {row['pedido'] for row in parsed_rows}

        for row in existing_rows:
            if row.pedido not in incoming_pedidos:
                s.delete(row)

        for item in parsed_rows:
            existing = existing_by_pedido.get(item['pedido'])
            if existing is None:
                s.add(
                    _PersyvexRow(
                        pedido=item['pedido'],
                        referencia=item['referencia'],
                        cliente=item['cliente'],
                        fecha=item['fecha'],
                        prevision=item['prevision'],
                        estado=('Procesado' if item['notas'] else 'Recibido'),
                        notas=item['notas'] or None,
                        sort_index=int(item['sort_index']),
                    )
                )
                continue
            existing.referencia = item['referencia']
            existing.cliente = item['cliente']
            existing.fecha = item['fecha']
            if not _norm(existing.prevision):
                existing.prevision = item['prevision']
            if not _norm(existing.notas):
                existing.notas = item['notas'] or None
            if not _norm(existing.estado):
                existing.estado = ('Procesado' if item['notas'] else 'Recibido')
            else:
                existing.estado = _normalize_status(existing.estado)
            existing.sort_index = int(item['sort_index'])

        s.commit()

    return _redirect_notice(_persyvex_redirect_url(status_filter), f'PERSYVEX actualizado: {len(parsed_rows)} pedidos cargados')


@router.post('/persyvex/save')
async def persyvex_save(request: Request):
    form = await request.form()
    status_filter = _normalize_status_filter(form.get('status_filter'))
    with _Session(_engine) as s:
        rows = s.execute(
            _select(_PersyvexRow).order_by(_PersyvexRow.sort_index.asc(), _PersyvexRow.id.asc())
        ).scalars().all()
        for row in rows:
            row.prevision = _normalize_date_input(form.get(f'prevision_{row.id}'))
            row.estado = _normalize_status(form.get(f'estado_{row.id}'))
            row.notas = _norm(form.get(f'notas_{row.id}')) or None
        s.commit()

    return _redirect_notice(_persyvex_redirect_url(status_filter), 'Cambios de PERSYVEX guardados correctamente')


@router.post('/persyvex/delete')
async def persyvex_delete(request: Request):
    form = await request.form()
    status_filter = _normalize_status_filter(form.get('status_filter'))
    raw_selected = form.getlist('selected_row')
    selected_ids: list[int] = []
    for value in raw_selected:
        try:
            selected_ids.append(int(value))
        except Exception:
            continue
    if not selected_ids:
        return _redirect_notice(_persyvex_redirect_url(status_filter), 'Selecciona al menos un pedido para borrar', 'error')

    with _Session(_engine) as s:
        rows = s.execute(_select(_PersyvexRow).where(_PersyvexRow.id.in_(selected_ids))).scalars().all()
        deleted = len(rows)
        for row in rows:
            s.delete(row)
        s.commit()

    return _redirect_notice(_persyvex_redirect_url(status_filter), f'{deleted} pedidos borrados de PERSYVEX')


@router.post('/persyvex/enrutar')
async def persyvex_enrutar(request: Request):
    form = await request.form()
    row_id_raw = _norm(form.get('row_id'))
    try:
        row_id = int(row_id_raw)
    except Exception:
        return _redirect_notice('/persyvex', 'Pedido de PERSYVEX no valido', 'error')

    with _Session(_engine) as s:
        row = s.get(_PersyvexRow, row_id)
        if row is None:
            return _redirect_notice('/persyvex', 'Pedido de PERSYVEX no encontrado', 'error')
        client_match = _find_client_by_code_or_name(s, _Client, None, row.cliente) if _find_client_by_code_or_name and _Client else None

        phone = _norm(getattr(client_match, 'phone', None)) if client_match is not None else ''
        address_line = _norm(getattr(client_match, 'address_line', None)) if client_match is not None else ''
        postal_city = _norm(getattr(client_match, 'postal_city', None)) if client_match is not None else ''
        client_code = _norm(getattr(client_match, 'client_no', None)) if client_match is not None else ''

    if not phone:
        phone = 'METER EN MANUAL'
    if not address_line:
        address_line = 'METER EN MANUAL'
    if not postal_city:
        postal_city = 'METER EN MANUAL'

    query = urlencode(
        {
            'order_no': row.pedido or '',
            'reference': row.referencia or '',
            'client_code': client_code or '',
            'client_name': row.cliente or '',
            'phone': phone,
            'address_line': address_line,
            'postal_city': postal_city,
            'ship_date': _normalize_date_input(row.prevision) or '',
            'next': '/persyvex',
            'persyvex_row_id': str(row.id),
        }
    )
    return _redirect_notice(f'/order/new?{query}', f'Pedido {row.pedido} cargado en manual')
