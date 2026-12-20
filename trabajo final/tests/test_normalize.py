from datetime import UTC, datetime

from railcontrol.data import normalize


def test_trenalia_trains_cleaning():
    payload = {
        "generatedAt": "2026-12-20T06:00:00Z",
        "trains": [
            {
                "id": "02192",
                "product": "AVE",
                "group": "ave",
                "lat": 37.0,
                "lon": -4.7,
                "delay": 294,
                "origin": {"name": "Córdoba"},
                "dest": {"name": "Málaga"},
                "next": {"name": "Antequera"},
            },
            {"id": "1", "product": "REGIONAL", "group": "md", "lat": 40.0, "lon": -3.0, "delay": 99999},
            {"id": "2", "product": "AVE", "lat": 51.5, "lon": -0.1, "delay": 3},  # Londres: fuera
            {"id": "3", "product": "AVE", "lat": None, "lon": None},  # sin coordenadas
        ],
    }
    trains = normalize.trains_from_trenalia(payload)
    assert [t.id for t in trains] == ["02192", "1"]
    ave, regional = trains
    assert ave.product == "AVE" and ave.origin == "Córdoba" and ave.delay_min == 294
    assert regional.product == "Regional"
    assert regional.delay_min is None  # retraso imposible -> anulado


def test_radar_commuter_and_filter():
    payload = {
        "trains": [
            {
                "trainCode": "23506",
                "type": "commuter",
                "latitude": 37.39,
                "longitude": -5.97,
                "productName": "Cercanías",
                "productCategory": "CERC",
                "line": "C1",
                "delayMinutes": 2,
            },
            {
                "trainCode": "13041",
                "type": "long_distance",
                "latitude": 37.3,
                "longitude": -6.2,
                "productName": "Media Distancia",
                "productCategory": "MD",
                "delayMinutes": -2,
            },
        ]
    }
    all_trains = normalize.trains_from_radar(payload)
    assert {t.group for t in all_trains} == {"cercanias", "md"}
    assert all_trains[0].product == "Cercanías C1"
    assert len(normalize.trains_from_radar(payload, include_commuter=False)) == 1


def test_merge_prefers_primary(ingestion):
    a = normalize.trains_from_trenalia(
        {"trains": [{"id": "X", "product": "AVE", "lat": 40, "lon": -3, "delay": 5}]}
    )
    b = normalize.trains_from_radar(
        {
            "trains": [
                {"trainCode": "X", "latitude": 41, "longitude": -3, "productName": "AVE", "delayMinutes": 50}
            ]
        }
    )
    merged = normalize.merge_trains(a, b)
    assert len(merged) == 1 and merged[0].delay_min == 5 and merged[0].source == "trenalia"


def test_incidents_skip_expired():
    now = datetime(2026, 12, 20, tzinfo=UTC)
    payload = {
        "incidents": [
            {
                "id": "a",
                "title": "Activa",
                "text": "x",
                "level": "afecta",
                "svc": {"severity": 3, "lines": ["R2"]},
            },
            {"id": "b", "title": "Caducada", "text": "y", "level": "info", "end": 1600000000, "svc": {}},
            {"id": "c", "title": "Expirada", "text": "z", "level": "info", "svc": {"expired": True}},
        ]
    }
    incidents = normalize.incidents_from_trenalia(payload, now=now)
    assert [i.id for i in incidents] == ["a"]
    assert incidents[0].lines == ["R2"] and incidents[0].severity == 3


def test_sample_snapshot_loads(ingestion):
    snap = ingestion.snapshot
    assert snap.mode == "sample"
    assert len(snap.trains) > 50
    assert snap.incidents
    assert all(27 <= t.lat <= 44.5 for t in snap.trains)
