from __future__ import annotations

import re

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session


_VALID_ROUTE_DAY_CODES = {'L', 'M', 'X', 'J', 'V'}
_UNSET = Ellipsis


def _clean_route_day_code(value) -> str | None:
    raw = str(value or '').strip().upper()
    if raw in _VALID_ROUTE_DAY_CODES:
        return raw
    return None


def _clean_route_time(value) -> str | None:
    raw = str(value or '').strip()
    if not raw:
        return None
    if re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', raw):
        return raw
    return None


def _clean_route_checkbox(value) -> bool:
    if isinstance(value, bool):
        return value
    raw = str(value or '').strip().lower()
    return raw in {'1', 'true', 'on', 'yes', 'si'}


def get_route_stop_details(engine, select, RouteStopModel, route_id: int) -> dict[str, dict[str, str | int | bool | None]]:
    with Session(engine) as s:
        rows = s.execute(select(RouteStopModel).where(RouteStopModel.route_id == route_id)).scalars().all()
    return {
        row.order_no: {
            'position': int(row.position),
            'route_day_code': _clean_route_day_code(getattr(row, 'route_day_code', None)),
            'route_time': _clean_route_time(getattr(row, 'route_time', None)),
            'route_km': getattr(row, 'route_km', None),
            'route_segment_time': _clean_route_time(getattr(row, 'route_segment_time', None)),
            'alb_ready': bool(getattr(row, 'alb_ready', False)),
            'contacted': bool(getattr(row, 'contacted', False)),
        }
        for row in rows
    }



def get_route_positions(engine, select, RouteStopModel, route_id: int) -> dict[str, int]:
    details = get_route_stop_details(engine, select, RouteStopModel, route_id)
    return {order_no: int(data.get('position') or 0) for order_no, data in details.items()}



def _clean_route_km(value) -> int | None:
    raw = str(value or '').strip()
    if not raw:
        return None
    try:
        km = int(raw)
    except Exception:
        return None
    return km if km >= 0 else None



def _clean_route_name(value) -> str | None:
    raw = str(value or '').strip()
    if not raw:
        return None
    return raw[:60]


def _clean_route_agency(value) -> str | None:
    raw = str(value or '').strip()
    if not raw:
        return None
    return raw[:80]



def get_route_by_id(engine, RouteModel, route_id: int):
    with Session(engine) as s:
        return s.get(RouteModel, route_id)



def get_first_route_for_day(engine, select, RouteModel, day: str):
    with Session(engine) as s:
        return s.execute(
            select(RouteModel)
            .where(RouteModel.day == day)
            .order_by(RouteModel.sort_index.asc(), RouteModel.id.asc())
        ).scalars().first()



def get_routes_for_day(engine, select, RouteModel, day: str):
    with Session(engine) as s:
        return s.execute(
            select(RouteModel)
            .where(RouteModel.day == day)
            .order_by(RouteModel.sort_index.asc(), RouteModel.id.asc())
        ).scalars().all()



def ensure_default_route_for_day(engine, select_fn, RouteModel, day: str, OrderModel=None, RouteStopModel=None, RouteDayMetaModel=None):
    route = get_first_route_for_day(engine, select_fn, RouteModel, day)
    if route is None:
        route = create_route_for_day(engine, select_fn, RouteModel, day)
    with Session(engine) as s:
        route_db = s.get(RouteModel, route.id)
        if route_db is None:
            return route
        if RouteDayMetaModel is not None:
            meta = s.get(RouteDayMetaModel, day)
            if meta is not None:
                if getattr(route_db, 'name', None) in (None, '') and getattr(meta, 'route_name', None):
                    route_db.name = meta.route_name
                if getattr(route_db, 'return_to_base_km', None) is None and getattr(meta, 'return_to_base_km', None) is not None:
                    route_db.return_to_base_km = meta.return_to_base_km
                if getattr(route_db, 'route_cost', None) is None and getattr(meta, 'route_cost', None) is not None:
                    route_db.route_cost = meta.route_cost
                if getattr(route_db, 'route_agency', None) in (None, '') and getattr(meta, 'route_agency', None):
                    route_db.route_agency = meta.route_agency
        if OrderModel is not None:
            stmt = select_fn(OrderModel).where(OrderModel.route_id == None).where(OrderModel.ship_date != None)
            if hasattr(OrderModel, 'is_agency'):
                stmt = stmt.where(or_(OrderModel.is_agency == None, OrderModel.is_agency == False))
            orders = s.execute(stmt).scalars().all()
            for order in orders:
                if order.ship_date and order.ship_date.date().isoformat() == day:
                    order.route_id = route_db.id
        if RouteStopModel is not None:
            stops = s.execute(select_fn(RouteStopModel).where(RouteStopModel.route_id == None).where(RouteStopModel.day == day)).scalars().all()
            for stop in stops:
                stop.route_id = route_db.id
        s.commit()
        s.refresh(route_db)
        return route_db



def create_route_for_day(engine, select_fn, RouteModel, day: str, name: str | None = None):
    with Session(engine) as s:
        current_max = s.execute(
            select_fn(RouteModel.sort_index)
            .where(RouteModel.day == day)
            .order_by(RouteModel.sort_index.desc(), RouteModel.id.desc())
        ).scalars().first()
        route = RouteModel(day=day, sort_index=(int(current_max or 0) + 1), name=_clean_route_name(name))
        s.add(route)
        s.commit()
        s.refresh(route)
        return route



def delete_empty_route(engine, select_fn, delete_fn, RouteModel, OrderModel, RouteStopModel, route_id: int, RouteDayMetaModel=None):
    with Session(engine) as s:
        route = s.get(RouteModel, route_id)
        if route is None:
            return {'deleted': False, 'reason': 'not_found', 'day': None, 'remaining_route_id': None}

        day = route.day
        order_exists = s.execute(
            select_fn(OrderModel.order_no).where(OrderModel.route_id == route_id)
        ).first()
        if order_exists:
            return {'deleted': False, 'reason': 'not_empty', 'day': day, 'remaining_route_id': route_id}

        s.execute(delete_fn(RouteStopModel).where(RouteStopModel.route_id == route_id))
        s.delete(route)
        s.flush()

        remaining_routes = s.execute(
            select_fn(RouteModel)
            .where(RouteModel.day == day)
            .order_by(RouteModel.sort_index.asc(), RouteModel.id.asc())
        ).scalars().all()
        for idx, item in enumerate(remaining_routes, start=1):
            item.sort_index = idx

        remaining_route_id = remaining_routes[0].id if remaining_routes else None
        if not remaining_routes:
            s.execute(
                delete_fn(RouteStopModel)
                .where(RouteStopModel.day == day)
                .where(RouteStopModel.route_id == None)
            )
            if RouteDayMetaModel is not None:
                meta = s.get(RouteDayMetaModel, day)
                if meta is not None:
                    s.delete(meta)
        s.commit()
        return {'deleted': True, 'reason': None, 'day': day, 'remaining_route_id': remaining_route_id}



def get_route_meta(engine, RouteModel, route_id: int) -> dict[str, int | str | bool | None]:
    with Session(engine) as s:
        row = s.get(RouteModel, route_id)
    if not row:
        return {'return_to_base_km': None, 'route_cost': None, 'route_agency': None, 'route_name': None, 'is_contracted': False, 'day': None, 'sort_index': None}
    return {
        'return_to_base_km': _clean_route_km(getattr(row, 'return_to_base_km', None)),
        'route_cost': _clean_route_km(getattr(row, 'route_cost', None)),
        'route_agency': _clean_route_agency(getattr(row, 'route_agency', None)),
        'route_driver': _clean_route_agency(getattr(row, 'route_driver', None)),
        'route_name': _clean_route_name(getattr(row, 'name', None)),
        'is_contracted': bool(getattr(row, 'is_contracted', False)),
        'day': getattr(row, 'day', None),
        'sort_index': getattr(row, 'sort_index', None),
    }



def save_route_meta(engine, RouteModel, route_id: int, return_to_base_km=None, route_name=None, route_cost=None, route_agency=None, route_driver=None, is_contracted=_UNSET) -> None:
    with Session(engine) as s:
        row = s.get(RouteModel, route_id)
        if row is None:
            return
        row.return_to_base_km = _clean_route_km(return_to_base_km)
        row.route_cost = _clean_route_km(route_cost)
        row.route_agency = _clean_route_agency(route_agency)
        row.route_driver = _clean_route_agency(route_driver)
        row.name = _clean_route_name(route_name)
        if is_contracted is not _UNSET:
            row.is_contracted = bool(is_contracted)
        s.commit()



def route_stop_key(order, norm_fn) -> str:
    address = norm_fn(getattr(order, 'address_line', None)).upper()
    postal_city = norm_fn(getattr(order, 'postal_city', None)).upper()
    if address or postal_city:
        return f'{address}|{postal_city}'
    return f'ORDER::{getattr(order, "order_no", "")}'



def build_visible_stop_numbers(orders, norm_fn) -> dict[str, int]:
    stop_numbers: dict[str, int] = {}
    prev_key = None
    current_stop = 0
    for order in orders:
        stop_key = route_stop_key(order, norm_fn)
        if stop_key != prev_key:
            current_stop += 1
            prev_key = stop_key
        stop_numbers[getattr(order, 'order_no')] = current_stop
    return stop_numbers



def save_route_positions(engine, delete_fn, RouteStopModel, route_id: int, day: str, positions: dict[str, int], stop_meta: dict[str, dict[str, str | bool | None]] | None = None) -> None:
    stop_meta = stop_meta or {}
    with Session(engine) as s:
        s.execute(delete_fn(RouteStopModel).where(RouteStopModel.route_id == route_id))
        for order_no, pos in positions.items():
            meta = stop_meta.get(order_no) or {}
            s.add(
                RouteStopModel(
                    day=day,
                    route_id=route_id,
                    order_no=order_no,
                    position=int(pos),
                    route_day_code=_clean_route_day_code(meta.get('route_day_code')),
                    route_time=_clean_route_time(meta.get('route_time')),
                    route_km=_clean_route_km(meta.get('route_km')),
                    route_segment_time=_clean_route_time(meta.get('route_segment_time')),
                    alb_ready=_clean_route_checkbox(meta.get('alb_ready')),
                    contacted=_clean_route_checkbox(meta.get('contacted')),
                )
            )
        s.commit()


def columns_for_sheet(sheet_type: str) -> list[dict]:
    if sheet_type == "seguimiento":
        return [
            {"key": "num_show", "label": "NUM", "th_class": "w-num", "td_class": "mono"},
            {"key": "cliente_show", "label": "CLIENTE", "th_class": "w-cliente", "td_class": ""},
            {"key": "direccion_show", "label": "DIRECCION", "th_class": "w-dir", "td_class": ""},
            {"key": "telefono_show", "label": "TELEFONO", "th_class": "w-tel", "td_class": "mono"},
            {"key": "orden_show", "label": "ORDEN", "th_class": "w-orden center", "td_class": "center mono"},
            {"key": "pedido_show", "label": "PEDIDO", "th_class": "w-pedido", "td_class": "mono"},
            {"key": "bult", "label": "BULT", "th_class": "w-bult center", "td_class": "center mono"},
            {"key": "l", "label": "L", "th_class": "w-dim center", "td_class": "center mono"},
            {"key": "an", "label": "AN", "th_class": "w-dim center", "td_class": "center mono"},
            {"key": "al", "label": "AL", "th_class": "w-dim center", "td_class": "center mono"},
            {"key": "km_tramo_show", "label": "KM TRAMO", "th_class": "w-km center", "td_class": "center mono"},
            {"key": "tiempo_tramo_show", "label": "TIEMPO TRAMO", "th_class": "w-time center", "td_class": "center mono"},
            {"key": "dia_show", "label": "DIA", "th_class": "w-day center", "td_class": "center mono"},
            {"key": "hora_show", "label": "HORA", "th_class": "w-hour center", "td_class": "center mono"},
            {"key": "obs", "label": "OBSERVACIONES", "th_class": "w-obs", "td_class": ""},
        ]

    if sheet_type == "contabilidad":
        return [
            {"key": "num_show", "label": "NUM", "th_class": "w-num", "td_class": "mono"},
            {"key": "cliente_show", "label": "CLIENTE", "th_class": "w-cliente", "td_class": ""},
            {"key": "direccion_show", "label": "DIRECCION", "th_class": "w-dir", "td_class": ""},
            {"key": "pedido_show", "label": "PEDIDO", "th_class": "w-pedido", "td_class": "mono"},
            {"key": "bult", "label": "BULT", "th_class": "w-bult center", "td_class": "center mono"},
            {"key": "l", "label": "L", "th_class": "w-dim center", "td_class": "center mono"},
            {"key": "an", "label": "AN", "th_class": "w-dim center", "td_class": "center mono"},
            {"key": "al", "label": "AL", "th_class": "w-dim center", "td_class": "center mono"},
            {"key": "importe_ht_show", "label": "IMPORTE (HT)", "th_class": "w-imp center", "td_class": "center mono"},
            {"key": "portes_show", "label": "PORTES", "th_class": "w-portes center", "td_class": "center mono"},
            {"key": "obs", "label": "OBSERVACIONES", "th_class": "w-obs", "td_class": ""},
        ]

    if sheet_type == "taller":
        return [
            {"key": "orden_show", "label": "ORDEN", "th_class": "w-orden center", "td_class": "center mono"},
            {"key": "num_show", "label": "NUM", "th_class": "w-num", "td_class": "mono"},
            {"key": "cliente_show", "label": "CLIENTE", "th_class": "w-cliente", "td_class": ""},
            {"key": "pedido_show", "label": "PEDIDO", "th_class": "w-pedido", "td_class": "mono"},
            {"key": "bult", "label": "BULT", "th_class": "w-bult center", "td_class": "center mono"},
            {"key": "l", "label": "L", "th_class": "w-dim center", "td_class": "center mono"},
            {"key": "an", "label": "AN", "th_class": "w-dim center", "td_class": "center mono"},
            {"key": "al", "label": "AL", "th_class": "w-dim center", "td_class": "center mono"},
            {"key": "obs", "label": "OBSERVACIONES", "th_class": "w-obs", "td_class": ""},
        ]

    return [
        {"key": "orden_show", "label": "ORDEN", "th_class": "w-orden center", "td_class": "center mono"},
        {"key": "num_show", "label": "NUM", "th_class": "w-num", "td_class": "mono"},
        {"key": "pale_show", "label": "PALE", "th_class": "w-pale", "td_class": "mono"},
        {"key": "cliente_show", "label": "CLIENTE", "th_class": "w-cliente", "td_class": ""},
        {"key": "direccion_show", "label": "DIRECCION", "th_class": "w-dir", "td_class": ""},
        {"key": "alb_show", "label": "ALB", "th_class": "w-dim center", "td_class": "center mono"},
        {"key": "pedido_show", "label": "PEDIDO", "th_class": "w-pedido", "td_class": "mono"},
        {"key": "bult", "label": "BULT", "th_class": "w-bult center", "td_class": "center mono"},
        {"key": "l", "label": "L", "th_class": "w-dim center", "td_class": "center mono"},
        {"key": "an", "label": "AN", "th_class": "w-dim center", "td_class": "center mono"},
        {"key": "al", "label": "AL", "th_class": "w-dim center", "td_class": "center mono"},
        {"key": "obs", "label": "OBSERVACIONES", "th_class": "w-obs", "td_class": ""},
    ]


def route_orders_for_route(s, OrderModel, select, order_nos: list[str], route_id: int):
    return s.execute(
        select(OrderModel)
        .where(OrderModel.order_no.in_(order_nos))
        .where(OrderModel.route_id == route_id)
    ).scalars().all()



def mark_route_orders_delivered(s, OrderModel, select, order_nos: list[str], route_id: int, delivery_dt):
    orders = route_orders_for_route(s, OrderModel, select, order_nos, route_id)
    for order in orders:
        order.delivery_date = delivery_dt
    s.commit()
    return orders



def clear_route_orders_delivery(s, OrderModel, select, order_nos: list[str], route_id: int):
    orders = route_orders_for_route(s, OrderModel, select, order_nos, route_id)
    for order in orders:
        order.delivery_date = None
    s.commit()
    return orders



def move_route_orders(s, OrderModel, RouteStopModel, select, delete_fn, order_nos: list[str], source_route_id: int, target_day, target_route_id: int):
    orders = route_orders_for_route(s, OrderModel, select, order_nos, source_route_id)
    target_day_iso = target_day.date().isoformat() if hasattr(target_day, 'date') else str(target_day)
    for order in orders:
        order.ship_date = target_day
        order.route_id = target_route_id
    s.execute(delete_fn(RouteStopModel).where(RouteStopModel.order_no.in_(order_nos)))
    s.commit()
    return orders



def move_orders_between_routes(s, OrderModel, RouteStopModel, select, delete_fn, order_nos: list[str], source_route_id: int, target_route_id: int):
    orders = route_orders_for_route(s, OrderModel, select, order_nos, source_route_id)
    for order in orders:
        order.route_id = target_route_id
    s.execute(delete_fn(RouteStopModel).where(RouteStopModel.order_no.in_(order_nos)))
    s.commit()
    return orders



def move_whole_route(s, RouteModel, OrderModel, RouteStopModel, select_fn, route_id: int, target_day):
    route = s.get(RouteModel, route_id)
    if route is None:
        return None

    target_day_iso = target_day.date().isoformat() if hasattr(target_day, 'date') else str(target_day)
    source_day = route.day
    if target_day_iso == source_day:
        return route

    target_max = s.execute(
        select_fn(RouteModel.sort_index)
        .where(RouteModel.day == target_day_iso)
        .order_by(RouteModel.sort_index.desc(), RouteModel.id.desc())
    ).scalars().first()

    orders = s.execute(select_fn(OrderModel).where(OrderModel.route_id == route_id)).scalars().all()
    for order in orders:
        order.ship_date = target_day

    stops = s.execute(select_fn(RouteStopModel).where(RouteStopModel.route_id == route_id)).scalars().all()
    for stop in stops:
        stop.day = target_day_iso

    route.day = target_day_iso
    route.sort_index = int(target_max or 0) + 1

    remaining_source_routes = s.execute(
        select_fn(RouteModel)
        .where(RouteModel.day == source_day)
        .order_by(RouteModel.sort_index.asc(), RouteModel.id.asc())
    ).scalars().all()
    for idx, item in enumerate(remaining_source_routes, start=1):
        item.sort_index = idx

    s.commit()
    s.refresh(route)
    return route



def load_route_orders_and_packages(s, OrderModel, PackageModel, select, route_id: int, saved_pos: dict[str, int]):
    orders = s.execute(
        select(OrderModel).where(OrderModel.route_id == route_id)
    ).scalars().all()

    def _sort_key(order):
        if order.order_no in saved_pos:
            return (0, int(saved_pos[order.order_no]))
        return (1, order.order_no)

    orders.sort(key=_sort_key)
    order_nos = [order.order_no for order in orders]

    packages_by_order: dict[str, list] = {}
    if order_nos:
        packages = s.execute(
            select(PackageModel).where(PackageModel.order_no.in_(order_nos)).order_by(PackageModel.id.asc())
        ).scalars().all()
        for package in packages:
            packages_by_order.setdefault(package.order_no, []).append(package)

    return orders, packages_by_order


def build_route_segments_for_sheet(engine, SessionCls, routing_service, OrderModel, ClientModel, select, sheet_type: str, orders, day: str, build_geocode_query_fn, find_client_fn, copy_client_geo_fn, round_up_minutes_fn, fmt_duration_minutes_fn, norm_fn, logger):
    seg_by_order_no: dict[str, dict] = {}
    if sheet_type != "seguimiento" or not routing_service or not orders:
        return seg_by_order_no

    queries: list[str] = []
    all_have_address = True
    for order in orders:
        query = build_geocode_query_fn(order.address_line, order.postal_city)
        if not query:
            all_have_address = False
        queries.append(query)

    if not all_have_address:
        return seg_by_order_no

    origin_coord = None
    try:
        origin_coord = routing_service.geocode_address("C/ Forja 1, 28946 Fuenlabrada, Madrid")
    except Exception as e:
        logger.warning("ORS origen no disponible para hoja %s de %s: %s", sheet_type, day, repr(e))
        origin_coord = None

    if origin_coord is None:
        return seg_by_order_no

    dest_coords: list[tuple[float, float]] = []
    coords_ok = True

    with SessionCls(engine) as s2:
        for order, query in zip(orders, queries):
            db_order = s2.get(OrderModel, order.order_no)
            if not db_order:
                coords_ok = False
                break

            if db_order.geo_lon is not None and db_order.geo_lat is not None and (db_order.geo_query or "") == query:
                dest_coords.append((float(db_order.geo_lon), float(db_order.geo_lat)))
                continue

            client_for_order = find_client_fn(s2, ClientModel, db_order.client_code, db_order.client_name)
            if client_for_order and copy_client_geo_fn(db_order, client_for_order):
                dest_coords.append((float(db_order.geo_lon), float(db_order.geo_lat)))
                continue

            try:
                lon, lat = routing_service.geocode_address(query)
                db_order.geo_lon = float(lon)
                db_order.geo_lat = float(lat)
                db_order.geo_query = query
                dest_coords.append((float(lon), float(lat)))
            except Exception as e:
                logger.warning("ORS geocode fallido en hoja %s de %s pedido %s query=%s error=%s", sheet_type, day, order.order_no, query, repr(e))
                coords_ok = False
                break

        if coords_ok:
            try:
                s2.commit()
            except Exception:
                pass

    if not coords_ok or len(dest_coords) != len(orders):
        return seg_by_order_no

    try:
        segments = routing_service.calculate_route_segments_coords(
            origin_coord=origin_coord,
            dest_coords=dest_coords,
            dest_labels=queries,
        )
    except Exception as e:
        logger.warning("ORS calculo de tramos fallido en hoja %s de %s: %s", sheet_type, day, repr(e))
        segments = []

    if segments and len(segments) == len(orders):
        for i, order in enumerate(orders):
            seg = dict(segments[i] or {})
            mins_raw = None
            try:
                mins_raw = int(seg.get("minutes")) if seg.get("minutes") is not None else None
            except Exception:
                mins_raw = None
            mins_round = round_up_minutes_fn(mins_raw, 10)
            seg["duration"] = fmt_duration_minutes_fn(mins_round)
            seg_by_order_no[order.order_no] = seg

    return seg_by_order_no



def build_route_sheet_rows(orders, packages_by_order: dict[str, list], saved_pos: dict[str, int], seg_by_order_no: dict[str, dict], stop_details: dict[str, dict[str, str | int | None]], norm_fn, estimate_package_weight_relaxed_fn):
    total_packages = 0
    total_weight = 0.0
    rows: list[dict] = []
    visible_stop_numbers = build_visible_stop_numbers(orders, norm_fn)

    for idx, order in enumerate(orders, start=1):
        order_pos = int(visible_stop_numbers.get(order.order_no, idx))
        ref_up = norm_fn(order.reference).upper()
        pedido = f"{order.order_no} - {ref_up}" if ref_up else order.order_no

        addr = norm_fn(f"{norm_fn(order.address_line)} {norm_fn(order.postal_city)}") or "-"
        num = norm_fn(order.client_code) or "-"
        cliente = norm_fn(order.client_name) or "-"
        telefono = norm_fn(order.phone) or "-"
        importe_ht = norm_fn(order.amount_ht) or "-"
        portes = norm_fn(order.transport_fee) or "-"

        stop_meta = stop_details.get(order.order_no) or {}
        alb = "SI" if bool(stop_meta.get("alb_ready")) else ""
        seg = seg_by_order_no.get(order.order_no) or {}
        km_value = stop_meta.get("route_km")
        km_tramo = "-" if km_value in (None, "") else str(km_value)
        tiempo_tramo = norm_fn(stop_meta.get("route_segment_time")) or "-"
        dia = norm_fn(stop_meta.get("route_day_code")) or "-"
        hora = norm_fn(stop_meta.get("route_time")) or "-"
        if km_tramo == "-" and seg:
            try:
                km_raw = seg.get("km")
                if km_raw is not None:
                    km_tramo = f"{float(km_raw):.1f}"
            except Exception:
                km_tramo = "-"
        if tiempo_tramo == "-":
            dur = norm_fn(seg.get("duration"))
            if dur:
                tiempo_tramo = dur

        order_info = norm_fn(getattr(order, "info_text", None))
        pkg_rows = packages_by_order.get(order.order_no, []) or [None]

        for package in pkg_rows:
            if package is None:
                qty = 0
                pale = "-"
                l = "-"
                an = "-"
                al = "-"
                obs = "-"
            else:
                qty = int(package.qty or 0)
                total_packages += qty

                pale = norm_fn(package.pallet) or "-"
                l = str(int(package.length_cm)) if package.length_cm is not None else "-"
                an = str(int(package.width_cm)) if package.width_cm is not None else "-"
                al = str(int(package.height_cm)) if package.height_cm is not None else "-"

                unit = estimate_package_weight_relaxed_fn(
                    package.length_cm, package.width_cm, package.height_cm, package.package_type
                )
                total_weight += float(unit) * float(qty)

                obs_parts = []
                ptype = norm_fn(package.package_type)
                if ptype and ptype.lower() != "normal":
                    obs_parts.append(f"[{ptype}]")
                pinfo = norm_fn(package.package_info)
                if pinfo:
                    obs_parts.append(pinfo)
                obs = " ".join(obs_parts) if obs_parts else "-"

            rows.append(
                {
                    "num": num,
                    "pale": pale,
                    "cliente": cliente,
                    "direccion": addr,
                    "telefono": telefono,
                    "alb": alb,
                    "orden": str(order_pos),
                    "pedido": pedido,
                    "bult": str(qty),
                    "l": l,
                    "an": an,
                    "al": al,
                    "obs": obs,
                    "info_text": order_info,
                    "km_tramo": km_tramo,
                    "tiempo_tramo": tiempo_tramo,
                    "dia": dia,
                    "hora": hora,
                    "importe_ht": importe_ht,
                    "portes": portes,
                    "client_key": cliente,
                }
            )

    prev = None
    for row in rows:
        row["client_break"] = bool(prev is not None and row["client_key"] != prev.get("client_key"))
        row["num_show"] = row.get("num", "")
        row["pale_show"] = row.get("pale", "")
        row["alb_show"] = row.get("alb", "")

        for key in (
            "cliente",
            "direccion",
            "telefono",
            "orden",
            "pedido",
            "km_tramo",
            "tiempo_tramo",
            "dia",
            "hora",
            "importe_ht",
            "portes",
        ):
            show_key = f"{key}_show"
            if key == 'orden':
                if prev is not None and row.get(key) == prev.get(key) and row.get('pedido') == prev.get('pedido'):
                    row[show_key] = ""
                else:
                    row[show_key] = row.get(key, "")
            elif prev is not None and row.get(key) == prev.get(key):
                row[show_key] = ""
            else:
                row[show_key] = row.get(key, "")

        prev = row

    return rows, total_packages, total_weight

