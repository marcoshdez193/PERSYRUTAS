from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re
from typing import Optional
from urllib.parse import urlencode

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse

from app.order_package_helpers import build_manual_attachment_path, remove_manual_attachments_for_order
from sqlalchemy import delete, func, or_

router = APIRouter()

_engine = None
_templates = None
_Order = None
_Package = None
_Client = None
_Holiday = None
_RouteStop = None
_Session = None
_select = None
_norm = None
_is_valid_postal_city = None
_parse_date_yyyy_mm_dd = None
_safe_next_url = None
_redirect_notice = None
_estimate_package_weight_kg = None
_fmt_kg = None
_find_client_by_code_or_name = None
_addresses_match_order_client = None
_apply_client_address_to_order = None
_pdf_filename_for_order = None
_pdf_processed = None
_order_no_from_filename = None
_resolve_order_client_address_state = None
_compose_address = None
_normalize_address = None
_sync_order_geo_if_address_changed = None
_build_geocode_query = None
_rename_order_dependencies = None
_delete_order_with_dependencies = None
_create_package_for_order = None
_delete_package_record = None
_update_package_record = None
_to_qty = None
_to_int_or_none = None
_clean_order_no_list = None
_ensure_default_route_for_day = None
_get_routes_for_day = None
_PersyvexRow = None
_list_order_attachments = None
_rename_order_attachments = None
_delete_order_attachments = None


_WHATSAPP_MANUAL_PLACEHOLDER = 'METER EN MANUAL'


def _can_view_sensitive_data(request: Request | None) -> bool:
    if request is None:
        return True
    user = getattr(request.state, 'user', None)
    return bool(user and user['sensitive_data'])



def configure(**kwargs):
    bindings = {}
    for k, v in kwargs.items():
        name = k[:-1] if k.endswith('_') else k
        bindings[f'_{name}'] = v
    globals().update(bindings)



def _safe_orders_status(status: Optional[str]) -> str:
    value = (status or '').strip().lower()
    if value in {'pending', 'scheduled', 'delivered'}:
        return value
    return 'all'



def _orders_view_url(q: str = '', status: str = 'all', ship_date: str = '', delivery_date: str = '', page: int = 1) -> str:
    params = {
        'q': q,
        'status': status if status != 'all' else '',
        'ship_date': ship_date,
        'delivery_date': delivery_date,
        'page': page if page > 1 else '',
    }
    if not any(params.values()):
        return '/orders'
    return '/orders?' + urlencode(params)


def _normalize_whatsapp_order_no(value: str) -> str:
    text = _norm(value).upper()
    if not text:
        return ''
    compact = re.sub(r'\s+', '', text)
    if compact.startswith('PX'):
        return compact
    return text


def _parse_whatsapp_manual_text(raw_text: str) -> dict[str, str]:
    raw_clean = _norm(raw_text)
    if not raw_clean:
        return {'order_no': '', 'client_name': '', 'package_qty': '', 'source_line': ''}

    lines = [' '.join(_norm(line).split()) for line in raw_clean.splitlines()]
    lines = [line for line in lines if line]
    source_line = next((line for line in lines if re.search(r'\bPX\s*\d+\b', line, re.IGNORECASE)), '')
    if not source_line:
        source_line = lines[0] if lines else raw_clean

    order_match = re.search(r'\bPX\s*(\d+)\b', source_line, re.IGNORECASE)
    qty_match = re.search(r'\b(\d{1,3})\s*(?:BULTOS?|BULTO|B)\b', source_line, re.IGNORECASE)

    client_guess = source_line
    if order_match:
        client_guess = client_guess.replace(order_match.group(0), ' ')
    if qty_match:
        client_guess = client_guess.replace(qty_match.group(0), ' ')
    client_guess = re.sub(r'\s+', ' ', client_guess).strip(' -,:;/')

    return {
        'order_no': _normalize_whatsapp_order_no(order_match.group(0) if order_match else ''),
        'client_name': client_guess,
        'package_qty': (qty_match.group(1) if qty_match else ''),
        'source_line': source_line,
    }



def _holiday_notice_text(ship_dt) -> str | None:
    if not ship_dt or not _Holiday:
        return None
    day_iso = ship_dt.date().isoformat()
    with _Session(_engine) as s:
        if s.get(_Holiday, day_iso):
            return f'Atencion: la fecha {ship_dt.strftime("%d/%m/%Y")} esta marcada como festiva para clientes'
    return None


def _is_checked(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return str(int(value)).strip().lower() in ('1', 'true', 'on', 'yes', 'si')
    if not isinstance(value, str):
        return False
    return _norm(value).lower() in ('1', 'true', 'on', 'yes', 'si')


def _route_label(route, total_routes: int) -> str:
    name = _norm(getattr(route, 'name', None))
    if name:
        return name
    sort_index = int(getattr(route, 'sort_index', 1) or 1)
    if total_routes <= 1:
        return 'Ruta principal'
    return f'Ruta {sort_index}'



def _fallback_request(path: str = '/route-selection') -> Request:
    return Request({'type': 'http', 'method': 'GET', 'path': path, 'query_string': b'', 'headers': []})



def _choose_route_response(ship_dt, target_route_id, action: str, hidden_fields: list[tuple[str, str]], title: str, cancel_url: str, request: Request | None = None):
    day_iso = ship_dt.date().isoformat()
    routes = list(_get_routes_for_day(day_iso) or []) if _get_routes_for_day else []
    if not routes:
        route = _ensure_default_route_for_day(day_iso) if _ensure_default_route_for_day else None
        return route, None
    if len(routes) == 1:
        return routes[0], None
    try:
        target_id = int(target_route_id or 0)
    except Exception:
        target_id = 0
    if target_id:
        for route in routes:
            if int(getattr(route, 'id', 0) or 0) == target_id:
                return route, None
    req = request or _fallback_request(action)
    route_options = [
        {'id': route.id, 'label': _route_label(route, len(routes))}
        for route in routes
    ]
    response = _templates.TemplateResponse(
        req,
        'choose_route.html',
        {
            'request': req,
            'title': title,
            'subtitle': f'La fecha {ship_dt.strftime("%d/%m/%Y")} tiene varias rutas. Selecciona a cual quieres añadir el pedido.',
            'routes': route_options,
            'action': action,
            'hidden_fields': hidden_fields,
            'cancel_url': cancel_url,
            'now': datetime.now().strftime('%d/%m/%Y %H:%M'),
        },
    )
    return None, response


def _apply_orders_filters(stmt, q: str, status: str, ship_date: str, delivery_date: str):
    q_norm = _norm(q)
    if q_norm:
        like = f'%{q_norm}%'
        stmt = stmt.where(
            or_(
                _Order.order_no.ilike(like),
                _Order.reference.ilike(like),
                _Order.client_name.ilike(like),
            )
        )

    status = _safe_orders_status(status)
    if status == 'pending':
        stmt = stmt.where(_Order.ship_date == None).where(_Order.delivery_date == None)
    elif status == 'scheduled':
        stmt = stmt.where(_Order.ship_date != None).where(_Order.delivery_date == None)
    elif status == 'delivered':
        stmt = stmt.where(_Order.delivery_date != None)

    ship_dt = _parse_date_yyyy_mm_dd(ship_date) if _norm(ship_date) else None
    if ship_dt:
        stmt = stmt.where(func.date(_Order.ship_date) == ship_dt.date().isoformat())

    delivery_dt = _parse_date_yyyy_mm_dd(delivery_date) if _norm(delivery_date) else None
    if delivery_dt:
        stmt = stmt.where(func.date(_Order.delivery_date) == delivery_dt.date().isoformat())

    return stmt


@router.get('/orders', response_class=HTMLResponse)
def orders_page(
    request: Request,
    q: str = '',
    status: str = 'all',
    ship_date: str = '',
    delivery_date: str = '',
    page: int = 1,
):
    page_size = 15
    page = max(1, page)
    current_status = _safe_orders_status(status)

    with _Session(_engine) as s:
        count_stmt = _apply_orders_filters(
            _select(func.count()).select_from(_Order), q, current_status, ship_date, delivery_date
        )
        results_total = int(s.execute(count_stmt).scalar_one() or 0)
        total_pages = max(1, (results_total + page_size - 1) // page_size)
        page = min(page, total_pages)
        stmt = _apply_orders_filters(_select(_Order), q, current_status, ship_date, delivery_date)
        stmt = stmt.order_by(
            _Order.ship_date.is_(None).desc(),
            _Order.ship_date.desc(),
            _Order.delivery_date.desc(),
            _Order.order_no.asc(),
        ).limit(page_size).offset((page - 1) * page_size)
        orders = s.execute(stmt).scalars().all()
        holiday_days = {
            row[0]
            for row in s.execute(
                _select(_Holiday.day).where(
                    _Holiday.day.in_(
                        [o.ship_date.date().isoformat() for o in orders if o.ship_date]
                    )
                )
            ).all()
        } if orders and _Holiday else set()
        for order in orders:
            client_match = _find_client_by_code_or_name(s, _Client, order.client_code, order.client_name)
            setattr(order, 'client_info_text', _norm(getattr(client_match, 'info_text', None)) or '')
            setattr(order, 'has_geo', order.geo_lon is not None and order.geo_lat is not None)
            setattr(order, 'is_holiday_ship_date', bool(order.ship_date and order.ship_date.date().isoformat() in holiday_days))
            setattr(order, 'attachment_count', len(_list_order_attachments(order.order_no)))
            setattr(order, 'pdf_filename', _pdf_filename_for_order(order.order_no, _pdf_processed, _order_no_from_filename))

    view_url = str(request.url.path)
    if request.url.query:
        view_url = f'{view_url}?{request.url.query}'

    return _templates.TemplateResponse(
        request,
        'orders.html',
        {
            'request': request,
            'orders': orders,
            'q': q,
            'current_status': current_status,
            'ship_date_filter': ship_date,
            'delivery_date_filter': delivery_date,
            'results_total': results_total,
            'page': page,
            'total_pages': total_pages,
            'pagination_pages': range(max(1, page - 2), min(total_pages, page + 2) + 1),
            'page_url': lambda target: _orders_view_url(q, current_status, ship_date, delivery_date, target),
            'view_url': view_url,
            'order_needs_portes_alert': __import__('app.package_helpers', fromlist=['order_needs_portes_alert']).order_needs_portes_alert,
            'now': datetime.now().strftime('%d/%m/%Y %H:%M'),
        },
    )


@router.post('/orders/ship-date-bulk')
async def orders_ship_date_bulk(request: Request):
    form = await request.form()
    order_nos = _clean_order_no_list(form.getlist('order_no'))
    ship_dt = _parse_date_yyyy_mm_dd(form.get('ship_date'))
    return_to = _safe_next_url(form.get('return_to'), '/orders')
    target_route_id = _norm(form.get('target_route_id'))

    if not order_nos or ship_dt is None:
        return _redirect_notice(return_to, 'Selecciona pedidos y una fecha de ruta valida', 'error')

    with _Session(_engine) as s:
        orders = s.execute(_select(_Order).where(_Order.order_no.in_(order_nos))).scalars().all()
        agency_free_orders = [o for o in orders if not bool(getattr(o, 'is_agency', False))]

        route = None
        if agency_free_orders:
            route, choose_response = _choose_route_response(
                ship_dt,
                target_route_id,
                '/orders/ship-date-bulk',
                [('order_no', order_no) for order_no in order_nos] + [('ship_date', ship_dt.date().isoformat()), ('return_to', return_to)],
                'Selecciona la ruta destino',
                return_to,
                request=request,
            )
            if choose_response is not None:
                return choose_response

        for o in orders:
            o.ship_date = ship_dt
            o.needs_fechar = False
            o.route_id = (None if bool(getattr(o, 'is_agency', False)) else (route.id if route is not None else None))
        s.execute(delete(_RouteStop).where(_RouteStop.order_no.in_(order_nos)))
        s.commit()

    holiday_notice = _holiday_notice_text(ship_dt)
    if holiday_notice:
        return _redirect_notice(return_to, f'Fecha de ruta actualizada en {len(orders)} pedidos. {holiday_notice}', 'info')
    return _redirect_notice(return_to, f'Fecha de ruta actualizada en {len(orders)} pedidos')


@router.post('/orders/delivery-date-bulk')
async def orders_delivery_date_bulk(request: Request):
    form = await request.form()
    order_nos = _clean_order_no_list(form.getlist('order_no'))
    delivery_dt = _parse_date_yyyy_mm_dd(form.get('delivery_date'))
    return_to = _safe_next_url(form.get('return_to'), '/orders')

    if not order_nos or delivery_dt is None:
        return _redirect_notice(return_to, 'Selecciona pedidos y una fecha de entrega valida', 'error')

    with _Session(_engine) as s:
        orders = s.execute(_select(_Order).where(_Order.order_no.in_(order_nos))).scalars().all()
        for o in orders:
            o.delivery_date = delivery_dt
        s.commit()

    return _redirect_notice(return_to, f'Fecha de entrega actualizada en {len(orders)} pedidos')


@router.post('/orders/undeliver-bulk')
async def orders_undeliver_bulk(request: Request):
    form = await request.form()
    order_nos = _clean_order_no_list(form.getlist('order_no'))
    return_to = _safe_next_url(form.get('return_to'), '/orders')

    if not order_nos:
        return _redirect_notice(return_to, 'Selecciona al menos un pedido', 'error')

    with _Session(_engine) as s:
        orders = s.execute(_select(_Order).where(_Order.order_no.in_(order_nos))).scalars().all()
        for o in orders:
            o.delivery_date = None
        s.commit()

    return _redirect_notice(return_to, f'Entrega quitada en {len(orders)} pedidos')


@router.get('/order/new', response_class=HTMLResponse)
def new_order_page(
    request: Request,
    next: Optional[str] = None,
    whatsapp_text: str = '',
    order_no: str = '',
    reference: str = '',
    client_code: str = '',
    client_name: str = '',
    phone: str = '',
    info_text: str = '',
    address_line: str = '',
    postal_city: str = '',
    amount_ht: str = '',
    transport_fee: str = '',
    ship_date: str = '',
    package_qty: str = '',
    persyvex_row_id: str = '',
):
    o = _Order(order_no='', source='manual', is_agency=False, visible_univers=False, portes_pagados=False)
    o.order_no = _norm(order_no) or ''
    o.reference = _norm(reference) or ''
    o.client_code = _norm(client_code) or ''
    o.client_name = _norm(client_name) or ''
    o.phone = _norm(phone) or ''
    o.info_text = _norm(info_text) or ''
    o.address_line = _norm(address_line) or ''
    o.postal_city = _norm(postal_city) or ''
    o.amount_ht = _norm(amount_ht) or ''
    o.transport_fee = _norm(transport_fee) or ''
    ship_dt = _parse_date_yyyy_mm_dd(ship_date) if _norm(ship_date) else None
    if ship_dt is not None:
        o.ship_date = ship_dt
    next_url = _safe_next_url(next, '/queue')
    return _templates.TemplateResponse(
        request,
        'edit_order.html',
        {
            'request': request,
            'o': o,
            'order': o,
            'packages': [],
            'is_new': True,
            'next': next_url,
            'next_url': next_url,
            'whatsapp_text': _norm(whatsapp_text) or '',
            'package_qty': _norm(package_qty) or '',
            'persyvex_row_id': _norm(persyvex_row_id),
            'pdf_name': None,
            'pdf_filename': None,
            'estimate_package_weight_kg': _estimate_package_weight_kg,
            'fmt_kg': _fmt_kg,
            'now': datetime.now().strftime('%d/%m/%Y %H:%M'),
        },
    )


@router.post('/order/new/whatsapp-parse')
async def parse_whatsapp_manual_order(request: Request):
    form = await request.form()
    whatsapp_text = _norm(form.get('whatsapp_text'))
    next_url = _safe_next_url(form.get('next'), '/queue')
    parsed = _parse_whatsapp_manual_text(whatsapp_text)

    if not parsed['order_no'] or not parsed['client_name'] or not parsed['package_qty']:
        query = urlencode({'next': next_url, 'whatsapp_text': whatsapp_text})
        return _redirect_notice(f'/order/new?{query}', 'No he podido interpretar pedido, cliente y bultos del texto de WhatsApp', 'error')

    client_code = ''
    phone = ''
    info_text = ''
    address_line = ''
    postal_city = ''

    with _Session(_engine) as s:
        client_match = _find_client_by_code_or_name(s, _Client, None, parsed['client_name'])
        if client_match is not None:
            client_code = _norm(getattr(client_match, 'client_no', None)) or ''
            phone = _norm(getattr(client_match, 'phone', None)) or ''
            info_text = _norm(getattr(client_match, 'info_text', None)) or ''
            address_line = _norm(getattr(client_match, 'address_line', None)) or ''
            postal_city = _norm(getattr(client_match, 'postal_city', None)) or ''

    if not phone:
        phone = _WHATSAPP_MANUAL_PLACEHOLDER
    if not address_line:
        address_line = _WHATSAPP_MANUAL_PLACEHOLDER
    if not postal_city:
        postal_city = _WHATSAPP_MANUAL_PLACEHOLDER

    query = urlencode(
        {
            'next': next_url,
            'whatsapp_text': whatsapp_text,
            'order_no': parsed['order_no'],
            'client_code': client_code,
            'client_name': parsed['client_name'],
            'phone': phone,
            'info_text': info_text,
            'address_line': address_line,
            'postal_city': postal_city,
            'package_qty': parsed['package_qty'],
        }
    )
    return _redirect_notice(f'/order/new?{query}', f'Pedido {parsed["order_no"]} cargado desde WhatsApp')


@router.post('/order/new')
def create_order(
    order_no: str = Form(''),
    reference: str = Form(''),
    client_code: str = Form(''),
    client_name: str = Form(''),
    phone: str = Form(''),
    info_text: str = Form(''),
    address_line: str = Form(''),
    postal_city: str = Form(''),
    amount_ht: str = Form(''),
    transport_fee: str = Form(''),
    ship_date: str = Form(''),
    is_agency: str = Form(''),
    visible_univers: str = Form(''),
    portes_pagados: str = Form(''),
    package_qty: str = Form(''),
    next: str = Form(''),
    target_route_id: str = Form(''),
    persyvex_row_id: str = Form(''),
    request: Request = None,
):
    if not _can_view_sensitive_data(request):
        amount_ht = ''
        transport_fee = ''
    order_no = _norm(order_no)
    try:
        persyvex_row_id_clean = _norm(persyvex_row_id)
    except Exception:
        persyvex_row_id_clean = ''
    if not order_no:
        return _redirect_notice('/order/new', 'El numero de pedido es obligatorio', 'error')

    postal_city_clean = _norm(postal_city)
    if not _is_valid_postal_city(postal_city_clean):
        return _redirect_notice('/order/new', 'CP / Ciudad invalido o incompleto', 'error')

    ship_date_clean = _norm(ship_date)
    ship_dt = _parse_date_yyyy_mm_dd(ship_date_clean) if ship_date_clean else None
    if ship_date_clean and ship_dt is None:
        return _redirect_notice('/order/new', 'Fecha de ruta invalida', 'error')

    if not isinstance(package_qty, str):
        package_qty = getattr(package_qty, 'default', '') or ''
    package_qty_clean = _norm(package_qty)
    package_qty_value = None
    if package_qty_clean:
        package_qty_value = _to_qty(package_qty_clean)
        if package_qty_value is None or package_qty_value <= 0:
            return _redirect_notice('/order/new', 'El numero de bultos no es valido', 'error')

    agency_marked = _is_checked(is_agency)
    univers_visible = _is_checked(visible_univers)
    route = None
    if ship_dt and not agency_marked:
        route, choose_response = _choose_route_response(
            ship_dt,
            target_route_id,
            '/order/new',
            [
                ('order_no', order_no),
                ('reference', _norm(reference)),
                ('client_code', _norm(client_code)),
                ('client_name', _norm(client_name)),
                ('phone', _norm(phone)),
                ('info_text', _norm(info_text)),
                ('address_line', _norm(address_line)),
                ('postal_city', postal_city_clean),
                ('amount_ht', _norm(amount_ht)),
                ('transport_fee', _norm(transport_fee)),
                ('ship_date', ship_date_clean),
                ('is_agency', is_agency),
                ('visible_univers', visible_univers),
                ('package_qty', package_qty_clean),
                ('next', _norm(next)),
                ('persyvex_row_id', persyvex_row_id_clean),
            ],
            'Selecciona la ruta destino',
            '/order/new',
        )
        if choose_response is not None:
            return choose_response

    with _Session(_engine) as s:
        existing = s.get(_Order, order_no)
        if existing:
            return _redirect_notice(f'/order/{order_no}/edit', f'El pedido {order_no} ya existe', 'info')

        s.add(
            _Order(
                order_no=order_no,
                ship_date=ship_dt,
                is_agency=agency_marked,
                visible_univers=univers_visible,
                portes_pagados=bool(_norm(portes_pagados)),
                needs_fechar=False,
                route_id=(None if agency_marked else (route.id if route is not None else None)),
                reference=_norm(reference) or None,
                source='manual',
                client_code=_norm(client_code) or None,
                client_name=_norm(client_name) or None,
                phone=_norm(phone) or None,
                info_text=_norm(info_text) or None,
                address_line=_norm(address_line) or None,
                postal_city=postal_city_clean or None,
                amount_ht=_norm(amount_ht) or None,
                transport_fee=_norm(transport_fee) or None,
                geo_lon=None,
                geo_lat=None,
                geo_query=None,
            )
        )
        if package_qty_value:
            s.add(
                _Package(
                    order_no=order_no,
                    qty=package_qty_value,
                    length_cm=None,
                    width_cm=None,
                    height_cm=None,
                    pallet=None,
                    package_type=None,
                    package_info=None,
                )
            )
        persyvex_row_id_int = None
        try:
            persyvex_row_id_int = int(persyvex_row_id_clean)
        except Exception:
            persyvex_row_id_int = None
        if persyvex_row_id_int and _PersyvexRow is not None:
            persyvex_row = s.get(_PersyvexRow, persyvex_row_id_int)
            if persyvex_row is not None:
                s.delete(persyvex_row)
        s.commit()

    success_url = f'/order/{order_no}/edit'
    holiday_notice = _holiday_notice_text(ship_dt)
    if holiday_notice:
        return _redirect_notice(success_url, f'Pedido {order_no} creado correctamente. {holiday_notice}', 'info')
    return _redirect_notice(success_url, f'Pedido {order_no} creado correctamente')


_ALLOWED_ATTACHMENT_SUFFIXES = {'.jpg', '.jpeg', '.png', '.webp', '.pdf'}


@router.post('/order/{order_no}/attachment')
async def upload_order_attachment(
    order_no: str,
    attachment: UploadFile = File(...),
    next: str = Form(''),
):
    target_url = _safe_next_url(next, f'/order/{order_no}/edit')

    with _Session(_engine) as s:
        o = s.get(_Order, order_no)
        if not o:
            return _redirect_notice(target_url, 'Pedido no encontrado', 'error')
        if _norm(getattr(o, 'source', '')) != 'manual':
            return _redirect_notice(target_url, 'Solo los pedidos manuales pueden adjuntar archivo', 'error')

    filename = (attachment.filename or '').strip()
    if not filename:
        return _redirect_notice(target_url, 'Selecciona un archivo valido', 'error')

    suffix = Path(filename).suffix.lower()
    if suffix not in _ALLOWED_ATTACHMENT_SUFFIXES:
        return _redirect_notice(target_url, 'Formato no permitido. Usa JPG, JPEG, PNG, WEBP o PDF', 'error')

    data = await attachment.read()
    await attachment.close()
    if not data:
        return _redirect_notice(target_url, 'El archivo seleccionado esta vacio', 'error')

    _pdf_processed.mkdir(parents=True, exist_ok=True)
    remove_manual_attachments_for_order(order_no, _pdf_processed)
    target_path = build_manual_attachment_path(order_no, filename, _pdf_processed)
    target_path.write_bytes(data)

    return _redirect_notice(target_url, 'Archivo adjuntado correctamente')


@router.get('/order/{order_no}/edit', response_class=HTMLResponse)
def edit_order(request: Request, order_no: str, next: Optional[str] = None):
    with _Session(_engine) as s:
        o = s.get(_Order, order_no)
        if not o:
            return PlainTextResponse('Order not found', status_code=404)

        pkgs = s.execute(_select(_Package).where(_Package.order_no == order_no).order_by(_Package.id.asc())).scalars().all()
        client_match = _find_client_by_code_or_name(s, _Client, o.client_code, o.client_name)

    pdf_name = _pdf_filename_for_order(order_no, _pdf_processed, _order_no_from_filename)
    document_label = 'PDF' if pdf_name and pdf_name.lower().endswith('.pdf') else 'Archivo'
    next_url = _safe_next_url(next, '/queue')
    edit_view_url = str(request.url.path)
    if request.url.query:
        edit_view_url = f'{edit_view_url}?{request.url.query}'

    client_address_text, has_client_habitual_address, uses_habitual_address = _resolve_order_client_address_state(
        o,
        client_match,
        _compose_address,
        _addresses_match_order_client,
    )

    return _templates.TemplateResponse(
        request,
        'edit_order.html',
        {
            'request': request,
            'o': o,
            'order': o,
            'packages': pkgs,
            'is_new': False,
            'next': next_url,
            'next_url': next_url,
            'pdf_name': pdf_name,
            'pdf_filename': pdf_name,
            'document_label': document_label,
            'attachment_count': len(_list_order_attachments(order_no)),
            'edit_view_url': edit_view_url,
            'estimate_package_weight_kg': _estimate_package_weight_kg,
            'fmt_kg': _fmt_kg,
            'client_match': client_match,
            'client_address_text': client_address_text,
            'has_client_habitual_address': has_client_habitual_address,
            'uses_habitual_address': uses_habitual_address,
            'portes_alert': __import__('app.package_helpers', fromlist=['order_needs_portes_alert']).order_needs_portes_alert(o),
            'portes_mailto': __import__('app.package_helpers', fromlist=['build_portes_mailto']).build_portes_mailto(o),
            'portes_email_tpl': __import__('app.package_helpers', fromlist=['load_portes_email_template']).load_portes_email_template(_engine),
            'now': datetime.now().strftime('%d/%m/%Y %H:%M'),
        },
    )


@router.post('/order/{order_no}/use-client-address')
def use_client_address(order_no: str, next: str = Form('')):
    with _Session(_engine) as s:
        o = s.get(_Order, order_no)
        if not o:
            return PlainTextResponse('Order not found', status_code=404)

        client = _find_client_by_code_or_name(s, _Client, o.client_code, o.client_name)
        if not client:
            return _redirect_notice(_safe_next_url(next, f'/order/{order_no}/edit'), 'No se encontro direccion habitual del cliente', 'error')

        _apply_client_address_to_order(o, client, _norm)
        s.commit()

    return _redirect_notice(_safe_next_url(next, f'/order/{order_no}/edit'), 'Direccion habitual aplicada')


@router.post('/order/{order_no}/edit')
def save_order(
    order_no: str,
    order_no_new: str = Form(''),
    reference: str = Form(''),
    client_code: str = Form(''),
    client_name: str = Form(''),
    phone: str = Form(''),
    info_text: str = Form(''),
    address_line: str = Form(''),
    postal_city: str = Form(''),
    amount_ht: str = Form(''),
    transport_fee: str = Form(''),
    ship_date: str = Form(''),
    is_agency: str = Form(''),
    visible_univers: str = Form(''),
    portes_pagados: str = Form(''),
    delivered: str = Form(''),
    delivery_date: str = Form(''),
    next: str = Form(''),
    target_route_id: str = Form(''),
    request: Request = None,
):
    current_edit_url = f'/order/{order_no}/edit'
    next_url = _safe_next_url(next, current_edit_url)
    route = None

    order_no_new_clean = _norm(order_no_new) or order_no
    if not order_no_new_clean:
        return _redirect_notice(next_url, 'El numero de pedido es obligatorio', 'error')

    postal_city_clean = _norm(postal_city)
    if not _is_valid_postal_city(postal_city_clean):
        return _redirect_notice(next_url, 'CP / Ciudad invalido o incompleto', 'error')

    ship_date_clean = _norm(ship_date)
    ship_dt = _parse_date_yyyy_mm_dd(ship_date_clean) if ship_date_clean else None
    if ship_date_clean and ship_dt is None:
        return _redirect_notice(next_url, 'Fecha de ruta invalida', 'error')

    agency_marked = _is_checked(is_agency)
    univers_visible = _is_checked(visible_univers)
    if ship_dt and not agency_marked:
        route, choose_response = _choose_route_response(
            ship_dt,
            target_route_id,
            f'/order/{order_no}/edit',
            [
                ('order_no_new', order_no_new_clean),
                ('reference', _norm(reference)),
                ('client_code', _norm(client_code)),
                ('client_name', _norm(client_name)),
                ('phone', _norm(phone)),
                ('info_text', _norm(info_text)),
                ('address_line', _norm(address_line)),
                ('postal_city', postal_city_clean),
                ('amount_ht', _norm(amount_ht)),
                ('transport_fee', _norm(transport_fee)),
                ('ship_date', ship_date_clean),
                ('is_agency', is_agency),
                ('visible_univers', visible_univers),
                ('delivered', delivered),
                ('delivery_date', _norm(delivery_date)),
                ('next', next_url),
            ],
            'Selecciona la ruta destino',
            next_url,
        )
        if choose_response is not None:
            return choose_response

    delivered_marked = _norm(delivered).lower() in ('1', 'true', 'on', 'yes')
    delivery_date_clean = _norm(delivery_date)
    delivery_dt = _parse_date_yyyy_mm_dd(delivery_date_clean) if delivery_date_clean else None
    if delivered_marked and delivery_dt is None:
        return _redirect_notice(next_url, 'Si marcas entregado, la fecha de entrega es obligatoria', 'error')

    with _Session(_engine) as s:
        o = s.get(_Order, order_no)
        if not o and order_no_new_clean and order_no_new_clean != order_no:
            o = s.get(_Order, order_no_new_clean)
            if o:
                order_no = o.order_no
                current_edit_url = f'/order/{order_no}/edit'
                next_url = _safe_next_url(next, current_edit_url)
        if not o:
            return _redirect_notice(next_url, 'Pedido no encontrado', 'error')

        if order_no_new_clean != order_no:
            existing = s.get(_Order, order_no_new_clean)
            if existing:
                return _redirect_notice(next_url, f'Ya existe un pedido con numero {order_no_new_clean}', 'error')

        old_addr_norm = _normalize_address(_compose_address(o.address_line, o.postal_city))
        old_ship_day = o.ship_date.date().isoformat() if o.ship_date else ''
        old_route_id = o.route_id

        o.reference = _norm(reference) or None
        o.client_code = _norm(client_code) or None
        o.client_name = _norm(client_name) or None
        o.phone = _norm(phone) or None
        o.info_text = _norm(info_text) or None
        o.address_line = _norm(address_line) or None
        o.postal_city = postal_city_clean or None
        if _can_view_sensitive_data(request):
            o.amount_ht = _norm(amount_ht) or None
            o.transport_fee = _norm(transport_fee) or None

        _sync_order_geo_if_address_changed(
            o,
            old_addr_norm,
            _normalize_address,
            _compose_address,
            _build_geocode_query,
        )

        o.ship_date = ship_dt
        if ship_dt is not None:
            o.needs_fechar = False
        o.is_agency = agency_marked
        o.visible_univers = univers_visible
        o.portes_pagados = bool(_norm(portes_pagados))
        o.route_id = (None if agency_marked else (route.id if route is not None else None))
        o.delivery_date = delivery_dt if delivered_marked else None

        new_ship_day = ship_dt.date().isoformat() if ship_dt else ''
        if (not ship_dt) or (new_ship_day != old_ship_day) or (o.route_id != old_route_id):
            s.execute(delete(_RouteStop).where(_RouteStop.order_no == order_no))

        if order_no_new_clean != order_no:
            s.execute(delete(_RouteStop).where(_RouteStop.order_no.in_([order_no, order_no_new_clean])))
            _rename_order_dependencies(s, order_no, order_no_new_clean, _pdf_processed)
            o.order_no = order_no_new_clean

        s.commit()
        if order_no_new_clean != order_no:
            _rename_order_attachments(order_no, order_no_new_clean)

    success_url = _safe_next_url(next, '/queue')
    if success_url == current_edit_url and order_no_new_clean != order_no:
        success_url = f'/order/{order_no_new_clean}/edit'
    holiday_notice = _holiday_notice_text(ship_dt)
    if holiday_notice:
        return _redirect_notice(success_url, f'Pedido {order_no_new_clean} guardado correctamente. {holiday_notice}', 'info')
    return _redirect_notice(success_url, f'Pedido {order_no_new_clean} guardado correctamente')


@router.post('/order/{order_no}/delete')
def delete_order(order_no: str, next: str = Form('')):
    redirect_url = _safe_next_url(next, '/queue')
    if redirect_url == f'/order/{order_no}/edit':
        redirect_url = '/queue'

    deleted_order_no = order_no
    with _Session(_engine) as s:
        o = s.get(_Order, order_no)
        if o:
            deleted_order_no = o.order_no
            _delete_order_with_dependencies(s, o, _RouteStop, _pdf_processed)
            _delete_order_attachments(deleted_order_no)

    return _redirect_notice(redirect_url, f'pedido {deleted_order_no} borrado correctamente')


@router.post('/order/{order_no}/packages/add')
def add_package(
    order_no: str,
    qty: str = Form('1'),
    length_cm: str = Form(''),
    width_cm: str = Form(''),
    height_cm: str = Form(''),
    pallet: str = Form(''),
    package_type: str = Form(''),
    package_info: str = Form(''),
    next: str = Form(''),
):
    with _Session(_engine) as s:
        package = _create_package_for_order(
            s,
            _Order,
            _Package,
            order_no,
            qty,
            length_cm,
            width_cm,
            height_cm,
            pallet,
            package_type,
            package_info,
            _to_qty,
            _to_int_or_none,
            _norm,
        )
        if not package:
            return PlainTextResponse('Order not found', status_code=404)

    return _redirect_notice(_safe_next_url(next, f'/order/{order_no}/edit'), 'Bulto añadido correctamente')


@router.post('/order/{order_no}/package/add')
def add_package_alias(
    order_no: str,
    qty: str = Form('1'),
    length_cm: str = Form(''),
    width_cm: str = Form(''),
    height_cm: str = Form(''),
    pallet: str = Form(''),
    package_type: str = Form(''),
    package_info: str = Form(''),
    next: str = Form(''),
):
    return add_package(
        order_no=order_no,
        qty=qty,
        length_cm=length_cm,
        width_cm=width_cm,
        height_cm=height_cm,
        pallet=pallet,
        package_type=package_type,
        package_info=package_info,
        next=next,
    )


@router.post('/package/{pkg_id}/delete')
def delete_package(pkg_id: int, order_no: str = Form(''), next: str = Form('')):
    with _Session(_engine) as s:
        _delete_package_record(s, _Package, pkg_id)

    if next:
        return _redirect_notice(_safe_next_url(next, '/queue'), 'Bulto borrado correctamente')
    if order_no:
        return _redirect_notice(f'/order/{order_no}/edit', 'Bulto borrado correctamente')
    return _redirect_notice('/queue', 'Bulto borrado correctamente')


@router.post('/packages/{pkg_id}/delete')
def delete_package_alias(pkg_id: int, order_no: str = Form(''), next: str = Form('')):
    return delete_package(pkg_id=pkg_id, order_no=order_no, next=next)


@router.post('/package/{pkg_id}/update')
def update_package(
    pkg_id: int,
    order_no: str = Form(''),
    qty: str = Form('1'),
    length_cm: str = Form(''),
    width_cm: str = Form(''),
    height_cm: str = Form(''),
    pallet: str = Form(''),
    package_type: str = Form(''),
    package_info: str = Form(''),
    next: str = Form(''),
):
    with _Session(_engine) as s:
        p = _update_package_record(
            s,
            _Package,
            pkg_id,
            qty,
            length_cm,
            width_cm,
            height_cm,
            pallet,
            package_type,
            package_info,
            _to_qty,
            _to_int_or_none,
            _norm,
        )
        if not p:
            return PlainTextResponse('Package not found', status_code=404)

    target_order_no = (order_no or p.order_no or '').strip()
    if target_order_no:
        return _redirect_notice(f'/order/{target_order_no}/edit', 'Bulto actualizado correctamente')
    return _redirect_notice('/queue', 'Bulto actualizado correctamente')


@router.post('/packages/{pkg_id}/edit')
def update_package_alias(
    pkg_id: int,
    order_no: str = Form(''),
    qty: str = Form('1'),
    length_cm: str = Form(''),
    width_cm: str = Form(''),
    height_cm: str = Form(''),
    pallet: str = Form(''),
    package_type: str = Form(''),
    package_info: str = Form(''),
    next: str = Form(''),
):
    return update_package(
        pkg_id=pkg_id,
        order_no=order_no,
        qty=qty,
        length_cm=length_cm,
        width_cm=width_cm,
        height_cm=height_cm,
        pallet=pallet,
        package_type=package_type,
        package_info=package_info,
        next=next,
    )


@router.get('/api/settings/portes-email')
def get_portes_email_settings():
    from fastapi.responses import JSONResponse
    from app.package_helpers import load_portes_email_template
    return JSONResponse(load_portes_email_template(_engine))


@router.post('/api/settings/portes-email')
async def save_portes_email_settings(request: Request):
    from fastapi.responses import JSONResponse
    from app.package_helpers import save_portes_email_template
    data = await request.json()
    saved = save_portes_email_template(_engine, data if isinstance(data, dict) else {})
    return JSONResponse(saved)
