"""Descarga una muestra actual de las fuentes a ``data/sample`` (modo sin conexión y tests)."""

from __future__ import annotations

import json

from railcontrol.config import get_settings
from railcontrol.data.clients import RadarClient, TrenaliaClient


def main() -> None:
    s = get_settings()
    s.sample_dir.mkdir(parents=True, exist_ok=True)
    trenalia = TrenaliaClient(s.trenalia_base_url, timeout_s=30, user_agent=s.user_agent)
    radar = RadarClient(s.radar_base_url, timeout_s=30, user_agent=s.user_agent)
    files = {
        "trenalia_trains.json": trenalia.trains,
        "trenalia_incidents.json": trenalia.incidents,
        "trenalia_alerts.json": trenalia.alerts,
        "radar_fleet.json": radar.fleet,
    }
    for name, fetch in files.items():
        payload = fetch().payload
        (s.sample_dir / name).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        print(f"OK {name}")


if __name__ == "__main__":
    main()
