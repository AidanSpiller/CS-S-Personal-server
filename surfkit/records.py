"""Read records from the timer database. Read-only, and WAL means it never blocks the server."""
import sqlite3
from urllib.parse import quote


def _open(cfg):
    db = sqlite3.connect(f"file:{quote(str(cfg.db))}?mode=ro", uri=True, timeout=3)
    db.row_factory = sqlite3.Row
    return db


def for_map(cfg, name, limit=10):
    """Top times on the map, each stage and each bonus. Normal style only."""
    if not cfg.db.exists():
        return []
    db = _open(cfg)
    try:
        boards = []
        q = ("SELECT t.time, t.date, t.completions, COALESCE(u.name, 'unknown') AS name FROM {} t LEFT JOIN users u ON u.auth = t.auth"
             " WHERE t.map = ? AND t.style = 0 AND t.{} = ? {} ORDER BY t.time LIMIT ?")
        for track, in db.execute("SELECT DISTINCT track FROM playertimes WHERE map=? AND style=0 ORDER BY track", (name.lower(),)).fetchall():
            rows = db.execute(q.format("playertimes", "track", ""), (name.lower(), track, limit)).fetchall()
            boards.append({"title": "Map" if track == 0 else f"Bonus {track}", "rows": [dict(r) for r in rows]})
        for stage, in db.execute("SELECT DISTINCT stage FROM stagetimes WHERE map=? AND style=0 AND track=0 ORDER BY stage", (name.lower(),)).fetchall():
            rows = db.execute(q.format("stagetimes", "stage", "AND t.track = 0"), (name.lower(), stage, limit)).fetchall()
            boards.append({"title": f"Stage {stage}", "rows": [dict(r) for r in rows]})
        return boards
    finally:
        db.close()


def recent(cfg, limit=20):
    """Server records, newest first."""
    if not cfg.db.exists():
        return []
    db = _open(cfg)
    try:
        rows = db.execute(
            "SELECT r.map, r.track, 0 AS stage, r.time, r.date, u.name FROM wrs r LEFT JOIN users u ON u.auth=r.auth WHERE r.style=0"
            " UNION ALL SELECT s.map, s.track, s.stage, s.time, s.date, u.name FROM stagewrs s LEFT JOIN users u ON u.auth=s.auth WHERE s.style=0"
            " ORDER BY 5 DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        db.close()
