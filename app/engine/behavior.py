from __future__ import annotations
import asyncio, math, random
from urllib.parse import urlsplit

FIRST, NEXT = (25, 120), (15, 70)

def dwell(bounds):
    lo, hi = bounds
    return max(lo * 0.5, min(hi * 1.6, random.lognormvariate(math.log((lo + hi) / 2), 0.5)))

def pause(rank):
    return FIRST if rank and rank <= 3 else NEXT

def bounce_chance(rank):
    return {1: 0.2, 2: 0.28, 3: 0.33, 4: 0.38}.get(rank, 0.45)

def registrable(value):
    """Çıplak alan adı, tam adres ve host:port biçimlerini kabul eder."""
    raw = (value or "").strip()
    if not raw:
        return ""
    host = urlsplit(raw).netloc.lower() if "//" in raw else raw.lower()
    host = host.split("/")[0].split("?")[0].split("#")[0].split("@")[-1]
    host = host.split(":")[0].strip(".")
    if host.startswith("www."):
        host = host[4:]
    parts = [p for p in host.split(".") if p]
    return ".".join(parts[-2:]) if len(parts) >= 2 else host

async def micro(page):
    try:
        for _ in range(random.randint(1, 3)):
            await page.mouse.move(random.randint(40, 900), random.randint(60, 600),
                                  steps=random.randint(4, 12))
            await asyncio.sleep(random.uniform(0.2, 0.9))
    except Exception:
        pass

async def scroll(page, ratio=None):
    try:
        height = await page.evaluate("document.body.scrollHeight")
        target = int(height * (ratio if ratio is not None else random.uniform(0.15, 0.8)))
        steps = random.randint(3, 8)
        for _ in range(steps):
            await page.mouse.wheel(0, int(target / steps) + random.randint(-20, 40))
            await asyncio.sleep(random.uniform(0.15, 0.6))
    except Exception:
        pass

async def internal_links(page, domain, limit=20):
    try:
        hrefs = await page.eval_on_selector_all("a[href]", "e=>e.map(x=>x.href)")
    except Exception:
        return []
    target = registrable(domain)
    out, seen = [], set()
    for h in hrefs:
        if not h.startswith("http") or registrable(h) != target:
            continue
        if any(x in h for x in ("#", "?", ".jpg", ".png", ".pdf", ".zip", ".svg")):
            continue
        if h in seen:
            continue
        seen.add(h)
        out.append(h)
        if len(out) >= limit:
            break
    return out
