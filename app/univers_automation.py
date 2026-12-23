from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, time as dt_time
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urljoin, urlparse
from urllib.request import HTTPCookieProcessor, Request, build_opener
from http.cookiejar import CookieJar


_engine = None
_Session = None
_select = None
_Order = None
_ProcessedLog = None
_UniversOrderSync = None
_logger = None
_pdf_inbox = None
_process_inbox_pdfs = None
_get_routes_for_day = None
_create_route_for_day = None
_univers_base_url = ""
_univers_username = ""
_univers_password = ""
_univers_enabled = True
_univers_start_time = "06:30"
_univers_end_time = "16:00"
_univers_interval_minutes = 30

_thread: threading.Thread | None = None
_stop_event = threading.Event()
_run_lock = threading.Lock()
_last_slot_key = ""
_NO_NEW_FILES_MESSAGE = "No hay nuevos archivos importados."


def configure(**kwargs):
    bindings = {}
    for k, v in kwargs.items():
        name = k[:-1] if k.endswith("_") else k
        bindings[f"_{name}"] = v
    globals().update(bindings)


@dataclass
class UniversPedidoRow:
    order_no: str
    order_date: str
    pdf_href: str
    planned_departure: str = ""
    shipment_date: str = ""
    status_text: str = ""
    portes_paid: bool = False


class _PedidosLinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._anchor_href: str | None = None
        self._anchor_text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "a":
            return
        attr_map = dict(attrs)
        self._anchor_href = attr_map.get("href")
        self._anchor_text = []

    def handle_data(self, data):
        if self._anchor_href is not None:
            self._anchor_text.append(data)

    def handle_endtag(self, tag):
        if tag.lower() != "a" or self._anchor_href is None:
            return
        text = _norm_text("".join(self._anchor_text))
        self.links.append((text, self._anchor_href))
        self._anchor_href = None
        self._anchor_text = []


class _PedidosTableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows: list[UniversPedidoRow] = []
        self._current_row: list[dict[str, Any]] | None = None
        self._current_cell: dict[str, Any] | None = None
        self._current_anchor: dict[str, Any] | None = None
        self._header_map: dict[str, int] | None = None

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        attr_map = dict(attrs)
        if tag == "tr":
            self._current_row = []
            return
        if tag in {"td", "th"} and self._current_row is not None:
            self._current_cell = {"text": [], "anchors": []}
            return
        if tag == "a" and self._current_cell is not None:
            self._current_anchor = {"href": attr_map.get("href", ""), "text": [], "images": []}
            return
        if tag == "img" and self._current_anchor is not None:
            self._current_anchor["images"].append(attr_map.get("src", ""))

    def handle_data(self, data):
        if self._current_cell is not None:
            self._current_cell["text"].append(data)
        if self._current_anchor is not None:
            self._current_anchor["text"].append(data)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "a" and self._current_anchor is not None and self._current_cell is not None:
            self._current_cell["anchors"].append(
                {
                    "href": self._current_anchor["href"],
                    "text": _norm_text("".join(self._current_anchor["text"])),
                    "images": self._current_anchor["images"],
                }
            )
            self._current_anchor = None
            return

        if tag in {"td", "th"} and self._current_cell is not None and self._current_row is not None:
            self._current_row.append(
                {
                    "text": _norm_text("".join(self._current_cell["text"])),
                    "anchors": self._current_cell["anchors"],
                }
            )
            self._current_cell = None
            return

        if tag != "tr" or self._current_row is None:
            return

        self._finalize_row(self._current_row)
        self._current_row = None

    def _finalize_row(self, cells: list[dict[str, Any]]):
        if not cells:
            return

        keys = [_key(cell["text"]) for cell in cells]
        if self._header_map is None:
            if "npedido" in keys and "fecha" in keys and "documentos" in keys:
                self._header_map = {key: idx for idx, key in enumerate(keys) if key}
            return

        order_idx = self._header_map.get("npedido")
        date_idx = self._header_map.get("fecha")
        planned_idx = self._header_map.get("prevsalida")
        shipment_idx = self._header_map.get("fecenvio")
        status_idx = self._header_map.get("estado")
        if order_idx is None or date_idx is None:
            return
        required_indexes = [order_idx, date_idx]
        if max(required_indexes) >= len(cells):
            return

        order_no = _norm_text(cells[order_idx]["text"])
        order_date = _norm_text(cells[date_idx]["text"])
        row_anchors = [anchor for cell in cells for anchor in cell.get("anchors", [])]
        pdf_href = _first_french_pdf_href(row_anchors)

        planned_departure = ""
        if planned_idx is not None and planned_idx < len(cells):
            planned_departure = _norm_text(cells[planned_idx]["text"])
        if not _parse_order_date(planned_departure):
            for idx in range(date_idx + 1, len(cells)):
                candidate = _norm_text(cells[idx]["text"])
                if candidate and _parse_order_date(candidate):
                    planned_departure = candidate
                    break

        if not order_no or not order_date:
            return

        self.rows.append(
            UniversPedidoRow(
                order_no=order_no,
                order_date=order_date,
                pdf_href=pdf_href,
                planned_departure=planned_departure,
                shipment_date=_norm_text(cells[shipment_idx]["text"]) if shipment_idx is not None and shipment_idx < len(cells) else "",
                status_text=_norm_text(cells[status_idx]["text"]) if status_idx is not None and status_idx < len(cells) else "",
                portes_paid=any(
                    any(tok in k for tok in ("porte", "frais", "port"))
                    and idx < len(cells)
                    and any(m in _key(cells[idx]["text"]) for m in ("50", "si", "oui", "ok", "pagado", "paye", "1"))
                    for k, idx in self._header_map.items()
                ),
            )
        )


def _norm_text(value: Any) -> str:
    return re.sub(r"\s+", " ", unescape(str(value or ""))).strip()


def _key(value: Any) -> str:
    text = _norm_text(value).lower()
    replacements = (
        ("á", "a"),
        ("à", "a"),
        ("ä", "a"),
        ("â", "a"),
        ("é", "e"),
        ("è", "e"),
        ("ë", "e"),
        ("ê", "e"),
        ("í", "i"),
        ("ì", "i"),
        ("ï", "i"),
        ("î", "i"),
        ("ó", "o"),
        ("ò", "o"),
        ("ö", "o"),
        ("ô", "o"),
        ("ú", "u"),
        ("ù", "u"),
        ("ü", "u"),
        ("û", "u"),
        ("ñ", "n"),
        ("º", ""),
    )
    for src, dst in replacements:
        text = text.replace(src, dst)
    return "".join(ch for ch in text if ch.isalnum())


def _first_french_pdf_href(anchors: list[dict[str, Any]]) -> str:
    if not anchors:
        return ""
    for anchor in anchors:
        href = anchor.get("href", "") or ""
        anchor_text = _key(anchor.get("text", ""))
        images = " ".join(anchor.get("images", []) or [])
        href_key = href.lower()
        if "idi=fr" in href_key or "pdffr" in anchor_text or "ico.pdf_fr" in images.lower():
            return href
    for anchor in anchors:
        href = anchor.get("href", "") or ""
        if href:
            return href
    return ""


def _extract_rows_with_regex(html: str) -> list[UniversPedidoRow]:
    rows: list[UniversPedidoRow] = []
    pattern = re.compile(
        r"""
        <tr[^>]*>
        .*?
        <td\s+class="tb_list"[^>]*>\s*(?P<reference>.*?)\s*</td>
        \s*
        <td\s+class="tb_listc"[^>]*>\s*(?P<order>\d+)\s*</td>
        .*?
        <td\s+class="tb_listc"[^>]*>\s*(?P<date>\d{2}-\d{2}-\d{4})\s*</td>
        .*?
        <a\s+href="(?P<href>/pop/pdf_pedN\.php\?idi=fr[^"]+)"[^>]*title="PDF\s+FR"
        """,
        re.IGNORECASE | re.DOTALL | re.VERBOSE,
    )
    for match in pattern.finditer(html):
        order_no = _norm_text(match.group("order"))
        order_date = _norm_text(match.group("date"))
        pdf_href = _norm_text(match.group("href"))
        if not order_no or not order_date or not pdf_href:
            continue
        rows.append(UniversPedidoRow(order_no=order_no, order_date=order_date, pdf_href=pdf_href, planned_departure=""))
    return rows


def _parse_time(raw: str, fallback: str) -> dt_time:
    text = (raw or "").strip() or fallback
    try:
        return datetime.strptime(text, "%H:%M").time()
    except Exception:
        return datetime.strptime(fallback, "%H:%M").time()


def univers_ready() -> bool:
    return bool(_univers_enabled and _univers_base_url and _univers_username and _univers_password)


def univers_status() -> dict[str, Any]:
    return {
        "enabled": bool(_univers_enabled),
        "ready": univers_ready(),
        "base_url": _univers_base_url,
        "schedule_text": f"{_univers_start_time} - {_univers_end_time} cada {_univers_interval_minutes} minutos",
        "username_configured": bool(_univers_username),
        "password_configured": bool(_univers_password),
    }


def recent_logs(days: int = 4, limit: int = 200) -> list[Any]:
    cutoff = datetime.now() - timedelta(days=days)
    with _Session(_engine) as s:
        rows = (
            s.execute(
                _select(_ProcessedLog)
                .where(_ProcessedLog.created_at >= cutoff)
                .order_by(_ProcessedLog.created_at.desc(), _ProcessedLog.id.desc())
            )
            .scalars()
            .all()
        )
    return rows[:limit]


def start_scheduler() -> None:
    global _thread
    if _thread is not None and _thread.is_alive():
        return
    _stop_event.clear()
    _thread = threading.Thread(target=_scheduler_loop, name="univers-automation", daemon=True)
    _thread.start()


def _scheduler_loop() -> None:
    global _last_slot_key
    while not _stop_event.wait(20):
        if not univers_ready():
            continue
        now = datetime.now()
        slot_key = _slot_key_for(now)
        if not slot_key or slot_key == _last_slot_key:
            continue
        result = run_univers_cycle(manual=False, now=now)
        if result.get("started"):
            _last_slot_key = slot_key


def _slot_key_for(now: datetime) -> str:
    start = _parse_time(_univers_start_time, "06:30")
    end = _parse_time(_univers_end_time, "16:00")
    now_time = now.time().replace(second=0, microsecond=0)
    if now_time < start or now_time > end:
        return ""
    if (_univers_interval_minutes or 30) <= 0:
        return ""
    if now.minute % int(_univers_interval_minutes or 30) != 0:
        return ""
    return now.strftime("%Y-%m-%d %H:%M")


def run_univers_cycle(*, manual: bool = False, now: datetime | None = None) -> dict[str, Any]:
    current_time = now or datetime.now()
    if not _run_lock.acquire(blocking=False):
        return {
            "started": False,
            "ok": False,
            "notice_type": "info",
            "message": "La automatizacion ya esta en ejecucion.",
        }

    try:
        if not univers_ready():
            message = "Automatizacion Univers no configurada: faltan usuario y/o contraseña."
            _store_log("error", message, current_time)
            return {
                "started": True,
                "ok": False,
                "notice_type": "error",
                "message": message,
            }

        try:
            result = _run_cycle_internal(current_time)
            _store_log(result["level"], result["message"], current_time, kind=result.get("kind", "event"))
            return {
                "started": True,
                "ok": result["level"] != "error",
                "notice_type": "success" if result["level"] == "success" else ("info" if result["level"] == "info" else "error"),
                "message": result["message"],
            }
        except Exception as exc:
            if _logger:
                _logger.exception("Error en la automatizacion de Univers", exc_info=exc)
            message = "Error en la automatizacion de Univers."
            _store_log("error", message, current_time)
            return {
                "started": True,
                "ok": False,
                "notice_type": "error",
                "message": message,
            }
    finally:
        _run_lock.release()


def _run_cycle_internal(current_time: datetime) -> dict[str, str]:
    opener = _build_opener()
    login_html = _http_read_text(opener, _univers_base_url)
    post_url = urljoin(_univers_base_url, "/login.php")
    payload = urlencode(
        {
            "inp_login": _univers_username,
            "inp_pass": _univers_password,
            "env": "Conexi??n",
        }
    ).encode("utf-8")
    after_login_html = _http_read_text(opener, post_url, data=payload, referer=_univers_base_url)

    if 'name="inp_login"' in after_login_html.lower():
        return {"level": "error", "message": "No se pudo iniciar sesion en Univers."}

    pedidos_url = _discover_pedidos_url(after_login_html, post_url)
    received_rows = _fetch_pedidos_rows(opener, pedidos_url, post_url, "1")
    production_rows = _fetch_pedidos_rows(opener, pedidos_url, pedidos_url, "2")
    sent_rows = _fetch_pedidos_rows(opener, pedidos_url, pedidos_url, "3")
    # Univers puede conservar un entregado en distintas pestañas según su estado.
    delivered_orders = _sync_univers_deliveries(received_rows + production_rows + sent_rows, current_time)


    recent_received_rows = [row for row in received_rows if _is_within_last_days(row.order_date, current_time, 7)]
    production_rescue_rows = [row for row in production_rows if _has_planned_departure_today_or_later(row.planned_departure, current_time)]
    sent_rescue_rows = [row for row in sent_rows if _is_within_last_days(row.planned_departure, current_time, 7)]
    rescue_rows = production_rescue_rows + sent_rescue_rows
    active_order_nos = [row.order_no for row in received_rows]
    auto_assigned_before = _sync_pending_univers_orders(active_order_nos, rescue_rows)

    rows_to_process: list[tuple[str, UniversPedidoRow]] = []
    production_rescue_order_nos: set[str] = set()
    sent_rescue_order_nos: set[str] = set()
    seen_order_nos: set[str] = set()

    for row in recent_received_rows:
        order_no = _norm_text(row.order_no)
        if not order_no or order_no in seen_order_nos:
            continue
        seen_order_nos.add(order_no)
        rows_to_process.append(("received", row))

    for row in production_rescue_rows:
        order_no = _norm_text(row.order_no)
        if not order_no or order_no in seen_order_nos:
            continue
        seen_order_nos.add(order_no)
        production_rescue_order_nos.add(order_no)
        rows_to_process.append(("production", row))

    for row in sent_rescue_rows:
        order_no = _norm_text(row.order_no)
        if not order_no or order_no in seen_order_nos:
            continue
        seen_order_nos.add(order_no)
        sent_rescue_order_nos.add(order_no)
        rows_to_process.append(("sent", row))

    if not rows_to_process:
        if delivered_orders:
            return {"level": "success", "message": f"Entregas actualizadas desde Univers: {', '.join(delivered_orders)}.", "kind": "import"}
        return {"level": "info", "message": _NO_NEW_FILES_MESSAGE, "kind": "idle"}

    already_imported: list[str] = []
    downloaded_orders: list[str] = []
    download_errors: list[str] = []
    production_download_errors: list[str] = []

    with _Session(_engine) as s:
        for row_source, row in rows_to_process:
            sync = s.execute(_select(_UniversOrderSync).where(_UniversOrderSync.order_no == row.order_no)).scalar_one_or_none()
            existing_order = s.get(_Order, row.order_no)
            if existing_order is not None:
                already_imported.append(row.order_no)
                existing_order.visible_univers = True
                if sync is None:
                    sync = _UniversOrderSync(order_no=row.order_no, order_date=row.order_date)
                    s.add(sync)
                sync.order_date = row.order_date
                sync.last_seen_at = current_time
                sync.last_result = "already_imported"
                continue

            try:
                if not _norm_text(row.pdf_href):
                    raise ValueError("Fila de Univers sin PDF frances")
                pdf_url = urljoin(pedidos_url, row.pdf_href)
                pdf_bytes = _http_read_bytes(opener, pdf_url, referer=pedidos_url)
                target_path = _target_pdf_path(row.order_no)
                target_path.write_bytes(pdf_bytes)
                downloaded_orders.append(row.order_no)
                if sync is None:
                    sync = _UniversOrderSync(order_no=row.order_no, order_date=row.order_date)
                    s.add(sync)
                sync.order_date = row.order_date
                sync.last_seen_at = current_time
                sync.last_downloaded_at = current_time
                sync.last_result = "downloaded"
            except Exception as exc:
                if _logger:
                    _logger.exception("No se pudo descargar el PDF frances de Univers para %s", row.order_no, exc_info=exc)
                download_errors.append(row.order_no)
                if row_source == "production":
                    production_download_errors.append(row.order_no)
                if sync is None:
                    sync = _UniversOrderSync(order_no=row.order_no, order_date=row.order_date)
                    s.add(sync)
                sync.order_date = row.order_date
                sync.last_seen_at = current_time
                sync.last_result = "download_error"
        s.commit()

    import_result = _process_inbox_pdfs()
    imported_orders = [str(value) for value in import_result.get("imported_orders", [])]
    skipped_orders = [str(value) for value in import_result.get("skipped_orders", [])]
    all_already_imported = _ordered_unique(already_imported + skipped_orders)
    auto_assigned_after = _sync_pending_univers_orders(active_order_nos, rescue_rows)
    auto_assigned_existing = [order_no for order_no in _ordered_unique(auto_assigned_before + auto_assigned_after) if order_no not in imported_orders]

    with _Session(_engine) as s:
        sync_rows = s.execute(_select(_UniversOrderSync).where(_UniversOrderSync.order_no.in_(imported_orders + all_already_imported + download_errors))).scalars().all()
        by_order = {row.order_no: row for row in sync_rows}
        synchronized_orders = s.execute(
            _select(_Order).where(_Order.order_no.in_(_ordered_unique(imported_orders + all_already_imported)))
        ).scalars().all()
        from app.package_helpers import order_has_paid_portes

        portes_paid_orders = {
            row.order_no for row in (received_rows + production_rows + sent_rows) if getattr(row, "portes_paid", False)
        }
        for order in synchronized_orders:
            order.visible_univers = True
            if order.order_no in portes_paid_orders or order_has_paid_portes(order):
                order.portes_pagados = True
        for order_no in imported_orders:
            row = by_order.get(order_no)
            if row is not None:
                row.last_result = "imported"
                row.last_seen_at = current_time
        for order_no in all_already_imported:
            row = by_order.get(order_no)
            if row is not None:
                row.last_result = "already_imported"
                row.last_seen_at = current_time
        for order_no in download_errors:
            row = by_order.get(order_no)
            if row is not None:
                row.last_result = "download_error"
                row.last_seen_at = current_time
        s.commit()

    imported_rescued_production = [order_no for order_no in imported_orders if order_no in production_rescue_order_nos]
    imported_rescued_sent = [order_no for order_no in imported_orders if order_no in sent_rescue_order_nos]
    imported_regular = [order_no for order_no in imported_orders if order_no not in production_rescue_order_nos and order_no not in sent_rescue_order_nos]
    message_parts: list[str] = []
    if delivered_orders:
        message_parts.append(f"Entregas actualizadas desde Univers: {', '.join(delivered_orders)}.")
    if imported_regular:
        message_parts.append(f"Importados los pedidos {', '.join(imported_regular)}.")
    if imported_rescued_production:
        message_parts.append(f"Rescatados desde En produccion: {', '.join(imported_rescued_production)}.")
    if imported_rescued_sent:
        message_parts.append(f"Rescatados desde Enviado / Entregado: {', '.join(imported_rescued_sent)}.")
    if auto_assigned_existing:
        message_parts.append(f"Fechados automaticamente: {', '.join(auto_assigned_existing)}.")
    if production_download_errors:
        message_parts.append(f"No se pudieron descargar desde En produccion: {', '.join(production_download_errors)}.")
    elif download_errors:
        message_parts.append(f"No se pudieron descargar los pedidos {', '.join(download_errors)}.")

    if not message_parts:
        return {"level": "info", "message": _NO_NEW_FILES_MESSAGE, "kind": "idle"}
    if download_errors and not imported_orders:
        return {"level": "error", "message": " ".join(message_parts), "kind": "error"}
    if download_errors:
        return {"level": "error", "message": " ".join(message_parts), "kind": "error"}
    return {"level": "success", "message": " ".join(message_parts), "kind": "import"}


def _discover_pedidos_url(html: str, base_url: str) -> str:
    parser = _PedidosLinkParser()
    parser.feed(html)
    for text, href in parser.links:
        if "pedidos" in _key(text):
            return urljoin(base_url, href)
    return urljoin(base_url, "/pedidos.php")


def _build_opener():
    cookies = CookieJar()
    return build_opener(HTTPCookieProcessor(cookies))


def _http_read_text(opener, url: str, data: bytes | None = None, referer: str | None = None) -> str:
    request = Request(
        url,
        data=data,
        headers=_request_headers(referer=referer, content_type=("application/x-www-form-urlencoded" if data else None)),
    )
    with opener.open(request, timeout=30) as response:
        payload = response.read()
        charset = response.headers.get_content_charset() or "utf-8"
    return payload.decode(charset, errors="replace")


def _http_read_bytes(opener, url: str, referer: str | None = None) -> bytes:
    request = Request(url, headers=_request_headers(referer=referer))
    with opener.open(request, timeout=60) as response:
        return response.read()


def _request_headers(*, referer: str | None = None, content_type: str | None = None) -> dict[str, str]:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
        "Accept": "*/*",
    }
    if referer:
        headers["Referer"] = referer
    if content_type:
        headers["Content-Type"] = content_type
    return headers


def _normalize_date(raw: str) -> str:
    text = _norm_text(raw)
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).strftime("%d-%m-%Y")
        except Exception:
            continue
    return text


def _parse_order_date(raw: str) -> datetime | None:
    text = _normalize_date(raw)
    try:
        return datetime.strptime(text, "%d-%m-%Y")
    except Exception:
        return None


def _delivered_date(row: UniversPedidoRow, current_time: datetime) -> datetime | None:
    match = re.search(r"\bentreg\w*(?:\s*[:\-]?\s*(?:el\s+)?)?(\d{1,2})[-/](\d{1,2})(?:[-/](\d{2,4}))?(?:\s+(\d{1,2}):(\d{2}))?", _norm_text(row.status_text), re.IGNORECASE)
    if not match:
        return None
    day, month = int(match.group(1)), int(match.group(2))
    base = _parse_order_date(row.shipment_date) or _parse_order_date(row.planned_departure) or _parse_order_date(row.order_date) or current_time
    explicit_year = int(match.group(3)) if match.group(3) else None
    if explicit_year is not None and explicit_year < 100:
        explicit_year += 2000
    years = [explicit_year] if explicit_year else [base.year, base.year - 1, base.year + 1]
    candidates = []
    for year in years:
        try:
            candidates.append(datetime(year, month, day, int(match.group(4) or 0), int(match.group(5) or 0)))
        except ValueError:
            continue
    return min(candidates, key=lambda value: abs((value.date() - base.date()).days)) if candidates else None


def _sync_univers_deliveries(rows: list[UniversPedidoRow], current_time: datetime) -> list[str]:
    delivered = {row.order_no: _delivered_date(row, current_time) for row in rows}
    delivered = {order_no: date for order_no, date in delivered.items() if order_no and date is not None}
    if not delivered:
        return []
    updated: list[str] = []
    with _Session(_engine) as s:
        orders = s.execute(_select(_Order).where(_Order.order_no.in_(list(delivered)))).scalars().all()
        for order in orders:
            if order.delivery_date is None:
                order.delivery_date = delivered[order.order_no]
                order.visible_univers = True
                updated.append(order.order_no)
        s.commit()
    return updated


def _is_within_last_days(raw: str, current_time: datetime, days: int) -> bool:
    parsed = _parse_order_date(raw)
    if parsed is None:
        return False
    delta = (current_time.date() - parsed.date()).days
    return 0 <= delta < max(days, 1)


def _has_planned_departure_today_or_later(raw: str, current_time: datetime) -> bool:
    parsed = _parse_order_date(raw)
    if parsed is None:
        return False
    return parsed.date() >= current_time.date()


def _fetch_pedidos_rows(opener, pedidos_url: str, referer: str, status_value: str) -> list[UniversPedidoRow]:
    payload = urlencode(
        {
            "filtro_ord": "",
            "filtro_cli": "",
            "est": status_value,
            "slt_prev_salida": "",
            "slt_enviado": "",
        }
    ).encode("utf-8")
    pedidos_html = _http_read_text(opener, pedidos_url, data=payload, referer=referer)
    parser = _PedidosTableParser()
    parser.feed(pedidos_html)
    return parser.rows or _extract_rows_with_regex(pedidos_html)


def _target_pdf_path(order_no: str) -> Path:
    safe_order = re.sub(r"[^A-Za-z0-9_-]+", "-", order_no).strip("-") or "univers"
    candidate = Path(_pdf_inbox) / f"univers-{safe_order}.pdf"
    if not candidate.exists():
        return candidate
    index = 1
    while True:
        alt = Path(_pdf_inbox) / f"univers-{safe_order}-{index}.pdf"
        if not alt.exists():
            return alt
        index += 1


def _store_log(level: str, message: str, created_at: datetime, kind: str = "event") -> None:
    with _Session(_engine) as s:
        clean_message = (message or "").strip()
        if kind == "idle" and clean_message == _NO_NEW_FILES_MESSAGE:
            recent_rows = (
                s.execute(
                    _select(_ProcessedLog)
                    .where(_ProcessedLog.source == "univers")
                    .order_by(_ProcessedLog.created_at.desc(), _ProcessedLog.id.desc())
                )
                .scalars()
                .all()
            )[:3]
            latest = recent_rows[0] if recent_rows else None
            previous = recent_rows[1] if len(recent_rows) > 1 else None

            if latest is None or latest.message != _NO_NEW_FILES_MESSAGE:
                s.add(
                    _ProcessedLog(
                        created_at=created_at,
                        level="info",
                        source="univers",
                        message=_NO_NEW_FILES_MESSAGE,
                    )
                )
            elif previous is None or previous.message != _NO_NEW_FILES_MESSAGE:
                s.add(
                    _ProcessedLog(
                        created_at=created_at,
                        level="info",
                        source="univers",
                        message=_NO_NEW_FILES_MESSAGE,
                    )
                )
            else:
                latest.created_at = created_at
                latest.level = "info"
                latest.message = _NO_NEW_FILES_MESSAGE
        else:
            s.add(
                _ProcessedLog(
                    created_at=created_at,
                    level=(level or "info")[:20],
                    source="univers",
                    message=clean_message,
                )
            )
        old_cutoff = created_at - timedelta(days=30)
        old_rows = (
            s.execute(
                _select(_ProcessedLog)
                .where(_ProcessedLog.created_at < old_cutoff)
                .order_by(_ProcessedLog.created_at.asc())
            )
            .scalars()
            .all()
        )
        for row in old_rows:
            s.delete(row)
        s.commit()


def _ordered_unique(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = _norm_text(value)
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _pick_route_for_univers_ship_date(day_iso: str):
    routes = list(_get_routes_for_day(day_iso) or []) if _get_routes_for_day else []
    if not routes:
        return _create_route_for_day(day_iso, "FRANCIA") if _create_route_for_day else None
    if len(routes) == 1:
        return routes[0]
    for route in routes:
        route_name = _norm_text(getattr(route, "name", "")).upper()
        if route_name.startswith("FR"):
            return route
    return routes[0]


def _sync_pending_univers_orders(active_order_nos: list[str], production_rows: list[UniversPedidoRow]) -> list[str]:
    active_set = {(_norm_text(value)) for value in active_order_nos if _norm_text(value)}
    production_dates: dict[str, datetime] = {}
    for row in production_rows:
        order_no = _norm_text(row.order_no)
        planned_departure = _parse_order_date(row.planned_departure)
        if order_no and planned_departure is not None:
            production_dates[order_no] = planned_departure

    auto_assigned_orders: list[str] = []
    with _Session(_engine) as s:
        pending_orders = (
            s.execute(
                _select(_Order).where(_Order.ship_date == None)  # noqa: E711
            )
            .scalars()
            .all()
        )
        for order in pending_orders:
            source = _norm_text(getattr(order, "source", ""))
            order_no = _norm_text(getattr(order, "order_no", ""))
            if source != "pdf":
                order.needs_fechar = False
                continue
            if order_no in active_set:
                order.needs_fechar = False
                continue

            planned_departure = production_dates.get(order_no)
            if planned_departure is None:
                order.needs_fechar = True
                continue

            route_id = None
            if not bool(getattr(order, "is_agency", False)):
                route = _pick_route_for_univers_ship_date(planned_departure.date().isoformat())
                route_id = getattr(route, "id", None) if route is not None else None

            order.ship_date = planned_departure
            order.route_id = route_id
            order.needs_fechar = False
            auto_assigned_orders.append(order_no)
        s.commit()
    return auto_assigned_orders
