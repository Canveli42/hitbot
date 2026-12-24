"""One process, one browser, bounded concurrent contexts."""
import asyncio
import time
from urllib.parse import urlsplit,unquote
from playwright.async_api import async_playwright
from ..db import tx,get_db,log
from . import planner,session

_worker = None
STOP = ('captcha','limited','consent','unreadable','site-captcha','site-limited')
GOOD = ('ok','not-found','end-links','visited')

def busy():
    return _worker is not None and not _worker.done()

def recover():
    with tx() as c:
        c.execute("UPDATE runs SET result='stopped',ended_at=datetime('now') WHERE result='running'")

def route(c,opts):
    if not opts['proxy_id']:
        return None
    row=c.execute("SELECT url FROM proxies WHERE id=? AND active=1 AND health='ok'",(opts['proxy_id'],)).fetchone()
    if not row:
        raise ValueError('proxy')
    u=urlsplit(row['url'])
    if u.scheme not in ('http','https') or not u.hostname or not u.port:
        raise ValueError('proxy')
    proxy={'server':f'{u.scheme}://{u.hostname}:{u.port}'}
    if u.username:
        proxy.update(username=unquote(u.username),password=unquote(u.password or ''))
    return proxy

def pending(c, opts,manual,limit,skip=()):
    now=planner.now()
    today=now.date().isoformat()
    due=opts['default_daily_cap'] if manual else planner.auto_due(now,opts)
    if not due:
        return []
    planner.build(c,today,opts['default_daily_cap'])
    clause=' AND p.id NOT IN ('+','.join('?' for _ in skip)+')' if skip else ''
    return c.execute("SELECT p.id,k.id AS kid,k.query,k.country,k.lang,s.domain" + planner.ACTIVE +
        " AND p.sent<MIN(?,p.daily_target)"+clause+" ORDER BY p.sent,k.priority DESC,k.id LIMIT ?",
        (today,due,*skip,limit)).fetchall()

def claim(opts,manual,count,skip):
    with tx() as c:
        if not manual and not planner.read(c)['engine_enabled']:
            return []
        rows=pending(c,opts,manual,count,skip)
        tasks=[]
        for row in rows:
            run_id=c.execute("INSERT INTO runs(plan_id,keyword_id,proxy_id,result) VALUES(?,?,?,'running')",
                             (row['id'],row['kid'],opts['proxy_id'] or None)).lastrowid
            c.execute("UPDATE plans SET sent=sent+1 WHERE id=?", (row['id'],))
            tasks.append(dict(row,run_id=run_id))
        return tasks

def pause(c):
    c.execute("UPDATE settings SET value='0',updated_at=datetime('now') WHERE key='engine_enabled'")

async def process(browser,row,opts,proxy):
    start=time.monotonic()
    state=row.setdefault('progress',dict(rank=None,url=None,visited=[]))
    code,rank,url='stopped',state['rank'],state['url']
    try:
        code,rank,url=await session.run_session(browser,row,opts,proxy)
    finally:
        if code=='stopped':
            rank,url=state['rank'],state['url']
        paths=state['visited']
        with tx() as c:
            c.executemany("INSERT INTO run_pages(run_id,step,path) VALUES(?,?,?)",
                [(row['run_id'],i,path) for i,path in enumerate(paths,1)])
            c.execute("""UPDATE runs SET ended_at=datetime('now'),dwell_s=dwell_s+?,captcha=max(captcha,?),pages=?,
                    found_rank=?,result_url=?,result=? WHERE id=?""",
                    (round(time.monotonic()-start,1),int(code in ('captcha','site-captcha')),len(paths),rank,url,code,row['run_id']))
            if code in STOP:
                pause(c)
        log('info' if code in GOOD else 'warn',
            f"{row['domain']} · {row['query']} · {session.STATUS[code]}" +
            (' · Otomatik takip durduruldu.' if code in STOP else ''),'arama')
    return code

async def batch(opts,manual,proxy,matched=None):
    todo=opts['manual_limit'] if manual else opts['max_concurrency']
    skipped=[]
    try:
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(headless=True,timeout=25000)
            try:
                if matched:
                    await process(browser,matched,opts,proxy)
                    return
                while todo>0:
                    rows=claim(opts,manual,min(todo,opts['max_concurrency']),skipped)
                    if not rows:
                        break
                    completed=await asyncio.gather(*(process(browser,r,opts,proxy) for r in rows))
                    if any(status not in GOOD for status in completed):
                        break
                    skipped.extend(r['id'] for r in rows)
                    todo-=len(rows)
                    if todo>0:
                        await asyncio.sleep(3)
            finally:
                await browser.close()
    except Exception as exc:
        with tx() as c: pause(c)
        log('error','Arama durdu · '+type(exc).__name__,'plan')
    finally:
        recover()

def confirm_and_browse(run_id,rank,url):
    global _worker
    if busy():
        return 'busy'
    from .browse import url_for_site
    with tx() as c:
        opts=planner.read(c)
        row=c.execute("""SELECT r.id AS run_id,k.query,k.country,k.lang,s.domain
                FROM runs r JOIN keywords k ON k.id=r.keyword_id JOIN sites s ON s.id=k.site_id
                WHERE r.id=? AND k.active=1 AND s.active=1 AND r.found_rank IS NULL
                AND r.result IN ('captcha','limited','consent','unreadable','timeout','error')""",(run_id,)).fetchone()
        if not row or not opts['browse_enabled']:
            return 'disabled'
        if rank<=0:
            return 'invalid-url'
        try:
            url=url_for_site(url,row['domain'])
        except ValueError:
            return 'invalid-url'
        try:
            proxy=route(c,opts)
        except ValueError:
            return 'proxy'
        c.execute("""UPDATE runs SET result='running',result_url=?,found_rank=?,ended_at=NULL,proxy_id=?
            WHERE id=?""",(url,rank,opts['proxy_id'] or None,run_id))
        c.execute("INSERT INTO events(level,scope,message) VALUES('info','arama',?)",
                  (f'{run_id}. sonuç elle doğrulandı. Gezinme başlatıldı.',))
    task=dict(row,manual_url=url,progress=dict(rank=rank,url=url,visited=[]))
    _worker=asyncio.create_task(batch(opts,True,proxy,task))
    return 'started'

def start(manual=True):
    global _worker
    if busy():
        return 'busy'
    with tx() as c:
        opts=planner.read(c)
        if not pending(c,opts,manual,1):
            return 'empty'
        try:
            proxy=route(c,opts)
        except ValueError:
            pause(c)
            c.execute("INSERT INTO events(level,scope,message) VALUES('warn','arama','Seçili proxy hazır değil. Ayarları kontrol et.')")
            return 'proxy'
    _worker=asyncio.create_task(batch(opts,manual,proxy))
    return 'started'

async def stop():
    if busy():
        _worker.cancel()
        await asyncio.gather(_worker,return_exceptions=True)

async def loop():
    last=0
    try:
        while True:
            try:
                if not busy():
                    with get_db() as c:
                        opts=planner.read(c)
                    if planner.auto_due(planner.now(),opts) and time.monotonic()-last>=opts['interval_s']:
                        start(False)
                        last=time.monotonic()
            except Exception as exc:
                log('error','Zamanlama hatası · '+type(exc).__name__,'plan')
            await asyncio.sleep(15)
    finally:
        await stop()
