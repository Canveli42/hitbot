from .paging import window, nav, SIZE
import asyncio
import time
from collections import Counter

import httpx
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pathlib import Path

from ..db import get_db, get_setting, log, tx
from ..engine import proxy_pool
from ..security import require_auth

router = APIRouter(prefix="/proxies")
templates = Jinja2Templates(directory=str(Path(__file__).parent.parent / "templates"))
CHECK_URL = "https://api.ipify.org?format=json"


def _num(key, default):
    try:
        return max(1, int(get_setting(key, str(default)) or default))
    except ValueError:
        return default


@router.get("", response_class=HTMLResponse)
def index(request: Request, _: str = Depends(require_auth)):
    w = window(request)
    with get_db() as c:
        rows = c.execute(
            "SELECT * FROM proxies ORDER BY active DESC, COALESCE(fail_count,0) ASC, id DESC "
            "LIMIT :count OFFSET :offset", w).fetchall()
        stats = c.execute(
            "SELECT COUNT(*) total, SUM(health='ok') ok, SUM(health='bad') bad, SUM(health='dead') dead, "
            "SUM(active=0) off FROM proxies").fetchone()
    view = [dict(r) | {"masked": proxy_pool.mask(r["url"])} for r in rows[:SIZE]]
    return templates.TemplateResponse("proxies.html",
        {"request": request, "proxies": view, "pager": nav(w, rows), "stats": stats})


@router.post("/bulk")
def bulk(
    lines: str = Form(...),
    country: str = Form(""),
    kind: str = Form("residential"),
    _: str = Depends(require_auth),
):
    items = proxy_pool.parse_bulk(lines, country.strip() or None, kind.strip() or "residential")
    added = 0
    with tx() as c:
        for it in items:
            cur = c.execute("INSERT OR IGNORE INTO proxies(url, country, kind) VALUES (?,?,?)",
                            (it["url"], it["country"], it["kind"]))
            added += cur.rowcount
    log("info", f"{added} proxy eklendi ({len(items) - added} zaten vardı/geçersiz)", "proxies")
    return RedirectResponse("/proxies", status_code=303)


@router.post("/{proxy_id}/toggle")
def toggle(proxy_id: int, _: str = Depends(require_auth)):
    with tx() as c:
        c.execute("UPDATE proxies SET active = 1 - active, health='unknown', cooldown_until=NULL "
                  "WHERE id=?", (proxy_id,))
    return RedirectResponse("/proxies", status_code=303)


@router.post("/{proxy_id}/delete")
def delete(proxy_id: int, _: str = Depends(require_auth)):
    with tx() as c:
        c.execute("DELETE FROM proxies WHERE id=?", (proxy_id,))
    return RedirectResponse("/proxies", status_code=303)


async def _check_one(proxy_id: int, url: str, timeout: int):
    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(proxy=url, timeout=timeout, trust_env=False,
                                     follow_redirects=True) as client:
            r = await client.get(CHECK_URL)
        return proxy_id, r.status_code == 200, int((time.perf_counter() - t0) * 1000), ""
    except Exception as exc:
        return proxy_id, False, int((time.perf_counter() - t0) * 1000), type(exc).__name__


async def _run_check() -> None:
    batch = _num("proxy_batch", 200)
    checks = _num("proxy_checks", 4)
    timeout = _num("proxy_timeout_s", 20)

    with get_db() as c:
        rows = c.execute(
            "SELECT id, url FROM proxies WHERE active=1 AND health!='ok' "
            "ORDER BY COALESCE(fail_count,0) ASC LIMIT ?", (batch,)).fetchall()
    if not rows:
        log("info", "kontrol edilecek proxy yok", "proxies")
        return

    sem = asyncio.Semaphore(checks)

    async def guarded(pid: int, url: str):
        async with sem:
            return await _check_one(pid, url, timeout)

    results = await asyncio.gather(*(guarded(r["id"], r["url"]) for r in rows))

    okc = sum(1 for _, ok, _, _ in results if ok)
    errors = Counter(err for _, ok, _, err in results if not ok and err)
    with tx() as c:
        for pid, ok, ms, _ in results:
            if ok:
                proxy_pool.mark_ok(c, pid, ms)
            else:
                proxy_pool.mark_fail(c, pid)
    detail = (" · " + ", ".join(f"{k}:{v}" for k, v in errors.most_common(4))) if errors else ""
    log("info", f"proxy kontrolü: {okc}/{len(results)} sağlam{detail}", "proxies")


_check_task: asyncio.Task | None = None


@router.post("/check")
async def check(_: str = Depends(require_auth)):
    global _check_task
    if _check_task is None or _check_task.done():
        _check_task = asyncio.create_task(_run_check())
        log("info", "proxy kontrolü başlatıldı", "proxies")
    return RedirectResponse("/proxies", status_code=303)
