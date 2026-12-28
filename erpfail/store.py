"""SQLite storage for signals, predictions, incidents (alert episodes) and ground-truth events."""
import json
import sqlite3
import threading
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (t TEXT PRIMARY KEY, data TEXT);
CREATE TABLE IF NOT EXISTS predictions (
  t TEXT PRIMARY KEY, risk REAL, p_failure REAL, anomaly REAL, tte_min REAL, tte_signal TEXT,
  alert INTEGER, components TEXT, drivers TEXT, run_id TEXT);
CREATE TABLE IF NOT EXISTS incidents (
  id INTEGER PRIMARY KEY AUTOINCREMENT, start TEXT, end TEXT, peak_risk REAL, run_id TEXT,
  explanation TEXT, facts TEXT, meta TEXT, explained_at TEXT);
CREATE TABLE IF NOT EXISTS events (t TEXT, type TEXT, detail TEXT);
"""


class Store:
    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.db.executescript(SCHEMA)

    def reset(self):
        with self.lock:
            self.db.executescript("DELETE FROM signals; DELETE FROM predictions; DELETE FROM incidents; DELETE FROM events;")

    def _exec(self, sql, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    def _all(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    # ---------------------------------------------------------------- writes
    def add_signals(self, t: str, data: dict):
        self._exec("INSERT OR REPLACE INTO signals VALUES (?, ?)", (t, json.dumps(data)))

    def add_prediction(self, p: dict):
        self._exec("INSERT OR REPLACE INTO predictions VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (p["t"], p["risk"], p["p_failure"], p["anomaly"], p["tte_min"], p["tte_signal"],
                    int(p["alert"]), json.dumps(p["components"]), json.dumps(p["drivers"]), p.get("run_id")))

    def open_incident(self, start: str, risk: float, run_id: str | None) -> int:
        return self._exec("INSERT INTO incidents (start, peak_risk, run_id) VALUES (?, ?, ?)",
                          (start, risk, run_id)).lastrowid

    def update_incident(self, iid: int, **fields):
        if not fields:
            return
        for k in ("explanation", "facts", "meta"):
            if k in fields and not isinstance(fields[k], str):
                fields[k] = json.dumps(fields[k])
        cols = ", ".join(f"{k} = ?" for k in fields)
        self._exec(f"UPDATE incidents SET {cols} WHERE id = ?", (*fields.values(), iid))

    def add_event(self, t: str, type_: str, detail: str = ""):
        self._exec("INSERT INTO events VALUES (?, ?, ?)", (t, type_, detail))

    # ---------------------------------------------------------------- reads
    def latest_prediction(self):
        rows = self._all("SELECT * FROM predictions ORDER BY t DESC LIMIT 1")
        return self._decode_pred(rows[0]) if rows else None

    def predictions(self, since: str):
        return [self._decode_pred(r) for r in self._all("SELECT * FROM predictions WHERE t >= ? ORDER BY t", (since,))]

    def predictions_last(self, n: int):
        rows = self._all("SELECT * FROM predictions ORDER BY t DESC LIMIT ?", (n,))
        return [self._decode_pred(r) for r in reversed(rows)]

    def signals_last(self, n: int):
        rows = self._all("SELECT * FROM signals ORDER BY t DESC LIMIT ?", (n,))
        return [{"t": r["t"], **json.loads(r["data"])} for r in reversed(rows)]

    def signals(self, since: str):
        return [{"t": r["t"], **json.loads(r["data"])} for r in self._all("SELECT * FROM signals WHERE t >= ? ORDER BY t", (since,))]

    def incidents(self, limit=50):
        return [self._decode_inc(r) for r in self._all("SELECT * FROM incidents ORDER BY start DESC LIMIT ?", (limit,))]

    def incident(self, iid: int):
        rows = self._all("SELECT * FROM incidents WHERE id = ?", (iid,))
        return self._decode_inc(rows[0]) if rows else None

    def events(self, since: str):
        return self._all("SELECT * FROM events WHERE t >= ? ORDER BY t", (since,))

    @staticmethod
    def _decode_pred(r):
        r = dict(r)
        r["components"] = json.loads(r["components"] or "{}")
        r["drivers"] = json.loads(r["drivers"] or "[]")
        r["alert"] = bool(r["alert"])
        return r

    @staticmethod
    def _decode_inc(r):
        r = dict(r)
        for k in ("explanation", "facts", "meta"):
            r[k] = json.loads(r[k]) if r.get(k) else None
        return r
