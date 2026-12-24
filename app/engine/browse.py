"""Hedef sitede insan gibi gezinir. JS açık, görsel/font kapalı."""
import asyncio, random
from urllib.parse import urlsplit, urlunsplit, unquote, urljoin
from . import behavior

BAD = ("signout", "logout", "login", "signin", "register", "subscribe", "cart", "checkout",
       "sepet", "giris", "giriş", "hesabim", "odeme", "ödeme", "admin", "wp-admin")
EXT = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".pdf", ".zip", ".mp4", ".mp3", ".css", ".js")

def url_ok(raw, domain):
    try:
        u = urlsplit(urljoin("https://x/", raw))
        if u.scheme not in ("http", "https") or not u.hostname:
            return None
        if behavior.registrable(raw) != behavior.registrable(domain):
            return None
        path = unquote(u.path).casefold()
        if any(b in path for b in BAD) or any(path.endswith(e) for e in EXT):
            return None
        return urlunsplit((u.scheme, u.netloc, u.path or "/", "", ""))
    except Exception:
        return None

async def block_heavy(route):
    if route.request.resource_type in ("image", "font", "media"):
        await route.abort()
    else:
        await route.continue_()

async def visit(context, row, opts, progress, rank):
    domain = row["domain"]
    page = await context.new_page()
    try:
        await context.route("**/*", block_heavy)
        if not progress.get("url"):
            return "site-error"
        await page.goto(progress["url"], wait_until="domcontentloaded", timeout=60000)

        if random.random() < behavior.bounce_chance(rank or 5):
            await behavior.scroll(page, random.uniform(0.05, 0.25))
            await asyncio.sleep(behavior.dwell(behavior.FIRST) * 0.5)
            progress["visited"].append(urlsplit(page.url).path or "/")
            return "visited"

        for i in range(opts["browse_pages"]):
            if i:
                await asyncio.sleep(behavior.dwell(behavior.NEXT))
                await behavior.micro(page)
                await behavior.scroll(page)
                links = await behavior.internal_links(page, domain)
                nxt = None
                for h in random.sample(links, len(links)):
                    cand = url_ok(h, domain)
                    if cand and cand not in progress["visited"]:
                        nxt = cand
                        break
                if not nxt:
                    return "end-links"
                try:
                    await page.goto(nxt, wait_until="domcontentloaded", timeout=60000)
                except Exception:
                    return "site-error"
            progress["visited"].append(urlsplit(page.url).path or "/")
            if i == 0:
                await asyncio.sleep(behavior.dwell(behavior.pause(rank or 5)))
            await behavior.micro(page)
            await behavior.scroll(page, random.uniform(0.15, 0.9))
        return "visited"
    except Exception:
        return "site-error"
    finally:
        try: await page.close()
        except Exception: pass
