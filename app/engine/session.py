"""Tek oturum: proxy seç, sıra bul (Serper), tarayıcıda gez."""
import asyncio
import random
import re
from urllib.parse import urlsplit, unquote, urlencode, parse_qs

import httpx
from playwright.async_api import TimeoutError as BrowserTimeout

from ..config import settings as cfg
from ..db import log, tx
from . import behavior, browse, fingerprint, profiles, proxy_pool

STATUS = {
    "ok": "Bulundu", "not-found": "İlk sayfalarda yok", "captcha": "Doğrulama",
    "consent": "Onay ekranı", "timeout": "Süre doldu", "unreadable": "Okunamadı",
    "limited": "Sınırlama", "error": "Bağlantı hatası", "visited": "Gezindi",
    "end-links": "Yeni bağlantı yok", "site-captcha": "Site doğrulama",
    "site-limited": "Site sınırladı", "site-error": "Sayfa açılamadı",
    "site-timeout": "Gezinme süresi", "stopped": "Yarıda kaldı",
    "no-proxy": "Proxy yok", "running": "Çalışıyor",
}
CAPTCHA_TEXT = ("unusual traffic", "olağan dışı trafik", "olağandışı trafik",
                "robot olmadığınızı doğrulayın")
SERPER = "https://google.serper.dev/search"
PAGES = (0, 10, 20)
RANK_URL = re.compile(r'/url\?q=(https?://[^&"\'<>]+)')
RANK_HREF = re.compile(r'href="(https?://[^"]+)"')

def normalize_url(raw):
    raw = (raw or "").strip()
    if not raw or any(c.isspace() or ord(c) < 32 or c == "\\" for c in raw):
        raise ValueError("domain")
    parsed = urlsplit(raw if "://" in raw else "https://" + raw)
    if (parsed.scheme not in ("http", "https") or parsed.username is not None
            or parsed.port not in (None, 80, 443) or not parsed.hostname):
        raise ValueError("domain")
    host = parsed.hostname.rstrip(".").lower().encode("idna").decode().removeprefix("www.")
    labels = host.split(".")
    if (len(host) > 253 or len(labels) < 2 or labels[-1].isdigit() or len(labels[-1]) < 2
            or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", x) for x in labels)):
        raise ValueError("domain")
    return host

def search_url(query, country="tr", lang="tr"):
    return "https://www.google.com/search?" + urlencode(
        {"q": query, "hl": lang, "gl": country})

def serp_url(query, country="tr", lang="tr", start=0):
    params = {"q": query, "hl": lang, "gl": country, "num": 30}
    if start:
        params["start"] = start
    return "https://www.google.com/search?" + urlencode(params) + "&gbv=1"

def clean_link(link):
    if not link:
        return ""
    u = urlsplit(link)
    if "google" in u.netloc.lower() and "url=" in link:
        q = parse_qs(u.query)
        return (q.get("url") or [""])[0] or link
    return link

def pw_proxy(url):
    u = urlsplit(url)
    if not u.hostname or not u.port:
        return None
    p = {"server": f"{u.scheme}://{u.hostname}:{u.port}"}
    if u.username:
        p["username"] = unquote(u.username)
        p["password"] = unquote(u.password or "")
    return p

async def _serper(client, row, page):
    body = {"q": row["query"], "gl": row["country"] or "tr",
            "hl": row["lang"] or "tr", "num": 10, "page": page}
    try:
        r = await client.post(SERPER, json=body, headers={"X-API-KEY": cfg.serper_key})
    except Exception as exc:
        return "error", None, None, type(exc).__name__
    if r.status_code in (401, 403):
        return "error", None, None, f"anahtar{r.status_code}"
    if r.status_code == 429:
        return "limited", None, None, "429"
    if r.status_code != 200:
        return "error", None, None, str(r.status_code)
    try:
        organic = (r.json() or {}).get("organic") or []
    except Exception:
        return "unreadable", None, None, "json"
    target = behavior.registrable(row["domain"])
    for i, item in enumerate(organic, 1):
        link = clean_link(item.get("link") or "")
        if behavior.registrable(link) == target:
            return "ok", (page - 1) * 10 + i, link, f"n={len(organic)}"
    return "not-found", None, None, f"n={len(organic)}"

def _ranks(html, domain):
    target = behavior.registrable(domain)
    seen, rank = set(), 0
    for pattern in (RANK_URL, RANK_HREF):
        for raw in pattern.findall(html):
            href = unquote(raw)
            host = urlsplit(href).netloc.lower()
            if not host or "google" in host:
                continue
            reg = behavior.registrable(href)
            if not reg or reg in seen:
                continue
            seen.add(reg)
            rank += 1
            if reg == target:
                return rank, href
        if seen:
            break
    return None, None

async def _google(proxy_url, fp, row, start):
    headers = {
        "User-Agent": fp["ua"],
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": f"{fp['locale']},en;q=0.8",
    }
    try:
        async with httpx.AsyncClient(proxy=proxy_url, headers=headers, timeout=35,
                                     follow_redirects=True, trust_env=False) as client:
            r = await client.get(serp_url(row["query"], row["country"], row["lang"], start))
    except Exception as exc:
        return "error", None, None, type(exc).__name__
    url, html = str(r.url), (r.text or "")
    low = html[:4000].lower()
    if "/sorry/" in url or any(s in low for s in CAPTCHA_TEXT):
        return "captcha", None, None, "captcha"
    if "consent.google" in url:
        return "consent", None, None, "consent"
    if r.status_code == 429:
        return "limited", None, None, "429"
    if r.status_code != 200:
        return "error", None, None, str(r.status_code)
    if not (RANK_URL.search(html) or RANK_HREF.search(html)):
        return "unreadable", None, None, f"html={len(html)}"
    total = len(set(RANK_URL.findall(html) + RANK_HREF.findall(html)))
    rank, href = _ranks(html, row["domain"])
    if href:
        return "ok", start + rank, href, f"hits={total}"
    return "not-found", None, None, f"hits={total}"

async def _find(proxy_url, fp, row):
    empty, last = 0, "not-found"
    if cfg.serper_key:
        async with httpx.AsyncClient(timeout=30, trust_env=False) as client:
            for page in (1, 2, 3):
                code, rank, href, note = await _serper(client, row, page)
                log("info" if code in ("ok", "not-found") else "warn",
                    f"serper {page} · {code} · {note}", "arama")
                if code == "ok":
                    return code, rank, href
                if code in ("limited", "error"):
                    return code, None, None
                if code == "unreadable":
                    empty += 1
                last = code
        return ("unreadable" if empty == 3 else last), None, None

    for start in PAGES:
        code, rank, href, note = await _google(proxy_url, fp, row, start)
        log("info" if code in ("ok", "not-found") else "warn",
            f"arama {start} · {code} · {note}", "arama")
        if code == "ok":
            return code, rank, href
        if code in ("captcha", "limited", "consent", "error"):
            return code, None, None
        if code == "unreadable":
            empty += 1
        last = code
    return ("unreadable" if empty == len(PAGES) else last), None, None

async def _attempt(browser, row, opts, proxy, prof):
    fp = prof["fp"] or fingerprint.build(row["country"], opts["mobile_ratio"])
    state = {"rank": None, "url": None, "visited": []}
    pid = proxy["id"]
    ctx = None
    try:
        rank = row.get("manual_rank")
        if row.get("manual_url"):
            code, url = "ok", row["manual_url"]
        else:
            code, rank, url = await _find(proxy["url"], fp, row)
        state.update(rank=rank, url=url)
        if code != "ok":
            return code, rank, url, 0, pid

        with tx() as c:
            proxy_pool.mark_ok(c, pid)

        ctx = await browser.new_context(
            user_agent=fp["ua"], viewport=fp["viewport"], locale=fp["locale"],
            timezone_id=fp["timezone"], device_scale_factor=fp.get("scale", 1),
            is_mobile=fp.get("is_mobile", False), has_touch=fp.get("has_touch", False),
            ignore_https_errors=True, proxy=pw_proxy(proxy["url"]),
            extra_http_headers={"Accept-Language": f"{fp['locale']},en;q=0.8"},
            storage_state={"cookies": prof["cookies"], "origins": []} if prof["cookies"] else None)
        await ctx.add_init_script(fingerprint.stealth_script(fp))
        page = await ctx.new_page()

        await page.goto(url, wait_until="domcontentloaded", timeout=60000,
                        referer=search_url(row["query"], row["country"], row["lang"]))
        state.update(clicked=True, url=page.url)
        await asyncio.sleep(random.uniform(1.0, 3.0))

        code = await browse.visit(ctx, row, opts, state, rank or 5)
        pages = max(1, len(state["visited"]))
        with tx() as c:
            profiles.save(c, prof["id"], await ctx.storage_state(), prof.get("visits", 0) + 1)
        return code, rank, state["url"], pages, pid
    except BrowserTimeout:
        return "timeout", state["rank"], state["url"], 0, pid
    except Exception as exc:
        log("warn", f"oturum hatası · {type(exc).__name__}: {str(exc)[:150]}", "arama")
        return "error", state["rank"], state["url"], 0, pid
    finally:
        if ctx:
            try: await ctx.close()
            except Exception: pass

async def run_session(browser, row, opts):
    used = set()
    last = ("no-proxy", None, None, 0, 0)
    with tx() as c:
        prof = profiles.acquire(c, row["site_id"], row["country"], opts["mobile_ratio"])
    for attempt in range(3):
        with tx() as c:
            proxy = proxy_pool.pick(c, row["country"], used)
        if not proxy:
            return last if attempt else ("no-proxy", None, None, 0, 0)
        used.add(proxy["id"])
        code, rank, url, pages, pid = await _attempt(browser, row, opts, proxy, prof)
        last = (code, rank, url, pages, pid)
        if code in ("ok", "visited", "end-links", "not-found"):
            return last
        if code in ("captcha", "limited"):
            with tx() as c:
                proxy_pool.mark_fail(c, pid, 5)
            await asyncio.sleep(random.uniform(3, 8))
            continue
        if code in ("unreadable", "consent", "timeout"):
            await asyncio.sleep(random.uniform(2, 5))
            continue
        return last
    return last
