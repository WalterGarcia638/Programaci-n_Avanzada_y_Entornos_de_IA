"""Detección de situaciones anómalas en la red.

Reglas deterministas y explicables (cada anomalía guarda su evidencia):

1. ``retraso_elevado``: retraso por encima de los umbrales configurados.
2. ``retraso_atipico``: retraso atípico dentro de su grupo de producto
   (z-score robusto con mediana y MAD).
3. ``retraso_creciente``: el retraso de un tren aumenta entre snapshots
   (el retraso no es puntual: se está agravando).
4. ``foco_de_retrasos``: varios trenes retrasados en un radio pequeño
   (posible causa local que se propaga a otros servicios).
5. ``incidencia_multiservicio``: incidencia que afecta a varias líneas/trenes
   o de severidad alta.
6. ``retraso_junto_a_incidencia``: tren retrasado cerca de una estación con
   incidencia activa (correlación espacial).
7. ``tren_detenido``: alerta externa de tren parado en plena vía.
8. ``calidad_del_dato``: fuentes caídas.
"""

from __future__ import annotations

import math
import re
import statistics
from collections import defaultdict

from railcontrol.config import Settings
from railcontrol.data.models import Anomaly, Incident, NetworkSnapshot, Severity, Train

_LINE_PREFIX = re.compile(r"^\s*[A-Z]{1,3}\d{0,3}[A-Z]?(\s+SUD|\s+NORD)?\s*:\s*")


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def robust_zscores(values: list[float]) -> list[float]:
    """z-score modificado (Iglewicz y Hoaglin): 0.6745 * (x - mediana) / MAD."""
    if len(values) < 5:
        return [0.0] * len(values)
    med = statistics.median(values)
    mad = statistics.median(abs(v - med) for v in values)
    if mad == 0:
        # Más de la mitad de los valores son iguales: se usa la desviación media.
        mean_ad = statistics.fmean(abs(v - med) for v in values)
        if mean_ad == 0:
            return [0.0] * len(values)
        return [(v - med) / (1.253314 * mean_ad) for v in values]
    return [0.6745 * (v - med) / mad for v in values]


class AnomalyDetector:
    def __init__(self, settings: Settings) -> None:
        self.s = settings

    def detect(self, snap: NetworkSnapshot, history: dict[str, list[int]] | None = None) -> list[Anomaly]:
        history = history or {}
        found: list[Anomaly] = []
        found += self._high_delays(snap.trains)
        found += self._outliers(snap.trains)
        found += self._growing_delays(snap.trains, history)
        found += self._clusters(snap.trains)
        found += self._multi_service_incidents(snap.incidents)
        found += self._delays_near_incidents(snap.trains, snap.incidents)
        found += self._external_alerts(snap)
        found += self._data_quality(snap)
        # Más graves primero; a igualdad, más trenes implicados primero.
        found.sort(key=lambda a: (-a.severity.rank, -len(a.trains), a.id))
        return found

    # ------------------------------------------------------------ reglas --
    def _delay_severity(self, delay: int) -> Severity | None:
        if delay >= self.s.delay_critical_min:
            return Severity.CRITICA
        if delay >= self.s.delay_high_min:
            return Severity.ALTA
        if delay >= self.s.delay_warn_min:
            return Severity.MEDIA
        return None

    def _high_delays(self, trains: list[Train]) -> list[Anomaly]:
        out = []
        for t in trains:
            sev = self._delay_severity(t.delay_min or 0)
            if sev is None:
                continue
            out.append(
                Anomaly(
                    id=f"delay:{t.id}",
                    type="retraso_elevado",
                    severity=sev,
                    title=f"{t.product} {t.id} con {t.delay_min} min de retraso",
                    description=(
                        f"El tren {t.product} {t.id} ({t.origin or '?'} → "
                        f"{t.destination or '?'}) acumula {t.delay_min} min de retraso; "
                        f"próxima parada: {t.next_station or 'desconocida'}."
                    ),
                    trains=[t.id],
                    lat=t.lat,
                    lon=t.lon,
                    evidence={"delay_min": t.delay_min, "umbral": self.s.delay_warn_min},
                    procedure_query="gestión de retrasos umbrales actuación",
                )
            )
        return out

    def _outliers(self, trains: list[Train]) -> list[Anomaly]:
        by_group: dict[str, list[Train]] = defaultdict(list)
        for t in trains:
            if t.delay_min is not None:
                by_group[t.group].append(t)
        out = []
        for group, items in by_group.items():
            zs = robust_zscores([float(t.delay_min or 0) for t in items])
            for t, z in zip(items, zs, strict=True):
                # Los que ya superan el umbral fijo se reportan como retraso_elevado.
                if z >= self.s.zscore_threshold and 10 <= (t.delay_min or 0) < self.s.delay_warn_min:
                    out.append(
                        Anomaly(
                            id=f"outlier:{t.id}",
                            type="retraso_atipico",
                            severity=Severity.BAJA,
                            title=f"Retraso atípico en {t.product} {t.id}",
                            description=(
                                f"{t.delay_min} min de retraso, muy por encima de lo habitual "
                                f"en el grupo '{group}' ahora mismo (z={z:.1f})."
                            ),
                            trains=[t.id],
                            lat=t.lat,
                            lon=t.lon,
                            evidence={"z": round(z, 2), "grupo": group, "n_grupo": len(items)},
                            procedure_query="retraso anómalo análisis causa",
                        )
                    )
        return out

    def _growing_delays(self, trains: list[Train], history: dict[str, list[int]]) -> list[Anomaly]:
        out = []
        for t in trains:
            past = history.get(t.id, [])
            if not past or t.delay_min is None:
                continue
            series = [*past, t.delay_min]
            increase = series[-1] - min(series)
            if increase >= self.s.propagation_min_increase and series[-1] > series[0]:
                sev = Severity.ALTA if increase >= 2 * self.s.propagation_min_increase else Severity.MEDIA
                out.append(
                    Anomaly(
                        id=f"growing:{t.id}",
                        type="retraso_creciente",
                        severity=sev,
                        title=f"El retraso de {t.product} {t.id} sigue aumentando",
                        description=(
                            f"El retraso ha pasado de {min(series)} a {series[-1]} min en las "
                            "últimas observaciones: no es puntual, se está agravando."
                        ),
                        trains=[t.id],
                        lat=t.lat,
                        lon=t.lon,
                        evidence={"serie": series[-10:], "incremento": increase},
                        procedure_query="retraso que se propaga seguimiento escalado",
                    )
                )
        return out

    def _clusters(self, trains: list[Train]) -> list[Anomaly]:
        delayed = [t for t in trains if (t.delay_min or 0) >= 10]
        used: set[str] = set()
        out = []
        for seed in sorted(delayed, key=lambda t: -(t.delay_min or 0)):
            if seed.id in used:
                continue
            group = [
                t
                for t in delayed
                if t.id not in used
                and haversine_km(seed.lat, seed.lon, t.lat, t.lon) <= self.s.cluster_radius_km
            ]
            if len(group) < self.s.cluster_min_trains:
                continue
            used.update(t.id for t in group)
            ids = [t.id for t in group]
            out.append(
                Anomaly(
                    id=f"cluster:{seed.id}",
                    type="foco_de_retrasos",
                    severity=Severity.ALTA if len(group) >= 5 else Severity.MEDIA,
                    title=f"Foco de retrasos: {len(group)} trenes cerca de {seed.next_station or 'un mismo punto'}",
                    description=(
                        f"{len(group)} trenes con ≥10 min de retraso en un radio de "
                        f"{self.s.cluster_radius_km:.0f} km. Puede indicar una causa local "
                        "(infraestructura, meteorología) que se propaga a otros servicios."
                    ),
                    trains=ids,
                    lat=statistics.fmean(t.lat for t in group),
                    lon=statistics.fmean(t.lon for t in group),
                    evidence={"retrasos": {t.id: t.delay_min for t in group}},
                    procedure_query="propagación de retrasos varios trenes misma zona",
                )
            )
        return out

    @staticmethod
    def group_incidents(incidents: list[Incident]) -> list[list[Incident]]:
        """Agrupa avisos con el mismo texto publicados por línea (p. ej. R2, R13, R14...)."""
        groups: dict[str, list[Incident]] = {}
        for inc in incidents:
            key = _LINE_PREFIX.sub("", inc.text).strip().lower()[:200] or inc.id
            groups.setdefault(key, []).append(inc)
        return list(groups.values())

    def _multi_service_incidents(self, incidents: list[Incident]) -> list[Anomaly]:
        out = []
        for group in self.group_incidents(incidents):
            inc = max(group, key=lambda i: i.severity)
            lines = list(dict.fromkeys(line for i in group for line in i.lines))
            trains = list(dict.fromkeys(t for i in group for t in i.affected_trains))
            # Solo cuenta lo que afecta a la circulación: los avisos "info" son informativos.
            affects_traffic = inc.level != "info" or inc.kind in ("bus", "delay") or inc.severity >= 2
            multi = len(lines) >= 2 or len(trains) >= 2
            if not affects_traffic or not (multi or inc.severity >= 3):
                continue
            interrupted = inc.severity >= 3 or inc.kind == "bus"
            sev = Severity.ALTA if interrupted else Severity.MEDIA
            st = next((s for i in group for s in i.stations if s.lat is not None), None)
            label = ", ".join(lines) or "varios servicios"
            text = _LINE_PREFIX.sub("", inc.text)
            out.append(
                Anomaly(
                    id=f"incident:{inc.id}",
                    type="incidencia_multiservicio",
                    severity=sev,
                    title=f"Incidencia en {label}: {text[:90]}",
                    description=(
                        f"Incidencia ({inc.source}) que afecta a {label}"
                        + (" con servicio alternativo por carretera." if inc.kind == "bus" else ".")
                        + f" {text[:300]}"
                    ),
                    trains=trains,
                    incident_ids=[i.id for i in group],
                    lat=st.lat if st else None,
                    lon=st.lon if st else None,
                    evidence={
                        "lineas": lines,
                        "avisos_agrupados": len(group),
                        "severidad_fuente": inc.severity,
                        "tipo": inc.kind,
                    },
                    procedure_query=(
                        "interrupción de circulación transbordo por carretera"
                        if inc.kind == "bus"
                        else "incidencia de infraestructura varios servicios"
                    ),
                )
            )
        return out

    def _delays_near_incidents(self, trains: list[Train], incidents: list[Incident]) -> list[Anomaly]:
        points = [
            (inc, st)
            for inc in incidents
            if inc.kind not in ("access",)  # ascensores/escaleras no afectan a la circulación
            for st in inc.stations
            if st.lat is not None and st.lon is not None
        ]
        out = []
        for t in trains:
            if (t.delay_min or 0) < 10:
                continue
            for inc, st in points:
                dist = haversine_km(t.lat, t.lon, st.lat, st.lon)  # type: ignore[arg-type]
                if dist <= self.s.incident_radius_km:
                    out.append(
                        Anomaly(
                            id=f"near:{t.id}:{inc.id}",
                            type="retraso_junto_a_incidencia",
                            severity=Severity.MEDIA,
                            title=f"{t.product} {t.id} retrasado cerca de una incidencia",
                            description=(
                                f"El tren acumula {t.delay_min} min y está a {dist:.1f} km de "
                                f"{st.name}, donde hay una incidencia activa: «{inc.title}»."
                            ),
                            trains=[t.id],
                            incident_ids=[inc.id],
                            lat=t.lat,
                            lon=t.lon,
                            evidence={"distancia_km": round(dist, 1), "estacion": st.name},
                            procedure_query="correlación retraso incidencia infraestructura",
                        )
                    )
                    break
        return out

    def _external_alerts(self, snap: NetworkSnapshot) -> list[Anomaly]:
        out = []
        for al in snap.external_alerts:
            stopped = al.kind == "stopped"
            if stopped and (al.minutes or 0) >= 60:
                sev = Severity.CRITICA
            elif al.level >= 2:
                sev = Severity.ALTA
            else:
                sev = Severity.MEDIA
            out.append(
                Anomaly(
                    id=f"ext:{al.id}",
                    type="tren_detenido" if stopped else f"alerta_{al.kind}",
                    severity=sev,
                    title=al.title,
                    description=f"{al.title}. (Inferencia de la fuente, no aviso oficial de Adif.)",
                    trains=al.trains,
                    lat=al.lat,
                    lon=al.lon,
                    evidence={"minutos": al.minutes, "nivel_fuente": al.level},
                    procedure_query=(
                        "tren detenido en plena vía atención a viajeros"
                        if stopped
                        else "alerta de circulación"
                    ),
                )
            )
        return out

    def _data_quality(self, snap: NetworkSnapshot) -> list[Anomaly]:
        down = [s for s in snap.sources if not s.ok]
        if not down and snap.mode == "live":
            return []
        if snap.mode == "sample":
            title, desc = (
                "Trabajando con datos de muestra",
                "Las fuentes en tiempo real no están disponibles o están desactivadas; "
                "los datos mostrados no son actuales.",
            )
            sev = Severity.MEDIA
        else:
            names = ", ".join(s.name for s in down)
            title = f"Fuentes caídas: {names}"
            desc = "Parte de la información puede estar incompleta. " + "; ".join(
                f"{s.name}: {s.detail}" for s in down
            )
            sev = Severity.MEDIA if len(down) < len(snap.sources) else Severity.ALTA
        return [
            Anomaly(
                id="data-quality",
                type="calidad_del_dato",
                severity=sev,
                title=title,
                description=desc,
                evidence={"fuentes": [s.model_dump() for s in snap.sources]},
                procedure_query="calidad del dato fuente no disponible",
            )
        ]
