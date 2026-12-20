"""Normalización y limpieza de los datos de cada fuente.

Reglas de limpieza aplicadas:
- Se descartan trenes sin coordenadas o con coordenadas fuera de España
  (península, Baleares y Canarias).
- Los retrasos fuera de [-30, 1440] min se consideran erróneos y se anulan.
- Se eliminan duplicados por identificador (gana la fuente prioritaria).
- Los textos se recortan y se normalizan espacios.
- Las incidencias caducadas (fecha de fin pasada) se descartan.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from railcontrol.data.models import ExternalAlert, Incident, StationRef, Train

log = logging.getLogger(__name__)

# Caja aproximada que cubre España peninsular, Baleares y Canarias.
_LAT_RANGE = (27.0, 44.5)
_LON_RANGE = (-18.5, 4.6)
_DELAY_RANGE = (-30, 1440)

_GROUP_BY_CATEGORY = {
    "AV": "ave",
    "AV-MD": "avant",
    "LD": "ld",
    "MD": "md",
    "CERC": "cercanias",
}


def _clean_text(value: Any, max_len: int = 2000) -> str:
    if value is None:
        return ""
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text[:max_len]


def _parse_dt(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        if isinstance(value, int | float):
            # epoch en segundos o milisegundos
            secs = value / 1000 if value > 1e11 else value
            return datetime.fromtimestamp(secs, tz=UTC)
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except (ValueError, OverflowError, OSError):
        return None


def _valid_coords(lat: Any, lon: Any) -> bool:
    try:
        lat_f, lon_f = float(lat), float(lon)
    except (TypeError, ValueError):
        return False
    return _LAT_RANGE[0] <= lat_f <= _LAT_RANGE[1] and _LON_RANGE[0] <= lon_f <= _LON_RANGE[1]


def _clean_delay(value: Any) -> int | None:
    try:
        delay = int(round(float(value)))
    except (TypeError, ValueError):
        return None
    return delay if _DELAY_RANGE[0] <= delay <= _DELAY_RANGE[1] else None


def _product_name(value: Any) -> str:
    """'REGIONAL' -> 'Regional', pero respeta siglas cortas como 'AVE'."""
    name = _clean_text(value)
    if not name:
        return "Desconocido"
    return name.capitalize() if name.isupper() and len(name) > 4 else name


def _name(obj: Any) -> str | None:
    if isinstance(obj, dict):
        return _clean_text(obj.get("name")) or None
    return _clean_text(obj) or None


# ---------------------------------------------------------------- Trenalia --


def trains_from_trenalia(payload: dict) -> list[Train]:
    observed = _parse_dt(payload.get("generatedAt")) or datetime.now(UTC)
    out: list[Train] = []
    for raw in payload.get("trains", []) or []:
        if not _valid_coords(raw.get("lat"), raw.get("lon")) or not raw.get("id"):
            continue
        out.append(
            Train(
                id=str(raw["id"]).strip(),
                product=_product_name(raw.get("product")),
                group=_clean_text(raw.get("group")).lower() or "otros",
                company=_clean_text(raw.get("company")) or "Renfe",
                origin=_name(raw.get("origin")),
                destination=_name(raw.get("dest")),
                lat=float(raw["lat"]),
                lon=float(raw["lon"]),
                delay_min=_clean_delay(raw.get("delay")),
                speed_kmh=raw.get("speedKmh"),
                next_station=_name(raw.get("next")),
                source="trenalia",
                observed_at=observed,
            )
        )
    return out


def incidents_from_trenalia(payload: dict, now: datetime | None = None) -> list[Incident]:
    now = now or datetime.now(UTC)
    out: list[Incident] = []
    for raw in payload.get("incidents", []) or []:
        svc = raw.get("svc") or {}
        if svc.get("expired"):
            continue
        period = svc.get("period") or {}
        end = _parse_dt(raw.get("end")) or _parse_dt(period.get("to"))
        if end and end < now:
            continue
        stations = [
            StationRef(name=_clean_text(s.get("name")), lat=s.get("lat"), lon=s.get("lon"))
            for s in svc.get("stations", []) or []
            if s.get("name")
        ]
        lines = list(dict.fromkeys(svc.get("lines") or ([raw["line"]] if raw.get("line") else [])))
        out.append(
            Incident(
                id=str(raw.get("id")),
                source=_clean_text(raw.get("source")) or "ADIF",
                title=_clean_text(raw.get("title"), 300) or "Incidencia",
                text=_clean_text(raw.get("text")),
                level=_clean_text(raw.get("level")).lower() or "info",
                severity=int(svc.get("severity") or 0),
                kind=_clean_text(svc.get("kind")) or "info",
                lines=lines,
                nucleo=svc.get("nucleo"),
                stations=stations,
                affected_trains=[str(t) for t in svc.get("trains", []) or []],
                start=_parse_dt(raw.get("start"))
                or _parse_dt(period.get("from"))
                or _parse_dt(raw.get("pubDate")),
                end=end,
                url=raw.get("url") or svc.get("url"),
            )
        )
    return dedupe(out, key=lambda i: i.id)


def alerts_from_trenalia(payload: dict) -> list[ExternalAlert]:
    out: list[ExternalAlert] = []
    for raw in payload.get("alerts", []) or []:
        lat, lon = raw.get("lat"), raw.get("lon")
        coords_ok = _valid_coords(lat, lon)
        out.append(
            ExternalAlert(
                id=str(raw.get("id")),
                kind=_clean_text(raw.get("kind")) or "otro",
                level=int(raw.get("level") or 1),
                trains=[str(t) for t in raw.get("trains", []) or []],
                title=_clean_text(raw.get("title"), 300),
                minutes=raw.get("minutes"),
                lat=float(lat) if coords_ok else None,
                lon=float(lon) if coords_ok else None,
            )
        )
    return out


# ----------------------------------------------------------- RadarDeTrenes --


def trains_from_radar(payload: dict, *, include_commuter: bool = True) -> list[Train]:
    out: list[Train] = []
    for raw in payload.get("trains", []) or []:
        if raw.get("type") == "commuter" and not include_commuter:
            continue
        if not _valid_coords(raw.get("latitude"), raw.get("longitude")):
            continue
        code = raw.get("trainCode") or raw.get("id")
        if not code:
            continue
        category = _clean_text(raw.get("productCategory")).upper()
        product = _clean_text(raw.get("productName")) or "Desconocido"
        if raw.get("type") == "commuter" and raw.get("line"):
            product = f"Cercanías {raw['line']}"
        out.append(
            Train(
                id=str(code).strip(),
                product=product,
                group=_GROUP_BY_CATEGORY.get(category, "otros"),
                origin=_clean_text(raw.get("originName")) or None,
                destination=_clean_text(raw.get("destinationName")) or None,
                lat=float(raw["latitude"]),
                lon=float(raw["longitude"]),
                delay_min=_clean_delay(raw.get("delayMinutes")),
                speed_kmh=raw.get("speedKmh"),
                next_station=_clean_text(raw.get("nextStationName")) or None,
                source="radardetrenes",
                observed_at=_parse_dt(raw.get("timestamp")) or datetime.now(UTC),
            )
        )
    return out


# ------------------------------------------------------------------ utils --


def dedupe[T](items: Iterable[T], key) -> list[T]:
    seen: dict[Any, T] = {}
    for item in items:
        seen.setdefault(key(item), item)
    return list(seen.values())


def merge_trains(primary: list[Train], secondary: list[Train]) -> list[Train]:
    """Une dos listas de trenes; en duplicados gana ``primary``."""
    return dedupe([*primary, *secondary], key=lambda t: t.id)
