"""Clientes HTTP para las fuentes de datos ferroviarios abiertos.

- Trenalia (https://trenalia.org/api): trenes de larga/media distancia,
  incidencias de Adif/Renfe y alertas inferidas. Límite: 120 req/min por IP.
- RadarDeTrenes (https://radardetrenes.com/docs): flota completa, incluida
  Cercanías. Límite: 10 req/min en /fleet.

Ambas exigen atribución, que se conserva y se muestra en la UI.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx

from railcontrol.monitoring import metrics

log = logging.getLogger(__name__)


class SourceError(RuntimeError):
    """Fallo al obtener datos de una fuente externa."""


@dataclass
class FetchResult:
    payload: Any
    latency_ms: float


class JsonApiClient:
    """Cliente JSON mínimo con reintento único ante 429/5xx y métricas."""

    source_name = "generic"

    def __init__(
        self,
        base_url: str,
        *,
        timeout_s: float = 15.0,
        user_agent: str = "railcontrol",
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            timeout=timeout_s,
            headers={"User-Agent": user_agent, "Accept": "application/json"},
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def get(self, path: str, params: dict[str, Any] | None = None) -> FetchResult:
        attempts = 2
        last_exc: Exception | None = None
        for attempt in range(attempts):
            start = time.perf_counter()
            try:
                resp = self._client.get(path, params=params)
                latency = (time.perf_counter() - start) * 1000
                metrics.SOURCE_LATENCY.labels(self.source_name).observe(latency / 1000)
                if resp.status_code == 429 or resp.status_code >= 500:
                    retry_after = min(float(resp.headers.get("Retry-After", "2")), 5.0)
                    last_exc = SourceError(f"{self.source_name} {path}: HTTP {resp.status_code}")
                    if attempt + 1 < attempts:
                        time.sleep(retry_after)
                        continue
                    break
                resp.raise_for_status()
                return FetchResult(payload=resp.json(), latency_ms=latency)
            except (httpx.HTTPError, ValueError) as exc:
                last_exc = exc
                log.warning("Fallo en %s%s: %s", self.source_name, path, exc)
        metrics.SOURCE_ERRORS.labels(self.source_name).inc()
        raise SourceError(str(last_exc))


class TrenaliaClient(JsonApiClient):
    source_name = "trenalia"

    def trains(self, limit: int = 1000) -> FetchResult:
        return self.get("/trains", {"limit": limit, "lang": "es"})

    def incidents(self) -> FetchResult:
        return self.get("/incidents")

    def alerts(self) -> FetchResult:
        return self.get("/alerts")


class RadarClient(JsonApiClient):
    source_name = "radardetrenes"

    def fleet(self, kind: str = "all") -> FetchResult:
        return self.get("/fleet", {"type": kind})
