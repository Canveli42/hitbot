from __future__ import annotations
import re
from urllib.parse import quote, urlsplit, unquote

HOSTPORT = re.compile(r"^[a-zA-Z0-9.\-]+:\d{2,5}$")


def parse_line(raw, default_country=None, default_kind="residential"):
    line = raw.strip()
    if not line or line.startswith("#"):
        return None
    country = default_country
    if "|" in line:
        line, _, c = line.partition("|")
        country = c.strip().lower() or country
    line = line.strip()
    scheme = "http"
    if "://" in line:
        scheme, _, line = line.partition("://")
    user = pw = None
    hostport = line
    if "@" in line:
        creds, _, hostport = line.rpartition("@")
        if ":" in creds:
            user, _, pw = creds.partition(":")
    elif line.count(":") == 3:
        host, port, user, pw = line.split(":", 3)
        hostport = f"{host}:{port}"
    if (scheme not in ("http", "https") or not HOSTPORT.fullmatch(hostport)
            or not 1 <= int(hostport.rsplit(":", 1)[1]) <= 65535):
        return None
    url = (f"{scheme}://{quote(user, safe='')}:{quote(pw or '', safe='')}@{hostport}"
           if user is not None else f"{scheme}://{hostport}")
    return {"url": url, "country": country, "kind": default_kind}


def parse_bulk(text, default_country=None, default_kind="residential"):
    out, seen = [], set()
    for raw in text.replace(",", "\n").splitlines():
        item = parse_line(raw, default_country, default_kind)
        if item and item["url"] not in seen:
            seen.add(item["url"])
            out.append(item)
    return out


def mask(url):
    if "@" not in url:
        return url
    scheme, _, rest = url.partition("://")
    _, _, hostport = rest.rpartition("@")
    return f"{scheme}://{hostport}"


def pw_proxy(url):
    """Playwright yapılandırması. Sunucu şemasız, kimlik ayrı verilir."""
    u = urlsplit(url)
    if not u.hostname or not u.port:
        return None
    p = {"server": f"{u.hostname}:{u.port}"}
    if u.username:
        p["username"] = unquote(u.username)
        p["password"] = unquote(u.password or "")
    return p


def _query(conn, country, exclude, use_country, use_cd):
    sql = "SELECT id, url, country FROM proxies WHERE active=1 AND health!='dead'"
    params = []
    if use_country:
        sql += " AND (country=? OR country IS NULL)"
        params.append(country)
    if use_cd:
        sql += " AND (cooldown_until IS NULL OR cooldown_until < datetime('now'))"
    sql += " ORDER BY COALESCE(fail_count,0) ASC, RANDOM() LIMIT 30"
    return [r for r in conn.execute(sql, params) if not exclude or r["id"] not in exclude]


def pick(conn, country=None, exclude=None):
    plans = [(True, True), (True, False), (False, False)] if country else [(False, True), (False, False)]
    for use_country, use_cd in plans:
        rows = _query(conn, country, exclude, use_country, use_cd)
        if rows:
            return dict(rows[0])
    return None


def mark_ok(conn, proxy_id, latency_ms=None):
    conn.execute("UPDATE proxies SET health='ok', ok_count=ok_count+1, fail_count=0, "
                 "latency_ms=?, last_checked=datetime('now'), cooldown_until=NULL WHERE id=?",
                 (latency_ms, proxy_id))


def mark_fail(conn, proxy_id, cooldown_min=5, dead_at=6):
    conn.execute("UPDATE proxies SET fail_count=fail_count+1, last_checked=datetime('now'), "
                 "health=CASE WHEN fail_count+1 >= ? THEN 'dead' ELSE 'bad' END, "
                 "cooldown_until=datetime('now', ?) WHERE id=?",
                 (dead_at, f"+{cooldown_min} minutes", proxy_id))
