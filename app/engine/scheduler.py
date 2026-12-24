"""Tek tarayıcı, sınırlı eşzamanlılık, dalgalı dağıtım."""
import asyncio
import time
from urllib.parse import urlsplit, unquote
from playwright.async_api import async_playwright
from ..db import tx, get_db, log
from . import planner, session

_worker = None
GOOD = ("ok", "not-found", "end-links", "visited")


def busy():
    return _worker is not None and not _worker.done()


def recover():
    with tx() as c:
        c.execute("UPDATE runs SET result='stopped',ended_at=datetime('now') WHERE result='running'")


def route(c, opts):
    pid = opts.get("proxy_id")
    if not pid:
        return None
    row = c.execute("SELECT url FROM proxies WHERE id=? AND active=1 AND health='ok'", (pid,)).fetchone()
    if not row:
        raise ValueError("proxy")
    u = urlsplit(row["url"])
    if not u.hostname or not u.port:
        raise ValueError("proxy")
    p = {"server": f"{u.scheme}://{u.hostname}:{u.port}"}
    if u.username:
        p["username"] = unquote(u.username)
        p["password"] = unquote(u.password or "")
    return p


def throttle_level(c):
    rows = c.execute("SELECT captcha FROM runs WHERE ended_at IS NOT NULL "
                     "ORDER BY id DESC LIMIT 20").fetchall()
    if len(rows) < 5:
        return 0
    ratio = sum(r[0] for r in rows) / len(rows)
    return 2 if ratio >= 0.5 else 1 if ratio >= 0.3 else 0


def claim(opts, count, skip, manual=False):
    with tx() as c:
        if not manual and not opts["engine_enabled"]:
            return []
        today = planner.now().date().isoformat()
        planner.build(c, today, opts)
        limit = count if manual else min(count, planner.due(c, today, opts))
        if limit <= 0:
            return []
        clause = " AND p.id NOT IN (" + ",".join("?" * len(skip)) + ")" if skip else ""
        rows = c.execute("SELECT p.id,k.id AS kid,k.query,k.country,k.lang,s.id AS site_id,s.domain"
                         + planner.ACTIVE + " AND p.sent<p.daily_target" + clause +
                         " ORDER BY p.sent,k.priority DESC,k.id LIMIT ?",
                         (today, *skip, limit)).fetchall()
        tasks = []
        for row in rows:
            run_id = c.execute("INSERT INTO runs(plan_id,keyword_id,result) VALUES(?,?,'running')",
                               (row["id"], row["kid"])).lastrowid
            c.execute("UPDATE plans SET sent=sent+1 WHERE id=?", (row["id"],))
            tasks.append(dict(row, run_id=run_id, progress={"rank": None, "url": None, "visited": []}))
        return tasks


async def process(browser, row, opts):
    start = time.monotonic()
    code, rank, url, pages, pid = "stopped", None, None, 0, None
    try:
        code, rank, url, pages, pid = await asyncio.wait_for(
            session.run_session(browser, row, opts), timeout=opts["session_timeout_s"])
    except asyncio.TimeoutError:
        code = "timeout"
    finally:
        paths = row["progress"]["visited"]
        try:
            with tx() as c:
                c.executemany("INSERT OR REPLACE INTO run_pages(run_id,step,path) VALUES(?,?,?)",
                              [(row["run_id"], i, p) for i, p in enumerate(paths, 1)])
        except Exception as exc:
            log("error", f"run_pages yazılamadı · {type(exc).__name__}: {exc}", "arama")
        try:
            with tx() as c:
                c.execute("UPDATE runs SET ended_at=datetime('now'),dwell_s=?,captcha=?,pages=?,"
                          "found_rank=?,result_url=?,proxy_id=?,result=? WHERE id=?",
                          (round(time.monotonic() - start, 1), int(code in ("captcha", "site-captcha")),
                           len(paths), rank, url, pid, code, row["run_id"]))
        except Exception as exc:
            log("error", f"run yazılamadı · {type(exc).__name__}: {exc}", "arama")
        log("info" if code in GOOD else "warn",
            f"{row['domain']} · {row['query']} · {session.STATUS.get(code, code)}", "arama")
    return code


async def batch(opts, manual=False, matched=None):
    todo = opts["manual_limit"] if manual else opts["max_concurrency"]
    skipped = []
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(
                headless=False, timeout=45000,
                args=["--headless=new", "--disable-blink-features=AutomationControlled",
                      "--no-sandbox", "--disable-dev-shm-usage", "--disable-quic"])
            try:
                if matched:
                    await process(browser, matched, opts)
                    return
                while todo > 0:
                    try:
                        rows = claim(opts, min(todo, opts["max_concurrency"]), skipped, manual)
                    except Exception as exc:
                        log("error", "claim hatası · " + type(exc).__name__, "plan")
                        break
                    if not rows:
                        break
                    done = await asyncio.gather(*(process(browser, r, opts) for r in rows))
                    skipped.extend(r["id"] for r in rows)
                    todo -= len(rows)
                    if any(d in ("captcha", "limited") for d in done):
                        break
                    if todo > 0:
                        await asyncio.sleep(4)
            finally:
                await browser.close()
    except Exception as exc:
        log("error", "Arama durdu · " + type(exc).__name__, "plan")
    finally:
        recover()


def start(manual=True):
    global _worker
    if busy():
        return "busy"
    with tx() as c:
        opts = planner.read(c)
        if not manual and not opts["engine_enabled"]:
            return "off"
        today = planner.now().date().isoformat()
        planner.build(c, today, opts)
        free = c.execute("SELECT 1" + planner.ACTIVE + " AND p.sent<p.daily_target LIMIT 1",
                         (today,)).fetchone()
        if not free:
            return "empty"
    _worker = asyncio.create_task(batch(opts, manual))
    return "started"


async def stop():
    if busy():
        _worker.cancel()
        await asyncio.gather(_worker, return_exceptions=True)


def confirm_and_browse(run_id, rank, url):
    global _worker
    if busy():
        return "busy"
    with tx() as c:
        opts = planner.read(c)
        row = c.execute("""SELECT r.id AS run_id,k.query,k.country,k.lang,k.id AS kid,
                s.id AS site_id,s.domain FROM runs r JOIN keywords k ON k.id=r.keyword_id
                JOIN sites s ON s.id=k.site_id WHERE r.id=? AND r.found_rank IS NULL""",
                (run_id,)).fetchone()
        if not row:
            return "stale"
        try:
            session.normalize_url(url)
        except ValueError:
            return "invalid-url"
        c.execute("""UPDATE runs SET result='running',result_url=?,found_rank=?,ended_at=NULL
                WHERE id=?""", (url, rank, run_id))
    task = dict(row, manual_url=url, manual_rank=rank, progress={"rank": rank, "url": url, "visited": []})
    _worker = asyncio.create_task(batch(opts, True, task))
    return "started"


async def loop():
    last = 0.0
    paused_until = 0.0
    try:
        while True:
            try:
                with get_db() as c:
                    opts = planner.read(c)
                    level = throttle_level(c)
                if level != opts["throttle"]:
                    with tx() as t:
                        t.execute("INSERT INTO settings(key,value) VALUES('throttle',?) "
                                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(level),))
                    log("info", f"Gaz seviyesi: {level}", "plan")
                if level == 2:
                    paused_until = time.monotonic() + 7200
                if (not busy() and opts["engine_enabled"]
                        and planner.auto_due(planner.now(), opts)
                        and time.monotonic() >= paused_until
                        and time.monotonic() - last >= 45):
                    start(False)
                    last = time.monotonic()
            except Exception as exc:
                log("error", "Zamanlama hatası · " + type(exc).__name__, "plan")
            await asyncio.sleep(20)
    finally:
        await stop()
