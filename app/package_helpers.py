from __future__ import annotations

from typing import Optional

BASE_DIM = (100, 25, 29)
BASE_WEIGHTS = {"Normal": 5.0, "Tunel": 1.0, "Cierre": 10.0, "PVex": 3.0}


def estimate_package_weight_kg(length_cm, width_cm, height_cm, package_type) -> Optional[float]:
    if not length_cm or not width_cm or not height_cm:
        return None
    if not package_type:
        return None

    t = (package_type or "").strip()
    if t not in BASE_WEIGHTS:
        return None

    base_l, base_w, base_h = BASE_DIM
    base_vol = float(base_l * base_w * base_h)
    vol = float(int(length_cm) * int(width_cm) * int(height_cm))
    if base_vol <= 0:
        return None

    ratio = vol / base_vol
    return float(BASE_WEIGHTS[t]) * ratio


def estimate_package_weight_kg_relaxed(length_cm, width_cm, height_cm, package_type) -> float:
    base_l, base_w, base_h = BASE_DIM
    base_vol = float(base_l * base_w * base_h) if (base_l and base_w and base_h) else 1.0

    def _safe_dim(v, fallback: int) -> int:
        try:
            iv = int(v)
            return iv if iv > 0 else fallback
        except Exception:
            return fallback

    l = _safe_dim(length_cm, base_l)
    w = _safe_dim(width_cm, base_w)
    h = _safe_dim(height_cm, base_h)

    raw_type = (package_type or "").strip().lower()
    weight_by_type = {k.lower(): float(v) for k, v in BASE_WEIGHTS.items()}
    base_weight = weight_by_type.get(raw_type, float(BASE_WEIGHTS["Normal"]))

    vol = float(l * w * h)
    ratio = (vol / base_vol) if base_vol > 0 else 1.0
    if ratio <= 0:
        ratio = 1.0
    return base_weight * ratio


def _order_weight_warning(pkgs) -> bool:
    for p in pkgs:
        unit = estimate_package_weight_kg(p.length_cm, p.width_cm, p.height_cm, p.package_type)
        if unit is None:
            return True
    return False


def has_warning(o) -> bool:
    if not (o.reference or "").strip():
        return True
    if not (o.client_name or "").strip():
        return True
    if not (o.address_line or "").strip():
        return True
    if not (o.postal_city or "").strip():
        return True
    return False


def parse_money_eur(value: Optional[str]) -> Optional[float]:
    import re

    raw = str(value or "").strip()
    if not raw:
        return None
    cleaned = re.sub(r"[^0-9,.-]", "", raw)
    if not cleaned:
        return None
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        return float(cleaned)
    except Exception:
        return None


def order_is_univers(o) -> bool:
    order_no = str(getattr(o, "order_no", "") or "").strip().upper()
    if order_no.startswith("PX"):
        return False
    return getattr(o, "source", "") == "pdf" or bool(getattr(o, "visible_univers", False))


def order_has_paid_portes(o) -> bool:
    if bool(getattr(o, "portes_pagados", False)):
        return True
    fee = parse_money_eur(getattr(o, "transport_fee", None))
    return fee is not None and fee > 0.0


def order_needs_portes_alert(o) -> bool:
    if not order_is_univers(o):
        return False
    if order_has_paid_portes(o):
        return False
    amount = parse_money_eur(getattr(o, "amount_ht", None))
    return amount is not None and 0.0 < amount < 700.0


def build_portes_mailto(o) -> str:
    from urllib.parse import quote

    order_no = str(getattr(o, "order_no", "") or "").strip()
    reference = str(getattr(o, "reference", "") or "").strip() or "-"
    client_name = str(getattr(o, "client_name", "") or "").strip() or "-"
    amount_ht = str(getattr(o, "amount_ht", "") or "").strip() or "-"

    subject = f"Supplément frais de port 50 € - Commande N° {order_no} ({reference})"
    body = (
        f"Bonjour,\n\n"
        f"Sauf erreur de notre part, la commande N° {order_no} (Réf. : {reference}, Client : {client_name}) "
        f"présente un montant HT de {amount_ht}, inférieur à 700 €.\n\n"
        f"Conformément aux conditions convenues, le supplément de frais de port de 50,00 € n'apparaît pas "
        f"comme réglé / validé sur cette commande.\n\n"
        f"Merci de bien vouloir nous confirmer la prise en charge et le règlement de ce supplément de 50,00 €.\n\n"
        f"Cordialement,\n"
        f"Persycom"
    )
    return f"mailto:service-commercial-1@univers-home.com?subject={quote(subject)}&body={quote(body)}"


DEFAULT_PORTES_EMAIL_TEMPLATE = {
    "to": "service-commercial-1@univers-home.com",
    "cc": "",
    "subject": "Supplément frais de port 50 € - Commande N° {pedido} ({referencia})",
    "body": (
        "Bonjour,\n\n"
        "Sauf erreur de notre part, la commande N° {pedido} (Réf. : {referencia}, Client : {cliente}) "
        "présente un montant HT de {importe}, inférieur à 700 €.\n\n"
        "Conformément aux conditions convenues, le supplément de frais de port de 50,00 € n'apparaît pas "
        "comme réglé / validé sur cette commande.\n\n"
        "Merci de bien vouloir nous confirmer la prise en charge et le règlement de ce supplément de 50,00 €.\n\n"
        "Cordialement,\n"
        "Persycom"
    ),
}


def load_portes_email_template(engine) -> dict[str, str]:
    import json
    from sqlalchemy import text as sql_text

    res = dict(DEFAULT_PORTES_EMAIL_TEMPLATE)
    try:
        with engine.connect() as conn:
            row = conn.execute(
                sql_text("SELECT value FROM app_settings WHERE key = 'portes_email_template'")
            ).fetchone()
        if row and row[0]:
            parsed = json.loads(row[0])
            if isinstance(parsed, dict):
                for k in ("to", "cc", "subject", "body"):
                    if k in parsed and parsed[k] is not None:
                        res[k] = str(parsed[k])
    except Exception:
        pass
    return res


def save_portes_email_template(engine, data: dict[str, str]) -> dict[str, str]:
    import json
    from sqlalchemy import text as sql_text

    clean = {
        "to": str(data.get("to") or "").strip() or DEFAULT_PORTES_EMAIL_TEMPLATE["to"],
        "cc": str(data.get("cc") or "").strip(),
        "subject": str(data.get("subject") or "").strip() or DEFAULT_PORTES_EMAIL_TEMPLATE["subject"],
        "body": str(data.get("body") or "").strip() or DEFAULT_PORTES_EMAIL_TEMPLATE["body"],
    }
    payload = json.dumps(clean, ensure_ascii=False)
    with engine.begin() as conn:
        conn.execute(
            sql_text(
                "INSERT INTO app_settings (key, value) VALUES ('portes_email_template', :val) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            ),
            {"val": payload},
        )
    return clean
