from __future__ import annotations
import re
from urllib.parse import quote

HOSTPORT = re.compile(r"^[a-zA-Z0-9.\-]+:\d{2,5}$")


def parse_line(raw: str, default_country: str | None = None, default_kind: str = "residential") -> dict | None:
    line = raw.strip()
    if not line or line.startswith("#"):
        return None
    country = default_country
    if "|" in line:
        line, _, c = line.partition("|")
        country = (c.strip().lower() or country)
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
    elif line.count(":") == 1 and not HOSTPORT.match(line):
        pass

    if scheme not in ("http", "https") or not HOSTPORT.fullmatch(hostport) or not 1 <= int(hostport.rsplit(":",1)[1]) <= 65535:
        return None

    if user is not None:
        url = f"{scheme}://{quote(user, safe='')}:{quote(pw or '', safe='')}@{hostport}"
    else:
        url = f"{scheme}://{hostport}"

    return {"url": url, "country": country, "kind": default_kind}


def parse_bulk(text: str, default_country: str | None = None, default_kind: str = "residential") -> list[dict]:
    out, seen = [], set()
    for raw in text.replace(",", "\n").splitlines():
        item = parse_line(raw, default_country, default_kind)
        if item and item["url"] not in seen:
            seen.add(item["url"])
            out.append(item)
    return out


def mask(url: str) -> str:
    if "@" not in url:
        return url
    scheme, _, rest = url.partition("://")
    creds, _, hostport = rest.rpartition("@")
    user = creds.split(":")[0]
    return f"{scheme}://{hostport}"


def pick(conn, country: str | None = None, exclude: set[int] | None = None) -> dict | None:
    sql = (
        "SELECT id, url, country FROM proxies WHERE active=1 AND health!='dead' "
        "AND (cooldown_until IS NULL OR cooldown_until < datetime('now'))"
    )
    params: list = []
    if country:
        sql += " AND (country=? OR country IS NULL)"
        params.append(country)
    sql += " ORDER BY COALESCE(fail_count,0) ASC, RANDOM() LIMIT 25"
    rows = [r for r in conn.execute(sql, params) if not exclude or r["id"] not in exclude]
    return dict(rows[0]) if rows else None


def mark_ok(conn, proxy_id: int, latency_ms: int | None = None) -> None:
    conn.execute(
        "UPDATE proxies SET health='ok', ok_count=ok_count+1, fail_count=0, "
        "latency_ms=?, last_checked=datetime('now'), cooldown_until=NULL WHERE id=?",
        (latency_ms, proxy_id),
    )


def mark_fail(conn, proxy_id: int, cooldown_min: int = 10, dead_at: int = 5) -> None:
    conn.execute(
        "UPDATE proxies SET fail_count=fail_count+1, last_checked=datetime('now'), "
        "health=CASE WHEN fail_count+1 >= ? THEN 'dead' ELSE 'bad' END, "
        "cooldown_until=datetime('now', ?) WHERE id=?",
        (dead_at, f"+{cooldown_min} minutes", proxy_id),
    )
