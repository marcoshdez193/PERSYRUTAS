from __future__ import annotations

from typing import List, Dict, Optional, Tuple
import os
import json
import urllib.parse
import urllib.request
import urllib.error
import socket


ORIGIN_ADDRESS = "C/ Forja 1, 28946 Fuenlabrada, Madrid"
ORS_BASE_URL = "https://api.openrouteservice.org"
ORS_PROFILE = "driving-car"
ORS_TIMEOUT_SECONDS = 12

ORS_DEBUG = (os.getenv("ORS_DEBUG") or "").strip() in ("1", "true", "True", "YES", "yes")


class BaseRoutingProvider:
    def calculate_segments(self, origin: str, destinations: List[str]) -> List[Dict]:
        raise NotImplementedError

    def geocode(self, text: str) -> Tuple[float, float]:
        raise NotImplementedError

    def directions_segment(self, a: Tuple[float, float], b: Tuple[float, float]) -> Tuple[float, float]:
        raise NotImplementedError


class OpenRouteServiceProvider(BaseRoutingProvider):
    def __init__(self, api_key: Optional[str] = None):
        self.api_key = (api_key or os.getenv("ORS_API_KEY") or "").strip()
        self._geocode_cache: Dict[str, Tuple[float, float]] = {}
        self._segment_cache: Dict[Tuple[Tuple[float, float], Tuple[float, float]], Tuple[float, float]] = {}

    def _debug(self, *args):
        if ORS_DEBUG:
            print("[ORS]", *args)

    def _sanitize_url(self, url: str) -> str:
        return url.replace(self.api_key, "***") if self.api_key else url

    def _http_get_json(self, url: str, accept: str = "application/json") -> dict:
        if not self.api_key:
            raise RuntimeError("Missing ORS_API_KEY")

        headers = {
            "Accept": accept,
            "Authorization": self.api_key,
            "User-Agent": "TransporteOK/1.0",
        }

        self._debug("GET", self._sanitize_url(url))

        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=ORS_TIMEOUT_SECONDS) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                status = getattr(resp, "status", None)
                if status is not None:
                    self._debug("HTTP", status)
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", errors="replace")
            except Exception:
                body = ""
            self._debug("HTTPError", e.code, body[:300])
            raise RuntimeError(f"ORS HTTP {e.code}: {body[:200]}") from e
        except socket.timeout as e:
            self._debug("TIMEOUT", f"{ORS_TIMEOUT_SECONDS}s", self._sanitize_url(url))
            raise RuntimeError(f"ORS timeout after {ORS_TIMEOUT_SECONDS}s") from e
        except Exception as e:
            self._debug("Error", repr(e))
            raise RuntimeError(f"ORS request failed: {repr(e)}") from e

        try:
            return json.loads(raw)
        except Exception as e:
            self._debug("JSON parse error", raw[:300])
            raise RuntimeError("ORS returned non-JSON response") from e

    def _guess_country_code(self, text: str) -> Optional[str]:
        t = (text or "").lower()
        if "france" in t or " france" in t:
            return "FR"
        if "madrid" in t or "fuenlabrada" in t or "españa" in t or "espana" in t:
            return "ES"
        return None

    def geocode(self, text: str) -> Tuple[float, float]:
        text = (text or "").strip()
        if not text:
            raise RuntimeError("Empty address")

        if text in self._geocode_cache:
            return self._geocode_cache[text]

        params = {
            "api_key": self.api_key,
            "text": text,
            "size": 1,
        }

        cc = self._guess_country_code(text)
        if cc:
            params["boundary.country"] = cc

        qs = urllib.parse.urlencode(params)
        url = f"{ORS_BASE_URL}/geocode/search?{qs}"
        payload = self._http_get_json(url, accept="application/json")

        feats = payload.get("features") or []
        if not feats:
            raise RuntimeError(f"Geocode no results for: {text}")

        coords = ((feats[0].get("geometry") or {}).get("coordinates") or [])
        if len(coords) < 2:
            raise RuntimeError(f"Geocode bad coordinates for: {text}")

        lon, lat = float(coords[0]), float(coords[1])
        self._geocode_cache[text] = (lon, lat)
        self._debug("Geocode OK:", text, "=>", lon, lat)
        return lon, lat

    def directions_segment(self, a: Tuple[float, float], b: Tuple[float, float]) -> Tuple[float, float]:
        key = (a, b)
        if key in self._segment_cache:
            return self._segment_cache[key]

        start = f"{a[0]},{a[1]}"
        end = f"{b[0]},{b[1]}"

        qs = urllib.parse.urlencode({
            "api_key": self.api_key,
            "start": start,
            "end": end,
        })
        url = f"{ORS_BASE_URL}/v2/directions/{ORS_PROFILE}?{qs}"

        # ORS exige geo+json en directions (si no -> 406)
        payload = self._http_get_json(url, accept="application/geo+json;charset=UTF-8")

        features = payload.get("features") or []
        if not features:
            if "error" in payload:
                raise RuntimeError(f"Directions error: {payload.get('error')}")
            raise RuntimeError("Directions: empty features")

        props = (features[0].get("properties") or {})
        segments = props.get("segments") or []
        if not segments:
            raise RuntimeError("Directions: empty segments")

        seg0 = segments[0]
        dist_m = float(seg0.get("distance", 0.0))
        dur_s = float(seg0.get("duration", 0.0))

        self._segment_cache[key] = (dist_m, dur_s)
        self._debug("Directions OK:", start, "->", end, "dist_m", dist_m, "dur_s", dur_s)
        return dist_m, dur_s

    def calculate_segments(self, origin: str, destinations: List[str]) -> List[Dict]:
        if not destinations:
            return []

        origin_coord = self.geocode(origin)
        coords: List[Tuple[float, float]] = [self.geocode(d) for d in destinations]

        out: List[Dict] = []
        prev_addr = origin
        prev_coord = origin_coord

        for i, dest_addr in enumerate(destinations):
            dest_coord = coords[i]
            dist_m, dur_s = self.directions_segment(prev_coord, dest_coord)

            km = dist_m / 1000.0
            minutes = int(round(dur_s / 60.0))

            out.append({
                "from": prev_addr,
                "to": dest_addr,
                "km": float(round(km, 1)),
                "minutes": int(minutes),
            })

            prev_addr = dest_addr
            prev_coord = dest_coord

        return out


class RoutingService:
    def __init__(self, provider: BaseRoutingProvider | None = None):
        self.provider = provider or OpenRouteServiceProvider()

    def geocode_address(self, address: str) -> Tuple[float, float]:
        return self.provider.geocode(address)

    def calculate_route_segments(self, addresses: List[str]) -> List[Dict]:
        if not addresses:
            return []
        return self.provider.calculate_segments(ORIGIN_ADDRESS, addresses)

    def calculate_route_segments_coords(
        self,
        origin_coord: Tuple[float, float],
        dest_coords: List[Tuple[float, float]],
        dest_labels: Optional[List[str]] = None,
    ) -> List[Dict]:
        """
        Calcula tramos usando COORDENADAS, sin geocoding.
        - origin_coord: (lon, lat)
        - dest_coords: lista (lon, lat)
        - dest_labels: opcional, textos para 'to'
        """
        if not dest_coords:
            return []

        if dest_labels is None:
            dest_labels = [f"Stop {i+1}" for i in range(len(dest_coords))]

        out: List[Dict] = []
        prev_coord = origin_coord
        prev_label = "ORIGIN"

        for i, coord in enumerate(dest_coords):
            dist_m, dur_s = self.provider.directions_segment(prev_coord, coord)

            km = dist_m / 1000.0
            minutes = int(round(dur_s / 60.0))

            out.append({
                "from": prev_label,
                "to": dest_labels[i],
                "km": float(round(km, 1)),
                "minutes": int(minutes),
            })

            prev_coord = coord
            prev_label = dest_labels[i]

        return out


routing_service = RoutingService()