from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from ..config import settings

TZ = ZoneInfo(settings.tz)

NUMBERS = {
    "engine_enabled": (0, 0, 1), "quiet_start": (2, 0, 23), "quiet_end": (7, 0, 23),
    "default_daily_cap": (20, 1, None), "max_concurrency": (2, 1, 6),
    "session_timeout_s": (300, 30, None), "manual_limit": (3, 1, None),
    "mobile_ratio": (45, 0, 100), "browse_pages": (3, 1, 8),
    "weekend_factor": (85, 30, 150), "throttle": (0, 0, 2), "proxy_id": (0, 0, None),
    "login_hours": (24, 1, 720),
}
DEFAULTS = {k: v[0] for k, v in NUMBERS.items()} | {"country": "tr", "lang": "tr", "curve": "consumer"}

BASE = {1: 2, 2: 4, 3: 4, 4: 7, 5: 7, 6: 7, 7: 7, 8: 10, 9: 10, 10: 10}
LOW, FAR, FRESH = 18, 20, 6

CURVES = {
    "consumer": [0.15, 0.08, 0.05, 0.04, 0.04, 0.06, 0.10, 0.20, 0.45, 0.70, 0.90, 0.95,
                 0.85, 0.80, 0.85, 0.90, 0.95, 1.00, 0.95, 1.00, 1.00, 0.90, 0.70, 0.40],
    "b2b": [0.10, 0.05, 0.03, 0.03, 0.03, 0.05, 0.10, 0.25, 0.60, 0.95, 1.00, 0.95,
            0.80, 0.85, 0.95, 1.00, 0.90, 0.70, 0.45, 0.35, 0.30, 0.25, 0.20, 0.15],
    "flat": [1.0] * 24,
}


def now():
    return datetime.now(TZ)


def day_start():
    return now().replace(hour=0, minute=0, second=0, microsecond=0).astimezone(
        timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def local_stamp(v):
    return datetime.fromisoformat(v).replace(tzinfo=timezone.utc).astimezone(
        TZ).strftime("%d.%m.%Y %H:%M")


def read(c):
    vals = dict(DEFAULTS)
    for row in c.execute("SELECT key,value FROM settings"):
        if row["key"] in vals:
            vals[row["key"]] = int(row["value"]) if row["key"] in NUMBERS else row["value"]
    return vals


def quiet(h, vals):
    a, b = vals["quiet_start"], vals["quiet_end"]
    return a <= h < b if a <= b else h >= a or h < b


def weights(vals):
    w = list(CURVES.get(vals["curve"], CURVES["consumer"]))
    for h in range(24):
        if quiet(h, vals):
            w[h] = 0.0
    return w if any(w) else [1.0] * 24


def median_rank(c, kid):
    rows = [r[0] for r in c.execute(
        "SELECT found_rank FROM runs WHERE keyword_id=? AND found_rank IS NOT NULL "
        "ORDER BY id DESC LIMIT 5", (kid,))]
    if len(rows) < 3:
        return None
    rows.sort()
    return rows[len(rows) // 2]


def target_for(c, kw, vals, factor):
    rank = median_rank(c, kw["id"])
    if rank is None:
        runs = c.execute("SELECT COUNT(*) FROM runs WHERE keyword_id=? AND result IS NOT NULL",
                         (kw["id"],)).fetchone()[0]
        base = FRESH if runs < 3 else FAR
    else:
        base = BASE.get(rank, LOW if rank <= 20 else FAR)
    cap = kw["daily_cap"] or vals["default_daily_cap"]
    return max(1, min(int(round(base * (kw["priority"] or 1) * factor)), cap))


def build(c, date, vals=None):
    vals = vals or read(c)
    factor = vals["weekend_factor"] / 100 if now().weekday() >= 5 else 1.0
    made = 0
    for kw in c.execute("SELECT k.* FROM keywords k JOIN sites s ON s.id=k.site_id "
                        "WHERE k.active=1 AND s.active=1 AND trim(k.query)<>''").fetchall():
        c.execute("INSERT INTO plans(run_date,site_id,keyword_id,daily_target) VALUES (?,?,?,?) "
                  "ON CONFLICT(run_date,keyword_id) DO UPDATE SET daily_target=excluded.daily_target "
                  "WHERE plans.daily_target<>excluded.daily_target",
                  (date, kw["site_id"], kw["id"], target_for(c, kw, vals, factor)))
        made += 1
    return made


ACTIVE = (" FROM plans p JOIN keywords k ON k.id=p.keyword_id AND k.site_id=p.site_id "
          "JOIN sites s ON s.id=p.site_id WHERE s.active=1 AND k.active=1 "
          "AND trim(k.query)<>'' AND p.run_date=?")


def total(c, date):
    row = c.execute("SELECT COALESCE(SUM(p.daily_target),0),COALESCE(SUM(p.sent),0)"
                    + ACTIVE, (date,)).fetchone()
    return row[0], row[1]


def due(c, date, vals, t=None):
    t = t or now()
    planned, sent = total(c, date)
    if not planned:
        return 0
    w = weights(vals)
    elapsed = sum(w[:t.hour]) + w[t.hour] * (t.minute / 60)
    want = int(planned * elapsed / sum(w))
    if vals["throttle"] == 1:
        want = int(want * 0.5)
    return max(0, want - sent)


def auto_due(t, vals):
    return bool(vals["engine_enabled"]) and not quiet(t.hour, vals)
