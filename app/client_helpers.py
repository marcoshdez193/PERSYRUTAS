from __future__ import annotations

from datetime import datetime
from difflib import SequenceMatcher
import re
from typing import Optional

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.web_helpers import (
    _address_tokens,
    _build_geocode_query,
    _compose_address,
    _norm,
    _postal_code_from_tokens,
    _safe_client_orders_status,
    normalize_address,
)


def _client_name_key(value: Optional[str]) -> str:
    return ' '.join(_norm(value).casefold().split())


def _client_name_tokens(value: Optional[str]) -> list[str]:
    return re.findall(r'[a-z0-9]+', _client_name_key(value))


def _client_name_score(client_name: Optional[str], target_name: Optional[str]) -> tuple[int, float, int]:
    candidate = _client_name_key(client_name)
    target = _client_name_key(target_name)
    if not candidate or not target:
        return (0, 0.0, 0)
    if candidate == target:
        return (4, 1.0, -abs(len(candidate) - len(target)))

    candidate_tokens = _client_name_tokens(candidate)
    target_tokens = _client_name_tokens(target)
    if candidate_tokens and target_tokens:
        candidate_set = set(candidate_tokens)
        target_set = set(target_tokens)
        shared = len(candidate_set.intersection(target_set))
        if shared:
            if target_set.issubset(candidate_set) or candidate_set.issubset(target_set):
                ratio = SequenceMatcher(None, candidate, target).ratio()
                return (3, ratio, -abs(len(candidate) - len(target)))
            ratio = shared / max(len(candidate_set), len(target_set))
            if ratio >= 0.75:
                seq_ratio = SequenceMatcher(None, candidate, target).ratio()
                return (2, seq_ratio, shared)

    if target in candidate or candidate in target:
        ratio = SequenceMatcher(None, candidate, target).ratio()
        return (2, ratio, -abs(len(candidate) - len(target)))

    ratio = SequenceMatcher(None, candidate, target).ratio()
    if ratio >= 0.86:
        return (1, ratio, -abs(len(candidate) - len(target)))
    return (0, ratio, 0)


def _pick_best_client_by_name(rows: list, client_name: Optional[str]):
    target = _client_name_key(client_name)
    if not rows or not target:
        return None

    ranked = []
    for client in rows:
        score = _client_name_score(getattr(client, 'name', None), target)
        ranked.append((score, client))

    ranked.sort(key=lambda item: item[0], reverse=True)
    best_score, best_client = ranked[0]
    if best_score[0] == 0:
        return None
    if len(ranked) == 1:
        return best_client

    second_score = ranked[1][0]
    if best_score > second_score:
        return best_client
    return None


def _find_client_by_code_or_name(s: Session, ClientModel, client_no: Optional[str], client_name: Optional[str]):
    code = _norm(client_no)
    name = _norm(client_name)

    if code:
        rows = s.execute(
            select(ClientModel)
            .where(ClientModel.client_no == code)
            .order_by(ClientModel.id.asc())
        ).scalars().all()
        if rows:
            best = _pick_best_client_by_name(rows, name)
            if best:
                return best
            if len(rows) == 1:
                return rows[0]

    if name:
        rows = s.execute(
            select(ClientModel)
            .order_by(ClientModel.id.asc())
        ).scalars().all()
        best = _pick_best_client_by_name(rows, name)
        if best:
            return best

    return None


def _addresses_match_order_client(order, client) -> bool:
    o_raw = _compose_address(order.address_line, order.postal_city)
    c_raw = _compose_address(client.address_line, client.postal_city)

    o_addr = normalize_address(o_raw)
    c_addr = normalize_address(c_raw)
    if not o_addr or not c_addr:
        return False
    if o_addr == c_addr:
        return True

    o_tokens = _address_tokens(o_raw)
    c_tokens = _address_tokens(c_raw)
    if not o_tokens or not c_tokens:
        return False

    o_cp = _postal_code_from_tokens(o_tokens)
    c_cp = _postal_code_from_tokens(c_tokens)
    if o_cp and c_cp and o_cp != c_cp:
        return False

    o_set = set(o_tokens)
    c_set = set(c_tokens)
    inter = len(o_set.intersection(c_set))
    token_ratio = inter / max(len(o_set), len(c_set))

    if token_ratio >= 0.86:
        return True

    seq_ratio = SequenceMatcher(None, o_addr, c_addr).ratio()
    if o_cp and c_cp and o_cp == c_cp and token_ratio >= 0.70 and seq_ratio >= 0.88:
        return True

    return False


def _client_orders_url(client_id: int, status: Optional[str] = None) -> str:
    safe_status = _safe_client_orders_status(status)
    if safe_status == 'all':
        return f'/clients/{client_id}/orders?status=all'
    return f'/clients/{client_id}/orders?status={safe_status}'


def _orders_for_client(s: Session, OrderModel, client) -> list:
    found = {}
    client_no = _norm(client.client_no)
    client_name = _norm(client.name)

    if client_no:
        rows = s.execute(select(OrderModel).where(OrderModel.client_code == client_no)).scalars().all()
        for o in rows:
            found[o.order_no] = o

    if client_name:
        if client_no:
            rows = s.execute(
                select(OrderModel)
                .where(or_(OrderModel.client_code == None, OrderModel.client_code == ''))
                .where(OrderModel.client_name == client_name)
            ).scalars().all()
        else:
            rows = s.execute(select(OrderModel).where(OrderModel.client_name == client_name)).scalars().all()
        for o in rows:
            found[o.order_no] = o

    return list(found.values())


def _sort_client_orders(orders: list) -> list:
    without_ship = [o for o in orders if o.ship_date is None]
    with_ship = [o for o in orders if o.ship_date is not None]

    without_ship.sort(
        key=lambda o: (
            o.created_at or datetime.min,
            o.order_no,
        ),
        reverse=True,
    )
    with_ship.sort(
        key=lambda o: (
            o.ship_date or datetime.min,
            o.created_at or datetime.min,
            o.order_no,
        ),
        reverse=True,
    )
    return without_ship + with_ship


def _selected_client_orders(s: Session, OrderModel, client, order_nos: list[str]) -> list:
    allowed = {o.order_no for o in _orders_for_client(s, OrderModel, client)}
    selected = [order_no for order_no in order_nos if order_no in allowed]
    if not selected:
        return []
    return s.execute(select(OrderModel).where(OrderModel.order_no.in_(selected))).scalars().all()


def _copy_client_geo_to_order(order, client) -> bool:
    if not _addresses_match_order_client(order, client):
        return False
    if client.geo_lon is None or client.geo_lat is None:
        return False

    order.geo_lon = float(client.geo_lon)
    order.geo_lat = float(client.geo_lat)
    order.geo_query = _norm(client.geo_query) or (_build_geocode_query(order.address_line, order.postal_city) or None)
    return True
