from railcontrol.analysis.anomalies import AnomalyDetector, haversine_km, robust_zscores
from railcontrol.data.models import ExternalAlert, Incident, NetworkSnapshot, Severity, StationRef, Train


def _train(id_, delay, lat=40.4, lon=-3.7, group="ave"):
    return Train(id=id_, product="AVE", group=group, lat=lat, lon=lon, delay_min=delay, source="test")


def test_haversine_madrid_barcelona():
    assert 480 < haversine_km(40.4168, -3.7038, 41.3874, 2.1686) < 520


def test_robust_zscores_flags_outlier():
    zs = robust_zscores([0, 1, 0, 2, 1, 0, 30])
    assert zs[-1] > 3.5 and max(zs[:-1]) < 3.5


def test_delay_thresholds(settings):
    snap = NetworkSnapshot(
        trains=[_train("A", 3), _train("B", 20, lat=36), _train("C", 45, lat=42), _train("D", 90, lat=43)]
    )
    found = {a.id: a for a in AnomalyDetector(settings).detect(snap)}
    assert "delay:A" not in found
    assert found["delay:B"].severity == Severity.MEDIA
    assert found["delay:C"].severity == Severity.ALTA
    assert found["delay:D"].severity == Severity.CRITICA


def test_growing_delay_uses_history(settings):
    snap = NetworkSnapshot(trains=[_train("A", 25)])
    found = AnomalyDetector(settings).detect(snap, {"A": [5, 10, 18]})
    growing = [a for a in found if a.type == "retraso_creciente"]
    assert growing and growing[0].evidence["incremento"] == 20


def test_stable_delay_is_not_growing(settings):
    snap = NetworkSnapshot(trains=[_train("A", 20)])
    found = AnomalyDetector(settings).detect(snap, {"A": [20, 21, 20]})
    assert not [a for a in found if a.type == "retraso_creciente"]


def test_cluster_of_delays(settings):
    trains = [_train(str(i), 12 + i, lat=40.40 + i * 0.01, lon=-3.70) for i in range(4)]
    found = AnomalyDetector(settings).detect(NetworkSnapshot(trains=trains))
    clusters = [a for a in found if a.type == "foco_de_retrasos"]
    assert len(clusters) == 1 and len(clusters[0].trains) == 4


def test_incidents_grouped_and_info_ignored(settings):
    text = "Circulación interrumpida entre A y B por obras."
    incidents = [
        Incident(
            id="1",
            source="Rodalies",
            title="R2",
            text=f"R2: {text}",
            level="afecta",
            severity=3,
            kind="bus",
            lines=["R2"],
        ),
        Incident(
            id="2",
            source="Rodalies",
            title="R13",
            text=f"R13: {text}",
            level="afecta",
            severity=3,
            kind="bus",
            lines=["R13"],
        ),
        Incident(
            id="3",
            source="Renfe",
            title="Info",
            text="Nuevo horario de taquillas",
            level="info",
            kind="info",
            lines=["C3", "C4"],
        ),
    ]
    found = AnomalyDetector(settings).detect(NetworkSnapshot(incidents=incidents))
    multi = [a for a in found if a.type == "incidencia_multiservicio"]
    assert len(multi) == 1
    assert set(multi[0].evidence["lineas"]) == {"R2", "R13"}
    assert multi[0].severity == Severity.ALTA


def test_delay_near_incident(settings):
    inc = Incident(
        id="i",
        source="Adif",
        title="Avería de señalización",
        text="x",
        level="afecta",
        kind="delay",
        stations=[StationRef(name="Atocha", lat=40.406, lon=-3.690)],
    )
    snap = NetworkSnapshot(trains=[_train("A", 12, lat=40.41, lon=-3.70)], incidents=[inc])
    found = AnomalyDetector(settings).detect(snap)
    assert any(a.type == "retraso_junto_a_incidencia" for a in found)


def test_stopped_train_is_critical(settings):
    alert = ExternalAlert(id="stop:1", kind="stopped", level=2, trains=["1"], title="Parado", minutes=90)
    found = AnomalyDetector(settings).detect(NetworkSnapshot(external_alerts=[alert]))
    assert found[0].type == "tren_detenido" and found[0].severity == Severity.CRITICA


def test_sorted_by_severity(ingestion):
    ranks = [a.severity.rank for a in ingestion.anomalies]
    assert ranks == sorted(ranks, reverse=True)
