from __future__ import annotations

from datetime import date, datetime
from typing import Optional
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi.responses import RedirectResponse


def _norm(s: Optional[str]) -> str:
    return (s or "").strip()


def _safe_next_url(next_url: Optional[str], fallback: str) -> str:
    n = _norm(next_url)
    if not n:
        return fallback
    if not n.startswith("/") or n.startswith("//"):
        return fallback
    if "\n" in n or "\r" in n:
        return fallback
    return n


def _with_notice(url: str, message: str, level: str = "success") -> str:
    safe_url = _safe_next_url(url, "/")
    parts = urlsplit(safe_url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in {"notice", "notice_type", "success", "error", "geo_result"}]
    query.append(("notice", _norm(message)))
    query.append(("notice_type", _norm(level) or "success"))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _redirect_notice(url: str, message: str, level: str = "success") -> RedirectResponse:
    return RedirectResponse(url=_with_notice(url, message, level), status_code=303)


def _clean_order_no_list(values) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in values or []:
        value = _norm(str(raw))
        if not value or value in seen:
            continue
        seen.add(value)
        cleaned.append(value)
    return cleaned


def _to_int_or_none(x: Optional[str]) -> Optional[int]:
    raw = _norm(x)
    if not raw:
        return None
    try:
        return int(raw)
    except Exception:
        return None


def _to_qty(x: Optional[str], default: int = 1) -> int:
    v = _to_int_or_none(x)
    if v is None:
        return int(default)
    return max(0, int(v))


def _safe_month(month: Optional[str]) -> Optional[str]:
    raw = _norm(month)
    if not raw:
        return None
    if not re.match(r"^\d{4}-\d{2}$", raw):
        return None
    try:
        y, m = raw.split("-")
        date(int(y), int(m), 1)
        return raw
    except Exception:
        return None


def _parse_date_yyyy_mm_dd(raw: Optional[str]) -> Optional[datetime]:
    value = _norm(raw)
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d")
    except Exception:
        return None


def _safe_day_iso(raw: Optional[str]) -> Optional[str]:
    dt = _parse_date_yyyy_mm_dd(raw)
    if not dt:
        return None
    return dt.date().isoformat()


def _holiday_redirect_url(day_iso: str, month: Optional[str]) -> str:
    month_ok = _safe_month(month) or day_iso[:7]
    return f"/planner?month={month_ok}&holiday_date={day_iso}"


def _is_valid_postal_city(raw: Optional[str]) -> bool:
    value = _norm(raw)
    if not value:
        return False
    return bool(re.match(r"^\s*(?:\d{4,5}|[A-Za-z]{2}\s*-?\s*\d{3})\s*[-,]?\s*.+$", value))


def _order_status_code(order) -> str:
    if getattr(order, "delivery_date", None):
        return "delivered"
    if getattr(order, "ship_date", None):
        return "scheduled"
    return "pending"


def _order_status_label(order) -> str:
    code = _order_status_code(order)
    if code == "delivered":
        return "Entregado"
    if code == "scheduled":
        return "Programado"
    return "Pendiente"


def normalize_address(s: Optional[str]) -> str:
    txt = _norm(s).lower()
    txt = unicodedata.normalize("NFKD", txt)
    txt = "".join(ch for ch in txt if not unicodedata.combining(ch))
    txt = txt.replace(" - ", " ")
    txt = re.sub(r"[^a-z0-9]+", " ", txt)
    txt = re.sub(r"\s+", " ", txt)
    return txt.strip()


def _compose_address(address_line: Optional[str], postal_city: Optional[str]) -> str:
    return _norm(f"{_norm(address_line)} {_norm(postal_city)}")


def _address_tokens(s: str) -> list[str]:
    return [tok for tok in normalize_address(s).split(" ") if tok]


def _postal_code_from_tokens(tokens: list[str]) -> Optional[str]:
    for tok in tokens:
        if re.fullmatch(r"\d{5}", tok):
            return tok
    return None


def _safe_client_orders_status(status: Optional[str]) -> str:
    value = _norm(status).lower()
    if value in ("pending", "scheduled", "delivered"):
        return value
    return "all"


def _build_geocode_query(address_line: Optional[str], postal_city: Optional[str]) -> str:
    parts = [(_norm(address_line) or ""), (_norm(postal_city) or "")]
    addr = ", ".join([p for p in parts if p])
    addr = addr.replace(" - ", " ")
    while "  " in addr:
        addr = addr.replace("  ", " ")
    addr = addr.strip().strip(",")
    addr_lower = addr.lower()
    if addr and re.search(r"\bad\s*-?\s*\d{3}\b", addr_lower):
        if "andorra" not in addr_lower:
            addr = f"{addr}, Andorra"
    elif addr and "france" not in addr_lower and "madrid" not in addr_lower and "espa?a" not in addr_lower and "espana" not in addr_lower and "andorra" not in addr_lower:
        addr = f"{addr}, France"
    return addr


def round_up_minutes(value: Optional[int], step: int = 10) -> Optional[int]:
    if value is None:
        return None
    try:
        v = int(value)
    except Exception:
        return None
    if v <= 0:
        return 0
    return ((v + step - 1) // step) * step


def fmt_duration_minutes(total_minutes: Optional[int]) -> str:
    if total_minutes is None:
        return "-"
    try:
        mins = int(total_minutes)
    except Exception:
        return "-"
    if mins < 0:
        mins = 0
    h = mins // 60
    m = mins % 60
    if h <= 0:
        return f"{m}min"
    return f"{h}h{m:02d}min"


def fmt_kg(v: Optional[float]) -> str:
    if v is None:
        return "-"
    try:
        return f"{round(float(v), 1):.1f}"
    except Exception:
        return "-"
