from pathlib import Path
from re import fullmatch
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from ..db import get_db, tx, log
from ..engine import planner
from ..security import require_auth

router = APIRouter(prefix="/settings", dependencies=[Depends(require_auth)])
templates = Jinja2Templates(directory=str(Path(__file__).parent.parent / "templates"))

TEXT = ("country", "lang", "curve")


@router.get("", response_class=HTMLResponse)
def index(request: Request):
    with get_db() as c:
        vals = planner.read(c)
    return templates.TemplateResponse("settings.html", dict(request=request, vals=vals))


@router.post("/save")
async def save(request: Request):
    form = await request.form()
    try:
        with get_db() as c:
            vals = planner.read(c)
        for key, (_, low, high) in planner.NUMBERS.items():
            if key not in form:
                continue
            val = int(form[key])
            if val < low or (high is not None and val > high):
                raise ValueError()
            vals[key] = val
        for key in TEXT:
            if key not in form:
                continue
            val = str(form[key]).strip().lower()
            if not val:
                raise ValueError()
            vals[key] = val
        if not all(fullmatch("[a-z]{2}", vals[k]) for k in ("country", "lang")):
            raise ValueError()
        if vals["curve"] not in planner.CURVES:
            raise ValueError()
    except (ValueError, KeyError):
        return RedirectResponse("/settings?notice=invalid", 303)

    with tx() as c:
        c.executemany("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) "
                      "DO UPDATE SET value=excluded.value,updated_at=datetime('now')",
                      [(k, str(v)) for k, v in vals.items()])
        c.execute("DELETE FROM plans WHERE run_date=?", (planner.now().date().isoformat(),))
    log("info", "Ayarlar güncellendi.", "ayarlar")
    return RedirectResponse("/settings?notice=saved", 303)


@router.post("/password")
def password(current: str = Form(""), new: str = Form(""), repeat: str = Form("")):
    from ..security import verify_admin_password, hash_password, COOKIE_NAME
    if not verify_admin_password(current):
        return RedirectResponse("/settings?notice=wrong#password", 303)
    if new != repeat or not 12 <= len(new) <= 256 or new == current:
        return RedirectResponse("/settings?notice=retry#password", 303)
    with tx() as c:
        c.execute("UPDATE admin SET password_hash=? WHERE id=1", (hash_password(new),))
        c.execute("DELETE FROM auth_sessions")
    log("info", "Şifre değiştirildi.", "ayarlar")
    r = RedirectResponse("/login?changed=1", 303)
    r.delete_cookie(COOKIE_NAME, path="/")
    return r
