"""Find the ranked result and optionally check its internal links."""
import asyncio
import random
import re
from urllib.parse import urlsplit, parse_qs, urlencode, urljoin
from . import browse
from playwright.async_api import TimeoutError as BrowserTimeout

STATUS = {
    'visited':'Gezinme tamamlandı','end-links':'Yeni bağlantı yok',
    'blocked':'Uygun olmayan adres','site-captcha':'Site doğrulama istedi',
    'site-limited':'Site erişimi sınırladı','site-error':'Sayfa açılamadı',
    'site-timeout':'Gezinme süresi doldu','non-html':'Sayfa okunamadı',
    'ok': 'Bulundu', 'not-found': 'İlk sayfada yok', 'captcha': 'Doğrulama gerekiyor',
    'consent': 'Onay ekranı', 'timeout': 'Süre doldu', 'unreadable': 'Sonuçlar okunamadı',
    'limited': 'İstek sınırı', 'error': 'Bağlantı hatası', 'running': 'Aranıyor',
    'stopped': 'Yarıda kaldı', 'manual':'Elle doğrulandı','manual-miss':'Elle kontrol · yok',
}

def normalize_url(raw):
    raw = raw.strip()
    if not raw or any(c.isspace() or ord(c)<32 or c=='\\' for c in raw):
        raise ValueError('domain')
    parsed = urlsplit(raw if '://' in raw else 'https://' + raw)
    if (parsed.scheme not in ('http','https') or parsed.username is not None
            or parsed.port not in (None,80,443) or not parsed.hostname):
        raise ValueError('domain')
    host = parsed.hostname.rstrip('.').lower().encode('idna').decode().removeprefix('www.')
    labels = host.split('.')
    if len(host)>253 or len(labels)<2 or labels[-1].isdigit() or len(labels[-1])<2 or not all(
            re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', x) for x in labels):
        raise ValueError('domain')
    return host

def search_url(query, country='tr', lang='tr'):
    return 'https://www.google.com/search?' + urlencode({'q':query, 'hl':lang, 'gl':country})

def result_links(links, domain):
    target = normalize_url(domain)
    seen = set()
    for href in links:
        try:
            raw = urljoin('https://www.google.com/', href)
            link = urlsplit(raw)
            if link.hostname in ('www.google.com','google.com') and link.path == '/url':
                args = parse_qs(link.query)
                raw = (args.get('q') or args.get('url') or [''])[0]
                link = urlsplit(raw)
            if link.scheme not in ('https','http') or not link.hostname:
                continue
            host = normalize_url(raw)
        except ValueError:
            continue
        if host=='google.com' or host.endswith('.google.com'):
            continue
        seen.add(raw.split('#',1)[0])
        if host==target or host.endswith('.'+target):
            return 'ok',len(seen),raw
    return ('not-found' if seen else 'unreadable'),None,None

async def extract(page, domain, status=200):
    url = urlsplit(page.url)
    text = (await page.locator("body").inner_text(timeout=6000))[:1800].lower()
    if '/sorry/' in url.path or any(s in text for s in ('our systems have detected unusual traffic','olağan dışı trafik','olağandışı trafik','robot olmadığınızı doğrulayın')) or await page.locator('form#captcha-form, .g-recaptcha, iframe[src*="/recaptcha/api2/anchor"]').count():
        return 'captcha',None,None
    if status in (403,429):
        return 'limited',None,None
    if status>=400:
        return 'error',None,None
    if url.hostname=='consent.google.com' or await page.locator('form[action*="consent.google.com"]').count():
        return 'consent',None,None
    links = await page.evaluate("""() => {
        const roots = document.querySelector('#rso') || document.querySelector('#search') || document.querySelector('#main');
        if (!roots) return [];
        return Array.from(roots.querySelectorAll('h3'))
            .filter(h=>!h.closest('#tads, #bottomads, [data-text-ad], [data-ta-slot]'))
            .map(h=>h.closest('a[href]')?.href).filter(Boolean);
    }""")
    return result_links(links,domain)

async def search(browser, row, opts, proxy):
    async def restrict(route):
        req=route.request
        host=urlsplit(req.url).hostname or ''
        if ((opts['block_assets'] and req.resource_type in ('image','font','media')) or not req.url.startswith('https://')
                or not any(host==h or host.endswith('.'+h) for h in ('google.com','gstatic.com','google.com.tr'))):
            await route.abort()
        else:
            await route.continue_()
    mobile = random.randrange(100)<opts['mobile_ratio']
    viewport={'width':390,'height':844} if mobile else {'width':1280,'height':800}
    row['viewport']=viewport
    context = await browser.new_context(service_workers='block', proxy=proxy,
            viewport=viewport,
            is_mobile=mobile,has_touch=mobile)
    try:
        await context.route('**/*',restrict)
        page = await context.new_page()
        response = await page.goto(search_url(row['query'],row['country'],row['lang']),
                                   wait_until='domcontentloaded',timeout=0)
        try:
            await page.wait_for_selector('a h3, #captcha-form, form[action*="consent.google.com"]',state='attached',timeout=3500)
        except BrowserTimeout:
            pass
        return await extract(page,row['domain'],response.status if response else 0)
    finally:
        await context.close()

async def run_session(browser,row,opts,proxy):
    state=row.setdefault('progress',dict(rank=None,url=None,visited=[]))
    async def run():
        if not row.get('manual_url'):
            code,rank,url=await search(browser,row,opts,proxy)
            state.update(rank=rank,url=url)
            if code!='ok' or not opts['browse_enabled']:
                return code
        return await browse.visit(browser,row,opts,proxy,state,row.get('viewport'))
    try:
        code=await asyncio.wait_for(run(),timeout=opts['session_timeout_s'])
    except (asyncio.TimeoutError,BrowserTimeout):
        code='site-timeout' if state['rank'] else 'timeout'
    except Exception:
        code='site-error' if state['rank'] else 'error'
    return code,state['rank'],state['url']
