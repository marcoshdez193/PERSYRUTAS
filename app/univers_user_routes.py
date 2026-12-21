from datetime import date, datetime, timedelta

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import and_, func, select


router = APIRouter()

_templates = _engine = _Route = _Order = _Package = _RouteStop = None
_UniversOrderSync = _UniversOrderMark = _Session = None
_list_order_attachments = None


def configure(**deps):
    globals().update({f'_{name}': value for name, value in deps.items()})


def _week_range(today: date | None = None) -> tuple[str, str]:
    today = today or date.today()
    monday = today - timedelta(days=today.weekday())
    return monday.isoformat(), (monday + timedelta(days=6)).isoformat()


def _current_routes(session):
    week_start, week_end = _week_range()
    return session.execute(
        select(
            _Route.id,
            _Route.day,
            _Route.name,
            func.count(func.distinct(_Order.order_no)).label('order_count'),
        )
        .join(_Order, _Order.route_id == _Route.id)
        .where(_Route.day.between(week_start, week_end), _Order.visible_univers.is_(True))
        .group_by(_Route.id, _Route.day, _Route.name)
        .order_by(_Route.day, _Route.sort_index, _Route.id)
    ).all()


@router.get('/univers', response_class=HTMLResponse)
def univers_home(request: Request):
    with _Session(_engine) as session:
        routes = _current_routes(session)
    week_start, week_end = _week_range()
    return _templates.TemplateResponse(
        request,
        'univers_home.html',
        {
            'request': request,
            'routes': routes,
            'week_start': datetime.strptime(week_start, '%Y-%m-%d').strftime('%d/%m/%Y'),
            'week_end': datetime.strptime(week_end, '%Y-%m-%d').strftime('%d/%m/%Y'),
        },
    )


def _route_is_available(session, route_id: int):
    return next((row for row in _current_routes(session) if row.id == route_id), None)


@router.get('/univers/routes/{route_id}', response_class=HTMLResponse)
def univers_route(request: Request, route_id: int):
    username = request.state.user['username']
    with _Session(_engine) as session:
        route = _route_is_available(session, route_id)
        if route is None:
            return RedirectResponse('/univers?notice=Ruta+no+disponible&notice_type=error', status_code=303)

        rows = session.execute(
            select(
                _Order.client_name.label('client'),
                _Order.address_line,
                _Order.postal_city,
                _Order.phone,
                _Order.order_no,
                _Order.reference,
                _Order.info_text,
                _Order.delivery_date,
                _Package.qty,
                _Package.length_cm,
                _Package.width_cm,
                _Package.height_cm,
                _Package.package_type,
                _Package.package_info,
                _RouteStop.route_day_code,
                _RouteStop.route_time,
                _RouteStop.contacted,
                _UniversOrderMark.order_no.label('marked_order_no'),
            )
            .outerjoin(_Package, _Package.order_no == _Order.order_no)
            .outerjoin(
                _RouteStop,
                and_(_RouteStop.route_id == route_id, _RouteStop.order_no == _Order.order_no),
            )
            .outerjoin(
                _UniversOrderMark,
                and_(_UniversOrderMark.username == username, _UniversOrderMark.order_no == _Order.order_no),
            )
            .where(_Order.route_id == route_id, _Order.visible_univers.is_(True))
            .order_by(_RouteStop.position, _Order.order_no, _Package.id)
        ).all()

    safe_rows = []
    previous_order = None
    shown_clients = set()
    for row in rows:
        info_text = str(row.info_text).strip() if getattr(row, 'info_text', None) and str(row.info_text).strip() else ''
        observations = [value for value in (row.package_type, row.package_info) if value and str(value).strip() and str(value).strip().lower() != 'normal']
        first_for_order = row.order_no != previous_order
        client_key = str(row.client or '').strip().casefold()
        show_client = first_for_order and client_key not in shown_clients
        if show_client and client_key:
            shown_clients.add(client_key)
        is_delivered = row.delivery_date is not None
        safe_rows.append({
            'client': (row.client or '-') if show_client else '',
            'address': (' '.join(value for value in (row.address_line, row.postal_city) if value) or '-') if first_for_order else '',
            'phone': (row.phone or '-') if first_for_order else '',
            'order_no': row.order_no,
            'order_display': f'{row.order_no}-{row.reference}' if row.reference else row.order_no,
            'packages': int(row.qty or 0),
            'length': row.length_cm if row.length_cm is not None else '-',
            'width': row.width_cm if row.width_cm is not None else '-',
            'height': row.height_cm if row.height_cm is not None else '-',
            'day': '' if is_delivered else (row.route_day_code or '-'),
            'time': '' if is_delivered else (row.route_time or '-'),
            'info_text': info_text if first_for_order else '',
            'observations': ' · '.join(str(value).strip() for value in observations) or ('-' if not (first_for_order and info_text) else ''),
            'delivery_date': row.delivery_date.strftime('%d/%m/%Y') if row.delivery_date else '',
            'contacted': bool(getattr(row, 'contacted', False)),
            'delivered': is_delivered,
            'marked': is_delivered,
            'first_for_order': first_for_order,
            'attachment_count': len(_list_order_attachments(row.order_no)) if first_for_order else 0,
        })
        previous_order = row.order_no

    return _templates.TemplateResponse(
        request,
        'univers_route.html',
        {'request': request, 'route': route, 'rows': safe_rows},
    )


@router.post('/univers/routes/{route_id}/orders/{order_no}/toggle')
def toggle_univers_order(request: Request, route_id: int, order_no: str):
    username = request.state.user['username']
    with _Session(_engine) as session:
        if _route_is_available(session, route_id) is None:
            return RedirectResponse('/univers?notice=Ruta+no+disponible&notice_type=error', status_code=303)
        allowed = session.execute(
            select(_Order.order_no)
            .where(_Order.route_id == route_id, _Order.order_no == order_no, _Order.visible_univers.is_(True))
        ).scalar_one_or_none()
        if not allowed:
            return RedirectResponse('/univers?notice=Pedido+no+disponible&notice_type=error', status_code=303)
        mark = session.get(_UniversOrderMark, (username, order_no))
        if mark:
            session.delete(mark)
        else:
            session.add(_UniversOrderMark(username=username, order_no=order_no))
        session.commit()
    return RedirectResponse(f'/univers/routes/{route_id}', status_code=303)
