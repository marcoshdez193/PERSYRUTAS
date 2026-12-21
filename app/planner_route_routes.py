from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta
from io import BytesIO
from typing import Optional

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from sqlalchemy.orm import noload

router = APIRouter()

_engine = None
_templates = None
_Order = None
_Package = None
_Holiday = None
_Route = None
_RouteStop = None
_RouteDayMeta = None
_Session = None
_select = None
_func = None
_case = None
_or = None
_delete = None
_norm = None
_safe_month = None
_safe_day_iso = None
_redirect_notice = None
_holiday_redirect_url = None
_clean_order_no_list = None
_parse_date_yyyy_mm_dd = None
_fmt_kg = None
_has_warning = None
_order_weight_warning = None
_estimate_package_weight_kg = None
_estimate_package_weight_kg_relaxed = None
_build_geocode_query = None
_find_client_by_code_or_name = None
_copy_client_geo_to_order = None
_round_up_minutes = None
_fmt_duration_minutes = None
_logger = None
_routing_service = None
_Client = None
_get_route_by_id = None
_get_first_route_for_day = None
_get_routes_for_day = None
_create_route_for_day = None
_ensure_default_route_for_day = None
_get_route_positions = None
_save_route_positions = None
_get_route_meta = None
_save_route_meta = None
_mark_route_orders_delivered = None
_clear_route_orders_delivery = None
_move_route_orders = None
_move_orders_between_routes = None
_move_whole_route = None
_load_route_orders_and_packages = None
_build_route_segments_for_sheet = None
_build_route_sheet_rows = None
_columns_for_sheet = None
_build_visible_stop_numbers = None
_route_stop_key = None


def _can_view_sensitive_data(request: Request) -> bool:
    user = getattr(request.state, 'user', None)
    return bool(user and user['sensitive_data'])


def configure(**kwargs):
    bindings = {}
    for k, v in kwargs.items():
        name = k[:-1] if k.endswith('_') else k
        bindings[f'_{name}'] = v
    globals().update(bindings)



def _month_bounds(dt: date) -> tuple[date, date]:
    first = dt.replace(day=1)
    last_day = calendar.monthrange(dt.year, dt.month)[1]
    last = dt.replace(day=last_day)
    return first, last



def _route_label(route, total_routes_for_day: int) -> str:
    name = _norm(getattr(route, 'name', None))
    if name:
        return name
    sort_index = int(getattr(route, 'sort_index', 1) or 1)
    if total_routes_for_day <= 1:
        return 'Ver ruta del dia'
    return f'Ruta {sort_index}'



def _route_redirect_url(route_id: int, month: Optional[str] = None, request: Optional[Request] = None) -> str:
    month_ok = _safe_month(month)
    is_embed = request is not None and request.query_params.get('embed') == '1'
    base = f'/routes/{route_id}'
    params = []
    if month_ok:
        params.append(f'month={month_ok}')
    if is_embed:
        params.append('embed=1')
    return f"{base}?{'&'.join(params)}" if params else base


def _save_legacy_route_day_meta(day: str, return_to_base_km=None, route_name=None, route_cost=None, route_agency=None) -> None:
    if not _RouteDayMeta:
        return
    with _Session(_engine) as s:
        meta = s.get(_RouteDayMeta, day)
        if meta is None:
            meta = _RouteDayMeta(day=day)
            s.add(meta)
        meta.return_to_base_km = int(return_to_base_km) if str(return_to_base_km or '').strip().isdigit() else None
        meta.route_cost = int(route_cost) if str(route_cost or '').strip().isdigit() else None
        meta.route_agency = (_norm(route_agency) or None)
        meta.route_name = (_norm(route_name) or None)
        s.commit()



def _first_route_or_error(day: str):
    route = _get_first_route_for_day(day) if _get_first_route_for_day else None
    if route is None:
        return None
    return route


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
            'subtitle': f'La fecha {ship_dt.strftime("%d/%m/%Y")} tiene varias rutas. Selecciona a cual quieres añadir los pedidos.',
            'routes': [{'id': route.id, 'label': _route_label(route, len(routes))} for route in routes],
            'action': action,
            'hidden_fields': hidden_fields,
            'cancel_url': cancel_url,
            'now': datetime.now().strftime('%d/%m/%Y %H:%M'),
        },
    )


@router.get('/planner', response_class=HTMLResponse)
def planner(request: Request, month: Optional[str] = None, holiday_date: Optional[str] = None, create_route_date: Optional[str] = None):
    month_ok = _safe_month(month)
    if month_ok:
        y, m = month_ok.split('-')
        cur = date(int(y), int(m), 1)
    else:
        cur = date.today().replace(day=1)

    start, end = _month_bounds(cur)
    selected_holiday_date = _safe_day_iso(holiday_date) or cur.isoformat()
    selected_create_route_date = _safe_day_iso(create_route_date) or selected_holiday_date

    with _Session(_engine) as s:
        legacy_days = [
            row[0]
            for row in s.execute(
                _select(_func.date(_Order.ship_date))
                .where(_Order.ship_date != None)
                .where(_Order.route_id.is_(None))
                .where(_or(_Order.is_agency == None, _Order.is_agency == False))
                .where(_func.date(_Order.ship_date) >= start.isoformat())
                .where(_func.date(_Order.ship_date) <= end.isoformat())
            ).all()
            if row and row[0]
        ]
    if _ensure_default_route_for_day:
        for legacy_day in sorted(set(legacy_days)):
            _ensure_default_route_for_day(str(legacy_day))

    with _Session(_engine) as s:
        routes = s.execute(
            _select(_Route)
            .where(_Route.day >= start.isoformat())
            .where(_Route.day <= end.isoformat())
            .order_by(_Route.day.asc(), _Route.sort_index.asc(), _Route.id.asc())
        ).scalars().all()
        route_ids = [route.id for route in routes]
        orders = s.execute(
            _select(_Order).options(noload('*')).where(_Order.route_id.in_(route_ids))
        ).scalars().all() if route_ids else []
        all_clients = s.execute(_select(_Client)).scalars().all() if orders else []
        clients_by_code: dict[str, object] = {}
        clients_by_name: dict[str, object] = {}
        for cl in all_clients:
            c_code = _norm(getattr(cl, 'client_code', None)).upper()
            c_name = _norm(getattr(cl, 'name', None)).upper()
            if c_code and c_code not in clients_by_code:
                clients_by_code[c_code] = cl
            if c_name and c_name not in clients_by_name:
                clients_by_name[c_name] = cl
        order_nos = [o.order_no for o in orders]
        pkgs = s.execute(
            _select(_Package)
            .where(_Package.order_no.in_(order_nos))
            .order_by(_Package.id.asc())
        ).scalars().all() if order_nos else []
        holiday_rows = s.execute(
            _select(_Holiday.day)
            .where(_Holiday.day >= start.isoformat())
            .where(_Holiday.day <= end.isoformat())
        ).all()

        pkgs_by_order: dict[str, list] = {}
        for pkg in pkgs:
            pkgs_by_order.setdefault(pkg.order_no, []).append(pkg)

        route_info_map: dict[int, dict[str, object]] = {}
        by_day_routes: dict[str, list] = {}
        for route in routes:
            route_info_map[route.id] = {
                'route': route,
                'orders': 0,
                'packages': 0,
                'warnings': 0,
                'has_long_packages': False,
                'all_delivered': True,
                'is_contracted': bool(getattr(route, 'is_contracted', False)),
            }
            by_day_routes.setdefault(route.day, []).append(route)

        for order in orders:
            if not order.route_id or order.route_id not in route_info_map:
                continue
            info = route_info_map[order.route_id]
            order_pkgs = pkgs_by_order.get(order.order_no, [])
            info['orders'] += 1
            if order.delivery_date is None:
                info['all_delivered'] = False
            info['packages'] += sum(int(pkg.qty or 0) for pkg in order_pkgs)
            if any((pkg.length_cm or 0) >= 450 for pkg in order_pkgs):
                info['has_long_packages'] = True

            client_match = clients_by_code.get(_norm(order.client_code).upper()) or clients_by_name.get(_norm(order.client_name).upper())
            client_info_text = _norm(getattr(client_match, 'info_text', None)) or ''
            has_warning = False
            if _has_warning(order):
                has_warning = True
            elif _norm(order.info_text):
                has_warning = True
            elif client_info_text:
                has_warning = True
            elif order_pkgs and _order_weight_warning(order_pkgs):
                has_warning = True
            if has_warning:
                info['warnings'] += 1

    holiday_days = {str(r[0]) for r in holiday_rows}

    cal = calendar.Calendar(firstweekday=0)
    cells = []
    days_with_orders = 0
    total_orders = 0
    total_packages = 0
    total_warnings = 0
    for week in cal.monthdatescalendar(cur.year, cur.month):
        for day_ in week:
            if day_.month != cur.month:
                cells.append({'is_empty': True})
                continue

            ds = day_.isoformat()
            day_routes = by_day_routes.get(ds, [])
            route_entries = []
            for route in day_routes:
                info = route_info_map.get(route.id, {})
                route_entries.append({
                    'id': route.id,
                    'label': _route_label(route, len(day_routes)),
                    'orders': int(info.get('orders') or 0),
                    'packages': int(info.get('packages') or 0),
                    'warnings': int(info.get('warnings') or 0),
                    'has_long_packages': bool(info.get('has_long_packages')),
                    'all_delivered': bool(info.get('all_delivered')) if int(info.get('orders') or 0) > 0 else False,
                    'is_contracted': bool(info.get('is_contracted')),
                    'is_named': bool(_norm(getattr(route, 'name', None))),
                })

            day_orders = sum(entry['orders'] for entry in route_entries)
            day_packages = sum(entry['packages'] for entry in route_entries)
            day_warnings = sum(entry['warnings'] for entry in route_entries)
            has_long_packages = any(entry['has_long_packages'] for entry in route_entries)
            if day_orders:
                days_with_orders += 1
            total_orders += day_orders
            total_packages += day_packages
            total_warnings += day_warnings

            cells.append({
                'is_empty': False,
                'day': day_.day,
                'date': ds,
                'is_holiday': ds in holiday_days,
                'has_route': bool(route_entries),
                'routes': route_entries,
                'orders': day_orders,
                'packages': day_packages,
                'warnings': day_warnings,
                'has_long_packages': has_long_packages,
                'route_name': (route_entries[0]['label'] if len(route_entries) == 1 else ''),
                'all_delivered': (route_entries[0]['all_delivered'] if len(route_entries) == 1 else False),
            })

    prev_month = (cur.replace(day=1) - timedelta(days=1)).replace(day=1)
    next_month = (cur.replace(day=calendar.monthrange(cur.year, cur.month)[1]) + timedelta(days=1)).replace(day=1)

    summary = {
        'total_days_with_orders': days_with_orders,
        'total_orders': total_orders,
        'total_packages': total_packages,
        'total_warnings': total_warnings,
    }

    return _templates.TemplateResponse(
        request,
        'planner.html',
        {
            'request': request,
            'month': f'{cur.year:04d}-{cur.month:02d}',
            'calendar_cells': cells,
            'summary': summary,
            'prev_month': prev_month.strftime('%Y-%m'),
            'next_month': next_month.strftime('%Y-%m'),
            'holiday_days': sorted(holiday_days),
            'selected_holiday_date': selected_holiday_date,
            'selected_holiday_is_marked': selected_holiday_date in holiday_days,
            'selected_create_route_date': selected_create_route_date,
            'now': datetime.now().strftime('%d/%m/%Y %H:%M'),
        },
    )



def _sheet_value(value) -> str:
    return _norm(value) or '-'


def _parse_money(value) -> float:
    raw = _norm(value) or ''
    if not raw:
        return 0.0
    euro = chr(8364)
    cleaned = raw.replace(euro, '').replace('?', '').replace('EUR', '').replace(' ', '').replace('\xa0', '')
    cleaned = ''.join(ch for ch in cleaned if ch.isdigit() or ch in ',.-')
    if not cleaned:
        return 0.0
    if ',' in cleaned and '.' in cleaned:
        if cleaned.rfind(',') > cleaned.rfind('.'):
            cleaned = cleaned.replace('.', '').replace(',', '.')
        else:
            cleaned = cleaned.replace(',', '')
    elif ',' in cleaned:
        cleaned = cleaned.replace('.', '').replace(',', '.')
    try:
        return float(cleaned)
    except Exception:
        return 0.0


def _fmt_money(value: float) -> str:
    try:
        s = f'{float(value):,.2f}'
    except Exception:
        s = '0.00'
    return s.replace(',', 'X').replace('.', ',').replace('X', '.') + ' ' + chr(8364)


def _fmt_percent(value: Optional[float]) -> str:
    if value is None:
        return ''
    try:
        rounded = round(float(value), 2)
    except Exception:
        return ''
    if abs(rounded - round(rounded)) < 0.000001:
        return f'{int(round(rounded))}%'
    text = f'{rounded:.2f}'.rstrip('0').rstrip('.')
    return text.replace('.', ',') + '%'


@router.get('/planner/export')
def planner_export(month: Optional[str] = None):
    month_ok = _safe_month(month)
    if month_ok:
        y, m = month_ok.split('-')
        cur = date(int(y), int(m), 1)
    else:
        cur = date.today().replace(day=1)

    start, end = _month_bounds(cur)

    with _Session(_engine) as s:
        legacy_days = [
            row[0]
            for row in s.execute(
                _select(_func.date(_Order.ship_date))
                .where(_Order.ship_date != None)
                .where(_or(_Order.is_agency == None, _Order.is_agency == False))
                .where(_func.date(_Order.ship_date) >= start.isoformat())
                .where(_func.date(_Order.ship_date) <= end.isoformat())
            ).all()
            if row and row[0]
        ]
    if _ensure_default_route_for_day:
        for legacy_day in sorted(set(legacy_days)):
            _ensure_default_route_for_day(str(legacy_day))

    with _Session(_engine) as s:
        routes = s.execute(
            _select(_Route)
            .where(_Route.day >= start.isoformat())
            .where(_Route.day <= end.isoformat())
            .order_by(_Route.day.asc(), _Route.sort_index.asc(), _Route.id.asc())
        ).scalars().all()
        route_ids = [route.id for route in routes]
        orders = s.execute(_select(_Order).where(_Order.route_id.in_(route_ids))).scalars().all() if route_ids else []
        agency_orders = s.execute(
            _select(_Order)
            .where(_Order.ship_date != None)
            .where(_Order.is_agency == True)
            .where(_func.date(_Order.ship_date) >= start.isoformat())
            .where(_func.date(_Order.ship_date) <= end.isoformat())
            .order_by(_Order.ship_date.asc(), _Order.order_no.asc())
        ).scalars().all()
        order_nos = [order.order_no for order in orders]
        agency_order_nos = [order.order_no for order in agency_orders]
        all_order_nos = order_nos + [order_no for order_no in agency_order_nos if order_no not in set(order_nos)]
        packages = s.execute(
            _select(_Package)
            .where(_Package.order_no.in_(all_order_nos))
            .order_by(_Package.id.asc())
        ).scalars().all() if all_order_nos else []
        stop_rows = s.execute(
            _select(_RouteStop)
            .where(_RouteStop.route_id.in_(route_ids))
            .order_by(_RouteStop.route_id.asc(), _RouteStop.position.asc(), _RouteStop.order_no.asc())
        ).scalars().all() if route_ids else []

    routes_by_day: dict[str, list] = {}
    for route in routes:
        routes_by_day.setdefault(route.day, []).append(route)

    orders_by_route: dict[int, list] = {}
    for order in orders:
        if order.route_id:
            orders_by_route.setdefault(int(order.route_id), []).append(order)

    packages_by_order: dict[str, list] = {}
    for package in packages:
        packages_by_order.setdefault(package.order_no, []).append(package)

    stop_details_by_route: dict[int, dict[str, dict[str, str | int | None]]] = {}
    positions_by_route: dict[int, dict[str, int]] = {}
    for stop in stop_rows:
        route_id = int(stop.route_id)
        stop_details_by_route.setdefault(route_id, {})[stop.order_no] = {
            'position': int(stop.position),
            'route_day_code': _norm(getattr(stop, 'route_day_code', None)),
            'route_time': _norm(getattr(stop, 'route_time', None)),
            'route_km': getattr(stop, 'route_km', None),
            'route_segment_time': _norm(getattr(stop, 'route_segment_time', None)),
        }
        positions_by_route.setdefault(route_id, {})[stop.order_no] = int(stop.position)

    wb = Workbook()
    ws = wb.active
    ws.title = f'{cur.year:04d}-{cur.month:02d}'

    headers = ['FECHA SALIDA', 'FECHA ENTREGA', 'NUM', 'CLIENTE', 'DIRECCION', 'PEDIDO', 'BULT', 'L', 'AN', 'AL', 'IMPORTE (HT)', 'PORTES', 'OBSERVACIONES', 'TOTAL RUTA', 'COSTE RUTA', '% COSTE']
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal='center')

    def _append_order_block(block_title: str, block_orders: list, saved_pos: dict[str, int] | None = None, stop_details: dict[str, dict[str, str | int | None]] | None = None, route_cost=None):
        nonlocal row_cursor
        if not block_orders:
            return

        saved_pos = saved_pos or {}
        stop_details = stop_details or {}

        def _sort_key(order):
            if order.order_no in saved_pos:
                return (0, int(saved_pos[order.order_no]))
            ship_dt = order.ship_date or datetime.max
            return (1, ship_dt, order.order_no)

        block_orders = list(block_orders)
        block_orders.sort(key=_sort_key)
        route_rows, _total_packages, _total_weight = _build_route_sheet_rows(
            block_orders,
            packages_by_order,
            saved_pos,
            {},
            stop_details,
            _norm,
            _estimate_package_weight_kg_relaxed,
        )

        route_total = sum(_parse_money(getattr(order, 'amount_ht', None)) for order in block_orders)
        route_cost_value = None
        if route_cost not in (None, ''):
            try:
                route_cost_value = float(route_cost)
            except Exception:
                route_cost_value = None
        route_total_show = _fmt_money(route_total) if route_total > 0 else ''
        route_cost_show = _fmt_money(route_cost_value) if route_cost_value is not None else ''
        route_pct_show = _fmt_percent((route_cost_value / route_total) * 100.0) if route_cost_value is not None and route_total > 0 else ''

        ws.merge_cells(start_row=row_cursor, start_column=1, end_row=row_cursor, end_column=13)
        ws.cell(row=row_cursor, column=1, value=block_title)
        ws.cell(row=row_cursor, column=1).font = Font(bold=True)
        ws.cell(row=row_cursor, column=14, value=route_total_show)
        ws.cell(row=row_cursor, column=15, value=route_cost_show)
        ws.cell(row=row_cursor, column=16, value=route_pct_show)
        row_cursor += 1

        order_by_label = {
            (
                f"{order.order_no} - {_norm(order.reference).upper()}"
                if _norm(order.reference) else order.order_no
            ): order
            for order in block_orders
        }
        current_order = None
        shown_import_orders: set[str] = set()
        for row in route_rows:
            pedido_value = row.get('pedido_show') or row.get('pedido')
            if pedido_value:
                current_order = order_by_label.get(pedido_value)
            ship_value = ''
            delivery_value = ''
            importe_value = ''
            if current_order is not None:
                ship_value = current_order.ship_date.strftime('%d/%m/%Y') if current_order.ship_date else ''
                delivery_value = current_order.delivery_date.strftime('%d/%m/%Y') if current_order.delivery_date else ''
                current_order_no = _norm(getattr(current_order, 'order_no', None))
                if current_order_no and current_order_no not in shown_import_orders:
                    shown_import_orders.add(current_order_no)
                    importe_value = row.get('importe_ht') or '-'

            ws.append([
                ship_value,
                delivery_value,
                row.get('num_show') or row.get('num') or '-',
                row.get('cliente_show') or row.get('cliente') or '-',
                row.get('direccion_show') or row.get('direccion') or '-',
                row.get('pedido_show') or row.get('pedido') or '-',
                row.get('bult') or '-',
                row.get('l') or '-',
                row.get('an') or '-',
                row.get('al') or '-',
                importe_value,
                row.get('portes_show') or row.get('portes') or '-',
                row.get('obs') or '-',
                '',
                '',
                '',
            ])
            row_cursor += 1

        row_cursor += 1

    row_cursor = 2
    for route in routes:
        route_orders = list(orders_by_route.get(route.id, []))
        if not route_orders:
            continue

        route_label = _route_label(route, len(routes_by_day.get(route.day, []) or [route]))
        _append_order_block(
            f'{route.day} - {route_label}',
            route_orders,
            saved_pos=positions_by_route.get(route.id, {}),
            stop_details=stop_details_by_route.get(route.id, {}),
            route_cost=getattr(route, 'route_cost', None),
        )

    if agency_orders:
        _append_order_block('AGENCIA', agency_orders)

    widths = {
        'A': 14,
        'B': 14,
        'C': 10,
        'D': 28,
        'E': 36,
        'F': 22,
        'G': 8,
        'H': 8,
        'I': 8,
        'J': 8,
        'K': 14,
        'L': 12,
        'M': 26,
        'N': 14,
        'O': 14,
        'P': 10,
    }
    for col, width in widths.items():
        ws.column_dimensions[col].width = width

    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    filename = f'pedidos-{cur.year:04d}-{cur.month:02d}.xlsx'
    headers_resp = {'Content-Disposition': f'attachment; filename="{filename}"'}
    return StreamingResponse(
        buffer,
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers=headers_resp,
    )

@router.post('/planner/holiday')
def planner_toggle_holiday(holiday_date: str = Form(''), month: str = Form('')):
    day_iso = _safe_day_iso(holiday_date)
    if not day_iso:
        base_month = _safe_month(month) or date.today().strftime('%Y-%m')
        return _redirect_notice(f'/planner?month={base_month}', 'Selecciona una fecha valida', 'error')

    redirect_url = _holiday_redirect_url(day_iso, month)
    with _Session(_engine) as s:
        existing = s.get(_Holiday, day_iso)
        if existing:
            s.delete(existing)
            s.commit()
            return _redirect_notice(redirect_url, f'Festivo quitado en {day_iso}')

        s.add(_Holiday(day=day_iso))
        s.commit()

    return _redirect_notice(redirect_url, f'Festivo marcado en {day_iso}')


@router.post('/planner/create-route')
def planner_create_route(create_route_date: str = Form(''), month: str = Form('')):
    day_iso = _safe_day_iso(create_route_date)
    if not day_iso:
        base_month = _safe_month(month) or date.today().strftime('%Y-%m')
        return _redirect_notice(f'/planner?month={base_month}', 'Selecciona una fecha valida', 'error')

    if not _create_route_for_day:
        target_month = _safe_month(month) or day_iso[:7]
        return _redirect_notice(f'/planner?month={target_month}&create_route_date={day_iso}', 'No se pudo crear la ruta', 'error')

    _create_route_for_day(day_iso)
    target_month = _safe_month(month) or day_iso[:7]
    return _redirect_notice(f'/planner?month={target_month}&create_route_date={day_iso}', f'Ruta creada en {day_iso}')


@router.post('/routes/{route_id}/create-next')
def route_create_next(route_id: int, month: Optional[str] = None):
    route = _get_route_by_id(route_id) if _get_route_by_id else None
    if route is None:
        return PlainTextResponse('Not found', status_code=404)
    new_route = _create_route_for_day(route.day)
    return _redirect_notice(_route_redirect_url(new_route.id, month), 'Nueva ruta creada')


@router.post('/routes/{route_id}/order-async')
async def route_save_order_async(request: Request, route_id: int, month: Optional[str] = None):
    route = _get_route_by_id(route_id) if _get_route_by_id else None
    if route is None:
        return PlainTextResponse('Not found', status_code=404)

    form = await request.form()
    positions: dict[str, int] = {}
    stop_meta: dict[str, dict[str, str]] = {}
    return_to_base_km = ''
    route_cost = ''
    route_agency = ''
    route_driver = ''
    route_name = ''
    for k, v in form.items():
        if k == 'return_to_base_km':
            return_to_base_km = _norm(v)
            continue
        if k == 'route_cost':
            route_cost = _norm(v)
            continue
        if k == 'route_agency':
            route_agency = _norm(v)
            continue
        if k == 'route_driver':
            route_driver = _norm(v)
            continue
        if k == 'route_name':
            route_name = _norm(v)
            continue
        if k.startswith('pos_'):
            order_no = k[4:]
            try:
                positions[order_no] = int(v)
            except Exception:
                pass
            continue
        if k.startswith('route_day_'):
            order_no = k[10:]
            stop_meta.setdefault(order_no, {})['route_day_code'] = _norm(v).upper()
            continue
        if k.startswith('route_time_'):
            order_no = k[11:]
            stop_meta.setdefault(order_no, {})['route_time'] = _norm(v)
            continue
        if k.startswith('route_km_'):
            order_no = k[9:]
            stop_meta.setdefault(order_no, {})['route_km'] = _norm(v)
            continue
        if k.startswith('route_segment_time_'):
            order_no = k[19:]
            stop_meta.setdefault(order_no, {})['route_segment_time'] = _norm(v)
            continue
        if k.startswith('alb_'):
            order_no = k[4:]
            stop_meta.setdefault(order_no, {})['alb_ready'] = True
        if k.startswith('contacted_'):
            order_no = k[10:]
            stop_meta.setdefault(order_no, {})['contacted'] = True

    if not _can_view_sensitive_data(request):
        current_meta = _get_route_meta(route_id) if _get_route_meta else {}
        current_cost = current_meta.get('route_cost')
        route_cost = '' if current_cost is None else str(current_cost)

    if positions:
        _save_route_positions(route_id, route.day, positions, stop_meta)
    if _save_route_meta:
        _save_route_meta(route_id, return_to_base_km, route_name, route_cost, route_agency, route_driver)
    _save_legacy_route_day_meta(route.day, return_to_base_km, route_name, route_cost, route_agency)

    return _redirect_notice(_route_redirect_url(route_id, month, request=request), 'Orden de ruta guardada')


@router.post('/routes/{route_id}/toggle-contracted')
async def route_toggle_contracted(request: Request, route_id: int, month: Optional[str] = None):
    route = _get_route_by_id(route_id) if _get_route_by_id else None
    if route is None:
        return PlainTextResponse('Not found', status_code=404)

    form = await request.form()
    current_meta = _get_route_meta(route_id) if _get_route_meta else {}
    return_to_base_km = _norm(form.get('return_to_base_km'))
    route_cost = _norm(form.get('route_cost'))
    route_agency = _norm(form.get('route_agency'))
    route_name = _norm(form.get('route_name'))
    if not _can_view_sensitive_data(request):
        current_cost = current_meta.get('route_cost')
        route_cost = '' if current_cost is None else str(current_cost)
    if not str(return_to_base_km or '').strip():
        current_km = current_meta.get('return_to_base_km')
        return_to_base_km = '' if current_km is None else str(current_km)
    if not str(route_cost or '').strip():
        current_cost = current_meta.get('route_cost')
        route_cost = '' if current_cost is None else str(current_cost)
    if not route_agency:
        route_agency = _norm(current_meta.get('route_agency'))
    if not route_name:
        route_name = _norm(current_meta.get('route_name'))
    is_contracted = not bool(getattr(route, 'is_contracted', False))

    if _save_route_meta:
        _save_route_meta(route_id, return_to_base_km, route_name, route_cost, route_agency, is_contracted=is_contracted)
    _save_legacy_route_day_meta(route.day, return_to_base_km, route_name, route_cost, route_agency)

    message = 'Ruta marcada como contratada' if is_contracted else 'Ruta desmarcada como contratada'
    return _redirect_notice(_route_redirect_url(route_id, month, request=request), message)


@router.post('/route/{day}/order', include_in_schema=False)
async def route_save_order_alias(request: Request, day: str, month: Optional[str] = None):
    route = _first_route_or_error(day)
    if route is None:
        route = _ensure_default_route_for_day(day) if _ensure_default_route_for_day else None
    if route is None:
        return _redirect_notice(f'/planner?month={_safe_month(month) or day[:7]}', 'No hay ruta para ese dia', 'error')
    return await route_save_order_async(request=request, route_id=route.id, month=month)


@router.post('/route/{day}/deliver-bulk', include_in_schema=False)
async def route_deliver_bulk_alias(request: Request, day: str, month: Optional[str] = None):
    route = _first_route_or_error(day)
    if route is None:
        route = _ensure_default_route_for_day(day) if _ensure_default_route_for_day else None
    if route is None:
        return PlainTextResponse('Not found', status_code=404)
    return await route_deliver_bulk(request=request, route_id=route.id, month=month)


@router.post('/routes/{route_id}/deliver-bulk')
async def route_deliver_bulk(request: Request, route_id: int, month: Optional[str] = None):
    route = _get_route_by_id(route_id) if _get_route_by_id else None
    if route is None:
        return PlainTextResponse('Not found', status_code=404)

    form = await request.form()
    order_nos = _clean_order_no_list(form.getlist('order_no'))
    delivery_dt = _parse_date_yyyy_mm_dd(form.get('delivery_date'))
    redirect_url = _route_redirect_url(route_id, month, request=request)
    if not order_nos or delivery_dt is None:
        return _redirect_notice(redirect_url, 'Selecciona pedidos y una fecha de entrega valida', 'error')

    with _Session(_engine) as s:
        orders = _mark_route_orders_delivered(s, _Order, _select, order_nos, route_id, delivery_dt)

    return _redirect_notice(redirect_url, f'{len(orders)} pedidos marcados como entregados')


@router.post('/route/{day}/undeliver-bulk', include_in_schema=False)
async def route_undeliver_bulk_alias(request: Request, day: str, month: Optional[str] = None):
    route = _first_route_or_error(day)
    if route is None:
        route = _ensure_default_route_for_day(day) if _ensure_default_route_for_day else None
    if route is None:
        return PlainTextResponse('Not found', status_code=404)
    return await route_undeliver_bulk(request=request, route_id=route.id, month=month)


@router.post('/routes/{route_id}/undeliver-bulk')
async def route_undeliver_bulk(request: Request, route_id: int, month: Optional[str] = None):
    route = _get_route_by_id(route_id) if _get_route_by_id else None
    if route is None:
        return PlainTextResponse('Not found', status_code=404)

    form = await request.form()
    order_nos = _clean_order_no_list(form.getlist('order_no'))
    redirect_url = _route_redirect_url(route_id, month, request=request)
    if not order_nos:
        return _redirect_notice(redirect_url, 'Selecciona al menos un pedido', 'error')

    with _Session(_engine) as s:
        orders = _clear_route_orders_delivery(s, _Order, _select, order_nos, route_id)

    return _redirect_notice(redirect_url, f'Entrega quitada en {len(orders)} pedidos')


@router.post('/route/{day}/move-bulk', include_in_schema=False)
async def route_move_bulk_alias(request: Request, day: str, month: Optional[str] = None):
    route = _first_route_or_error(day)
    if route is None:
        route = _ensure_default_route_for_day(day) if _ensure_default_route_for_day else None
    if route is None:
        return PlainTextResponse('Not found', status_code=404)
    return await route_move_bulk(request=request, route_id=route.id, month=month)


@router.post('/routes/{route_id}/move-bulk')
@router.post('/routes/{route_id}/move-selected')
async def route_move_bulk(request: Request, route_id: int, month: Optional[str] = None):
    route = _get_route_by_id(route_id) if _get_route_by_id else None
    if route is None:
        return PlainTextResponse('Not found', status_code=404)

    form = await request.form()
    order_nos = _clean_order_no_list(form.getlist('order_no'))
    ship_dt = _parse_date_yyyy_mm_dd(form.get('ship_date') or form.get('move_day'))
    target_route_id = _norm(form.get('target_route_id'))
    redirect_url = _route_redirect_url(route_id, month, request=request)
    if not order_nos or ship_dt is None:
        return _redirect_notice(redirect_url, 'Selecciona pedidos y una fecha de destino valida', 'error')

    target_day = ship_dt.date().isoformat()
    target_route, choose_response = _choose_route_response(
        ship_dt,
        target_route_id,
        f"/routes/{route_id}/move-bulk?month={_safe_month(month) or route.day[:7]}{'&embed=1' if request.query_params.get('embed') == '1' else ''}",
        [('order_no', order_no) for order_no in order_nos] + [('ship_date', ship_dt.date().isoformat())],
        'Selecciona la ruta destino',
        redirect_url,
        request=request,
    )
    if choose_response is not None:
        return choose_response

    with _Session(_engine) as s:
        orders = _move_route_orders(s, _Order, _RouteStop, _select, _delete, order_nos, route_id, ship_dt, target_route.id)
        holiday_notice = None
        if s.get(_Holiday, target_day):
            holiday_notice = f'Atencion: la fecha {ship_dt.strftime("%d/%m/%Y")} esta marcada como festiva para clientes'

    if holiday_notice:
        return _redirect_notice(redirect_url, f"{len(orders)} pedidos movidos a {ship_dt.strftime('%d/%m/%Y')}. {holiday_notice}", 'info')
    return _redirect_notice(redirect_url, f"{len(orders)} pedidos movidos a {ship_dt.strftime('%d/%m/%Y')}")


@router.post('/routes/{route_id}/move-route')
def route_move_route(request: Request, route_id: int, target_day: str = Form(''), month: Optional[str] = None):
    route = _get_route_by_id(route_id) if _get_route_by_id else None
    if route is None:
        return PlainTextResponse('Not found', status_code=404)

    redirect_url = _route_redirect_url(route_id, month, request=request)
    target_dt = _parse_date_yyyy_mm_dd(target_day)
    if target_dt is None:
        return _redirect_notice(redirect_url, 'Selecciona una fecha de destino valida', 'error')

    with _Session(_engine) as s:
        moved_route = _move_whole_route(s, _Route, _Order, _RouteStop, _select, route_id, target_dt) if _move_whole_route else None
        if moved_route is None:
            return PlainTextResponse('Not found', status_code=404)
        holiday_notice = None
        target_day_iso = target_dt.date().isoformat()
        if s.get(_Holiday, target_day_iso):
            holiday_notice = f'Atencion: la fecha {target_dt.strftime("%d/%m/%Y")} esta marcada como festiva para clientes'

    target_month = f'{target_dt.year:04d}-{target_dt.month:02d}'
    target_url = _route_redirect_url(moved_route.id, target_month, request=request)
    if holiday_notice:
        return _redirect_notice(target_url, f"Ruta movida a {target_dt.strftime('%d/%m/%Y')}. {holiday_notice}", 'info')
    return _redirect_notice(target_url, f"Ruta movida a {target_dt.strftime('%d/%m/%Y')}")



@router.post('/routes/{route_id}/move-selected-route')
async def route_move_selected_route(request: Request, route_id: int, month: Optional[str] = None):
    route = _get_route_by_id(route_id) if _get_route_by_id else None
    if route is None:
        return PlainTextResponse('Not found', status_code=404)

    form = await request.form()
    order_nos = _clean_order_no_list(form.getlist('order_no'))
    try:
        target_route_id = int(form.get('target_route_id') or 0)
    except Exception:
        target_route_id = 0
    target_route = _get_route_by_id(target_route_id) if target_route_id else None
    redirect_url = _route_redirect_url(route_id, month, request=request)

    if not order_nos or target_route is None or target_route.id == route.id or target_route.day != route.day:
        return _redirect_notice(redirect_url, 'Selecciona pedidos y una ruta valida del mismo dia', 'error')

    with _Session(_engine) as s:
        orders = _move_orders_between_routes(s, _Order, _RouteStop, _select, _delete, order_nos, route.id, target_route.id)

    return _redirect_notice(_route_redirect_url(target_route.id, month, request=request), f'{len(orders)} pedidos movidos a la ruta seleccionada')




