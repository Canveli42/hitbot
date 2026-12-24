from __future__ import annotations
import json, random
from datetime import datetime, timedelta, timezone
from . import fingerprint

def acquire(conn, site_id, country, mobile_ratio):
    cutoff = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
    rows = conn.execute("SELECT * FROM profiles WHERE site_id=? AND visits > 0 "
                        "AND (last_seen IS NULL OR last_seen < ?) ORDER BY RANDOM() LIMIT 5",
                        (site_id, cutoff)).fetchall()
    if rows and random.random() < 0.65:
        row = dict(random.choice(rows))
        row["fp"] = json.loads(row["fingerprint"] or "{}") or fingerprint.build(country, mobile_ratio)
        row["cookies"] = json.loads(row["cookie_jar"] or "[]")
        return row
    fp = fingerprint.build(country, mobile_ratio)
    cur = conn.execute("INSERT INTO profiles(site_id, fingerprint, cookie_jar) VALUES (?,?,'[]')",
                       (site_id, json.dumps(fp)))
    return {"id": cur.lastrowid, "site_id": site_id, "fp": fp, "cookies": [], "visits": 0}

def save(conn, profile_id, state, visits):
    conn.execute("UPDATE profiles SET cookie_jar=?, visits=?, last_seen=datetime('now') WHERE id=?",
                 (json.dumps(state.get("cookies", [])), visits, profile_id))
