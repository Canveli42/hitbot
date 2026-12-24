from .paging import window,nav,SIZE
from pathlib import Path
from fastapi import APIRouter, Depends, Request, Form
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from ..db import get_db,tx,log
from ..engine import scheduler, session, planner
from ..security import require_auth
router = APIRouter(prefix="/runs",dependencies=[Depends(require_auth)])
templates = Jinja2Templates(directory=str(Path(__file__).parent.parent / "templates"))

def recent(c,limit,offset=0):
    rows=c.execute("""SELECT r.*,k.query,k.country,k.lang,s.domain
            FROM runs r LEFT JOIN keywords k ON k.id=r.keyword_id LEFT JOIN sites s ON s.id=k.site_id
            ORDER BY r.id DESC LIMIT ? OFFSET ?""",(limit,offset)).fetchall()
    paths={}
    if rows:
        for entry in c.execute('SELECT run_id,path FROM run_pages WHERE run_id BETWEEN ? AND ? ORDER BY run_id,step',(rows[-1]['id'],rows[0]['id'])):
            paths.setdefault(entry[0],[]).append(entry[1])
    return [dict(r,visited=paths.get(r['id'],[]),started_at=planner.local_stamp(r['started_at']),
            status_text=session.STATUS.get(r['result'],r['result'] or 'Bekliyor'),
            search_url=session.search_url(r['query'],r['country'],r['lang']) if r['query'] else '') for r in rows]

def summary(c):
    return dict(c.execute("""SELECT COUNT(*) today, COALESCE(SUM(found_rank IS NOT NULL),0) found,
        COALESCE(SUM(captcha),0) captcha FROM runs WHERE started_at>=?""",(planner.day_start(),)).fetchone())

@router.get("",response_class=HTMLResponse)
def index(request:Request):
    w=window(request)
    with get_db() as c:
        rows=recent(c,w['count'],w['offset'])
        agg=summary(c)
    return templates.TemplateResponse("runs.html",dict(request=request,runs=rows[:SIZE],pager=nav(w,rows),agg=agg,busy=scheduler.busy()))

@router.post("/{run_id}/confirm")
async def confirm(run_id:int,rank:int=Form(...,ge=0),result_url:str=Form(""),visit:int=Form(0)):
    if rank.bit_length()>63:
        return RedirectResponse('/runs?notice=invalid-url',303)
    if visit:
        status=scheduler.confirm_and_browse(run_id,rank,result_url.strip())
        return RedirectResponse('/runs?notice='+status,303)
    with tx() as c:
        cur=c.execute("""UPDATE runs SET found_rank=?, result=? WHERE id=? AND result IN
            ('captcha','limited','consent','unreadable','error','timeout') AND keyword_id IS NOT NULL AND found_rank IS NULL""",
            (rank or None, 'manual' if rank else 'manual-miss',run_id))
    if cur.rowcount:
        log('info',f'{run_id}. arama elle doğrulandı.','arama')
    return RedirectResponse('/runs?notice='+('saved' if cur.rowcount else 'stale'),303)
