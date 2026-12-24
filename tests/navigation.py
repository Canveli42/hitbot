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
from app.engine import planner,scheduler,session,browse
from app.db import tx,get_db
from fastapi.testclient import TestClient
from playwright.async_api import async_playwright
from urllib.parse import urlsplit
import httpx
from html.parser import HTMLParser

assert not hasattr(planner.settings,'max_concurrency')
class Inputs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inputs={}
    def handle_starttag(self,t,attrs):
        a=dict(attrs)
        if t=="input" and 'name' in a: self.inputs[a['name']]=a

def post(path,status,**data):
    r=client.post(path,data=data)
    assert r.status_code==303 and r.headers['location']==status,(r.status_code,r.headers.get('location'))
def wait():
    for _ in range(280):
        if not scheduler.busy(): return
        time.sleep(.05)
    raise AssertionError("busy")
def db(sql):
    with get_db() as c: return [tuple(r) for r in c.execute(sql)]
async def fake_search(browser,row,opts,proxy):
    return 'ok',7,'https://shop.example.org/home'
request_log=[]
async def fake_fetch(client,url):
    request_log.append(url)
    assert urlsplit(url).hostname=='shop.example.org'
    pages={
        '/home':'''<html><body><script>location.href="https://other.example"</script>
        <main><form><a href="/pay">payment</a></form>
        <a href="https://shop.example.org.other.invalid/bad">exit</a>
        <a href="https://other.example.org/test">subdomain</a>
        <a href="/logout">out</a><a href="/remove/1">del</a><a href="/home#next">dup</a>
        <a href="/photos" download>download</a><a href="/news?utm_source=nav">News</a></main></body></html>''',
        '/news':'<main><a href="/home">Repeat</a><a href="/last">Latest</a></main>',
        '/last':'<a href="/overflow">Next</a>',
        '/verify':'<form id="captcha-form"></form>',
        '/one':'<a href="/">Start</a>',
        '/fail':'<a href="/fail">Repeat</a>'
    }
    path=urlsplit(url).path
    if path=='/redirect':
        return 302,'https://example.org.evil.invalid/',b''
    if path=='/failnet':
        raise httpx.ConnectError('offline')
    if path=='/delay':
        await asyncio.sleep(4)
    return 200,'text/html',pages[path].encode()

async def extra():
    for url in ('https://evil.example','https://example.org@evil.example','data:text/html,a','https://example.org:8080','https://example.org/%6Cogout','https://example.org/dir/add-to-cart','https://example.org/a?delete=4'):
        try: browse.url_for_site(url,'example.org')
        except ValueError: pass
        else: raise AssertionError(url)
    for host in ('127.0.0.1','::1','169.254.169.254','10.1.2.3'):
        try: await browse.public_address(host,443)
        except browse.Stop: pass
        else: raise AssertionError(host)
    async with async_playwright() as pw:
        browser=await pw.chromium.launch()
        try:
            for name,expected in [('verify','site-captcha'),('redirect','blocked'),('failnet','site-error'),('delay','site-timeout'),('fail','end-links')]:
                url='https://shop.example.org/'+name
                row=dict(domain='example.org',manual_url=url,progress=dict(url=url,rank=8,visited=[]))
                result=await session.run_session(browser,row,planner.DEFAULTS|{'session_timeout_s':1,'browse_wait_s':0},None)
                assert result==(expected,8,url),(name,result)
        finally: await browser.close()

with TestClient(app,follow_redirects=False) as client,patch.object(session,'search',fake_search),patch.object(browse,'fetch',fake_fetch):
    post('/login','/panel',username='tester',password=password)
    p=Inputs()
    p.feed(client.get('/settings').text)
    high=dict(max_concurrency=55,default_daily_cap=125,manual_limit=69,session_timeout_s=900,proxy_batch=800,
             proxy_timeout_s=61,browse_pages=24,browse_wait_s=22,login_hours=180,interval_s=7200,proxy_checks=15)
    for k in high: assert 'max' not in p.inputs[k],(k,p.inputs[k])
    post('/settings/save','/settings?notice=saved',**high)
    with get_db() as c:
        actual=planner.read(c)
        assert all(actual[k]==v for k,v in high.items())
    post('/settings/save','/settings?notice=invalid',mobile_ratio=101)
    post('/settings/save','/settings?notice=invalid',plan_hour=24)
    post('/settings/save','/settings?notice=saved',**(planner.DEFAULTS|dict(browse_wait_s=0,manual_limit=1)))
    print('Uncapped settings persisted OK')
    post('/sites','/sites',domain='example.org',queries='test')
    post('/settings/run','/runs?notice=started')
    wait()
    runs=db('select found_rank,result,pages from runs')
    print('Test run:',runs,request_log)
    assert runs==[(7,'visited',3)],db('SELECT level,message from events')
    assert db('select path from run_pages order by step')==[('/home',),('/news',),('/last',)]
    assert len(request_log)==3
    assert '3 sayfa' in client.get('/runs').text
    with tx() as c:
        c.execute("INSERT INTO runs(keyword_id,result,captcha,ended_at) values(1,'captcha',1,datetime('now'))")
    post('/runs/2/confirm','/runs?notice=invalid-url',rank=2,visit=1,result_url='https://other.example/')
    post('/runs/2/confirm','/runs?notice=started',rank=2,visit=1,result_url='https://shop.example.org/home')
    wait()
    assert db("select found_rank,captcha,result,pages from runs WHERE id=2")==[(2,1,'visited',3)]
    post('/runs/2/confirm','/runs?notice=disabled',rank=2,visit=1,result_url='https://shop.example.org/home')
    print('Search -> internal site navigation -> saved three URLs. Manual match and duplicate prevention OK')
    with tx() as c:
        c.executemany('INSERT INTO events(message) VALUES(?)',[(str(i),) for i in range(550)])
        c.executemany('INSERT INTO runs(result) VALUES(?)',[('ok',)]*350)
    for url,n in [('/events',6),('/runs',4)]:
        assert '?page=2' in client.get(url).text
        assert 'Önceki' in client.get(url+'?page='+str(n)).text
    asyncio.run(extra())
    print('Blocked URL, challenge, redirect, loop, timeout, DNS and rank preservation OK')
