from __future__ import annotations
import asyncio, logging
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from .config import settings
from .panel_errors import panel_errors, record
from .db import get_db, init_db, log, tx
from .engine import planner, scheduler
from .routers import events, keywords, plans, proxies, runs, settings as settings_router, sites
from .security import (COOKIE_NAME, client_ip, create_auth_session, ensure_admin,
                       require_auth, revoke_auth_session, verify_admin_password)

log_ = logging.getLogger("hitbot")
templates = Jinja2Templates(directory=str(Path(__file__).with_name("templates")))

@asynccontextmanager
async def lifespan(_: FastAPI):
    try:
        settings.ensure_dirs()
        init_db()
        ensure_admin()
        scheduler.recover()
        log("info", "Panel başlatıldı", "main")
    except Exception as exc:
        record("main", "Panel başlatılamadı", exc=exc)
        raise
    task = asyncio.create_task(scheduler.loop())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

app = FastAPI(title="Hitbot", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(sites.router)
app.include_router(keywords.router)
app.include_router(proxies.router)
app.include_router(plans.router)
app.include_router(runs.router)
app.include_router(events.router)
app.include_router(settings_router.router)

@app.middleware("http")
async def guard(request: Request, call_next):
    if request.method == "POST":
        origin = request.headers.get("origin")
        if (request.headers.get("sec-fetch-site") in ("cross-site", "same-site")
                or (origin and origin not in settings.allowed_origins)):
            if request.url.path == "/login":
                record("auth", "Giriş reddedildi · İstek kaynağı uygun değil", request=request, status=403)
            return PlainTextResponse("İstek reddedildi", status_code=403)
    if settings.ip_allowlist and request.url.path != "/healthz":
        if client_ip(request) not in settings.ip_allowlist:
            if request.url.path == "/login":
                record("auth", "Giriş reddedildi · IP izin listesinde yok",
                       request=request, status=403, address=client_ip(request))
            return PlainTextResponse("IP izinli değil", status_code=403)
    return await panel_errors(request, call_next)

@app.get("/healthz")
def healthz(): return {"ok": True}

@app.get("/", include_in_schema=False)
def root(): return RedirectResponse("/panel", status_code=303)

@app.get("/login", response_class=HTMLResponse)
def login_form(request: Request):
    return templates.TemplateResponse("login.html", {"request": request, "error": None})

@app.post("/login", response_class=HTMLResponse)
def login_submit(request: Request, username: str = Form(""), password: str = Form("")):
    if not verify_admin_password(password) or username != settings.admin_username:
        record("auth", "Giriş başarısız · Kullanıcı adı veya şifre hatalı",
               request=request, status=401, address=client_ip(request))
        return templates.TemplateResponse("login.html",
            {"request": request, "error": "Kullanıcı adı veya şifre hatalı."}, status_code=401)
    with get_db() as c:
        ttl = planner.read(c)["login_hours"]
    t = create_auth_session(client_ip(request), request.headers.get("user-agent", ""), ttl)
    resp = RedirectResponse("/panel", status_code=303)
    resp.set_cookie(COOKIE_NAME, t, httponly=True, samesite="lax",
                    secure=settings.secure_cookies, max_age=ttl * 3600, path="/")
    return resp

@app.post("/logout")
def logout(token: str = Depends(require_auth)):
    revoke_auth_session(token)
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(COOKIE_NAME, path="/")
    return resp

@app.post("/engine/toggle")
def engine_toggle():
    with tx() as c:
        cur = c.execute("SELECT value FROM settings WHERE key='engine_enabled'").fetchone()
        new = "0" if cur and cur["value"] == "1" else "1"
        c.execute("INSERT INTO settings(key,value) VALUES('engine_enabled',?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (new,))
    log("info", "Motor " + ("açıldı" if new == "1" else "kapatıldı"), "panel")
    return RedirectResponse("/panel", status_code=303)

@app.post("/engine/run")
async def engine_run():
    return RedirectResponse("/runs?notice=" + scheduler.start(), status_code=303)

@app.post("/engine/stop")
async def engine_stop():
    with tx() as c:
        c.execute("INSERT INTO settings(key,value) VALUES('engine_enabled','0') "
                  "ON CONFLICT(key) DO UPDATE SET value='0'")
    await scheduler.stop()
    return RedirectResponse("/runs?notice=stopped", status_code=303)

@app.get("/panel", response_class=HTMLResponse)
def panel(request: Request, _: str = Depends(require_auth)):
    with get_db() as c:
        planned, sent = planner.total(c, planner.now().date().isoformat())
        stats = {
            "sites": c.execute("SELECT COUNT(*) FROM sites WHERE active=1").fetchone()[0],
            "keywords": c.execute("SELECT COUNT(*) FROM keywords k JOIN sites s ON s.id=k.site_id "
                                  "WHERE k.active=1 AND s.active=1").fetchone()[0],
            "proxies": c.execute("SELECT COUNT(*) FROM proxies WHERE active=1 AND health='ok'").fetchone()[0],
            "enabled": bool(planner.read(c)["engine_enabled"]),
            "planned": planned, "sent": sent, **runs.summary(c),
        }
        recent = runs.recent(c, 8)
        ev = [dict(e, ts=planner.local_stamp(e["ts"])) for e in
              c.execute("SELECT ts,level,message FROM events ORDER BY id DESC LIMIT 6")]
    return templates.TemplateResponse("panel.html",
        dict(request=request, stats=stats, events=ev, recent=recent))
