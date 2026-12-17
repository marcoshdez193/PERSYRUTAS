from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from urllib.parse import quote_plus

router = APIRouter()

_templates = None
_engine = None
_Route = None
_RouteStop = None
_Order = None
_Session = None
_select = None
_norm = None


EURO = chr(8364)
PERCENT_GOOD_MAX = 10
PERCENT_WARNING_MAX = 20


def configure(**kwargs):
    bindings = {}
    for k, v in kwargs.items():
        name = k[:-1] if k.endswith('_') else k
        bindings[f'_{name}'] = v
    globals().update(bindings)



def _norm_text(value) -> str:
    try:
        return (_norm(value) if _norm else str(value or '')).strip()
    except Exception:
        return str(value or '').strip()



def _parse_money(value) -> float:
    raw = _norm_text(value)
    if not raw:
        return 0.0
    cleaned = raw.replace(EURO, '').replace('?', '').replace('EUR', '').replace(' ', '').replace(' ', '').replace('?', '')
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



def _to_int(value) -> int:
    try:
        return int(value)
    except Exception:
        return 0



def _fmt_money(value: float) -> str:
    try:
        s = f'{float(value):,.2f}'
    except Exception:
        s = '0.00'
    return s.replace(',', 'X').replace('.', ',').replace('X', '.') + f' {EURO}'



def _fmt_percent(value: float | None) -> str:
    if value is None:
        return ''
    try:
        rounded = round(float(value), 2)
    except Exception:
        return ''
    if abs(rounded - round(rounded)) < 0.000001:
        return f'{int(round(rounded))}%'
    return f'{rounded:.2f}'.rstrip('0').rstrip('.').replace('.', ',') + '%'





def _fmt_km(value: int) -> str:
    return str(int(value)) if int(value or 0) > 0 else ""
def _route_label(route, total_routes_for_day: int) -> str:
    name = _norm_text(getattr(route, 'name', None))
    if name:
        return name
    sort_index = int(getattr(route, 'sort_index', 1) or 1)
    if total_routes_for_day <= 1:
        return 'Ver ruta del dia'
    return f'Ruta {sort_index}'



def _safe_date(value: str) -> str:
    raw = _norm_text(value)
    if not raw:
        return ''
    try:
        return datetime.strptime(raw, '%Y-%m-%d').date().isoformat()
    except Exception:
        return ''



def _selected_route_ids(request: Request) -> list[int]:
    result: list[int] = []
    seen: set[int] = set()
    for raw in request.query_params.getlist('selected_route_id'):
        try:
            route_id = int(str(raw).strip())
        except Exception:
            continue
        if route_id <= 0 or route_id in seen:
            continue
        seen.add(route_id)
        result.append(route_id)
    return result


def _transport_filter_options():
    with _Session(_engine) as s:
        routes = s.execute(_select(_Route)).scalars().all()
    return {
        'drivers': sorted({_norm_text(getattr(item, 'route_driver', None)) for item in routes if _norm_text(getattr(item, 'route_driver', None))}, key=str.casefold),
        'agencies': sorted({_norm_text(getattr(item, 'route_agency', None)) for item in routes if _norm_text(getattr(item, 'route_agency', None))}, key=str.casefold),
        'routes': sorted({_norm_text(getattr(item, 'name', None)) for item in routes if _norm_text(getattr(item, 'name', None))}, key=str.casefold),
    }


@router.get('/transport/prices', response_class=HTMLResponse)
def transport_prices_page(request: Request):
    return RedirectResponse('/queue?view=prices', status_code=303)


@router.post('/transport/prices')
async def transport_prices_save(request: Request):
    form = await request.form()
    updates: dict[str, float] = {}
    for key, value in form.multi_items():
        if not str(key).startswith('price_'):
            continue
        order_no = str(key)[6:]
        amount = _parse_money(value)
        if order_no and amount > 0:
            updates[order_no] = amount
    if updates:
        with _Session(_engine) as s:
            orders = s.execute(_select(_Order).where(_Order.order_no.in_(list(updates)))).scalars().all()
            for order in orders:
                order.amount_ht = _fmt_money(updates[order.order_no])
            s.commit()
    message = f'{len(updates)} precios actualizados' if updates else 'No se introdujo ningun precio valido'
    return RedirectResponse(f'/queue?view=prices&notice={quote_plus(message)}&notice_type={"success" if updates else "info"}', status_code=303)



def _build_transport_rows(date_from: str, date_to: str, only_with_amount: bool, only_with_cost: bool, selected_ids: set[int] | None = None, driver: str = '', agency_filter: str = '', route_filter: str = '', route_type: str = ''):
    with _Session(_engine) as s:
        routes = s.execute(
            _select(_Route)
            .order_by(_Route.day.asc(), _Route.sort_index.asc(), _Route.id.asc())
        ).scalars().all()
        route_ids = [route.id for route in routes]
        orders = s.execute(_select(_Order).where(_Order.route_id.in_(route_ids))).scalars().all() if route_ids else []
        route_stops = s.execute(_select(_RouteStop).where(_RouteStop.route_id.in_(route_ids))).scalars().all() if route_ids and _RouteStop is not None else []

    routes_by_day: dict[str, list] = {}
    for route in routes:
        routes_by_day.setdefault(_norm_text(getattr(route, 'day', None)), []).append(route)

    orders_by_route: dict[int, list] = {}
    for order in orders:
        route_id = getattr(order, 'route_id', None)
        if route_id:
            orders_by_route.setdefault(int(route_id), []).append(order)

    kms_by_route: dict[int, int] = {}
    for stop in route_stops:
        route_id = getattr(stop, 'route_id', None)
        if route_id is None:
            continue
        kms_by_route[int(route_id)] = kms_by_route.get(int(route_id), 0) + _to_int(getattr(stop, 'route_km', None))

    rows = []
    total_amount = 0.0
    total_cost = 0.0
    selected_ids = selected_ids or set()

    for route in routes:
        if selected_ids and int(route.id) not in selected_ids:
            continue

        day = _norm_text(getattr(route, 'day', None))
        if date_from and day and day < date_from:
            continue
        if date_to and day and day > date_to:
            continue

        route_orders = list(orders_by_route.get(route.id, []))
        amount_value = sum(_parse_money(getattr(order, 'amount_ht', None)) for order in route_orders)
        route_cost_raw = getattr(route, 'route_cost', None)
        route_cost_value = float(route_cost_raw) if route_cost_raw not in (None, '') else 0.0
        agency = _norm_text(getattr(route, 'route_agency', None))
        driver_name = _norm_text(getattr(route, 'route_driver', None))
        route_name = _route_label(route, len(routes_by_day.get(day, []) or [route]))
        kms_total = kms_by_route.get(int(route.id), 0) + _to_int(getattr(route, 'return_to_base_km', None))

        if only_with_amount and amount_value <= 0:
            continue
        if only_with_cost and route_cost_value <= 0:
            continue
        if driver and driver.lower() not in driver_name.lower():
            continue
        if agency_filter and agency_filter.lower() not in agency.lower():
            continue
        if route_filter and route_filter.lower() not in route_name.lower():
            continue
        if route_type == 'contracted' and not bool(getattr(route, 'is_contracted', False)):
            continue
        if route_type == 'own' and bool(getattr(route, 'is_contracted', False)):
            continue

        pct_value = ((route_cost_value / amount_value) * 100.0) if route_cost_value > 0 and amount_value > 0 else None
        total_amount += amount_value
        total_cost += route_cost_value
        rows.append(
            {
                'route_id': int(route.id),
                'date': day,
                'route_name': route_name,
                'kms_total': kms_total,
                'kms_show': _fmt_km(kms_total),
                'amount_value': amount_value,
                'amount_show': _fmt_money(amount_value) if amount_value > 0 else '',
                'cost_value': route_cost_value,
                'cost_show': _fmt_money(route_cost_value) if route_cost_value > 0 else '',
                'agency': agency,
                'driver': driver_name,
                'percentage_show': _fmt_percent(pct_value),
            }
        )

    total_pct = ((total_cost / total_amount) * 100.0) if total_cost > 0 and total_amount > 0 else None
    summary = {
        'routes': len(rows),
        'amount_show': _fmt_money(total_amount) if total_amount > 0 else f'0,00 {EURO}',
        'cost_show': _fmt_money(total_cost) if total_cost > 0 else f'0,00 {EURO}',
        'percentage_show': _fmt_percent(total_pct) if total_pct is not None else '',
        'percentage_value': total_pct,
    }
    return rows, summary


@router.get('/transport', response_class=HTMLResponse)
def transport_page(request: Request, date_from: str = '', date_to: str = '', with_amount: str = '', with_cost: str = '', driver: str = '', agency: str = '', route: str = '', route_type: str = ''):
    date_from = _safe_date(date_from)
    date_to = _safe_date(date_to)
    only_with_amount = str(with_amount or '').strip().lower() in {'1', 'true', 'on', 'yes', 'si'}
    only_with_cost = str(with_cost or '').strip().lower() in {'1', 'true', 'on', 'yes', 'si'}
    selected_route_ids = _selected_route_ids(request)
    driver, agency, route, route_type = map(_norm_text, (driver, agency, route, route_type))
    rows, summary = _build_transport_rows(date_from, date_to, only_with_amount, only_with_cost, driver=driver, agency_filter=agency, route_filter=route, route_type=route_type)

    return _templates.TemplateResponse(
        request,
        'transport.html',
        {
            'request': request,
            'title': 'Transporte',
            'rows': rows,
            'date_from': date_from,
            'date_to': date_to,
            'with_amount': only_with_amount,
            'with_cost': only_with_cost,
            'driver': driver,
            'agency': agency,
            'route_filter': route,
            'route_type': route_type,
            'filter_options': _transport_filter_options(),
            'selected_route_ids': selected_route_ids,
            'summary': summary,
            'percent_good_max': PERCENT_GOOD_MAX,
            'percent_warning_max': PERCENT_WARNING_MAX,
            'now': datetime.now().strftime('%d/%m/%Y %H:%M'),
        },
    )


@router.get('/transport/print', response_class=HTMLResponse)
def transport_print_page(request: Request, date_from: str = '', date_to: str = '', with_amount: str = '', with_cost: str = ''):
    date_from = _safe_date(date_from)
    date_to = _safe_date(date_to)
    only_with_amount = str(with_amount or '').strip().lower() in {'1', 'true', 'on', 'yes', 'si'}
    only_with_cost = str(with_cost or '').strip().lower() in {'1', 'true', 'on', 'yes', 'si'}
    selected_route_ids = _selected_route_ids(request)
    rows, summary = _build_transport_rows(date_from, date_to, only_with_amount, only_with_cost, set(selected_route_ids))

    return _templates.TemplateResponse(
        request,
        'transport_print.html',
        {
            'request': request,
            'title': 'Transporte',
            'rows': rows,
            'summary': summary,
            'date_from': date_from,
            'date_to': date_to,
            'now': datetime.now().strftime('%d/%m/%Y %H:%M'),
        },
    )
