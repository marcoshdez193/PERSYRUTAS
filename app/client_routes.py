from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, PlainTextResponse

router = APIRouter()

_engine = None
_templates = None
_routing_service = None
_logger = None
_Client = None
_Order = None
_select = None
_or = None
_Session = None
_norm = None
_is_valid_postal_city = None
_redirect_notice = None
_safe_next_url = None
_build_geocode_query = None
_safe_client_orders_status = None
_client_orders_url = None
_orders_for_client = None
_sort_client_orders = None
_selected_client_orders = None
_clean_order_no_list = None
_parse_date_yyyy_mm_dd = None
_ensure_default_route_for_day = None
_get_routes_for_day = None
_ensure_default_route_for_day = None


def configure(**kwargs):
    bindings = {}
    for k, v in kwargs.items():
        name = k[:-1] if k.endswith('_') else k
        bindings[f'_{name}'] = v
    globals().update(bindings)


def _route_label(route, total_routes: int) -> str:
    name = _norm(getattr(route, 'name', None))
    if name:
        return name
    sort_index = int(getattr(route, 'sort_index', 1) or 1)
    if total_routes <= 1:
        return 'Ruta principal'
    return f'Ruta {sort_index}'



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
    req = request or Request({'type': 'http', 'method': 'GET', 'path': action, 'query_string': b'', 'headers': []})
    return None, _templates.TemplateResponse(
        req,
        'choose_route.html',
        {
            'request': req,
            'title': title,
            'subtitle': f'La fecha {ship_dt.strftime("%d/%m/%Y")} tiene varias rutas. Selecciona a cual quieres añadir el pedido.',
            'routes': [{'id': route.id, 'label': _route_label(route, len(routes))} for route in routes],
            'action': action,
            'hidden_fields': hidden_fields,
            'cancel_url': cancel_url,
            'now': datetime.now().strftime('%d/%m/%Y %H:%M'),
        },
    )
@router.get('/clients', response_class=HTMLResponse)
def clients(request: Request, q: Optional[str] = None, geo_result: Optional[str] = None):
    qn = _norm(q)
    with _Session(_engine) as s:
        stmt = _select(_Client).order_by(_Client.name.asc())
        if qn:
            like = f'%{qn}%'
            stmt = stmt.where(_or(_Client.name.ilike(like), _Client.client_no.ilike(like)))
        rows = s.execute(stmt).scalars().all()

    return _templates.TemplateResponse(
        request,
        'clients.html',
        {
            'request': request,
            'clients': rows,
            'q': qn,
            'geo_result': _norm(geo_result),
            'now': datetime.now().strftime('%d/%m/%Y %H:%M'),
        },
    )


@router.get('/clients/new', response_class=HTMLResponse)
def clients_new_page(request: Request):
    return _templates.TemplateResponse(
        request,
        'client_edit.html',
        {'request': request, 'c': None, 'is_new': True, 'now': datetime.now().strftime('%d/%m/%Y %H:%M')},
    )


@router.post('/clients/new')
def clients_new(
    name: str = Form(''),
    client_no: str = Form(''),
    phone: str = Form(''),
    address_line: str = Form(''),
    postal_city: str = Form(''),
    info_text: str = Form(''),
):
    name = _norm(name)
    address_line_clean = _norm(address_line)
    postal_city_clean = _norm(postal_city)
    if not name or not address_line_clean or not _is_valid_postal_city(postal_city_clean):
        return _redirect_notice('/clients/new', 'Nombre, direccion y CP / Ciudad son obligatorios', 'error')

    with _Session(_engine) as s:
        s.add(
            _Client(
                name=name,
                client_no=_norm(client_no) or None,
                phone=_norm(phone) or None,
                address_line=address_line_clean,
                postal_city=postal_city_clean,
                info_text=_norm(info_text) or None,
            )
        )
        s.commit()

    return _redirect_notice('/clients', f'Cliente {name} creado correctamente')


@router.get('/clients/{client_id}/edit', response_class=HTMLResponse)
def clients_edit_page(request: Request, client_id: int):
    with _Session(_engine) as s:
        c = s.get(_Client, client_id)
        if not c:
            return PlainTextResponse('Client not found', status_code=404)

    return _templates.TemplateResponse(
        request,
        'client_edit.html',
        {'request': request, 'c': c, 'is_new': False, 'now': datetime.now().strftime('%d/%m/%Y %H:%M')},
    )


@router.post('/clients/{client_id}/edit')
def clients_edit(
    client_id: int,
    name: str = Form(''),
    client_no: str = Form(''),
    phone: str = Form(''),
    address_line: str = Form(''),
    postal_city: str = Form(''),
    info_text: str = Form(''),
):
    name = _norm(name)
    address_line_clean = _norm(address_line)
    postal_city_clean = _norm(postal_city)
    if not name or not address_line_clean or not _is_valid_postal_city(postal_city_clean):
        return _redirect_notice(f'/clients/{client_id}/edit', 'Nombre, direccion y CP / Ciudad son obligatorios', 'error')

    with _Session(_engine) as s:
        c = s.get(_Client, client_id)
        if not c:
            return PlainTextResponse('Client not found', status_code=404)

        c.name = name
        c.client_no = _norm(client_no) or None
        c.phone = _norm(phone) or None
        c.address_line = address_line_clean
        c.postal_city = postal_city_clean
        c.info_text = _norm(info_text) or None
        s.commit()

    return _redirect_notice('/clients', f'Cliente {name} actualizado correctamente')


@router.post('/clients/{client_id}/geocode')
def clients_geocode_one(client_id: int, next: str = Form('')):
    fallback = '/clients'

    if not _routing_service:
        base = _safe_next_url(next, fallback)
        return _redirect_notice(base, 'Routing no disponible', 'error')

    with _Session(_engine) as s:
        c = s.get(_Client, client_id)
        if not c:
            return PlainTextResponse('Client not found', status_code=404)

        q = _build_geocode_query(c.address_line, c.postal_city)
        if not q:
            base = _safe_next_url(next, fallback)
            return _redirect_notice(base, f'Cliente {c.name}: sin direccion valida', 'error')

        try:
            lon, lat = _routing_service.geocode_address(q)
            c.geo_lon = float(lon)
            c.geo_lat = float(lat)
            c.geo_query = q
            s.commit()
            msg_txt = f'Cliente {c.name}: geolocalizado'
            level = 'success'
        except Exception as exc:
            _logger.warning('Geolocalizacion cliente fallida id=%s nombre=%s query=%s error=%s', c.id, c.name, q, repr(exc))
            msg_txt = f'Cliente {c.name}: error de geolocalizacion'
            level = 'error'

    base = _safe_next_url(next, fallback)
    return _redirect_notice(base, msg_txt, level)


@router.post('/clients/add')
def clients_add(
    name: str = Form(''),
    client_no: str = Form(''),
    phone: str = Form(''),
    address_line: str = Form(''),
    postal_city: str = Form(''),
    info_text: str = Form(''),
):
    name = _norm(name)
    address_line_clean = _norm(address_line)
    postal_city_clean = _norm(postal_city)
    if not name or not address_line_clean or not _is_valid_postal_city(postal_city_clean):
        return _redirect_notice('/clients', 'Nombre, direccion y CP / Ciudad son obligatorios', 'error')

    with _Session(_engine) as s:
        s.add(
            _Client(
                name=name,
                client_no=_norm(client_no) or None,
                phone=_norm(phone) or None,
                address_line=address_line_clean,
                postal_city=postal_city_clean,
                info_text=_norm(info_text) or None,
            )
        )
        s.commit()

    return _redirect_notice('/clients', f'Cliente {name} creado correctamente')


@router.get('/api/clients/search')
def api_clients_search(q: str = ''):
    qn = _norm(q)
    if len(qn) < 2:
        return []

    with _Session(_engine) as s:
        like = f'%{qn}%'
        rows = (
            s.execute(
                _select(_Client)
                .where(_or(_Client.name.ilike(like), _Client.client_no.ilike(like)))
                .order_by(_Client.name.asc())
                .limit(10)
            )
            .scalars()
            .all()
        )

    out = []
    for c in rows:
        cno = _norm(c.client_no)
        out.append(
            {
                'id': c.id,
                'name': c.name,
                'client_no': cno or None,
                'client_code': (cno[-3:] if len(cno) >= 3 else cno),
                'phone': c.phone,
                'address_line': c.address_line,
                'postal_city': c.postal_city,
                'address_raw': _norm(f'{c.address_line or ""} {c.postal_city or ""}') or None,
            }
        )
    return out


@router.get('/clients/{client_id}/orders', response_class=HTMLResponse)
def client_orders_page(request: Request, client_id: int, status: Optional[str] = None):
    status_filter = _safe_client_orders_status(status)

    with _Session(_engine) as s:
        client = s.get(_Client, client_id)
        if not client:
            return PlainTextResponse('Client not found', status_code=404)
        orders_all = _sort_client_orders(_orders_for_client(s, _Order, client))

    status_counts = {
        'all': len(orders_all),
        'pending': sum(1 for o in orders_all if o.status_code == 'pending'),
        'scheduled': sum(1 for o in orders_all if o.status_code == 'scheduled'),
        'delivered': sum(1 for o in orders_all if o.status_code == 'delivered'),
    }

    if status_filter == 'all':
        orders = orders_all
    else:
        orders = [o for o in orders_all if o.status_code == status_filter]

    address_text = _norm(f'{_norm(client.address_line)} {_norm(client.postal_city)}')
    view_url = _client_orders_url(client_id, status_filter)

    return _templates.TemplateResponse(
        request,
        'client_orders.html',
        {
            'request': request,
            'client': client,
            'orders': orders,
            'orders_total': len(orders_all),
            'status_counts': status_counts,
            'current_status': status_filter,
            'address_text': address_text,
            'view_url': view_url,
            'now': datetime.now().strftime('%d/%m/%Y %H:%M'),
        },
    )


@router.post('/clients/{client_id}/orders/ship-date-bulk')
async def client_orders_ship_date_bulk(client_id: int, request: Request, status: Optional[str] = None):
    form = await request.form()
    order_nos = _clean_order_no_list(form.getlist('order_no'))
    ship_dt = _parse_date_yyyy_mm_dd(form.get('ship_date'))
    target_route_id = _norm(form.get('target_route_id'))
    redirect_url = _client_orders_url(client_id, status)
    if not order_nos or ship_dt is None:
        return _redirect_notice(redirect_url, 'Selecciona pedidos y una fecha de envio valida', 'error')

    with _Session(_engine) as s:
        client = s.get(_Client, client_id)
        if not client:
            return PlainTextResponse('Client not found', status_code=404)
        orders = _selected_client_orders(s, _Order, client, order_nos)
        agency_free_orders = [o for o in orders if not bool(getattr(o, 'is_agency', False))]

        route = None
        if agency_free_orders:
            route, choose_response = _choose_route_response(
                ship_dt,
                target_route_id,
                f'/clients/{client_id}/orders/ship-date-bulk',
                [('order_no', order_no) for order_no in order_nos] + [('ship_date', ship_dt.date().isoformat())],
                'Selecciona la ruta destino',
                redirect_url,
                request=request,
            )
            if choose_response is not None:
                return choose_response

        for o in orders:
            o.ship_date = ship_dt
            o.route_id = (None if bool(getattr(o, 'is_agency', False)) else (route.id if route is not None else None))
        s.commit()

    return _redirect_notice(redirect_url, f'Fecha de envio actualizada en {len(orders)} pedidos')


@router.post('/clients/{client_id}/orders/delivery-date-bulk')
async def client_orders_delivery_date_bulk(client_id: int, request: Request, status: Optional[str] = None):
    form = await request.form()
    order_nos = _clean_order_no_list(form.getlist('order_no'))
    delivery_dt = _parse_date_yyyy_mm_dd(form.get('delivery_date'))
    redirect_url = _client_orders_url(client_id, status)
    if not order_nos or delivery_dt is None:
        return _redirect_notice(redirect_url, 'Selecciona pedidos y una fecha de entrega valida', 'error')

    with _Session(_engine) as s:
        client = s.get(_Client, client_id)
        if not client:
            return PlainTextResponse('Client not found', status_code=404)
        orders = _selected_client_orders(s, _Order, client, order_nos)
        for o in orders:
            o.delivery_date = delivery_dt
        s.commit()

    return _redirect_notice(redirect_url, f'Fecha de entrega actualizada en {len(orders)} pedidos')


@router.post('/clients/{client_id}/orders/undeliver-bulk')
async def client_orders_undeliver_bulk(client_id: int, request: Request, status: Optional[str] = None):
    form = await request.form()
    order_nos = _clean_order_no_list(form.getlist('order_no'))
    redirect_url = _client_orders_url(client_id, status)
    if not order_nos:
        return _redirect_notice(redirect_url, 'Selecciona al menos un pedido', 'error')

    with _Session(_engine) as s:
        client = s.get(_Client, client_id)
        if not client:
            return PlainTextResponse('Client not found', status_code=404)
        orders = _selected_client_orders(s, _Order, client, order_nos)
        for o in orders:
            o.delivery_date = None
        s.commit()

    return _redirect_notice(redirect_url, f'Entrega quitada en {len(orders)} pedidos')


@router.post('/clients/{client_id}/delete')
def clients_delete(client_id: int):
    with _Session(_engine) as s:
        c = s.get(_Client, client_id)
        if c:
            s.delete(c)
            s.commit()
    return _redirect_notice('/clients', 'Cliente borrado correctamente')
