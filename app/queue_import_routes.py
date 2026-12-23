from __future__ import annotations

from datetime import datetime
import re

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

router = APIRouter()

_engine = None
_templates = None
_Order = None
_Package = None
_Client = None
_Holiday = None
_Session = None
_select = None
_norm = None
_redirect_notice = None
_parse_date_yyyy_mm_dd = None
_ensure_default_route_for_day = None
_clean_order_no_list = None
_has_warning = None
_get_routes_for_day = None
_pdf_processed = None
_pdf_inbox = None
_pdf_error = None
_order_no_from_filename = None
_parse_order_from_pdf = None
_find_client_by_code_or_name = None
_copy_client_geo_to_order = None
_logger = None
_shutil = None


def configure(**kwargs):
    bindings = {}
    for k, v in kwargs.items():
        name = k[:-1] if k.endswith('_') else k
        bindings[f'_{name}'] = v
    globals().update(bindings)
def inbox_count() -> int:
    try:
        return sum(1 for _ in _pdf_inbox.glob('*.pdf'))
    except Exception:
        return 0


def _holiday_notice_text(ship_dt) -> str | None:
    if not ship_dt or not _Holiday:
        return None
    day_iso = ship_dt.date().isoformat()
    with _Session(_engine) as s:
        if s.get(_Holiday, day_iso):
            return f'Atencion: la fecha {ship_dt.strftime("%d/%m/%Y")} esta marcada como festiva para clientes'
    return None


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
    response = _templates.TemplateResponse(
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
    return None, response


def _order_has_price(order) -> bool:
    raw = _norm(getattr(order, 'amount_ht', None))
    cleaned = re.sub(r'[^0-9,.-]', '', raw)
    if ',' in cleaned:
        cleaned = cleaned.replace('.', '').replace(',', '.')
    try:
        return float(cleaned) > 0
    except Exception:
        return False


@router.get('/queue', response_class=HTMLResponse)
def queue(request: Request, view: str = 'dates'):
    price_view = view == 'prices'
    with _Session(_engine) as s:
        dates_rows = s.execute(_select(_Order).where(_Order.ship_date == None).order_by(_Order.order_no.asc())).scalars().all()
        dates_count = len(dates_rows)
        if price_view:
            all_orders = s.execute(_select(_Order).order_by(_Order.ship_date.desc(), _Order.order_no.asc())).scalars().all()
            rows = [order for order in all_orders if not _order_has_price(order)]
            prices_count = len(rows)
        else:
            rows = dates_rows
            all_amounts = s.execute(_select(_Order.amount_ht)).scalars().all()
            prices_count = sum(1 for amt in all_amounts if not _order_has_price(type('_O', (), {'amount_ht': amt})()))

    pdf_links: dict[str, str] = {}
    try:
        for pdf in _pdf_processed.glob('*.pdf'):
            ono = _order_no_from_filename(pdf)
            if ono:
                pdf_links[ono] = pdf.name
    except Exception:
        pdf_links = {}

    return _templates.TemplateResponse(
        request,
        'queue.html',
        {'request': request, 'orders': rows, 'queue_view': ('prices' if price_view else 'dates'), 'dates_count': dates_count, 'prices_count': prices_count, 'has_warning': _has_warning, 'pdf_links': pdf_links, 'now': datetime.now().strftime('%d/%m/%Y %H:%M')},
    )


@router.post('/queue/assign-date')
def queue_assign_date(order_no: str = Form(...), ship_date: str = Form(...), target_route_id: str = Form('')):
    order_no = _norm(order_no)
    ship_dt = _parse_date_yyyy_mm_dd(ship_date)
    if not order_no or ship_dt is None:
        return _redirect_notice('/queue', 'Fecha de ruta invalida', 'error')

    with _Session(_engine) as s:
        o = s.get(_Order, order_no)
        if not o:
            return _redirect_notice('/queue', 'Pedido no encontrado', 'error')

        route = None
        if not bool(getattr(o, 'is_agency', False)):
            route, choose_response = _choose_route_response(
                ship_dt,
                target_route_id,
                '/queue/assign-date',
                [('order_no', order_no), ('ship_date', ship_date)],
                'Selecciona la ruta destino',
                '/queue',
            )
            if choose_response is not None:
                return choose_response

        o.ship_date = ship_dt
        o.needs_fechar = False
        o.route_id = (None if bool(getattr(o, 'is_agency', False)) else (route.id if route is not None else None))
        s.commit()

    holiday_notice = _holiday_notice_text(ship_dt)
    if holiday_notice:
        return _redirect_notice('/queue', f"Pedido {order_no} asignado a {ship_dt.strftime('%d/%m/%Y')}. {holiday_notice}", 'info')
    return _redirect_notice('/queue', f"Pedido {order_no} asignado a {ship_dt.strftime('%d/%m/%Y')}")


@router.post('/queue/assign-date-bulk')
async def queue_assign_date_bulk(request: Request):
    form = await request.form()
    order_nos = _clean_order_no_list(form.getlist('order_no'))
    ship_dt = _parse_date_yyyy_mm_dd(form.get('ship_date'))
    target_route_id = _norm(form.get('target_route_id'))
    if not order_nos or ship_dt is None:
        return _redirect_notice('/queue', 'Selecciona pedidos y una fecha valida', 'error')

    with _Session(_engine) as s:
        orders = s.execute(_select(_Order).where(_Order.order_no.in_(order_nos))).scalars().all()
        agency_free_orders = [o for o in orders if not bool(getattr(o, 'is_agency', False))]

        route = None
        if agency_free_orders:
            route, choose_response = _choose_route_response(
                ship_dt,
                target_route_id,
                '/queue/assign-date-bulk',
                [('order_no', order_no) for order_no in order_nos] + [('ship_date', ship_dt.date().isoformat())],
                'Selecciona la ruta destino',
                '/queue',
                request=request,
            )
            if choose_response is not None:
                return choose_response

        for o in orders:
            o.ship_date = ship_dt
            o.needs_fechar = False
            o.route_id = (None if bool(getattr(o, 'is_agency', False)) else (route.id if route is not None else None))
        s.commit()

    holiday_notice = _holiday_notice_text(ship_dt)
    if holiday_notice:
        return _redirect_notice('/queue', f"{len(orders)} pedidos asignados a {ship_dt.strftime('%d/%m/%Y')}. {holiday_notice}", 'info')
    return _redirect_notice('/queue', f"{len(orders)} pedidos asignados a {ship_dt.strftime('%d/%m/%Y')}")


@router.get('/import', response_class=HTMLResponse)
def import_page(request: Request):
    return _templates.TemplateResponse(
        request,
        'import.html',
        {
            'request': request,
            'inbox_count': inbox_count(),
            'now': datetime.now().strftime('%d/%m/%Y %H:%M'),
        },
    )


def process_inbox_pdfs() -> dict[str, object]:
    imported_count = 0
    skipped_count = 0
    error_count = 0
    imported_orders: list[str] = []
    skipped_orders: list[str] = []
    error_files: list[str] = []

    for pdf in _pdf_inbox.glob('*.pdf'):
        try:
            data = _parse_order_from_pdf(pdf)
            order_no = data.get('order_no')
            if not order_no:
                raise ValueError('No order number')

            with _Session(_engine) as s:
                existing = s.get(_Order, order_no)
                if existing:
                    _shutil.move(str(pdf), str(_pdf_processed / pdf.name))
                    skipped_count += 1
                    skipped_orders.append(order_no)
                    continue

                parsed_client_no = _norm(data.get('client_code')) or None
                parsed_client_name = _norm(data.get('client_name')) or None
                parsed_phone = _norm(data.get('phone')) or None
                parsed_address_line = _norm(data.get('address_line')) or None
                parsed_postal_city = _norm(data.get('postal_city')) or None

                client = _find_client_by_code_or_name(s, _Client, parsed_client_no, parsed_client_name)
                if not client and parsed_client_name:
                    client = _Client(
                        name=parsed_client_name,
                        client_no=parsed_client_no,
                        phone=parsed_phone,
                        address_line=parsed_address_line,
                        postal_city=parsed_postal_city,
                        geo_lon=None,
                        geo_lat=None,
                        geo_query=None,
                    )
                    s.add(client)
                elif client:
                    # El codigo es la referencia estable. Algunos PDFs (p. ej.
                    # ISO2000) arrastran el nombre de UNIVERS aunque el codigo sea correcto.
                    if parsed_client_no and _norm(client.client_no) == parsed_client_no:
                        parsed_client_name = _norm(client.name) or parsed_client_name
                    if parsed_client_no and not _norm(client.client_no):
                        client.client_no = parsed_client_no
                    if parsed_phone and not _norm(client.phone):
                        client.phone = parsed_phone
                    if parsed_address_line and not _norm(client.address_line):
                        client.address_line = parsed_address_line
                    if parsed_postal_city and not _norm(client.postal_city):
                        client.postal_city = parsed_postal_city

                o = _Order(
                    order_no=order_no,
                    ship_date=None,
                    reference=_norm(data.get('reference')) or None,
                    source='pdf',
                    client_code=parsed_client_no,
                    client_name=parsed_client_name,
                    phone=parsed_phone,
                    address_line=parsed_address_line,
                    postal_city=parsed_postal_city,
                    amount_ht=_norm(data.get('amount_ht')) or None,
                    transport_fee=_norm(data.get('transport_fee')) or None,
                    portes_pagados=bool((lambda v: v is not None and v > 0)(__import__('app.package_helpers', fromlist=['parse_money_eur']).parse_money_eur(_norm(data.get('transport_fee'))))),
                    geo_lon=None,
                    geo_lat=None,
                    geo_query=None,
                )

                if client:
                    _copy_client_geo_to_order(o, client)

                s.add(o)

                total_qte = data.get('total_qte')
                try:
                    total_qte_int = int(total_qte) if total_qte is not None else 0
                except Exception:
                    total_qte_int = 0

                if total_qte_int > 0:
                    s.add_all(
                        [
                            _Package(
                                order_no=order_no,
                                qty=1,
                                length_cm=None,
                                width_cm=None,
                                height_cm=None,
                                pallet=None,
                                package_type=None,
                                package_info=None,
                            )
                            for _ in range(total_qte_int)
                        ]
                    )

                s.commit()

            _shutil.move(str(pdf), str(_pdf_processed / pdf.name))
            imported_count += 1
            imported_orders.append(order_no)
        except Exception as exc:
            error_count += 1
            error_files.append(pdf.name)
            _logger.exception('Error importando PDF %s', pdf.name, exc_info=exc)
            try:
                _shutil.move(str(pdf), str(_pdf_error / pdf.name))
            except Exception as move_exc:
                _logger.exception('No se pudo mover PDF %s a la carpeta de error', pdf.name, exc_info=move_exc)

    parts = []
    if imported_count:
        parts.append(f'{imported_count} importados')
    if skipped_count:
        parts.append(f'{skipped_count} ya existian')
    if error_count:
        parts.append(f'{error_count} con error (revisa pdf_error)')
    summary = ('Importacion completada: ' + ', '.join(parts)) if parts else 'No habia PDFs para importar'
    notice_type = 'error' if error_count and not imported_count else ('info' if not parts else 'success')

    return {
        'imported_count': imported_count,
        'skipped_count': skipped_count,
        'error_count': error_count,
        'imported_orders': imported_orders,
        'skipped_orders': skipped_orders,
        'error_files': error_files,
        'summary': summary,
        'notice_type': notice_type,
    }


@router.post('/import')
def import_pdfs():
    result = process_inbox_pdfs()
    return _redirect_notice('/queue', str(result['summary']), str(result['notice_type']))
