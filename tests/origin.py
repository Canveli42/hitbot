from secrets import token_urlsafe
from tempfile import TemporaryDirectory
import os

from fastapi.testclient import TestClient

with TemporaryDirectory() as path:
    password = token_urlsafe(24)
    origin = 'https://panel.example.com'
    os.environ.update(
        HB_DB_PATH=os.path.join(path, 'test.db'),
        HB_DATA_DIR=path,
        HB_ADMIN_USERNAME='tester',
        HB_ADMIN_PASSWORD=password,
        HB_IP_ALLOWLIST='',
        HB_PUBLIC_ORIGIN=origin + '/',
        HB_SECURE_COOKIES='1',
    )
    from app.main import app

    with TestClient(app, base_url=origin, follow_redirects=False) as client:
        form = dict(username='tester', password=password)
        for other in ['null', 'http://localhost:8080', origin + '.invalid']:
            assert client.post('/login', headers={'origin': other}, data=form).status_code == 403
        r = client.post('/login', headers={'origin': origin}, data=form)
        assert r.status_code == 303 and r.headers['location'] == '/panel'
        assert 'secure' in r.headers['set-cookie'].lower()
        assert client.get('/panel').status_code == 200
        assert 'Europe/Istanbul' in client.get('/settings').text
        assert client.post('/logout', headers={'sec-fetch-site': 'cross-site'}).status_code == 403
        assert client.post('/logout', headers={'origin': origin}).status_code == 303
    print('HTTPS origin, cookie, time zone, cross-site rejection and logout OK')
