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

from playwright.sync_api import sync_playwright
from app.main import app
from app.db import tx
from fastapi.testclient import TestClient
with TestClient(app) as c:
    c.post('/login',data={'username':'tester','password':password})
    c.post('/sites',data={'domain':'target.example','queries':'deneme'})
    with tx() as db: db.execute("insert into runs(keyword_id,result,captcha) values (1,'captcha',1)")
    body=c.get('/runs').text
    with sync_playwright() as pw:
        br=pw.chromium.launch()
        page=br.new_page(viewport={'width':390,'height':844})
        failures=[]
        page.on('pageerror',lambda e:failures.append(str(e)))
        page.set_content(body)
        page.locator("summary").click()
        def paste(typ,data):
            page.locator(".import-results").evaluate("""(el, a)=>{const d=new DataTransfer(); d.setData(a[0],a[1]); el.dispatchEvent(new ClipboardEvent('paste',{clipboardData:d,bubbles:true,cancelable:true}))}""",[typ,data])
            return page.locator('input[name=rank]').input_value()
        assert paste('text/html','<a href="https://x.example"><h3>other</h3></a><a href="https://not-target.example"><h3>other</h3></a><a href="/url?q=https%3A%2F%2Fwww.target.example"><h3>yes</h3></a>')=='3'
        assert paste('text/plain','https://not-target.example\nhttps://blog.target.example/a')=='2'
        assert page.locator('input[name=result_url]').input_value()=='https://blog.target.example/a'
        assert page.locator('button.visit').is_enabled()
        assert paste('text/plain','https://target.example.invalid')==''
        assert not page.locator('button.visit').is_enabled()
        assert not failures,failures
        print('Clipboard HTML, links, domain boundaries and empty case OK')
        br.close()
