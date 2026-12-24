from pathlib import Path
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from ..db import get_db, tx, log
from ..engine import scheduler,planner,proxy_pool
from ..security import require_auth

router=APIRouter(prefix="/settings",dependencies=[Depends(require_auth)])
templates=Jinja2Templates(directory=str(Path(__file__).parent.parent / "templates"))

@router.get("",response_class=HTMLResponse)
def index(request:Request):
    with get_db() as c:
        vals=planner.read(c)
        proxies=[dict(id=r["id"],masked=proxy_pool.mask(r["url"])) for r in c.execute(
             "SELECT id,url FROM proxies WHERE active=1 AND health='ok' ORDER BY id")]
    return templates.TemplateResponse("settings.html",dict(request=request,vals=vals,proxies=proxies,timezone=planner.TZ.key))

@router.post("/save")
async def save_form(request:Request):
    form=await request.form()
    try:
        with get_db() as c:
            vals=planner.read(c)
        for key,(_,low,high) in planner.NUMBERS.items():
            val=int(form.get(key,vals[key]))
            if val<low or (high is not None and val>high) or val.bit_length()>63:
                raise ValueError()
            vals[key]=val
        for key in ('country','lang'):
            val=str(form.get(key,vals[key])).strip().lower()
            if not (len(val)==2 and val.isascii() and val.isalpha()):
                raise ValueError()
            vals[key]=val
        with get_db() as c:
            scheduler.route(c,vals)
        if vals['engine_enabled'] and not any(not planner.quiet(h,vals) for h in range(vals['plan_hour'],24)):
            raise ValueError()
        from datetime import timedelta
        planner.now()+timedelta(hours=vals['login_hours'])
    except (KeyError,TypeError,ValueError,OverflowError):
        return RedirectResponse('/settings?notice=invalid',303)
    with tx() as c:
        c.executemany("""INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key)
            DO UPDATE SET value=excluded.value,updated_at=datetime('now')""",[(k,str(v)) for k,v in vals.items()])
        c.execute('UPDATE plans SET daily_target=? WHERE run_date=?',
                  (vals['default_daily_cap'],planner.now().date().isoformat()))
    log('info','Takip ayarları güncellendi.','ayarlar')
    return RedirectResponse('/settings?notice=saved',303)

@router.post('/run')
async def run_now():
    return RedirectResponse('/runs?notice='+scheduler.start(),303)

@router.post('/stop')
async def stop():
    with tx() as c:
        scheduler.pause(c)
    await scheduler.stop()
    log("info","Aramalar durduruldu.","ayarlar")
    return RedirectResponse('/runs?notice=stopped',303)

@router.post('/plan')
def plan_now():
    with tx() as c:
        today=planner.now().date().isoformat()
        planner.build(c,today,planner.read(c)['default_daily_cap'])
        total,_=planner.total(c,today)
    log("info",f"Günlük plan güncellendi · {total} arama","plan")
    return RedirectResponse('/plans?notice=ready',303)

@router.post('/password')
def password_change(current_password:str=Form(""),new_password:str=Form(""),repeat_password:str=Form("")):
    from ..security import verify_admin_password,hash_password,COOKIE_NAME
    if not verify_admin_password(current_password):
        return RedirectResponse('/settings?notice=wrong#password',303)
    if new_password!=repeat_password or not 12<=len(new_password)<=256 or new_password==current_password:
        return RedirectResponse('/settings?notice=retry#password',303)
    digest=hash_password(new_password)
    with tx() as c:
        c.execute("UPDATE admin SET password_hash=? WHERE id=1",(digest,))
        c.execute("DELETE FROM auth_sessions")
    log("info","Şifre değiştirildi ve oturumlar kapatıldı.","ayarlar")
    response=RedirectResponse('/login?changed=1',303)
    response.delete_cookie(COOKIE_NAME,path='/')
    return response
