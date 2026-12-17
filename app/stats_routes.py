from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import or_

router = APIRouter()

_engine = None
_templates = None
_Order = None
_Package = None
_Route = None
_Session = None
_select = None
_norm = None

_MONTH_NAMES = {
    1: 'Enero',
    2: 'Febrero',
    3: 'Marzo',
    4: 'Abril',
    5: 'Mayo',
    6: 'Junio',
    7: 'Julio',
    8: 'Agosto',
    9: 'Septiembre',
    10: 'Octubre',
    11: 'Noviembre',
    12: 'Diciembre',
}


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
    cleaned = raw.replace('€', '').replace('EUR', '').replace(' ', '').replace('\xa0', '')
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
    return s.replace(',', 'X').replace('.', ',').replace('X', '.') + ' €'



def _fmt_decimal(value: float) -> str:
    try:
        s = f'{float(value):,.2f}'
    except Exception:
        s = '0.00'
    return s.replace(',', 'X').replace('.', ',').replace('X', '.')



def _period_dt(order):
    return getattr(order, 'ship_date', None) or getattr(order, 'created_at', None)



def _month_key(dt: datetime) -> str:
    return f'{dt.year:04d}-{dt.month:02d}'



def _month_label(month_no: int) -> str:
    return _MONTH_NAMES.get(month_no, f'Mes {month_no}')



def _empty_bucket(month_no: Optional[int] = None) -> dict:
    label = _month_label(month_no) if month_no else 'Periodo'
    return {
        'label': label,
        'route_ids': set(),
        'orders': 0,
        'agency_orders': 0,
        'packages': 0,
        'amount_total': 0.0,
        'fee_total': 0.0,
        'client_keys': set(),
        'delivered': 0,
        'scheduled': 0,
        'pending': 0,
    }



def _apply_order_to_bucket(bucket: dict, order, package_qty: int):
    bucket['orders'] += 1
    if getattr(order, 'is_agency', False):
        bucket['agency_orders'] += 1
    route_id = getattr(order, 'route_id', None)
    if route_id and not getattr(order, 'is_agency', False):
        bucket['route_ids'].add(int(route_id))
    bucket['packages'] += int(package_qty or 0)
    bucket['amount_total'] += _parse_money(getattr(order, 'amount_ht', None))
    bucket['fee_total'] += _parse_money(getattr(order, 'transport_fee', None))
    client_key = (_norm_text(getattr(order, 'client_code', None)).upper(), _norm_text(getattr(order, 'client_name', None)).upper())
    if client_key != ('', ''):
        bucket['client_keys'].add(client_key)
    if getattr(order, 'delivery_date', None):
        bucket['delivered'] += 1
    elif getattr(order, 'ship_date', None):
        bucket['scheduled'] += 1
    else:
        bucket['pending'] += 1



def _finalize_bucket(bucket: dict) -> dict:
    orders = int(bucket['orders'])
    routes = len(bucket['route_ids'])
    packages = int(bucket['packages'])
    amount_total = float(bucket['amount_total'])
    fee_total = float(bucket['fee_total'])
    return {
        'label': bucket['label'],
        'routes': routes,
        'orders': orders,
        'agency_orders': int(bucket['agency_orders']),
        'packages': packages,
        'amount_total': amount_total,
        'amount_total_show': _fmt_money(amount_total),
        'fee_total': fee_total,
        'fee_total_show': _fmt_money(fee_total),
        'clients_unique': len(bucket['client_keys']),
        'delivered': int(bucket['delivered']),
        'scheduled': int(bucket['scheduled']),
        'pending': int(bucket['pending']),
        'avg_order_amount_show': _fmt_money(amount_total / orders if orders else 0.0),
        'avg_packages_show': _fmt_decimal(packages / orders if orders else 0.0),
    }



def _available_years() -> list[int]:
    years = set()
    with _Session(_engine) as s:
        orders = s.execute(_select(_Order)).scalars().all()
        routes = s.execute(_select(_Route)).scalars().all()
    for order in orders:
        dt = _period_dt(order)
        if dt:
            years.add(int(dt.year))
    for route in routes:
        day = _norm_text(getattr(route, 'day', None))
        if len(day) >= 4 and day[:4].isdigit():
            years.add(int(day[:4]))
    if not years:
        years.add(datetime.now().year)
    return sorted(years, reverse=True)



def _load_orders_for_year(year: int):
    start = datetime(year, 1, 1)
    end = datetime(year + 1, 1, 1)
    with _Session(_engine) as s:
        orders = s.execute(
            _select(_Order).where(
                or_(
                    _Order.ship_date.between(start, end),
                    (_Order.ship_date.is_(None) & _Order.created_at.between(start, end)),
                )
            )
        ).scalars().all()
    return orders



def _build_statistics(year: int, month_filter: str, sort_by: str = 'amount_total', client_view: str = 'all', chart_metric: str = 'orders'):
    month_rows_raw = {month_no: _empty_bucket(month_no) for month_no in range(1, 13)}
    summary_raw = _empty_bucket()
    client_buckets = {}
    selected_month_no = None
    if month_filter not in ('', 'all', None):
        try:
            selected_month_no = max(1, min(12, int(month_filter)))
        except Exception:
            selected_month_no = None

    orders = _load_orders_for_year(year)
    for order in orders:
        dt = _period_dt(order)
        if not dt or int(dt.year) != int(year):
            continue

        package_qty = 0
        for package in getattr(order, 'packages', []) or []:
            try:
                package_qty += int(getattr(package, 'qty', 0) or 0)
            except Exception:
                package_qty += 0

        month_bucket = month_rows_raw[int(dt.month)]
        _apply_order_to_bucket(month_bucket, order, package_qty)

        if selected_month_no is None or int(dt.month) == selected_month_no:
            _apply_order_to_bucket(summary_raw, order, package_qty)
            client_key = (_norm_text(getattr(order, 'client_code', None)), _norm_text(getattr(order, 'client_name', None)) or 'Sin cliente')
            if client_key not in client_buckets:
                client_buckets[client_key] = {
                    'client_code': client_key[0] or '-',
                    'client_name': client_key[1],
                    'orders': 0,
                    'agency_orders': 0,
                    'packages': 0,
                    'amount_total': 0.0,
                    'fee_total': 0.0,
                    'months': set(),
                    'last_activity': None,
                }
            bucket = client_buckets[client_key]
            bucket['orders'] += 1
            bucket['agency_orders'] += 1 if getattr(order, 'is_agency', False) else 0
            bucket['packages'] += package_qty
            bucket['amount_total'] += _parse_money(getattr(order, 'amount_ht', None))
            bucket['fee_total'] += _parse_money(getattr(order, 'transport_fee', None))
            bucket['months'].add(_month_key(dt))
            if bucket['last_activity'] is None or dt > bucket['last_activity']:
                bucket['last_activity'] = dt

    summary = _finalize_bucket(summary_raw)
    monthly_rows = []
    for month_no in range(1, 13):
        row = _finalize_bucket(month_rows_raw[month_no])
        row['month_no'] = month_no
        row['is_selected'] = selected_month_no == month_no
        monthly_rows.append(row)

    client_rows = []
    for bucket in client_buckets.values():
        months_active = len(bucket['months'])
        amount_total = float(bucket['amount_total'])
        fee_total = float(bucket['fee_total'])
        client_rows.append(
            {
                'client_code': bucket['client_code'],
                'client_name': bucket['client_name'],
                'orders': int(bucket['orders']),
                'agency_orders': int(bucket['agency_orders']),
                'packages': int(bucket['packages']),
                'amount_total': amount_total,
                'amount_total_show': _fmt_money(amount_total),
                'fee_total': fee_total,
                'fee_total_show': _fmt_money(fee_total),
                'months_active': months_active,
                'avg_orders_per_month_show': _fmt_decimal(bucket['orders'] / months_active if months_active else 0.0),
                'last_activity': bucket['last_activity'].strftime('%d/%m/%Y') if bucket['last_activity'] else '-',
            }
        )
    sort_key = sort_by if sort_by in ('orders', 'packages', 'amount_total') else 'amount_total'
    client_rows.sort(key=lambda row: (-row[sort_key], -row['amount_total'], -row['orders'], row['client_name']))

    max_client_chart_value = 0.0
    for row in client_rows:
        try:
            value = float(row.get(sort_key, 0) or 0)
        except Exception:
            value = 0.0
        row['chart_value'] = value
        if sort_key == 'amount_total':
            row['chart_value_show'] = row.get('amount_total_show', '0,00 €')
        else:
            row['chart_value_show'] = str(int(value))
        if value > max_client_chart_value:
            max_client_chart_value = value

    for row in client_rows:
        value = float(row.get('chart_value', 0) or 0)
        row['chart_width_pct'] = 0 if max_client_chart_value <= 0 else round((value / max_client_chart_value) * 100, 1)

    if client_view == 'top10':
        client_rows = client_rows[:10]

    chart_metric = chart_metric if chart_metric in ('orders', 'packages', 'amount_total') else 'orders'
    max_chart_value = 0.0
    for row in monthly_rows:
        try:
            value = float(row.get(chart_metric, 0) or 0)
        except Exception:
            value = 0.0
        row['chart_value'] = value
        if chart_metric == 'amount_total':
            row['chart_value_show'] = row.get('amount_total_show', '0,00 €')
        else:
            row['chart_value_show'] = str(int(value))
        if value > max_chart_value:
            max_chart_value = value

    for row in monthly_rows:
        value = float(row.get('chart_value', 0) or 0)
        row['chart_width_pct'] = 0 if max_chart_value <= 0 else round((value / max_chart_value) * 100, 1)

    return {
        'summary': summary,
        'monthly_rows': monthly_rows,
        'client_rows': client_rows,
        'selected_month_no': selected_month_no,
    }


@router.get('/statistics', response_class=HTMLResponse)
def statistics_page(request: Request, year: Optional[int] = None, month: str = 'all', sort_by: str = 'amount_total', client_view: str = 'all', chart_metric: str = 'orders'):
    years = _available_years()
    selected_year = int(year or years[0])
    if selected_year not in years:
        years.append(selected_year)
        years = sorted(set(years), reverse=True)
    month_filter = str(month or 'all')
    sort_by = str(sort_by or 'amount_total')
    if sort_by not in ('orders', 'packages', 'amount_total'):
        sort_by = 'amount_total'
    client_view = 'top10' if str(client_view or '').lower() == 'top10' else 'all'
    chart_metric = str(chart_metric or 'orders')
    if chart_metric not in ('orders', 'packages', 'amount_total'):
        chart_metric = 'orders'
    stats = _build_statistics(selected_year, month_filter, sort_by=sort_by, client_view=client_view, chart_metric=chart_metric)
    month_options = [{'value': 'all', 'label': 'Todo el año'}] + [
        {'value': str(month_no), 'label': _month_label(month_no)} for month_no in range(1, 13)
    ]
    selected_month_label = 'Todo el año' if stats['selected_month_no'] is None else _month_label(stats['selected_month_no'])
    return _templates.TemplateResponse(
        request,
        'statistics.html',
        {
            'request': request,
            'title': 'Estadísticas',
            'year': selected_year,
            'month': month_filter,
            'years': years,
            'month_options': month_options,
            'selected_month_label': selected_month_label,
            'sort_by': sort_by,
            'client_view': client_view,
            'chart_metric': chart_metric,
            'chart_metric_options': [
                {'value': 'orders', 'label': 'Pedidos'},
                {'value': 'packages', 'label': 'Bultos'},
                {'value': 'amount_total', 'label': 'Importe HT'},
            ],
            'sort_options': [
                {'value': 'orders', 'label': 'Pedidos'},
                {'value': 'packages', 'label': 'Bultos'},
                {'value': 'amount_total', 'label': 'Importe HT'},
            ],
            'summary': stats['summary'],
            'monthly_rows': stats['monthly_rows'],
            'client_rows': stats['client_rows'],
        },
    )





