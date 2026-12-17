from __future__ import annotations

from pathlib import Path
from typing import Optional
import re
import unicodedata

from pypdf import PdfReader


_POSTAL_CITY_RE = re.compile(r"^\s*(\d{5}|[A-Z]{1,3}-?\d{2,5})\b\s*[-,]?\s*(.+)\s*$", flags=re.IGNORECASE)
_FOOTER_NOISE_RE = re.compile(r"^(montant|tva|total|frais|transport|page|paiement|powered by)\b", flags=re.IGNORECASE)
_LABEL_NOISE_RE = re.compile(r"^(ref\.?|code\s+client|livraison|qte|qte:|qté|quantite|quantité|montant|frais|transport|total|tva|page|paiement)\b", flags=re.IGNORECASE)
_ADDRESS_HINT_RE = re.compile(
    r"\b(rue|avenue|av|boulevard|bd|chemin|route|ctra|carretera|calle|camino|plaza|place|allee|impasse|parc|zone|street|poligono|polígono)\b|(?:^|\s)c/|(?:^|\s)za\s|(?:^|\s)zi\s",
    flags=re.IGNORECASE,
)


def order_no_from_filename(path: Path) -> Optional[str]:
    match = re.search(r"(\d{4,})", path.stem)
    return match.group(1) if match else None


def pdf_to_text(pdf_path: Path) -> str:
    reader = PdfReader(str(pdf_path))
    parts = []
    for page in reader.pages:
        try:
            parts.append(page.extract_text() or "")
        except Exception:
            parts.append("")
    return "\n".join(parts)


def clean_ref(s: str) -> str:
    s = (s or "").strip()
    s = re.sub(r"\s+", " ", s)
    return s


def _strip_accents(s: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFD", s or "") if unicodedata.category(ch) != "Mn")


def _trim_footer_noise(raw: str) -> str:
    text = (raw or '').strip()
    if not text:
        return ''
    normalized = _strip_accents(text)
    match = re.search(r"\b(montant|tva|total|frais|transport|page|paiement|powered by)\b", normalized, flags=re.IGNORECASE)
    if match:
        text = text[:match.start()].strip(' -,:;')
    return text.strip()


def _find_phone_in_line(line: str) -> Optional[str]:
    raw = (line or "").strip()
    if not raw:
        return None

    match = re.search(r"(\+\d{2,3}\s+\d{9,10})", raw)
    if match:
        return re.sub(r"\s+", "", match.group(1))

    match = re.search(r"(\+\d{2,3}(?:\s+\d{1,3}){4,6})", raw)
    if match:
        return re.sub(r"\s+", "", match.group(1))

    match = re.search(r"\b(\d{9,10})\b", raw)
    if match:
        return match.group(1)

    return None


def _is_postal_city_line(normalized_line: str) -> bool:
    match = _POSTAL_CITY_RE.match((normalized_line or '').strip())
    if not match:
        return False
    city_part = match.group(2) or ''
    return bool(re.search(r"[A-Za-z]", city_part))


def _is_plausible_client_name(raw: str, normalized_line: str) -> bool:
    text = (raw or '').strip()
    norm = (normalized_line or '').strip()
    lowered = norm.lower()
    if not text:
        return False
    if _LABEL_NOISE_RE.match(lowered):
        return False
    if _FOOTER_NOISE_RE.match(lowered):
        return False
    if _is_postal_city_line(norm):
        return False
    if _find_phone_in_line(text):
        return False
    if _looks_like_address_line(text, norm):
        return False
    return True


def _looks_like_address_line(raw: str, normalized_line: str | None = None) -> bool:
    text = (raw or '').strip()
    norm = (normalized_line if normalized_line is not None else _strip_accents(text)).strip()
    lowered = norm.lower()
    if not text:
        return False
    if _LABEL_NOISE_RE.match(lowered) or _FOOTER_NOISE_RE.match(lowered):
        return False
    if _is_postal_city_line(norm):
        return False
    if _find_phone_in_line(text):
        return False
    if _ADDRESS_HINT_RE.search(lowered):
        return True
    if re.search(r"\d", text):
        return True
    return False


def _find_client_name(all_lines: list[str], normalized_lines: list[str], code_match: re.Match[str] | None) -> Optional[str]:
    if code_match is not None:
        code_idx = code_match.string[:code_match.end()].count('\n')
        after = all_lines[code_idx + 1:]
        after_norm = normalized_lines[code_idx + 1:]
        for raw, norm in zip(after[:5], after_norm[:5]):
            if _is_plausible_client_name(raw, norm):
                return raw.strip()

    first_postal_idx = next((i for i, norm in enumerate(normalized_lines) if _is_postal_city_line(norm)), None)
    limit = first_postal_idx if first_postal_idx is not None else min(len(all_lines), 12)
    for i in range(0, limit):
        raw = all_lines[i].strip()
        norm = normalized_lines[i].strip()
        if not _is_plausible_client_name(raw, norm):
            continue
        lookahead = normalized_lines[i + 1:min(i + 4, len(normalized_lines))]
        if any(_looks_like_address_line(all_lines[i + 1 + offset], next_norm) or _is_postal_city_line(next_norm) for offset, next_norm in enumerate(lookahead)):
            return raw
    return None


def _find_nearby_phone(all_lines: list[str], postal_idx: int) -> Optional[str]:
    start = max(0, postal_idx - 1)
    end = min(len(all_lines), postal_idx + 4)
    for idx in range(start, end):
        phone = _find_phone_in_line(all_lines[idx])
        if phone:
            return phone
    return None


def _parse_delivery_block_from(all_lines: list[str], normalized_lines: list[str], start_idx: int) -> dict[str, str | None] | None:
    for pc_idx in range(min(len(all_lines) - 1, start_idx + 10), start_idx, -1):
        raw_postal = all_lines[pc_idx].strip()
        norm_postal = normalized_lines[pc_idx].strip()
        if not _is_postal_city_line(norm_postal):
            continue

        address_line = None
        for addr_idx in range(pc_idx - 1, max(start_idx, pc_idx - 4) - 1, -1):
            raw_addr = all_lines[addr_idx].strip()
            norm_addr = normalized_lines[addr_idx].strip()
            if not raw_addr:
                continue
            if _FOOTER_NOISE_RE.match(norm_addr) or _LABEL_NOISE_RE.match(norm_addr):
                continue
            candidate = _trim_footer_noise(raw_addr)
            if not candidate:
                continue
            if not _looks_like_address_line(candidate, _strip_accents(candidate)):
                continue
            address_line = candidate
            break

        if not address_line:
            return None

        return {
            'address_line': address_line,
            'postal_city': raw_postal,
            'phone': _find_nearby_phone(all_lines, pc_idx),
        }
    return None


def _find_delivery_block(all_lines: list[str], normalized_lines: list[str]) -> tuple[dict[str, str | None] | None, bool]:
    marker_indexes = [
        idx for idx, normalized_line in enumerate(normalized_lines)
        if 'livraison' in normalized_line.lower() or 'adresse speciale' in normalized_line.lower()
    ]
    for idx in reversed(marker_indexes):
        block = _parse_delivery_block_from(all_lines, normalized_lines, idx)
        if block is not None:
            return block, True
    if marker_indexes:
        return None, True

    for pc_idx in range(len(all_lines) - 1, -1, -1):
        if not _is_postal_city_line(normalized_lines[pc_idx].strip()):
            continue
        block = _parse_delivery_block_from(all_lines, normalized_lines, max(-1, pc_idx - 4))
        if block is not None:
            return block, False
    return None, False


def sum_qte_from_pdf_text(text: str) -> int:
    try:
        normalized = _strip_accents(text)
        nums = re.findall(r"Qte\s*:\s*(\d+)", normalized, flags=re.IGNORECASE)
        if not nums:
            return 0
        return sum(int(n) for n in nums)
    except Exception:
        return 0


def parse_order_from_pdf_text(text: str) -> dict:
    out = {
        "reference": None,
        "client_code": None,
        "client_name": None,
        "address_line": None,
        "postal_city": None,
        "phone": None,
        "amount_ht": None,
        "transport_fee": None,
        "total_qte": 0,
    }

    normalized_text = _strip_accents(text)

    match = re.search(r"Ref\.\s*:\s*(.+?)(?:\s+Page\b|\n)", normalized_text, flags=re.IGNORECASE)
    if match:
        out["reference"] = clean_ref(match.group(1)).upper()

    code_match = re.search(r"Code\s+Client\s*:\s*([0-9]+)", normalized_text, flags=re.IGNORECASE)
    if code_match:
        code = code_match.group(1).strip()
        out["client_code"] = code[-3:] if len(code) >= 3 else code

    all_lines = [ln.rstrip() for ln in text.splitlines()]
    normalized_lines = [_strip_accents(ln).rstrip() for ln in text.splitlines()]
    client_name = _find_client_name(all_lines, normalized_lines, code_match)
    if client_name:
        out["client_name"] = client_name

    delivery_block, delivery_marker_seen = _find_delivery_block(all_lines, normalized_lines)
    if delivery_block is not None:
        out["address_line"] = delivery_block['address_line']
        out["postal_city"] = delivery_block['postal_city']
        if delivery_block.get('phone'):
            out["phone"] = delivery_block['phone']
    elif delivery_marker_seen:
        out["address_line"] = None
        out["postal_city"] = None
    else:
        out["address_line"] = None
        out["postal_city"] = None

    match = re.search(r"Montant\s+(?:Total\s+)?HT\s*([0-9\., ]+)\s*€?", normalized_text, flags=re.IGNORECASE)
    if match:
        out["amount_ht"] = clean_ref(match.group(1)) + " €"

    match = re.search(r"Frais\s+transport\s*([0-9\., ]+)\s*€?", normalized_text, flags=re.IGNORECASE)
    if match:
        out["transport_fee"] = clean_ref(match.group(1)) + " €"

    out["total_qte"] = sum_qte_from_pdf_text(text)
    return out


def parse_order_from_pdf(pdf_path: Path) -> dict:
    text = pdf_to_text(pdf_path)
    order_no = order_no_from_filename(pdf_path)
    base = parse_order_from_pdf_text(text)
    base["order_no"] = order_no
    base["source"] = "pdf"
    return base
