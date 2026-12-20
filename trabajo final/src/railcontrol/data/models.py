"""Modelos de dominio normalizados.

Las fuentes externas usan nombres y formatos distintos; todo se convierte a
estos modelos antes de llegar a la aplicación.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, Field


def utcnow() -> datetime:
    return datetime.now(UTC)


class Severity(StrEnum):
    BAJA = "baja"
    MEDIA = "media"
    ALTA = "alta"
    CRITICA = "critica"

    @property
    def rank(self) -> int:
        return ["baja", "media", "alta", "critica"].index(self.value)


class Train(BaseModel):
    id: str  # código comercial del tren, p. ej. "02192"
    product: str  # AVE, Alvia, Media Distancia, Cercanías...
    group: str  # ave, avlo, md, cercanias...
    company: str = "Renfe"
    origin: str | None = None
    destination: str | None = None
    lat: float
    lon: float
    delay_min: int | None = None
    speed_kmh: float | None = None
    next_station: str | None = None
    source: str
    observed_at: datetime = Field(default_factory=utcnow)

    @property
    def is_delayed(self) -> bool:
        return (self.delay_min or 0) >= 5


class StationRef(BaseModel):
    name: str
    lat: float | None = None
    lon: float | None = None


class Incident(BaseModel):
    id: str
    source: str
    title: str
    text: str
    level: str  # info | aviso | afecta (texto original de la fuente)
    severity: int = 0  # 0-3, según la fuente
    kind: str = "info"
    lines: list[str] = Field(default_factory=list)
    nucleo: str | None = None
    stations: list[StationRef] = Field(default_factory=list)
    affected_trains: list[str] = Field(default_factory=list)
    start: datetime | None = None
    end: datetime | None = None
    url: str | None = None

    @property
    def services_affected(self) -> int:
        return len(self.lines) + len(self.affected_trains)


class ExternalAlert(BaseModel):
    """Alerta inferida por la fuente (p. ej. tren parado en plena vía)."""

    id: str
    kind: str
    level: int = 1
    trains: list[str] = Field(default_factory=list)
    title: str
    minutes: int | None = None
    lat: float | None = None
    lon: float | None = None
    source: str = "trenalia"


class Anomaly(BaseModel):
    id: str
    type: str
    severity: Severity
    title: str
    description: str
    trains: list[str] = Field(default_factory=list)
    incident_ids: list[str] = Field(default_factory=list)
    lat: float | None = None
    lon: float | None = None
    evidence: dict = Field(default_factory=dict)
    procedure_query: str = ""  # consulta sugerida a la base de conocimiento
    detected_at: datetime = Field(default_factory=utcnow)


class SourceStatus(BaseModel):
    name: str
    ok: bool
    detail: str = ""
    latency_ms: float | None = None
    items: int = 0


class NetworkSnapshot(BaseModel):
    taken_at: datetime = Field(default_factory=utcnow)
    mode: str = "live"  # live | sample
    trains: list[Train] = Field(default_factory=list)
    incidents: list[Incident] = Field(default_factory=list)
    external_alerts: list[ExternalAlert] = Field(default_factory=list)
    sources: list[SourceStatus] = Field(default_factory=list)
    attribution: str = (
        "Datos: Renfe y ADIF, vía Trenalia (trenalia.org) y RadarDeTrenes "
        "(radardetrenes.com). Uso informativo: no apto para la seguridad ferroviaria."
    )
