"""Persistencia local en SQLite.

Guarda el histórico de observaciones de cada tren (para detectar retrasos que
crecen o se propagan) y un resumen por snapshot (para las series temporales
del panel de monitorización).
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from railcontrol.data.models import NetworkSnapshot

_SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    taken_at TEXT NOT NULL,
    mode TEXT NOT NULL,
    n_trains INTEGER NOT NULL,
    n_delayed INTEGER NOT NULL,
    mean_delay REAL,
    n_incidents INTEGER NOT NULL,
    n_anomalies INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS train_obs (
    snapshot_id INTEGER NOT NULL REFERENCES snapshots(id) ON DELETE CASCADE,
    train_id TEXT NOT NULL,
    product TEXT,
    delay_min INTEGER,
    lat REAL,
    lon REAL,
    observed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_obs_train ON train_obs(train_id, observed_at);
CREATE INDEX IF NOT EXISTS idx_snap_time ON snapshots(taken_at);
"""


class Store:
    def __init__(self, db_path: Path | str) -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(_SCHEMA)

    @contextmanager
    def _tx(self):
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def save_snapshot(self, snap: NetworkSnapshot, n_anomalies: int = 0) -> int:
        delays = [t.delay_min for t in snap.trains if t.delay_min is not None]
        mean_delay = sum(delays) / len(delays) if delays else None
        with self._tx() as conn:
            cur = conn.execute(
                "INSERT INTO snapshots (taken_at, mode, n_trains, n_delayed, mean_delay,"
                " n_incidents, n_anomalies) VALUES (?,?,?,?,?,?,?)",
                (
                    snap.taken_at.isoformat(),
                    snap.mode,
                    len(snap.trains),
                    sum(1 for t in snap.trains if t.is_delayed),
                    mean_delay,
                    len(snap.incidents),
                    n_anomalies,
                ),
            )
            snap_id = int(cur.lastrowid)
            conn.executemany(
                "INSERT INTO train_obs VALUES (?,?,?,?,?,?,?)",
                [
                    (
                        snap_id,
                        t.id,
                        t.product,
                        t.delay_min,
                        t.lat,
                        t.lon,
                        snap.taken_at.isoformat(),
                    )
                    for t in snap.trains
                ],
            )
        return snap_id

    def delay_history(self, train_ids: list[str], hours: int = 3) -> dict[str, list[int]]:
        """Retrasos observados por tren en orden cronológico."""
        if not train_ids:
            return {}
        since = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
        placeholders = ",".join("?" * len(train_ids))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT train_id, delay_min FROM train_obs WHERE train_id IN ({placeholders})"
                " AND observed_at >= ? AND delay_min IS NOT NULL ORDER BY observed_at",
                (*train_ids, since),
            ).fetchall()
        out: dict[str, list[int]] = {}
        for row in rows:
            out.setdefault(row["train_id"], []).append(row["delay_min"])
        return out

    def snapshot_series(self, hours: int = 24) -> list[dict]:
        since = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
        with self._lock:
            rows = self._conn.execute(
                "SELECT taken_at, mode, n_trains, n_delayed, mean_delay, n_incidents,"
                " n_anomalies FROM snapshots WHERE taken_at >= ? ORDER BY taken_at",
                (since,),
            ).fetchall()
        return [dict(r) for r in rows]

    def purge(self, retention_h: int) -> None:
        cutoff = (datetime.now(UTC) - timedelta(hours=retention_h)).isoformat()
        with self._tx() as conn:
            conn.execute("DELETE FROM snapshots WHERE taken_at < ?", (cutoff,))

    def close(self) -> None:
        self._conn.close()
