"""Tek oturum: proxy seç, profil yükle, ısın, ara, tıkla, gez."""
import asyncio
import random
import re
import time
from urllib.parse import urlsplit, urljoin, unquote, urlencode, parse_qs
from playwright.async_api import TimeoutError as BrowserTimeout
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
PAGES = (0, 10, 20)
WAIT = 20.0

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

def search_url(query, country="tr", lang="tr", start=0, num=30):
    params = {"q": query, "hl": lang, "gl": country, "num": num}
    if start:
        params["start"] = start
    return "https://www.google.com/search?" + urlencode(params)

def absolute(raw):
    if not raw:
        return None
    raw = raw.strip()
    if not raw or raw.startswith("#") or raw.startswith("javascript"):
        return None
    return urljoin("https://www.google.com/", raw)

def unwrap(href):
    if not href:
        return None
    u = urlsplit(href)
    if "google" in u.netloc and u.path == "/url":
        q = parse_qs(u.query)
        return (q.get("q") or q.get("url") or [""])[0] or None
    return href

def pw_proxy(url):
    u = urlsplit(url)
    if not u.hostname or not u.port:
        return None
    p = {"server": f"{u.scheme}://{u.hostname}:{u.port}"}
    if u.username:
        p["username"] = unquote(u.username)
        p["password"] = unquote(u.password or "")
    return p

async def _consent(page):
    for sel in ("button#L2AGLb", 'button:has-text("Tümünü kabul et")',
                'button:has-text("Accept all")', 'button:has-text("Kabul et")'):
        try:
            b = page.locator(sel).first
            if await b.count() and await b.is_visible():
                await b.click(timeout=3000)
                await page.wait_for_load_state("domcontentloaded")
                return
        except Exception:
            continue

async def _scan(page):
    try:
        hrefs = await page.eval_on_selector_all("a[href]", "e=>e.map(x=>x.getAttribute('href'))")
    except Exception:
        return []
    seen, out = set(), []
    for i, raw in enumerate(hrefs):
        href = unwrap(absolute(raw))
        if not href or not href.startswith("http"):
            continue
        if "google" in urlsplit(href).netloc.lower():
            continue
        reg = behavior.registrable(href)
        if not reg or reg in seen:
            continue
        seen.add(reg)
        out.append((len(out) + 1, href, i, reg))
    return out

async def _collect(page):
    deadline = time.monotonic() + WAIT
    hits = []
    while time.monotonic() < deadline:
        hits = await _scan(page)
        if len(hits) >= 3:
            return hits
        try:
            await page.mouse.wheel(0, 500)
        except Exception:
            pass
        await asyncio.sleep(0.8)
    return hits

async def _find(page, row):
    target = behavior.registrable(row["domain"])
    empty = 0
    for start in PAGES:
        try:
            await page.goto(search_url(row["query"], row["country"], row["lang"], start),
                            wait_until="load", timeout=60000)
        except Exception:
            return "error", None, None, None
        try:
            text = (await page.inner_text("body"))[:1500].lower()
        except Exception:
            text = ""
        if "/sorry/" in page.url or any(s in text for s in CAPTCHA_TEXT):
            return "captcha", None, None, None

        hits = await _collect(page)
        if not hits:
            empty += 1
            try:
                anchors = await page.locator("a").count()
                size = len(await page.content())
            except Exception:
                anchors, size = -1, -1
            log("warn", f"sayfa boş · a={anchors} html={size} · {text[:90]}", "arama")
            continue

        log("info", f"sayfa {start}: {len(hits)} bağlantı", "arama")
        for rank, href, idx, reg in hits:
            if reg == target:
                return "ok", start + rank, href, idx

    return ("unreadable" if empty == len(PAGES) else "not-found"), None, None, None

async def _attempt(browser, row, opts, proxy, prof):
    fp = prof["fp"] or fingerprint.build(row["country"], opts["mobile_ratio"])
    state = {"rank": None, "url": None, "visited": []}
    pid = proxy["id"]
    ctx = None
    try:
        ctx = await browser.new_context(
            user_agent=fp["ua"], viewport=fp["viewport"], locale=fp["locale"],
            timezone_id=fp["timezone"], device_scale_factor=fp.get("scale", 1),
            is_mobile=fp.get("is_mobile", False), has_touch=fp.get("has_touch", False),
            proxy=pw_proxy(proxy["url"]),
            extra_http_headers={
                "Accept-Language": f"{fp['locale']},en;q=0.8",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            },
            storage_state={"cookies": prof["cookies"], "origins": []} if prof["cookies"] else None)
        await ctx.add_init_script(fingerprint.stealth_script(fp))
        page = await ctx.new_page()

        rank = row.get("manual_rank")
        if row.get("manual_url"):
            await page.goto(row["manual_url"], wait_until="domcontentloaded", timeout=60000)
            state.update(rank=rank, url=row["manual_url"], clicked=True)
        else:
            await page.goto("https://www.google.com/", wait_until="load", timeout=45000)
            await _consent(page)
            await asyncio.sleep(random.uniform(1.5, 3.0))

            code, rank, url, idx = await _find(page, row)
            state.update(rank=rank, url=url)
            if code != "ok":
                return code, rank, url, 0, pid
            with tx() as c:
                proxy_pool.mark_ok(c, pid)
            try:
                anchor = page.locator("a[href]").nth(idx)
                await anchor.scroll_into_view_if_needed()
                await asyncio.sleep(random.uniform(0.4, 1.4))
                await anchor.click(timeout=12000)
                await page.wait_for_load_state("domcontentloaded", timeout=45000)
                state.update(clicked=True, url=page.url)
            except Exception:
                try:
                    await page.goto(url, wait_until="domcontentloaded", timeout=45000)
                    state.update(clicked=True, url=page.url)
                except Exception:
                    return "site-error", rank, url, 0, pid

        await asyncio.sleep(random.uniform(1.0, 3.0))
        code = await browse.visit(ctx, row, opts, state, rank or 5)
        pages = max(1, len(state["visited"]))
        with tx() as c:
            profiles.save(c, prof["id"], await ctx.storage_state(), prof.get("visits", 0) + 1)
        return code, rank, state["url"], pages, pid
    except BrowserTimeout:
        return "timeout", state["rank"], state["url"], 0, pid
    except Exception as exc:
        log("warn", f"oturum istisnası: {type(exc).__name__}", "arama")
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
