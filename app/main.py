from pathlib import Path
from datetime import datetime
from typing import Optional
import shutil
import json
import os
import logging

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from sqlalchemy import (
    create_engine,
    String,
    DateTime,
    Integer,
    Boolean,
    Float,
    text as sql_text,
    ForeignKey,
    select,
    func,
    case,
    or_,
    delete,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, Session, relationship


import app.client_routes as client_routes_module

import app.order_routes as order_routes_module

import app.planner_route_routes as planner_route_routes_module

import app.route_view_routes as route_view_routes_module

import app.queue_import_routes as queue_import_routes_module

import app.stats_routes as stats_routes_module

import app.persyvex_routes as persyvex_routes_module

import app.processed_routes as processed_routes_module
import app.storage_routes as storage_routes_module

import app.transport_routes as transport_routes_module

import app.incident_routes as incident_routes_module

import app.univers_user_routes as univers_user_routes_module
import app.attachment_routes as attachment_routes_module

import app.univers_automation as univers_automation_module

from app.config import (
    APP_TITLE,
    BACKUP_ROOT,
    DB_PATH,
    PDF_ERROR,
    PDF_INBOX,
    PDF_PROCESSED,
    ORDER_ATTACHMENTS,
    STATIC_DIR,
    TEMPLATE_DIR,
    UNIVERS_BASE_URL,
    UNIVERS_USERNAME,
    UNIVERS_PASSWORD,
    UNIVERS_ENABLED,
    UNIVERS_START_TIME,
    UNIVERS_END_TIME,
    UNIVERS_INTERVAL_MINUTES,
    ensure_runtime_dirs,
)
from app.user_auth import configure_auth

from app.client_helpers import (
    _addresses_match_order_client,
    _client_orders_url,
    _copy_client_geo_to_order,
    _find_client_by_code_or_name,
    _orders_for_client,
    _selected_client_orders,
    _sort_client_orders,
)
from app.order_package_helpers import (
    apply_client_address_to_order,
    create_package_for_order,
    delete_order_with_dependencies,
    delete_package_record,
    pdf_filename_for_order,
    rename_order_dependencies,
    resolve_order_client_address_state,
    sync_order_geo_if_address_changed,
    update_package_record,
)
from app.route_helpers import (
    build_route_segments_for_sheet,
    build_route_sheet_rows,
    build_visible_stop_numbers,
    clear_route_orders_delivery,
    columns_for_sheet,
    create_route_for_day,
    delete_empty_route,
    ensure_default_route_for_day,
    get_first_route_for_day,
    get_route_by_id,
    get_route_meta,
    get_route_positions,
    get_route_stop_details,
    get_routes_for_day,
    load_route_orders_and_packages,
    mark_route_orders_delivered,
    move_orders_between_routes,
    move_route_orders,
    move_whole_route,
    route_stop_key,
    save_route_meta,
    save_route_positions,
)
from app.package_helpers import (
    _order_weight_warning,
    estimate_package_weight_kg,
    estimate_package_weight_kg_relaxed,
    has_warning,
)
from app.pdf_helpers import (
    order_no_from_filename,
    parse_order_from_pdf,
)
from app.web_helpers import (
    _build_geocode_query,
    _clean_order_no_list,
    _compose_address,
    _holiday_redirect_url,
    _is_valid_postal_city,
    _norm,
    _order_status_code,
    _order_status_label,
    _parse_date_yyyy_mm_dd,
    _redirect_notice,
    _safe_client_orders_status,
    _safe_day_iso,
    _safe_month,
    _safe_next_url,
    _to_int_or_none,
    _to_qty,
    fmt_duration_minutes,
    fmt_kg,
    normalize_address,
    round_up_minutes,
)


logger = logging.getLogger("transporte")


def _load_routing_service():
    """
    Carga routing_service.py aunque no estÃƒÂ© dentro del paquete 'app'
    (para evitar el error de ModuleNotFoundError cuando el archivo estÃƒÂ¡ en la raÃƒÂ­z).
    """
    try:
        import importlib.util

        here = Path(__file__).resolve().parent
        candidates = [
            here / "routing_service.py",
            here.parent / "routing_service.py",
        ]

        for p in candidates:
            if p.exists():
                spec = importlib.util.spec_from_file_location("routing_service", str(p))
                if spec and spec.loader:
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    return getattr(mod, "routing_service", None)

        return None
    except Exception as exc:
        logger.exception("No se pudo cargar routing_service", exc_info=exc)
        return None


routing_service = _load_routing_service()

ORS_DEBUG = (os.getenv("ORS_DEBUG") or "").strip() in ("1", "true", "True", "YES", "yes")


ensure_runtime_dirs()





app = FastAPI(title=APP_TITLE)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/pdfs", StaticFiles(directory=str(PDF_PROCESSED)), name="pdfs")
templates = Jinja2Templates(directory=str(TEMPLATE_DIR))
configure_auth(app, templates)


class Base(DeclarativeBase):
    pass


class Order(Base):
    __tablename__ = "orders"

    order_no: Mapped[str] = mapped_column(String(50), primary_key=True)
    ship_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    delivery_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=datetime.now)

    reference: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    source: Mapped[str] = mapped_column(String(20), default="pdf")

    client_code: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    client_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    phone: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    info_text: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    address_line: Mapped[Optional[str]] = mapped_column(String(250), nullable=True)
    postal_city: Mapped[Optional[str]] = mapped_column(String(250), nullable=True)

    amount_ht: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    transport_fee: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    is_agency: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    visible_univers: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, server_default=sql_text("0"))
    portes_pagados: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, server_default=sql_text("0"))
    needs_fechar: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, server_default=sql_text("0"))
    route_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("routes.id"), nullable=True, index=True)

    # Ã¢Å“â€¦ cache de geocoding (se rellena automÃƒÂ¡ticamente al calcular rutas)
    geo_lon: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    geo_lat: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    geo_query: Mapped[Optional[str]] = mapped_column(String(400), nullable=True)

    packages: Mapped[list["Package"]] = relationship(
        back_populates="order",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    incidents: Mapped[list["Incident"]] = relationship(
        back_populates="order",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    @property
    def order_number(self) -> str:
        return self.order_no

    @property
    def ship_date_str(self) -> str:
        if not self.ship_date:
            return ""
        try:
            return self.ship_date.strftime("%Y-%m-%d")
        except Exception:
            return ""

    @property
    def delivery_date_str(self) -> str:
        if not self.delivery_date:
            return ""
        try:
            return self.delivery_date.strftime("%Y-%m-%d")
        except Exception:
            return ""

    @property
    def delivery_date_human(self) -> str:
        if not self.delivery_date:
            return ""
        try:
            return self.delivery_date.strftime("%d/%m/%Y")
        except Exception:
            return ""

    @property
    def ship_date_human(self) -> str:
        if not self.ship_date:
            return ""
        try:
            return self.ship_date.strftime("%d/%m/%Y")
        except Exception:
            return ""

    @property
    def created_at_human(self) -> str:
        if not self.created_at:
            return ""
        try:
            return self.created_at.strftime("%d/%m/%Y")
        except Exception:
            return ""

    @property
    def status_code(self) -> str:
        return _order_status_code(self)

    @property
    def status_label(self) -> str:
        return _order_status_label(self)

class Package(Base):
    __tablename__ = "packages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_no: Mapped[str] = mapped_column(String(50), ForeignKey("orders.order_no"), nullable=False, index=True)

    qty: Mapped[int] = mapped_column(Integer, default=1)
    length_cm: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    width_cm: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    height_cm: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    pallet: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)

    package_type: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    package_info: Mapped[Optional[str]] = mapped_column(String(250), nullable=True)

    order: Mapped["Order"] = relationship(back_populates="packages")


class Incident(Base):
    __tablename__ = "incidents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_no: Mapped[Optional[str]] = mapped_column(String(50), ForeignKey("orders.order_no"), nullable=True, index=True)
    client: Mapped[str] = mapped_column(String(250), nullable=False)
    concept: Mapped[str] = mapped_column(String(250), nullable=False)
    body: Mapped[str] = mapped_column(String(2000), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now, index=True)

    order: Mapped[Optional["Order"]] = relationship(back_populates="incidents")


class Client(Base):
    __tablename__ = "clients"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(250), nullable=False, index=True)

    client_no: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, index=True)
    phone: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    address_line: Mapped[Optional[str]] = mapped_column(String(250), nullable=True)
    postal_city: Mapped[Optional[str]] = mapped_column(String(250), nullable=True)
    info_text: Mapped[Optional[str]] = mapped_column(String(250), nullable=True)
    geo_lon: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    geo_lat: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    geo_query: Mapped[Optional[str]] = mapped_column(String(400), nullable=True)


class Route(Base):
    __tablename__ = "routes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    day: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    name: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    sort_index: Mapped[int] = mapped_column(Integer, default=1)
    return_to_base_km: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    route_cost: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    route_agency: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    route_driver: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    is_contracted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sql_text("0"))


class RouteStop(Base):
    __tablename__ = "route_stops"
    day: Mapped[str] = mapped_column(String(20), primary_key=True)
    order_no: Mapped[str] = mapped_column(String(50), primary_key=True)
    route_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("routes.id"), nullable=True, index=True)
    position: Mapped[int] = mapped_column(Integer, default=1)
    route_day_code: Mapped[Optional[str]] = mapped_column(String(1), nullable=True)
    route_time: Mapped[Optional[str]] = mapped_column(String(5), nullable=True)
    route_km: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    route_segment_time: Mapped[Optional[str]] = mapped_column(String(5), nullable=True)
    alb_ready: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sql_text("0"))
    contacted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sql_text("0"))


class RouteDayMeta(Base):
    __tablename__ = "route_day_meta"
    day: Mapped[str] = mapped_column(String(20), primary_key=True)
    return_to_base_km: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    route_cost: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    route_agency: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    route_name: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)


class Holiday(Base):
    __tablename__ = "holidays"
    day: Mapped[str] = mapped_column(String(20), primary_key=True)


class PersyvexRow(Base):
    __tablename__ = "persyvex_rows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    pedido: Mapped[str] = mapped_column(String(120), nullable=False, unique=True, index=True)
    referencia: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    cliente: Mapped[Optional[str]] = mapped_column(String(250), nullable=True)
    fecha: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    prevision: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    estado: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    notas: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class ProcessedLog(Base):
    __tablename__ = "processed_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now, index=True)
    level: Mapped[str] = mapped_column(String(20), nullable=False, default="info")
    source: Mapped[str] = mapped_column(String(50), nullable=False, default="univers")
    message: Mapped[str] = mapped_column(String(1000), nullable=False)


class UniversOrderSync(Base):
    __tablename__ = "univers_order_sync"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_no: Mapped[str] = mapped_column(String(50), nullable=False, unique=True, index=True)
    order_date: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_downloaded_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_result: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)


class UniversOrderMark(Base):
    __tablename__ = "univers_order_marks"

    username: Mapped[str] = mapped_column(String(40), primary_key=True)
    order_no: Mapped[str] = mapped_column(String(50), ForeignKey("orders.order_no"), primary_key=True)
    marked_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)


engine = create_engine(f"sqlite:///{DB_PATH}", echo=False, future=True)
Base.metadata.create_all(engine)


def _nav_counts() -> dict[str, int]:
    try:
        with Session(engine) as s:
            pending = s.execute(select(func.count(Order.order_no)).where(Order.ship_date.is_(None))).scalar() or 0
            incidents = s.execute(select(func.count(Incident.id))).scalar() or 0
            return {"pending": int(pending), "incidents": int(incidents)}
    except Exception:
        return {"pending": 0, "incidents": 0}


templates.env.globals["nav_counts"] = _nav_counts

def _configure_routers():
    client_routes_module.configure(
        engine=engine,
        templates=templates,
        routing_service=routing_service,
        logger=logger,
        Client=Client,
        Order=Order,
        select=select,
        or_=or_,
        Session=Session,
        norm=_norm,
        is_valid_postal_city=_is_valid_postal_city,
        redirect_notice=_redirect_notice,
        safe_next_url=_safe_next_url,
        build_geocode_query=_build_geocode_query,
        safe_client_orders_status=_safe_client_orders_status,
        client_orders_url=_client_orders_url,
        orders_for_client=_orders_for_client,
        sort_client_orders=_sort_client_orders,
        selected_client_orders=_selected_client_orders,
        clean_order_no_list=_clean_order_no_list,
        parse_date_yyyy_mm_dd=_parse_date_yyyy_mm_dd,
        ensure_default_route_for_day=lambda day: ensure_default_route_for_day(engine, select, Route, day, Order, RouteStop, RouteDayMeta),
        get_routes_for_day=lambda day: get_routes_for_day(engine, select, Route, day),
    )
    order_routes_module.configure(
        engine=engine,
        templates=templates,
        Order=Order,
        Package=Package,
        Client=Client,
        Holiday=Holiday,
        Route=Route,
        RouteStop=RouteStop,
        RouteDayMeta=RouteDayMeta,
        PersyvexRow=PersyvexRow,
        Session=Session,
        select=select,
        norm=_norm,
        is_valid_postal_city=_is_valid_postal_city,
        parse_date_yyyy_mm_dd=_parse_date_yyyy_mm_dd,
        safe_next_url=_safe_next_url,
        redirect_notice=_redirect_notice,
        estimate_package_weight_kg=estimate_package_weight_kg,
        fmt_kg=fmt_kg,
        find_client_by_code_or_name=_find_client_by_code_or_name,
        addresses_match_order_client=_addresses_match_order_client,
        apply_client_address_to_order=apply_client_address_to_order,
        pdf_filename_for_order=pdf_filename_for_order,
        pdf_processed=PDF_PROCESSED,
        order_no_from_filename=order_no_from_filename,
        resolve_order_client_address_state=resolve_order_client_address_state,
        compose_address=_compose_address,
        normalize_address=normalize_address,
        sync_order_geo_if_address_changed=sync_order_geo_if_address_changed,
        build_geocode_query=_build_geocode_query,
        rename_order_dependencies=rename_order_dependencies,
        delete_order_with_dependencies=delete_order_with_dependencies,
        create_package_for_order=create_package_for_order,
        delete_package_record=delete_package_record,
        update_package_record=update_package_record,
        to_qty=_to_qty,
        to_int_or_none=_to_int_or_none,
        clean_order_no_list=_clean_order_no_list,
        ensure_default_route_for_day=lambda day: ensure_default_route_for_day(engine, select, Route, day, Order, RouteStop, RouteDayMeta),
        get_routes_for_day=lambda day: get_routes_for_day(engine, select, Route, day),
        list_order_attachments=attachment_routes_module.list_order_attachments,
        rename_order_attachments=attachment_routes_module.rename_order_attachments,
        delete_order_attachments=attachment_routes_module.delete_order_attachments,
    )
    planner_route_routes_module.configure(
        engine=engine,
        templates=templates,
        Order=Order,
        Package=Package,
        Holiday=Holiday,
        Route=Route,
        RouteStop=RouteStop,
        RouteDayMeta=RouteDayMeta,
        Session=Session,
        select=select,
        func=func,
        case=case,
        or_=or_,
        delete=delete,
        norm=_norm,
        safe_month=_safe_month,
        safe_day_iso=_safe_day_iso,
        redirect_notice=_redirect_notice,
        holiday_redirect_url=_holiday_redirect_url,
        clean_order_no_list=_clean_order_no_list,
        parse_date_yyyy_mm_dd=_parse_date_yyyy_mm_dd,
        fmt_kg=fmt_kg,
        has_warning=has_warning,
        order_weight_warning=_order_weight_warning,
        estimate_package_weight_kg=estimate_package_weight_kg,
        estimate_package_weight_kg_relaxed=estimate_package_weight_kg_relaxed,
        build_geocode_query=_build_geocode_query,
        find_client_by_code_or_name=_find_client_by_code_or_name,
        copy_client_geo_to_order=_copy_client_geo_to_order,
        round_up_minutes=round_up_minutes,
        fmt_duration_minutes=fmt_duration_minutes,
        logger=logger,
        routing_service=routing_service,
        Client=Client,
        get_route_by_id=lambda route_id: get_route_by_id(engine, Route, route_id),
        get_first_route_for_day=lambda day: get_first_route_for_day(engine, select, Route, day),
        get_routes_for_day=lambda day: get_routes_for_day(engine, select, Route, day),
        create_route_for_day=lambda day, name=None: create_route_for_day(engine, select, Route, day, name),
        ensure_default_route_for_day=lambda day: ensure_default_route_for_day(engine, select, Route, day, Order, RouteStop, RouteDayMeta),
        delete_empty_route=lambda route_id: delete_empty_route(engine, select, delete, Route, Order, RouteStop, route_id, RouteDayMeta),
        get_route_positions=lambda route_id: get_route_positions(engine, select, RouteStop, route_id),
        save_route_positions=lambda route_id, day, positions, stop_meta=None: save_route_positions(engine, delete, RouteStop, route_id, day, positions, stop_meta),
        get_route_meta=lambda route_id: get_route_meta(engine, Route, route_id),
        save_route_meta=lambda route_id, return_to_base_km=None, route_name=None, route_cost=None, route_agency=None, route_driver=None, is_contracted=Ellipsis: save_route_meta(engine, Route, route_id, return_to_base_km, route_name, route_cost, route_agency, route_driver, is_contracted),
        move_orders_between_routes=move_orders_between_routes,
        mark_route_orders_delivered=mark_route_orders_delivered,
        clear_route_orders_delivery=clear_route_orders_delivery,
        move_route_orders=move_route_orders,
        move_whole_route=move_whole_route,
        load_route_orders_and_packages=load_route_orders_and_packages,
        build_route_segments_for_sheet=build_route_segments_for_sheet,
        build_route_sheet_rows=build_route_sheet_rows,
        columns_for_sheet=columns_for_sheet,
        build_visible_stop_numbers=build_visible_stop_numbers,
        route_stop_key=route_stop_key,
    )
    route_view_routes_module.configure(
        engine=engine,
        templates=templates,
        Order=Order,
        Package=Package,
        Holiday=Holiday,
        Route=Route,
        Client=Client,
        Session=Session,
        select=select,
        func=func,
        norm=_norm,
        safe_month=_safe_month,
        get_route_by_id=lambda route_id: get_route_by_id(engine, Route, route_id),
        get_first_route_for_day=lambda day: get_first_route_for_day(engine, select, Route, day),
        get_routes_for_day=lambda day: get_routes_for_day(engine, select, Route, day),
        create_route_for_day=lambda day, name=None: create_route_for_day(engine, select, Route, day, name),
        ensure_default_route_for_day=lambda day: ensure_default_route_for_day(engine, select, Route, day, Order, RouteStop, RouteDayMeta),
        delete_empty_route=lambda route_id: delete_empty_route(engine, select, delete, Route, Order, RouteStop, route_id, RouteDayMeta),
        get_route_positions=lambda route_id: get_route_positions(engine, select, RouteStop, route_id),
        get_route_stop_details=lambda route_id: get_route_stop_details(engine, select, RouteStop, route_id),
        get_route_meta=lambda route_id: get_route_meta(engine, Route, route_id),
        has_warning=has_warning,
        order_weight_warning=_order_weight_warning,
        estimate_package_weight_kg=estimate_package_weight_kg,
        estimate_package_weight_kg_relaxed=estimate_package_weight_kg_relaxed,
        build_geocode_query=_build_geocode_query,
        find_client_by_code_or_name=_find_client_by_code_or_name,
        copy_client_geo_to_order=_copy_client_geo_to_order,
        round_up_minutes=round_up_minutes,
        fmt_duration_minutes=fmt_duration_minutes,
        fmt_kg=fmt_kg,
        logger=logger,
        routing_service=routing_service,
        load_route_orders_and_packages=load_route_orders_and_packages,
        build_route_segments_for_sheet=build_route_segments_for_sheet,
        build_route_sheet_rows=build_route_sheet_rows,
        columns_for_sheet=columns_for_sheet,
        build_visible_stop_numbers=build_visible_stop_numbers,
        route_stop_key=route_stop_key,
    )
    queue_import_routes_module.configure(
        engine=engine,
        templates=templates,
        Order=Order,
        Package=Package,
        Client=Client,
        Holiday=Holiday,
        Session=Session,
        select=select,
        norm=_norm,
        redirect_notice=_redirect_notice,
        parse_date_yyyy_mm_dd=_parse_date_yyyy_mm_dd,
        clean_order_no_list=_clean_order_no_list,
        has_warning=has_warning,
        pdf_processed=PDF_PROCESSED,
        pdf_inbox=PDF_INBOX,
        pdf_error=PDF_ERROR,
        order_no_from_filename=order_no_from_filename,
        parse_order_from_pdf=parse_order_from_pdf,
        find_client_by_code_or_name=_find_client_by_code_or_name,
        copy_client_geo_to_order=_copy_client_geo_to_order,
        logger=logger,
        shutil=shutil,
        ensure_default_route_for_day=lambda day: ensure_default_route_for_day(engine, select, Route, day, Order, RouteStop, RouteDayMeta),
        get_routes_for_day=lambda day: get_routes_for_day(engine, select, Route, day),
    )
    stats_routes_module.configure(
        engine=engine,
        templates=templates,
        Order=Order,
        Package=Package,
        Route=Route,
        Session=Session,
        select=select,
        norm=_norm,
    )
    persyvex_routes_module.configure(
        engine=engine,
        templates=templates,
        PersyvexRow=PersyvexRow,
        Client=Client,
        Session=Session,
        select=select,
        norm=_norm,
        redirect_notice=_redirect_notice,
        logger=logger,
        find_client_by_code_or_name=_find_client_by_code_or_name,
    )
    univers_automation_module.configure(
        engine=engine,
        Session=Session,
        select=select,
        Order=Order,
        ProcessedLog=ProcessedLog,
        UniversOrderSync=UniversOrderSync,
        logger=logger,
        pdf_inbox=PDF_INBOX,
        process_inbox_pdfs=queue_import_routes_module.process_inbox_pdfs,
        get_routes_for_day=lambda day: get_routes_for_day(engine, select, Route, day),
        create_route_for_day=lambda day, name=None: create_route_for_day(engine, select, Route, day, name),
        univers_base_url=UNIVERS_BASE_URL,
        univers_username=UNIVERS_USERNAME,
        univers_password=UNIVERS_PASSWORD,
        univers_enabled=UNIVERS_ENABLED,
        univers_start_time=UNIVERS_START_TIME,
        univers_end_time=UNIVERS_END_TIME,
        univers_interval_minutes=UNIVERS_INTERVAL_MINUTES,
    )
    processed_routes_module.configure(
        templates=templates,
        recent_logs=univers_automation_module.recent_logs,
        univers_status=univers_automation_module.univers_status,
        run_univers_cycle=univers_automation_module.run_univers_cycle,
        redirect_notice=_redirect_notice,
    )
    transport_routes_module.configure(
        templates=templates,
        engine=engine,
        Route=Route,
        RouteStop=RouteStop,
        Order=Order,
        Session=Session,
        select=select,
        norm=_norm,
    )
    incident_routes_module.configure(
        templates=templates,
        engine=engine,
        Incident=Incident,
        Order=Order,
        Route=Route,
        Session=Session,
        select=select,
        norm=_norm,
        redirect_notice=_redirect_notice,
    )
    storage_routes_module.configure(
        templates=templates,
        folders={"Procesados": PDF_PROCESSED, "Errores": PDF_ERROR, "Pendientes": PDF_INBOX},
        redirect_notice=_redirect_notice,
        engine=engine,
        Session=Session,
        select=select,
        Order=Order,
    )
    univers_user_routes_module.configure(
        templates=templates,
        engine=engine,
        Route=Route,
        Order=Order,
        Package=Package,
        RouteStop=RouteStop,
        UniversOrderSync=UniversOrderSync,
        UniversOrderMark=UniversOrderMark,
        Session=Session,
        list_order_attachments=attachment_routes_module.list_order_attachments,
    )
    attachment_routes_module.configure(
        templates=templates,
        engine=engine,
        Order=Order,
        Route=Route,
        Session=Session,
        attachments_root=ORDER_ATTACHMENTS,
        redirect_notice=_redirect_notice,
    )


app.include_router(client_routes_module.router)
app.include_router(order_routes_module.router)
_configure_routers()

clients = client_routes_module.clients
clients_new_page = client_routes_module.clients_new_page
clients_new = client_routes_module.clients_new
clients_edit_page = client_routes_module.clients_edit_page
clients_edit = client_routes_module.clients_edit
clients_geocode_one = client_routes_module.clients_geocode_one
clients_add = client_routes_module.clients_add
api_clients_search = client_routes_module.api_clients_search
client_orders_page = client_routes_module.client_orders_page
client_orders_ship_date_bulk = client_routes_module.client_orders_ship_date_bulk
client_orders_delivery_date_bulk = client_routes_module.client_orders_delivery_date_bulk
client_orders_undeliver_bulk = client_routes_module.client_orders_undeliver_bulk
clients_delete = client_routes_module.clients_delete

orders_page = order_routes_module.orders_page
orders_ship_date_bulk = order_routes_module.orders_ship_date_bulk
orders_delivery_date_bulk = order_routes_module.orders_delivery_date_bulk
orders_undeliver_bulk = order_routes_module.orders_undeliver_bulk
new_order_page = order_routes_module.new_order_page
create_order = order_routes_module.create_order
edit_order = order_routes_module.edit_order
use_client_address = order_routes_module.use_client_address
save_order = order_routes_module.save_order
delete_order = order_routes_module.delete_order
upload_order_attachment = order_routes_module.upload_order_attachment
add_package = order_routes_module.add_package
add_package_alias = order_routes_module.add_package_alias
delete_package = order_routes_module.delete_package
delete_package_alias = order_routes_module.delete_package_alias
update_package = order_routes_module.update_package
update_package_alias = order_routes_module.update_package_alias

app.include_router(planner_route_routes_module.router)
app.include_router(route_view_routes_module.router)
app.include_router(queue_import_routes_module.router)
app.include_router(stats_routes_module.router)
app.include_router(persyvex_routes_module.router)
app.include_router(transport_routes_module.router)
app.include_router(processed_routes_module.router)
app.include_router(storage_routes_module.router)
app.include_router(incident_routes_module.router)
app.include_router(univers_user_routes_module.router)
app.include_router(attachment_routes_module.router)

planner = planner_route_routes_module.planner
planner_export = planner_route_routes_module.planner_export
planner_toggle_holiday = planner_route_routes_module.planner_toggle_holiday
planner_create_route = planner_route_routes_module.planner_create_route
route_save_order_async = planner_route_routes_module.route_save_order_alias
route_save_order_by_route = planner_route_routes_module.route_save_order_async
route_save_order_alias = planner_route_routes_module.route_save_order_alias
route_toggle_contracted = planner_route_routes_module.route_toggle_contracted
route_deliver_bulk = planner_route_routes_module.route_deliver_bulk_alias
route_deliver_bulk_by_route = planner_route_routes_module.route_deliver_bulk
route_undeliver_bulk = planner_route_routes_module.route_undeliver_bulk_alias
route_undeliver_bulk_by_route = planner_route_routes_module.route_undeliver_bulk
route_move_bulk = planner_route_routes_module.route_move_bulk_alias
route_move_bulk_by_route = planner_route_routes_module.route_move_bulk
route_move_route_by_route = planner_route_routes_module.route_move_route
route_day = route_view_routes_module.route_day_legacy
route_day_alias = route_view_routes_module.route_day_alias
route_day_by_route = route_view_routes_module.route_day
route_delete_by_route = route_view_routes_module.delete_route
route_day_destinations = route_view_routes_module.route_day_destinations_alias
route_driver_sheet = route_view_routes_module.route_driver_sheet_alias
route_driver_sheet_by_route = route_view_routes_module.route_driver_sheet
route_carga_sheet = route_view_routes_module.route_carga_sheet_alias
route_seguimiento_sheet = route_view_routes_module.route_seguimiento_sheet_alias
route_contabilidad_sheet = route_view_routes_module.route_contabilidad_sheet_alias
queue = queue_import_routes_module.queue
queue_assign_date = queue_import_routes_module.queue_assign_date
queue_assign_date_bulk = queue_import_routes_module.queue_assign_date_bulk
import_page = queue_import_routes_module.import_page
import_pdfs = queue_import_routes_module.import_pdfs
_inbox_count = queue_import_routes_module.inbox_count
statistics_page = stats_routes_module.statistics_page
persyvex_page = persyvex_routes_module.persyvex_page
persyvex_update = persyvex_routes_module.persyvex_update
persyvex_save = persyvex_routes_module.persyvex_save
persyvex_delete = persyvex_routes_module.persyvex_delete
persyvex_enrutar = persyvex_routes_module.persyvex_enrutar
transport_page = transport_routes_module.transport_page
transport_print_page = transport_routes_module.transport_print_page
processed_page = processed_routes_module.processed_page
processed_run_now = processed_routes_module.processed_run_now


def _ensure_orders_geo_columns():
    """MigraciÃƒÂ³n ligera: aÃƒÂ±ade columnas geo_* si la BD es de versiones anteriores."""
    with engine.begin() as conn:
        cols = conn.execute(sql_text("PRAGMA table_info(orders)")).fetchall()
        existing = {c[1] for c in cols}

        if "geo_lon" not in existing:
            conn.execute(sql_text("ALTER TABLE orders ADD COLUMN geo_lon REAL"))
        if "geo_lat" not in existing:
            conn.execute(sql_text("ALTER TABLE orders ADD COLUMN geo_lat REAL"))
        if "geo_query" not in existing:
            conn.execute(sql_text("ALTER TABLE orders ADD COLUMN geo_query TEXT"))


def _ensure_orders_delivery_column():
    """MigraciÃ³n ligera: aÃ±ade columna delivery_date si la BD es de versiones anteriores."""
    with engine.begin() as conn:
        cols = conn.execute(sql_text("PRAGMA table_info(orders)")).fetchall()
        existing = {c[1] for c in cols}

        if "delivery_date" not in existing:
            conn.execute(sql_text("ALTER TABLE orders ADD COLUMN delivery_date DATETIME"))


def _ensure_orders_created_at_column():
    """Migracion ligera: anade created_at y rellena pedidos antiguos."""
    with engine.begin() as conn:
        cols = conn.execute(sql_text("PRAGMA table_info(orders)")).fetchall()
        existing = {c[1] for c in cols}

        if "created_at" not in existing:
            conn.execute(sql_text("ALTER TABLE orders ADD COLUMN created_at DATETIME"))

        conn.execute(
            sql_text(
                "UPDATE orders SET created_at = COALESCE(created_at, ship_date, delivery_date, CURRENT_TIMESTAMP) WHERE created_at IS NULL"
            )
        )


def _ensure_orders_info_text_column():
    """Migracion ligera: anade campo de info opcional en pedidos."""
    with engine.begin() as conn:
        cols = conn.execute(sql_text("PRAGMA table_info(orders)")).fetchall()
        existing = {c[1] for c in cols}

        if "info_text" not in existing:
            conn.execute(sql_text("ALTER TABLE orders ADD COLUMN info_text TEXT"))


def _ensure_orders_agency_column():
    """Migracion ligera: anade flag de agencia externa en pedidos."""
    with engine.begin() as conn:
        cols = conn.execute(sql_text("PRAGMA table_info(orders)")).fetchall()
        existing = {c[1] for c in cols}

        if "is_agency" not in existing:
            conn.execute(sql_text("ALTER TABLE orders ADD COLUMN is_agency INTEGER DEFAULT 0"))
        conn.execute(sql_text("UPDATE orders SET is_agency = COALESCE(is_agency, 0)"))


def _ensure_orders_needs_fechar_column():
    with engine.begin() as conn:
        cols = conn.execute(sql_text("PRAGMA table_info(orders)")).fetchall()
        existing = {c[1] for c in cols}
        if "needs_fechar" not in existing:
            conn.execute(sql_text("ALTER TABLE orders ADD COLUMN needs_fechar INTEGER NOT NULL DEFAULT 0"))
        conn.execute(sql_text("UPDATE orders SET needs_fechar = COALESCE(needs_fechar, 0)"))


def _ensure_orders_visible_univers_column():
    with engine.begin() as conn:
        existing = {c[1] for c in conn.execute(sql_text("PRAGMA table_info(orders)")).fetchall()}
        if "visible_univers" not in existing:
            conn.execute(sql_text("ALTER TABLE orders ADD COLUMN visible_univers INTEGER NOT NULL DEFAULT 0"))
        conn.execute(sql_text("UPDATE orders SET visible_univers = COALESCE(visible_univers, 0)"))


def _ensure_orders_portes_pagados_column():
    from app.package_helpers import parse_money_eur

    with engine.begin() as conn:
        existing = {c[1] for c in conn.execute(sql_text("PRAGMA table_info(orders)")).fetchall()}
        is_new_col = "portes_pagados" not in existing
        if is_new_col:
            conn.execute(sql_text("ALTER TABLE orders ADD COLUMN portes_pagados INTEGER NOT NULL DEFAULT 0"))
        conn.execute(sql_text("UPDATE orders SET portes_pagados = COALESCE(portes_pagados, 0)"))
        if is_new_col:
            rows = conn.execute(sql_text("SELECT order_no, transport_fee FROM orders WHERE transport_fee IS NOT NULL")).fetchall()
            for row in rows:
                fee = parse_money_eur(row[1])
                if fee is not None and fee > 0:
                    conn.execute(
                        sql_text("UPDATE orders SET portes_pagados = 1 WHERE order_no = :order_no"),
                        {"order_no": row[0]},
                    )


def _ensure_app_settings_table():
    with engine.begin() as conn:
        conn.execute(
            sql_text(
                "CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
        )


def _ensure_clients_geo_columns():
    """Migraci??n ligera: a??ade columnas geo_* en clients si la BD es anterior."""
    with engine.begin() as conn:
        cols = conn.execute(sql_text("PRAGMA table_info(clients)")).fetchall()
        existing = {c[1] for c in cols}

        if "info_text" not in existing:
            conn.execute(sql_text("ALTER TABLE clients ADD COLUMN info_text TEXT"))
        if "geo_lon" not in existing:
            conn.execute(sql_text("ALTER TABLE clients ADD COLUMN geo_lon REAL"))
        if "geo_lat" not in existing:
            conn.execute(sql_text("ALTER TABLE clients ADD COLUMN geo_lat REAL"))
        if "geo_query" not in existing:
            conn.execute(sql_text("ALTER TABLE clients ADD COLUMN geo_query TEXT"))



def _ensure_route_stops_schedule_columns():
    """Migracion ligera: anade dia/hora y kms/tiempo auxiliares en route_stops."""
    with engine.begin() as conn:
        cols = conn.execute(sql_text("PRAGMA table_info(route_stops)")).fetchall()
        existing = {c[1] for c in cols}

        if "route_day_code" not in existing:
            conn.execute(sql_text("ALTER TABLE route_stops ADD COLUMN route_day_code TEXT"))
        if "route_time" not in existing:
            conn.execute(sql_text("ALTER TABLE route_stops ADD COLUMN route_time TEXT"))
        if "route_km" not in existing:
            conn.execute(sql_text("ALTER TABLE route_stops ADD COLUMN route_km INTEGER"))
        if "route_segment_time" not in existing:
            conn.execute(sql_text("ALTER TABLE route_stops ADD COLUMN route_segment_time TEXT"))
        if "alb_ready" not in existing:
            conn.execute(sql_text("ALTER TABLE route_stops ADD COLUMN alb_ready INTEGER NOT NULL DEFAULT 0"))
        if "contacted" not in existing:
            conn.execute(sql_text("ALTER TABLE route_stops ADD COLUMN contacted INTEGER NOT NULL DEFAULT 0"))

def _ensure_route_day_meta_columns():
    """Migracion ligera: anade columnas auxiliares de ruta en route_day_meta."""
    with engine.begin() as conn:
        cols = conn.execute(sql_text("PRAGMA table_info(route_day_meta)")).fetchall()
        existing = {c[1] for c in cols}

        if "route_name" not in existing:
            conn.execute(sql_text("ALTER TABLE route_day_meta ADD COLUMN route_name TEXT"))
        if "route_cost" not in existing:
            conn.execute(sql_text("ALTER TABLE route_day_meta ADD COLUMN route_cost INTEGER"))
        if "route_agency" not in existing:
            conn.execute(sql_text("ALTER TABLE route_day_meta ADD COLUMN route_agency TEXT"))


def _ensure_routes_route_cost_column():
    with engine.begin() as conn:
        cols = conn.execute(sql_text("PRAGMA table_info(routes)")).fetchall()
        existing = {c[1] for c in cols}
        if "route_cost" not in existing:
            conn.execute(sql_text("ALTER TABLE routes ADD COLUMN route_cost INTEGER"))


def _ensure_routes_route_agency_column():
    with engine.begin() as conn:
        cols = conn.execute(sql_text("PRAGMA table_info(routes)")).fetchall()
        existing = {c[1] for c in cols}
        if "route_agency" not in existing:
            conn.execute(sql_text("ALTER TABLE routes ADD COLUMN route_agency TEXT"))


def _ensure_routes_route_driver_column():
    with engine.begin() as conn:
        existing = {c[1] for c in conn.execute(sql_text("PRAGMA table_info(routes)")).fetchall()}
        if "route_driver" not in existing:
            conn.execute(sql_text("ALTER TABLE routes ADD COLUMN route_driver TEXT"))


def _ensure_routes_contracted_column():
    with engine.begin() as conn:
        cols = conn.execute(sql_text("PRAGMA table_info(routes)")).fetchall()
        existing = {c[1] for c in cols}
        if "is_contracted" not in existing:
            conn.execute(sql_text("ALTER TABLE routes ADD COLUMN is_contracted INTEGER NOT NULL DEFAULT 0"))


def _ensure_orders_route_id_column():
    with engine.begin() as conn:
        cols = conn.execute(sql_text("PRAGMA table_info(orders)")).fetchall()
        existing = {c[1] for c in cols}
        if "route_id" not in existing:
            conn.execute(sql_text("ALTER TABLE orders ADD COLUMN route_id INTEGER"))


def _ensure_route_stops_route_id_column():
    with engine.begin() as conn:
        cols = conn.execute(sql_text("PRAGMA table_info(route_stops)")).fetchall()
        existing = {c[1] for c in cols}
        if "route_id" not in existing:
            conn.execute(sql_text("ALTER TABLE route_stops ADD COLUMN route_id INTEGER"))


def _ensure_persyvex_columns():
    with engine.begin() as conn:
        cols = conn.execute(sql_text("PRAGMA table_info(persyvex_rows)")).fetchall()
        existing = {c[1] for c in cols}
        if "referencia" not in existing:
            conn.execute(sql_text("ALTER TABLE persyvex_rows ADD COLUMN referencia TEXT"))


def _seed_default_routes_from_existing_data():
    with engine.begin() as conn:
        route_days = set(row[0] for row in conn.execute(sql_text("SELECT day FROM routes")).fetchall() if row and row[0])
        source_days = set()
        source_days.update(row[0] for row in conn.execute(sql_text("SELECT DISTINCT DATE(ship_date) FROM orders WHERE ship_date IS NOT NULL AND COALESCE(is_agency, 0) = 0")).fetchall() if row and row[0])
        source_days.update(row[0] for row in conn.execute(sql_text("SELECT DISTINCT day FROM route_stops WHERE route_id IS NOT NULL")).fetchall() if row and row[0])

        for day in sorted(source_days):
            if day in route_days:
                continue
            meta = conn.execute(
                sql_text("SELECT route_name, return_to_base_km, route_cost, route_agency FROM route_day_meta WHERE day = :day"),
                {"day": day},
            ).fetchone()
            route_name = (meta[0] if meta else None)
            return_to_base_km = (meta[1] if meta else None)
            route_cost = (meta[2] if meta else None)
            route_agency = (meta[3] if meta else None)
            conn.execute(
                sql_text("INSERT INTO routes(day, name, sort_index, return_to_base_km, route_cost, route_agency) VALUES (:day, :name, 1, :return_to_base_km, :route_cost, :route_agency)"),
                {"day": day, "name": route_name, "return_to_base_km": return_to_base_km, "route_cost": route_cost, "route_agency": route_agency},
            )
            route_days.add(day)

        route_map = {
            row[0]: row[1]
            for row in conn.execute(sql_text("SELECT day, id FROM routes WHERE sort_index = 1 ORDER BY day, id")).fetchall()
            if row and row[0] and row[1] is not None
        }
        for day, route_id in route_map.items():
            conn.execute(
                sql_text("UPDATE orders SET route_id = :route_id WHERE route_id IS NULL AND ship_date IS NOT NULL AND DATE(ship_date) = :day"),
                {"route_id": route_id, "day": day},
            )
            conn.execute(
                sql_text("UPDATE route_stops SET route_id = :route_id WHERE route_id IS NULL AND day = :day"),
                {"route_id": route_id, "day": day},
            )
            conn.execute(
                sql_text("UPDATE routes SET return_to_base_km = COALESCE(return_to_base_km, (SELECT return_to_base_km FROM route_day_meta WHERE day = :day)) WHERE id = :route_id"),
                {"day": day, "route_id": route_id},
            )
            conn.execute(
                sql_text("UPDATE routes SET route_cost = COALESCE(route_cost, (SELECT route_cost FROM route_day_meta WHERE day = :day)) WHERE id = :route_id"),
                {"day": day, "route_id": route_id},
            )
            conn.execute(
                sql_text("UPDATE routes SET route_agency = COALESCE(route_agency, (SELECT route_agency FROM route_day_meta WHERE day = :day)) WHERE id = :route_id"),
                {"day": day, "route_id": route_id},
            )
            conn.execute(
                sql_text("UPDATE routes SET name = COALESCE(name, (SELECT route_name FROM route_day_meta WHERE day = :day)) WHERE id = :route_id"),
                {"day": day, "route_id": route_id},
            )


_ensure_orders_geo_columns()
_ensure_orders_delivery_column()
_ensure_orders_created_at_column()
_ensure_orders_info_text_column()
_ensure_orders_agency_column()
_ensure_orders_visible_univers_column()
_ensure_orders_portes_pagados_column()
_ensure_app_settings_table()
_ensure_orders_needs_fechar_column()
_ensure_clients_geo_columns()
_ensure_route_stops_schedule_columns()
_ensure_route_day_meta_columns()
_ensure_routes_route_cost_column()
_ensure_routes_route_agency_column()
_ensure_routes_route_driver_column()
_ensure_routes_contracted_column()
_ensure_orders_route_id_column()
_ensure_route_stops_route_id_column()
_ensure_persyvex_columns()
_seed_default_routes_from_existing_data()


def seed_clients_from_json() -> None:
    with Session(engine) as s:
        existing_count = s.execute(select(func.count(Client.id))).scalar_one()
        if existing_count and int(existing_count) > 0:
            return

    candidates = [
        ROOT / "data" / "clients.json",
        ROOT / "clients_seed.json",
    ]

    path = next((p for p in candidates if p.exists()), None)
    if not path:
        return

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return

    if not isinstance(payload, list):
        return

    with Session(engine) as s:
        for row in payload:
            if not isinstance(row, dict):
                continue

            name = _norm(row.get("name"))
            if not name:
                continue

            client_no = _norm(row.get("client_no")) or None
            phone = _norm(row.get("phone")) or None
            address_line = _norm(row.get("address_line")) or None
            postal_city = _norm(row.get("postal_city")) or None

            existing = None
            if client_no:
                existing = s.execute(select(Client).where(Client.client_no == client_no)).scalar_one_or_none()
            if not existing:
                existing = s.execute(select(Client).where(Client.name == name)).scalar_one_or_none()

            if existing:
                existing.name = name
                if not existing.client_no and client_no:
                    existing.client_no = client_no
                if not existing.phone and phone:
                    existing.phone = phone
                if not existing.address_line and address_line:
                    existing.address_line = address_line
                if not existing.postal_city and postal_city:
                    existing.postal_city = postal_city
            else:
                s.add(
                    Client(
                        name=name,
                        client_no=client_no,
                        phone=phone,
                        address_line=address_line,
                        postal_city=postal_city,
                    )
                )
        s.commit()


def _latest_backup_status() -> dict:
    try:
        if not BACKUP_ROOT.exists():
            return {"ok": False, "label": "Carpeta de backups no accesible", "backup_dir": ""}

        backups = [
            p for p in BACKUP_ROOT.iterdir()
            if p.is_dir() and len(p.name) == 17 and p.name[4] == '-' and p.name[7] == '-' and p.name[10] == '_'
        ]
        if not backups:
            return {"ok": False, "label": "Aun no hay backups", "backup_dir": ""}

        latest = sorted(backups, key=lambda p: p.name, reverse=True)[0]
        try:
            stamp = datetime.strptime(latest.name, "%Y-%m-%d_%H%M%S")
            label = stamp.strftime("%d/%m/%Y %H:%M")
        except Exception:
            label = latest.name

        return {
            "ok": True,
            "label": label,
            "backup_dir": str(latest),
        }
    except Exception as exc:
        logger.exception("No se pudo leer el ultimo backup", exc_info=exc)
        return {"ok": False, "label": "Error leyendo backups", "backup_dir": ""}

@app.on_event("startup")
def _startup_seed_clients() -> None:
    seed_clients_from_json()
    univers_automation_module.start_scheduler()


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return RedirectResponse(url="/static/favicon.ico?v=20260415-brand-refresh", status_code=307)


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "request": request,
            "inbox_count": _inbox_count(),
            "now": datetime.now().strftime("%d/%m/%Y %H:%M"),
            "backup_status": _latest_backup_status(),
        },
    )









