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
