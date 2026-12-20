"""Servicio de ingesta: obtiene, normaliza, limpia y publica el estado de la red.

Flujo: fuentes -> normalización/limpieza -> snapshot -> detección de anomalías
-> SQLite + métricas. Si las APIs fallan y ``data_mode=auto``, se usa la muestra
local de ``data/sample``.
"""

from __future__ import annotations

import json
import logging
import statistics
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from railcontrol.analysis.anomalies import AnomalyDetector
from railcontrol.config import Settings
from railcontrol.data import normalize
from railcontrol.data.clients import RadarClient, SourceError, TrenaliaClient
from railcontrol.data.models import Anomaly, NetworkSnapshot, SourceStatus
from railcontrol.data.store import Store
from railcontrol.monitoring import metrics

log = logging.getLogger(__name__)


def load_sample_snapshot(sample_dir: Path, include_commuter: bool = True) -> NetworkSnapshot:
    """Construye un snapshot a partir de los JSON guardados en local."""

    def read(name: str) -> dict:
        path = sample_dir / name
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    trains = normalize.merge_trains(
        normalize.trains_from_trenalia(read("trenalia_trains.json")),
        normalize.trains_from_radar(read("radar_fleet.json"), include_commuter=include_commuter),
    )
    # Las fechas de fin de la muestra pueden haber pasado: no filtrar por "ahora".
    incidents = normalize.incidents_from_trenalia(
        read("trenalia_incidents.json"), now=datetime(2000, 1, 1, tzinfo=UTC)
    )
    alerts = normalize.alerts_from_trenalia(read("trenalia_alerts.json"))
    return NetworkSnapshot(
        mode="sample",
        trains=trains,
        incidents=incidents,
        external_alerts=alerts,
        sources=[SourceStatus(name="muestra-local", ok=True, items=len(trains))],
    )


class IngestionService:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        *,
        trenalia: TrenaliaClient | None = None,
        radar: RadarClient | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.trenalia = trenalia or TrenaliaClient(
            settings.trenalia_base_url,
            timeout_s=settings.http_timeout_s,
            user_agent=settings.user_agent,
        )
        self.radar = radar or RadarClient(
            settings.radar_base_url,
            timeout_s=settings.http_timeout_s,
            user_agent=settings.user_agent,
        )
        self.detector = AnomalyDetector(settings)
        self._lock = threading.Lock()
        self._snapshot: NetworkSnapshot | None = None
        self._anomalies: list[Anomaly] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # Control de ingestas forzadas desde la API (independiente de la edad del dato).
        self._manual_lock = threading.Lock()
        self._last_manual_attempt: float | None = None

    # ------------------------------------------------------------ estado --
    @property
    def snapshot(self) -> NetworkSnapshot:
        if self._snapshot is None:
            self.refresh()
        assert self._snapshot is not None
        return self._snapshot

    @property
    def anomalies(self) -> list[Anomaly]:
        if self._snapshot is None:
            self.refresh()
        return self._anomalies

    # ----------------------------------------------------------- captura --
    def fetch_live(self) -> NetworkSnapshot:
        sources: list[SourceStatus] = []

        def call(name: str, fn, parse):
            try:
                res = fn()
                items = parse(res.payload)
                sources.append(SourceStatus(name=name, ok=True, latency_ms=res.latency_ms, items=len(items)))
                return items
            except SourceError as exc:
                sources.append(SourceStatus(name=name, ok=False, detail=str(exc)[:200]))
                return []

        lt_trains = call("trenalia/trains", self.trenalia.trains, normalize.trains_from_trenalia)
        incidents = call("trenalia/incidents", self.trenalia.incidents, normalize.incidents_from_trenalia)
        alerts = call("trenalia/alerts", self.trenalia.alerts, normalize.alerts_from_trenalia)
        radar_trains = call(
            "radardetrenes/fleet",
            self.radar.fleet,
            lambda p: normalize.trains_from_radar(p, include_commuter=self.settings.include_commuter),
        )
        trains = normalize.merge_trains(lt_trains, radar_trains)
        if not trains and not incidents:
            raise SourceError("Ninguna fuente devolvió datos")
        return NetworkSnapshot(
            mode="live",
            trains=trains,
            incidents=incidents,
            external_alerts=alerts,
            sources=sources,
        )

    def refresh(self) -> NetworkSnapshot:
        start = time.perf_counter()
        mode = self.settings.data_mode
        outcome = "ok"
        try:
            if mode == "sample":
                snap = load_sample_snapshot(self.settings.sample_dir, self.settings.include_commuter)
            else:
                try:
                    snap = self.fetch_live()
                except SourceError as exc:
                    if mode == "live":
                        raise
                    log.warning("Fuentes no disponibles (%s); uso la muestra local", exc)
                    outcome = "fallback"
                    snap = load_sample_snapshot(self.settings.sample_dir, self.settings.include_commuter)
            history = self.store.delay_history([t.id for t in snap.trains if t.is_delayed])
            anomalies = self.detector.detect(snap, history)
            self.store.save_snapshot(snap, n_anomalies=len(anomalies))
            self.store.purge(self.settings.history_retention_h)
            with self._lock:
                self._snapshot, self._anomalies = snap, anomalies
            self._publish_metrics(snap, anomalies)
            return snap
        except Exception:
            outcome = "error"
            raise
        finally:
            metrics.INGEST_RUNS.labels(outcome).inc()
            metrics.INGEST_SECONDS.observe(time.perf_counter() - start)

    # ---------------------------------------------------------- métricas --
    @staticmethod
    def _publish_metrics(snap: NetworkSnapshot, anomalies: list[Anomaly]) -> None:
        for src in snap.sources:
            metrics.SOURCE_UP.labels(src.name).set(1 if src.ok else 0)
        metrics.TRAINS_ACTIVE.clear()
        groups: dict[str, int] = {}
        for t in snap.trains:
            groups[t.group] = groups.get(t.group, 0) + 1
        for group, n in groups.items():
            metrics.TRAINS_ACTIVE.labels(group).set(n)
        delays = sorted(t.delay_min for t in snap.trains if t.delay_min is not None)
        metrics.TRAINS_DELAYED.set(sum(1 for t in snap.trains if t.is_delayed))
        metrics.DELAY_MEAN.set(statistics.fmean(delays) if delays else 0)
        metrics.DELAY_P90.set(delays[int(0.9 * (len(delays) - 1))] if delays else 0)
        metrics.INCIDENTS_ACTIVE.clear()
        levels: dict[str, int] = {}
        for i in snap.incidents:
            levels[i.level] = levels.get(i.level, 0) + 1
        for level, n in levels.items():
            metrics.INCIDENTS_ACTIVE.labels(level).set(n)
        metrics.ANOMALIES_ACTIVE.clear()
        for sev in ("baja", "media", "alta", "critica"):
            metrics.ANOMALIES_ACTIVE.labels(sev).set(sum(1 for a in anomalies if a.severity.value == sev))
        metrics.DATA_AGE.set(0)

    def data_age_s(self) -> float:
        if self._snapshot is None:
            return float("inf")
        age = (datetime.now(UTC) - self._snapshot.taken_at).total_seconds()
        metrics.DATA_AGE.set(age)
        return age

    def try_manual_refresh(self, cooldown_s: float) -> bool:
        """Ingesta forzada con enfriamiento. Devuelve True si se ha lanzado.

        - Si ya hay una ingesta forzada en curso, no espera: devuelve False.
        - El enfriamiento cuenta desde el último *intento* (reloj monotónico),
          se registre antes de llamar a las fuentes y tanto si acaba bien como mal,
          de modo que los fallos no anulan el límite.
        """
        if not self._manual_lock.acquire(blocking=False):
            return False
        try:
            now = time.monotonic()
            if self._last_manual_attempt is not None and now - self._last_manual_attempt < cooldown_s:
                return False
            self._last_manual_attempt = now
            self.refresh()
            return True
        finally:
            self._manual_lock.release()

    # -------------------------------------------------------- bucle fondo --
    def start_background(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="ingest", daemon=True)
        self._thread.start()

    def stop_background(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.refresh()
            except Exception:  # noqa: BLE001 - el bucle no debe morir
                log.exception("Fallo en el ciclo de ingesta")
            self._stop.wait(self.settings.ingest_interval_s)
