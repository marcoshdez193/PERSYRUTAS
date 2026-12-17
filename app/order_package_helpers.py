from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from sqlalchemy import delete, text as sql_text
from sqlalchemy.orm import Session


_MANUAL_ATTACHMENT_PREFIX = 'manual-order-'


def _safe_order_token(order_no: str) -> str:
    token = str(order_no or '').strip()
    token = re.sub(r'[^A-Za-z0-9._-]+', '_', token)
    return token.strip('._') or 'order'


def _manual_attachment_glob(order_no: str) -> str:
    return f'{_MANUAL_ATTACHMENT_PREFIX}{_safe_order_token(order_no)}.*'


def remove_manual_attachments_for_order(order_no: str, pdf_processed_dir) -> None:
    try:
        for path in pdf_processed_dir.glob(_manual_attachment_glob(order_no)):
            if path.is_file():
                path.unlink()
    except Exception:
        return


def build_manual_attachment_path(order_no: str, original_filename: str, pdf_processed_dir) -> Path:
    suffix = Path(original_filename or '').suffix.lower()
    return pdf_processed_dir / f'{_MANUAL_ATTACHMENT_PREFIX}{_safe_order_token(order_no)}{suffix}'


def pdf_filename_for_order(order_no: str, pdf_processed_dir, order_no_from_filename) -> Optional[str]:
    try:
        for pdf in pdf_processed_dir.glob('*.pdf'):
            ono = order_no_from_filename(pdf)
            if ono and str(ono) == str(order_no):
                return pdf.name
        for attachment in sorted(pdf_processed_dir.glob(_manual_attachment_glob(order_no))):
            if attachment.is_file():
                return attachment.name
    except Exception:
        return None
    return None


def resolve_order_client_address_state(order, client_match, compose_address_fn, addresses_match_fn):
    client_address_text = ''
    uses_habitual_address = False
    has_client_habitual_address = False
    if client_match:
        client_address_text = compose_address_fn(client_match.address_line, client_match.postal_city)
        has_client_habitual_address = bool(client_address_text)
        uses_habitual_address = addresses_match_fn(order, client_match)
    return client_address_text, has_client_habitual_address, uses_habitual_address


def apply_client_address_to_order(order, client, norm_fn):
    order.address_line = norm_fn(client.address_line) or None
    order.postal_city = norm_fn(client.postal_city) or None
    order.geo_lon = None
    order.geo_lat = None
    order.geo_query = None


def sync_order_geo_if_address_changed(order, old_address_norm: str, normalize_address_fn, compose_address_fn, build_geocode_query_fn):
    new_addr_norm = normalize_address_fn(compose_address_fn(order.address_line, order.postal_city))
    if old_address_norm != new_addr_norm:
        new_query = build_geocode_query_fn(order.address_line, order.postal_city)
        order.geo_lon = None
        order.geo_lat = None
        order.geo_query = new_query or None


def rename_order_dependencies(s: Session, old_order_no: str, new_order_no: str, pdf_processed_dir=None):
    s.execute(
        sql_text('UPDATE packages SET order_no = :new WHERE order_no = :old'),
        {'new': new_order_no, 'old': old_order_no},
    )
    s.execute(
        sql_text('UPDATE route_stops SET order_no = :new WHERE order_no = :old'),
        {'new': new_order_no, 'old': old_order_no},
    )
    s.execute(
        sql_text('UPDATE incidents SET order_no = :new WHERE order_no = :old'),
        {'new': new_order_no, 'old': old_order_no},
    )

    if not pdf_processed_dir:
        return

    try:
        manual_files = list(pdf_processed_dir.glob(_manual_attachment_glob(old_order_no)))
        for old_path in manual_files:
            if not old_path.is_file():
                continue
            new_path = pdf_processed_dir / f'{_MANUAL_ATTACHMENT_PREFIX}{_safe_order_token(new_order_no)}{old_path.suffix.lower()}'
            if new_path.exists() and new_path != old_path:
                new_path.unlink()
            if old_path != new_path:
                old_path.rename(new_path)
    except Exception:
        return


def delete_order_with_dependencies(s: Session, order, RouteStopModel, pdf_processed_dir=None):
    s.execute(delete(RouteStopModel).where(RouteStopModel.order_no == order.order_no))
    if pdf_processed_dir:
        remove_manual_attachments_for_order(order.order_no, pdf_processed_dir)
    s.delete(order)
    s.commit()


def create_package_for_order(s: Session, OrderModel, PackageModel, order_no: str, qty: str, length_cm: str, width_cm: str, height_cm: str, pallet: str, package_type: str, package_info: str, to_qty_fn, to_int_fn, norm_fn):
    order = s.get(OrderModel, order_no)
    if not order:
        return None

    package = PackageModel(
        order_no=order_no,
        qty=to_qty_fn(qty, default=1),
        length_cm=to_int_fn(length_cm),
        width_cm=to_int_fn(width_cm),
        height_cm=to_int_fn(height_cm),
        pallet=norm_fn(pallet) or None,
        package_type=norm_fn(package_type) or None,
        package_info=norm_fn(package_info) or None,
    )
    s.add(package)
    s.commit()
    return package


def update_package_record(s: Session, PackageModel, pkg_id: int, qty: str, length_cm: str, width_cm: str, height_cm: str, pallet: str, package_type: str, package_info: str, to_qty_fn, to_int_fn, norm_fn):
    package = s.get(PackageModel, pkg_id)
    if not package:
        return None

    package.qty = to_qty_fn(qty, default=1)
    package.length_cm = to_int_fn(length_cm)
    package.width_cm = to_int_fn(width_cm)
    package.height_cm = to_int_fn(height_cm)
    package.pallet = norm_fn(pallet) or None
    package.package_type = norm_fn(package_type) or None
    package.package_info = norm_fn(package_info) or None
    s.commit()
    return package


def delete_package_record(s: Session, PackageModel, pkg_id: int):
    package = s.get(PackageModel, pkg_id)
    if not package:
        return None
    s.delete(package)
    s.commit()
    return package
