from secrets import token_urlsafe
from tempfile import TemporaryDirectory
import os

# Isolate all test data from the configured application database.
scratch = TemporaryDirectory()
password = token_urlsafe(24)
os.environ.update(
    HB_DB_PATH=os.path.join(scratch.name, 'test.db'),
    HB_DATA_DIR=scratch.name,
    HB_ADMIN_USERNAME='tester',
    HB_ADMIN_PASSWORD=password,
    HB_IP_ALLOWLIST='',
    HB_PUBLIC_ORIGIN='',
    HB_SECURE_COOKIES='0',
)

import asyncio,time
from unittest.mock import patch
from app.main import app
from app.db import get_db
from app.engine import planner,session,scheduler
from fastapi.testclient import TestClient
from playwright.async_api import async_playwright

def db(sql):
    with get_db() as c: return [tuple(r) for r in c.execute(sql)]
async def check_results():
    assert session.normalize_url('HTTPS://WWW.sİTE.invalid:443/a')
    for bad in ['192.0.2.1','localhost','https://user:pass@site.invalid','mailto:user@site.invalid','foo.']:
        try: session.normalize_url(bad)
        except ValueError: pass
        else: raise AssertionError(bad)
    async with async_playwright() as pw:
        browser=await pw.chromium.launch()
        page=await browser.new_page()
        await page.set_content('<div id="rso"><div id="tads"><a href="https://target.example"><h3>ad</h3></a></div><a href="https://other.example"><h3>other</h3></a><a href="https://nottarget.example"><h3>other</h3></a><a href="https://www.google.com/url?q=https%3A%2F%2Fwww.target.example%2Fabc"><h3>target</h3></a></div>')
        res=await session.extract(page,'target.example')
        assert res==('ok',3,'https://www.target.example/abc'),res
        assert (await session.extract(page,'missing.example'))[0]=='not-found'
        await page.set_content('<form id="captcha-form"><div>challenge</div></form>')
        assert (await session.extract(page,'target.example'))[0]=='captcha'
        await browser.close()
asyncio.run(check_results())
print('Chromium: result links, target, ad exclusions, captcha OK')
with TestClient(app,follow_redirects=False) as c:
    def post(url,expected=None,**values):
        r=c.post(url,data=values)
        assert r.status_code==303,(url,r.status_code)
        if expected: assert r.headers.get('location')==expected,(url,r.headers.get('location'))
        return r.headers.get('location')
    def get(url):
        r=c.get(url)
        assert r.status_code==200,(url,r.status_code)
        assert 'gsc_property' not in r.text
        return r.text
    urls=['/panel','/plans','/sites','/runs','/settings','/events','/proxies']
    for url in urls: assert c.get(url).headers['location']=='/login'
    assert c.post('/login',data={'password':password}).status_code==401
    assert c.post('/login',data={'username':'bad','password':password}).status_code==401
    assert c.post('/login',headers={'origin':'https://x.invalid'}).status_code==403
    for origin in ('http://127.0.0.1:8080','http://localhost:8080'):
        assert c.post('/login',headers={'origin':origin}).status_code==401
    post('/login','/panel',username='tester',password=password)
    for url in urls: get(url)
    post('/sites','/sites?notice=empty',domain='example.com')
    assert not db('SELECT id FROM sites')
    vals=planner.DEFAULTS | dict(max_concurrency=2,manual_limit=2,login_hours=32,country='de',lang='en')
    post('/settings/save','/settings?notice=invalid',**(vals|{'max_concurrency':0}))
    post('/settings/save','/settings?notice=saved',**vals)
    assert len(db('SELECT * FROM settings'))==len(planner.DEFAULTS)
    post('/sites','/sites',domain='https://www.example.com/about',queries='   alfa  test\nBeta\nBeta')
    assert db('SELECT country,lang FROM keywords')==[('de','en')]*2
    assert 'alfa test' in get('/sites/1')
    assert 'example.com' in get('/sites')
    post('/settings/plan')
    post('/settings/plan')
    assert db('SELECT count(*) FROM plans')==[(2,)]
    assert 'Beta' in get('/plans')
    post('/sites/1/toggle')
    post('/settings/run','/runs?notice=empty')
    post('/sites/1/toggle')
    post('/keywords/1/toggle')
    post('/keywords/2/toggle')
    post('/settings/run','/runs?notice=empty')
    for id in (1,2): post(f'/keywords/{id}/toggle')
    active=peak=0
    async def fake(browser,row,opts,proxy):
        global active,peak
        active+=1; peak=max(peak,active)
        await asyncio.sleep(.15)
        active-=1
        return ('ok',2,'https://example.com/') if row['query']=='Beta' else ('captcha',None,None)
    with patch.object(session,'run_session',fake):
        post('/settings/run','/runs?notice=started')
        post('/settings/run','/runs?notice=busy')
        for _ in range(300):
            if not scheduler.busy(): break
            time.sleep(.05)
    assert not scheduler.busy() and peak==2, (peak,db('SELECT level,message from events'))
    assert db('SELECT SUM(sent) FROM plans')==[(2,)]
    assert 'Doğrulama gerekiyor' in get('/runs')
    assert 'Beta' in get('/panel')
    assert 'Oturum' in get('/sites/1')
    post('/settings/run','/runs?notice=empty')
    post('/runs/1/confirm','/runs?notice=saved',rank='3')
    assert db('SELECT found_rank FROM runs ORDER BY id')==[(3,),(2,)]
    assert 'Elle doğrulandı' in get('/runs')
    post('/proxies/bulk',lines='test.invalid:8888:user:secret')
    assert 'secret' not in get('/proxies')
    for u in urls: get(u)
    post('/logout','/login')
    assert c.get('/settings').status_code==303
    assert db('PRAGMA quick_check')==[('ok',)]
    assert not db('PRAGMA foreign_key_check')
print('auth, templates, CRUD, mandatory keywords, defaults, settings, planner, concurrent batch, quotas, stop on CAPTCHA and manual confirmation OK')
replacement = token_urlsafe(24)
from datetime import datetime
assert planner.quiet(1,{'quiet_start':23,'quiet_end':6})
assert not planner.quiet(6,{'quiet_start':23,'quiet_end':6})
assert not planner.quiet(6,{'quiet_start':6,'quiet_end':6})
assert not planner.auto_due(datetime(2026,12,25,10),planner.DEFAULTS)
assert planner.auto_due(datetime(2026,12,25,9),planner.DEFAULTS|{'engine_enabled':1})==1
with TestClient(app,follow_redirects=False) as c:
    post('/login','/panel',username='tester',password=password)
    post('/settings/password','/login?changed=1',current_password=password,new_password=replacement,repeat_password=replacement)
    assert c.get('/panel').status_code==303
    post('/login','/panel',username='tester',password=replacement)
print('Quiet hours and password change OK')
