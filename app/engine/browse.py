"""Follow public content pages on the matched host. Don't submit forms, load ads or run site scripts."""
import asyncio
import ipaddress
import re
import socket
from urllib.parse import urlsplit, urlunsplit, unquote, urljoin, parse_qsl, urlencode
import httpx
from playwright.async_api import Error as PlaywrightError

BAD_PATH = re.compile(r'(?:^|[/_.-])(?:sign[-_]?out|log[-_]?out|login|signin|register|subscribe|unsubscribe|'
                      r'activate|confirm|password|account|admin|wp-admin|wp-login|profile|cart|add-to-cart|'
                      r'checkout|payment|pay|order|basket|buy|edit|remove|delete|update|vote|like|report|'
                      r'api|logout|giris|giriş|cikis|çıkış|sepet|sil|odeme|ödeme|hesabim)(?:$|[/_.-])',re.I)
PAGE_TYPES = ('text/html','application/xhtml+xml')
MAX_BODY=2*1024*1024

class Stop(Exception):
    pass

def url_for_site(raw, domain, pinned=None):
    from .session import normalize_url
    if len(raw)>2048 or '\\' in raw or any(ord(ch)<32 for ch in raw):
        raise ValueError()
    url=urlsplit(raw)
    if url.scheme not in ('http','https') or url.port not in (None,443 if url.scheme=='https' else 80):
        raise ValueError()
    host=normalize_url(raw)
    target=normalize_url(domain)
    if not (host==target or host.endswith('.'+target)) or (pinned and host!=pinned):
        raise ValueError()
    path=unquote(unquote(url.path)).casefold()
    if (BAD_PATH.search(path) or path.startswith('//') or '..' in path.split('/') or
        any(ch in path for ch in ('\\',';','?','#','%','\x00')) or
        re.search(r'\.(?:jpg|gif|jpeg|png|svg|webp|ico|pdf|zip|rar|exe|mp4|mp3|js|css|xml|json|gz|webm|docx?)$',path)):
        raise ValueError()
    query=[]
    for k,v in parse_qsl(url.query,keep_blank_values=True):
        if k.casefold().startswith('utm_') or k in ('gclid','fbclid'):
            continue
        if k not in ('p','page','id','page_id','article','cat','lang','v') or not re.fullmatch('[a-zA-Z0-9_-]{1,80}',v):
            raise ValueError()
        query.append((k,v))
    name=url.hostname.rstrip('.').encode('idna').decode('ascii')
    return urlunsplit((url.scheme,name,url.path or '/',urlencode(query),''))

async def public_address(host,port):
    answers=await asyncio.get_running_loop().getaddrinfo(host,port,type=socket.SOCK_STREAM)
    ips=[ipaddress.ip_address(item[4][0]) for item in answers]
    if not ips or any(not ip.is_global or ip.is_multicast or ip.is_reserved or
                      (ip.version==6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo)) for ip in ips):
        raise Stop('blocked')
    return str(min(ips,key=lambda ip:ip.version))

async def fetch(client,url):
    """Pin each connection to the checked public IP, preserving TLS certificate verification."""
    u=httpx.URL(url)
    ip=await public_address(u.host,u.port or (443 if u.scheme=='https' else 80))
    host=u.raw_host.decode('ascii')
    headers={'Host':host,'Accept':'text/html,application/xhtml+xml','Accept-Encoding':'identity',
             'User-Agent':'Hitbot/1.0 (site navigation check)'}
    async with client.stream('GET',u.copy_with(host=ip),headers=headers,
                             extensions={'sni_hostname':host},follow_redirects=False) as r:
        if r.status_code in (301,302,303,307,308) and r.headers.get('location'):
            return r.status_code,r.headers['location'],b''
        if r.status_code in (403,429):
            raise Stop('site-limited')
        if r.status_code!=200:
            raise Stop('site-error')
        mime=r.headers.get('content-type','').split(';')[0].lower().strip()
        if (mime not in PAGE_TYPES or 'attachment' in r.headers.get('content-disposition','').lower()
                or r.headers.get('content-encoding','identity').lower() not in ('','identity')):
            raise Stop('non-html')
        data=bytearray()
        async for block in r.aiter_raw(32768):
            if len(data)+len(block)>MAX_BODY:
                raise Stop('non-html')
            data.extend(block)
        return 200,r.headers['content-type'],bytes(data)

async def walk(browser,row,opts,proxy,progress,viewport=None):
    from .session import normalize_url
    domain=row['domain']
    url=url_for_site(progress['url'],domain)
    pinned=normalize_url(url)
    transport=None
    if proxy:
        auth=(proxy['username'],proxy['password']) if proxy.get('username') else None
        transport=httpx.Proxy(proxy['server'],auth=auth)
    context=await browser.new_context(java_script_enabled=False,service_workers='block',
                                     accept_downloads=False,viewport=viewport or {'width':1280,'height':800})
    visited=set()
    pending={}
    page=None
    async def intercept(route):
        # Only the single preapproved document is rendered. Subrequests, refreshes
        # and popups never go to the network.
        req=route.request
        if (pending and req.method=='GET' and req.is_navigation_request() and
                req.frame==page.main_frame and req.url==pending.get('url')):
            document=pending.copy()
            pending.clear()
            return await route.fulfill(status=200,content_type=document['type'],body=document['body'],
                headers={'Content-Security-Policy':"default-src 'none'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'"})
        await route.abort()
    try:
        page=await context.new_page()
        await context.route('**/*',intercept)
        async with httpx.AsyncClient(trust_env=False,proxy=transport,timeout=10,
                        limits=httpx.Limits(max_keepalive_connections=0)) as client:
            for index in range(opts['browse_pages']):
                if index:
                    await asyncio.sleep(opts['browse_wait_s'])
                for _ in range(5):
                    canonical=str(httpx.URL(url))
                    if canonical in visited:
                        return 'end-links'
                    visited.add(canonical)
                    status,content,body=await fetch(client,canonical)
                    if status==200:
                        break
                    dest=url_for_site(urljoin(url,content),domain,pinned)
                    if url.startswith('https:') and not dest.startswith('https:'):
                        raise Stop('blocked')
                    url=dest
                else:
                    raise Stop('blocked')
                pending.update(url=canonical,type=content,body=body)
                response=await page.goto(canonical,wait_until='domcontentloaded',timeout=7000)
                if not response or response.status!=200 or pending:
                    raise Stop('site-error')
                if await page.locator('form#captcha-form, #challenge-form, iframe[src*="recaptcha/api2/anchor"]').count():
                    raise Stop('site-captcha')
                progress['visited'].append(urlsplit(canonical).path or '/')
                if len(progress['visited'])>=opts['browse_pages']:
                    return 'visited'
                links=await page.evaluate("""() => {
                    const links = Array.from(document.querySelectorAll('a[href]:not([download])'))
                      .filter(a => !a.closest('[hidden],[aria-hidden=true],form,[inert],[role=button]') &&
                             !/sponsored|external/i.test(a.rel) && a.getClientRects().length &&
                             !a.hasAttribute('onclick') && !a.getAttribute('href').trim().startsWith('#'));
                    const inContent=a=>Number(!!a.closest('main,article'));
                    return links.sort((a,b)=>inContent(b)-inContent(a)).slice(0,250).map(a=>a.href)
                }""")
                for href in links:
                    try:
                        dest=url_for_site(href,domain,pinned)
                    except ValueError:
                        continue
                    if (url.startswith('https:') and not dest.startswith('https:')) or str(httpx.URL(dest)) in visited:
                        continue
                    url=dest
                    break
                else:
                    return 'end-links'
            return 'visited'
    finally:
        await context.close()

async def visit(browser,row,opts,proxy,progress,viewport=None):
    try:
        return await walk(browser,row,opts,proxy,progress,viewport)
    except Stop as exc:
        return str(exc)
    except ValueError:
        return 'blocked'
    except (httpx.HTTPError,PlaywrightError,OSError):
        return 'site-error'
