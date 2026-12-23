from __future__ import annotations

import re
from datetime import datetime
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse

router = APIRouter()

_engine = None
_templates = None
_Order = None
_Package = None
_Holiday = None
_Route = None
_Client = None
_Session = None
_select = None
_func = None
_norm = None
_safe_month = None
_get_route_by_id = None
_get_first_route_for_day = None
_get_routes_for_day = None
_create_route_for_day = None
_ensure_default_route_for_day = None
_get_route_positions = None
_get_route_stop_details = None
_get_route_meta = None
_has_warning = None
_order_weight_warning = None
_estimate_package_weight_kg = None
_estimate_package_weight_kg_relaxed = None
_build_geocode_query = None
_find_client_by_code_or_name = None
_copy_client_geo_to_order = None
_round_up_minutes = None
_fmt_duration_minutes = None
_fmt_kg = None
_logger = None
_routing_service = None
_load_route_orders_and_packages = None
_build_route_segments_for_sheet = None
_build_route_sheet_rows = None
_columns_for_sheet = None
_build_visible_stop_numbers = None
_route_stop_key = None
_delete_empty_route = None


def configure(**kwargs):
    bindings = {}
    for k, v in kwargs.items():
        name = k[:-1] if k.endswith('_') else k
        bindings[f'_{name}'] = v
    globals().update(bindings)



def _fmt_hhmm(total_minutes) -> str:
    try:
        mins = int(total_minutes)
    except Exception:
        return '-'
    if mins < 0:
        mins = 0
    return f"{mins // 60:02d}:{mins % 60:02d}"



def _route_label(route, total_routes_for_day: int) -> str:
    name = _norm(getattr(route, 'name', None))
    if name:
        return name
    sort_index = int(getattr(route, 'sort_index', 1) or 1)
    if total_routes_for_day <= 1:
        return 'Ver ruta del dia'
    return f'Ruta {sort_index}'



def _route_url(route_id: int, month: Optional[str] = None) -> str:
    month_ok = _safe_month(month)
    base = f'/routes/{route_id}'
    if month_ok:
        return f'{base}?month={month_ok}'
    return base



def _resolve_route_or_redirect(day: str, month: Optional[str] = None):
    route = _get_first_route_for_day(day) if _get_first_route_for_day else None
    if route is None:
        route = _ensure_default_route_for_day(day) if _ensure_default_route_for_day else None
    if route is None:
        return None
    return RedirectResponse(url=_route_url(route.id, month), status_code=303)


def route_day_legacy(request: Request, day: str, month: Optional[str] = None):
    route = _get_first_route_for_day(day) if _get_first_route_for_day else None
    if route is None:
        route = _ensure_default_route_for_day(day) if _ensure_default_route_for_day else None
    if route is None:
        return PlainTextResponse('Not found', status_code=404)
    return route_day(request=request, route_id=route.id, month=month)


@router.get('/route/{day}', response_class=HTMLResponse)
def route_day_alias(request: Request, day: str, month: Optional[str] = None):
    try:
        datetime.strptime(day, '%Y-%m-%d').date()
    except Exception:
        return PlainTextResponse('Bad date', status_code=400)
    response = _resolve_route_or_redirect(day, month)
    if response is None:
        return PlainTextResponse('Not found', status_code=404)
    return response


@router.get('/routes/{route_id}', response_class=HTMLResponse)
def route_day(request: Request, route_id: int, month: Optional[str] = None):
    route = _get_route_by_id(route_id) if _get_route_by_id else None
    if route is None:
        return PlainTextResponse('Not found', status_code=404)

    day = route.day
    try:
        d = datetime.strptime(day, '%Y-%m-%d').date()
    except Exception:
        return PlainTextResponse('Bad date', status_code=400)

    month = _safe_month(month)
    if not month:
        month = f'{d.year:04d}-{d.month:02d}'

    saved_stop_details = _get_route_stop_details(route_id) if _get_route_stop_details else {}
    route_meta = _get_route_meta(route_id) if _get_route_meta else {'return_to_base_km': None, 'route_cost': None, 'route_agency': None, 'route_name': None, 'is_contracted': False}
    saved_pos = {order_no: int(data.get('position') or 0) for order_no, data in saved_stop_details.items()}

    with _Session(_engine) as s:
        is_holiday = s.get(_Holiday, day) is not None
        orders = s.execute(_select(_Order).where(_Order.route_id == route_id)).scalars().all()
        for order in orders:
            client_match = _find_client_by_code_or_name(s, _Client, order.client_code, order.client_name)
            setattr(order, 'client_info_text', _norm(getattr(client_match, 'info_text', None)) or '')

        same_day_routes = _get_routes_for_day(day) if _get_routes_for_day else [route]

        def _sort_key(order):
            if order.order_no in saved_pos:
                return (0, int(saved_pos[order.order_no]))
            return (1, order.order_no)

        orders.sort(key=_sort_key)
        order_nos = [order.order_no for order in orders]

        pkgs_by_order: dict[str, list] = {}
        pkg_count_map: dict[str, int] = {}
        total_packages = 0
        total_weight = 0.0
        total_weight_ok = True

        if order_nos:
            pkgs = s.execute(_select(_Package).where(_Package.order_no.in_(order_nos)).order_by(_Package.id.asc())).scalars().all()
            for p in pkgs:
                pkgs_by_order.setdefault(p.order_no, []).append(p)
                pkg_count_map[p.order_no] = pkg_count_map.get(p.order_no, 0) + int(p.qty or 0)
                unit = _estimate_package_weight_kg(p.length_cm, p.width_cm, p.height_cm, p.package_type)
                if unit is None:
                    total_weight_ok = False
                else:
                    total_weight += float(unit) * float(p.qty or 0)
            total_packages = sum(pkg_count_map.values())

    for order in orders:
        setattr(order, 'bultos', pkg_count_map.get(order.order_no, 0))
        setattr(order, 'has_long_package', any((pkg.length_cm or 0) >= 450 for pkg in pkgs_by_order.get(order.order_no, [])))

    warnings_orders = set()
    warning_details_by_order: dict[str, list[str]] = {}
    for order in orders:
        details: list[str] = []
        if _has_warning(order):
            details.append('Referencia vacia')
        if _norm(order.info_text):
            details.append(f'Info pedido: {_norm(order.info_text)}')
        if _norm(getattr(order, 'client_info_text', '')):
            details.append(f'Info cliente: {_norm(getattr(order, "client_info_text", ""))}')
        pkgs = pkgs_by_order.get(order.order_no, [])
        if pkgs and _order_weight_warning(pkgs):
            details.append('Peso estimado incompleto')
        from app.package_helpers import order_needs_portes_alert

        portes_alert = order_needs_portes_alert(order)
        setattr(order, 'portes_alert', portes_alert)
        if portes_alert:
            details.append('Falta marcar Portes Pagados (suplemento 50 €)')
        if details:
            warnings_orders.add(order.order_no)
            warning_details_by_order[order.order_no] = details

    warnings = len(warnings_orders)
    visible_stop_numbers = _build_visible_stop_numbers(orders, _norm) if _build_visible_stop_numbers else {o.order_no: idx for idx, o in enumerate(orders, start=1)}
    for order in orders:
        setattr(order, 'route_stop_key', _route_stop_key(order, _norm) if _route_stop_key else order.order_no)

    positions = list(range(1, len(orders) + 1))
    current_positions: dict[str, int] = {}
    current_route_days: dict[str, str] = {}
    current_route_times: dict[str, str] = {}
    current_route_kms: dict[str, str] = {}
    current_route_segment_times: dict[str, str] = {}
    current_alb_ready: dict[str, bool] = {}
    current_contacted: dict[str, bool] = {}
    for idx, order in enumerate(orders, start=1):
        meta = saved_stop_details.get(order.order_no) or {}
        current_positions[order.order_no] = int(meta.get('position') or saved_pos.get(order.order_no, idx) or idx)
        current_route_days[order.order_no] = _norm(meta.get('route_day_code'))
        current_route_times[order.order_no] = _norm(meta.get('route_time'))
        current_route_kms[order.order_no] = '' if meta.get('route_km') is None else str(meta.get('route_km'))
        current_route_segment_times[order.order_no] = _norm(meta.get('route_segment_time'))
        current_alb_ready[order.order_no] = bool(meta.get('alb_ready'))
        current_contacted[order.order_no] = bool(meta.get('contacted'))

    return_to_base_km = route_meta.get('return_to_base_km') if route_meta else None
    route_cost = route_meta.get('route_cost') if route_meta else None
    route_agency = route_meta.get('route_agency') if route_meta else None
    route_driver = route_meta.get('route_driver') if route_meta else None
    total_route_kms = sum(int(v) for v in current_route_kms.values() if str(v or '').strip().isdigit())
    if return_to_base_km is not None:
        total_route_kms += int(return_to_base_km)

    same_day_route_options = [
        {
            'id': item.id,
            'label': _route_label(item, len(same_day_routes)),
            'current': item.id == route.id,
        }
        for item in same_day_routes
    ]

    return _templates.TemplateResponse(
        request,
        'route_day.html',
        {
            'request': request,
            'route_id': route.id,
            'date': day,
            'month': month,
            'orders': orders,
            'total': len(orders),
            'packages': total_packages,
            'warnings': warnings,
            'warnings_orders': warnings_orders,
            'warning_details_by_order': warning_details_by_order,
            'has_warning': _has_warning,
            'route_weight': (_fmt_kg(total_weight) if total_weight_ok else '-'),
            'route_weight_warning': (not total_weight_ok),
            'is_holiday': is_holiday,
            'positions': positions,
            'current_positions': current_positions,
            'current_stop_numbers': visible_stop_numbers,
            'current_route_days': current_route_days,
            'current_route_times': current_route_times,
            'current_route_kms': current_route_kms,
            'current_route_segment_times': current_route_segment_times,
            'current_alb_ready': current_alb_ready,
            'current_contacted': current_contacted,
            'route_name': (_norm(route_meta.get('route_name')) if route_meta else ''),
            'route_is_contracted': bool(route_meta.get('is_contracted')) if route_meta else False,
            'return_to_base_km': ('' if return_to_base_km is None else str(return_to_base_km)),
            'route_cost': ('' if route_cost is None else str(route_cost)),
            'route_agency': (_norm(route_agency) if route_agency else ''),
            'route_driver': (_norm(route_driver) if route_driver else ''),
            'total_route_kms': total_route_kms,
            'pkgs_by_order': pkgs_by_order,
            'same_day_routes': same_day_route_options,
            'route_label': _route_label(route, len(same_day_routes)),
            'can_delete_route': (len(orders) == 0),
            'now': datetime.now().strftime('%d/%m/%Y %H:%M'),
        },
    )


@router.post('/routes/{route_id}/delete')
def delete_route(route_id: int, month: Optional[str] = None):
    route = _get_route_by_id(route_id) if _get_route_by_id else None
    if route is None:
        return PlainTextResponse('Not found', status_code=404)

    month_ok = _safe_month(month) or route.day[:7]
    current_url = _route_url(route_id, month_ok)
    result = _delete_empty_route(route_id) if _delete_empty_route else {'deleted': False, 'reason': 'unsupported', 'day': route.day, 'remaining_route_id': route_id}

    if not result.get('deleted'):
        reason = result.get('reason')
        if reason == 'not_empty':
            return RedirectResponse(url=f"{current_url}{'&' if '?' in current_url else '?'}notice=Solo+se+pueden+borrar+rutas+vacias&notice_type=error", status_code=303)
        return PlainTextResponse('Not found', status_code=404)

    remaining_route_id = result.get('remaining_route_id')
    if remaining_route_id:
        target_url = _route_url(int(remaining_route_id), month_ok)
    else:
        target_url = f'/planner?month={month_ok}'
    sep = '&' if '?' in target_url else '?'
    return RedirectResponse(url=f"{target_url}{sep}notice=Ruta+borrada+correctamente", status_code=303)



@router.get('/route/{day}/destinos', response_class=PlainTextResponse)
def route_day_destinations_alias(day: str):
    response = _resolve_route_or_redirect(day)
    if response is None:
        return PlainTextResponse('No hay destinos para esta ruta.', media_type='text/plain; charset=utf-8')
    route_id = int(response.headers['location'].split('/routes/')[1].split('?')[0])
    return route_day_destinations(route_id)


@router.get('/routes/{route_id}/destinos', response_class=PlainTextResponse)
def route_day_destinations(route_id: int):
    route = _get_route_by_id(route_id) if _get_route_by_id else None
    if route is None:
        return PlainTextResponse('Bad route', status_code=404)

    saved_pos = _get_route_positions(route_id)

    with _Session(_engine) as s:
        orders = s.execute(_select(_Order).where(_Order.route_id == route_id)).scalars().all()

    def _sort_key(order):
        if order.order_no in saved_pos:
            return (0, int(saved_pos[order.order_no]))
        return (1, order.order_no)

    orders.sort(key=_sort_key)

    lines: list[str] = []
    for order in orders:
        address = _norm(order.address_line)
        postal_city = _norm(order.postal_city)

        cp_city = ''
        if postal_city:
            match = re.match(r'^\s*(\d{4,5}|[A-Z]{1,3}-?\d{2,5})\s*[-,]?\s*(.+)\s*$', postal_city, flags=re.IGNORECASE)
            if match:
                cp = _norm(match.group(1))
                city = _norm(match.group(2))
                cp_city = _norm(f'{cp} {city}')
            else:
                cp_city = postal_city

        line_parts = [p for p in [address, cp_city] if p]
        if line_parts:
            lines.append(', '.join(line_parts))

    if not lines:
        return PlainTextResponse('No hay destinos para esta ruta.', media_type='text/plain; charset=utf-8')

    return PlainTextResponse('\n'.join(lines), media_type='text/plain; charset=utf-8')


@router.get('/routes/{route_id}/maps')
def route_day_maps(route_id: int):
    response = route_day_destinations(route_id)
    if response.status_code != 200:
        return response
    raw_lines = [line.strip() for line in response.body.decode('utf-8').splitlines() if line.strip()]
    if not raw_lines or raw_lines == ['No hay destinos para esta ruta.']:
        return PlainTextResponse('No hay destinos para esta ruta.', status_code=404)
    lines = list(dict.fromkeys(raw_lines))
    base_address = 'Calle la Forja 1, Fuenlabrada'
    params = f'origin={quote(base_address)}&destination={quote(base_address)}&travelmode=driving&waypoints=' + quote('|'.join(lines))
    return RedirectResponse(f'https://www.google.com/maps/dir/?api=1&{params}', status_code=307)


@router.get('/routes/{route_id}/driver-sheet', response_class=HTMLResponse)
def route_driver_sheet(request: Request, route_id: int, sheet_type: str = 'carga'):
    sheet_type = _norm(sheet_type).lower() or 'carga'
    if sheet_type not in ('carga', 'seguimiento', 'contabilidad', 'taller'):
        sheet_type = 'carga'

    route = _get_route_by_id(route_id) if _get_route_by_id else None
    if route is None:
        return PlainTextResponse('Bad route', status_code=404)

    day = route.day
    try:
        d = datetime.strptime(day, '%Y-%m-%d').date()
    except Exception:
        return PlainTextResponse('Bad date', status_code=400)

    saved_stop_details = _get_route_stop_details(route_id) if _get_route_stop_details else {}
    saved_pos = {order_no: int(data.get('position') or 0) for order_no, data in saved_stop_details.items()}

    with _Session(_engine) as s:
        orders, pkgs_by_order = _load_route_orders_and_packages(
            s,
            _Order,
            _Package,
            _select,
            route_id,
            saved_pos,
        )

    seg_by_order_no = {}
    if sheet_type != 'seguimiento':
        seg_by_order_no = _build_route_segments_for_sheet(
            _engine,
            _Session,
            _routing_service,
            _Order,
            _Client,
            _select,
            sheet_type,
            orders,
            day,
            _build_geocode_query,
            _find_client_by_code_or_name,
            _copy_client_geo_to_order,
            _round_up_minutes,
            _fmt_duration_minutes,
            _norm,
            _logger,
        )

    rows, total_packages, total_weight = _build_route_sheet_rows(
        orders,
        pkgs_by_order,
        saved_pos,
        seg_by_order_no,
        saved_stop_details,
        _norm,
        _estimate_package_weight_kg_relaxed,
    )

    route_meta = _get_route_meta(route_id) if _get_route_meta else {'return_to_base_km': None}
    total_route_kms = sum(int(data.get('route_km')) for data in saved_stop_details.values() if data.get('route_km') is not None)
    return_to_base_km = route_meta.get('return_to_base_km') if route_meta else None
    if return_to_base_km is not None:
        total_route_kms += int(return_to_base_km)

    return _templates.TemplateResponse(
        request,
        'route_driver_sheet.html',
        {
            'request': request,
            'date': d.strftime('%Y-%m-%d'),
            'sheet_type': sheet_type,
            'sheet_name': sheet_type.upper(),
            'route_name': (_norm(getattr(route, 'name', None)) or ''),
            'columns': _columns_for_sheet(sheet_type),
            'rows': rows,
            'total_orders': len(orders),
            'total_packages': total_packages,
            'estimated_weight': _fmt_kg(total_weight),
            'total_route_kms': total_route_kms,
        },
    )


def route_driver_sheet_alias(request: Request, day: str, sheet_type: str = 'carga'):
    response = _resolve_route_or_redirect(day)
    if response is None:
        return PlainTextResponse('Bad date', status_code=400)
    route_id = int(response.headers['location'].split('/routes/')[1].split('?')[0])
    return route_driver_sheet(request=request, route_id=route_id, sheet_type=sheet_type)


@router.get('/route/{day}/carga', response_class=HTMLResponse)
def route_carga_sheet_alias(request: Request, day: str):
    return route_driver_sheet_alias(request=request, day=day, sheet_type='carga')


@router.get('/route/{day}/seguimiento', response_class=HTMLResponse)
def route_seguimiento_sheet_alias(request: Request, day: str):
    return route_driver_sheet_alias(request=request, day=day, sheet_type='seguimiento')


@router.get('/route/{day}/contabilidad', response_class=HTMLResponse)
def route_contabilidad_sheet_alias(request: Request, day: str):
    return route_driver_sheet_alias(request=request, day=day, sheet_type='contabilidad')


@router.get('/route/{day}/taller', response_class=HTMLResponse)
def route_taller_sheet_alias(request: Request, day: str):
    return route_driver_sheet_alias(request=request, day=day, sheet_type='taller')


@router.get('/routes/{route_id}/carga', response_class=HTMLResponse)
def route_carga_sheet(request: Request, route_id: int):
    return route_driver_sheet(request=request, route_id=route_id, sheet_type='carga')


@router.get('/routes/{route_id}/seguimiento', response_class=HTMLResponse)
def route_seguimiento_sheet(request: Request, route_id: int):
    return route_driver_sheet(request=request, route_id=route_id, sheet_type='seguimiento')


@router.get('/routes/{route_id}/contabilidad', response_class=HTMLResponse)
def route_contabilidad_sheet(request: Request, route_id: int):
    return route_driver_sheet(request=request, route_id=route_id, sheet_type='contabilidad')


@router.get('/routes/{route_id}/taller', response_class=HTMLResponse)
def route_taller_sheet(request: Request, route_id: int):
    return route_driver_sheet(request=request, route_id=route_id, sheet_type='taller')


