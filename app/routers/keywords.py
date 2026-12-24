from math import isfinite
from re import fullmatch

from fastapi import APIRouter, Depends, Form
from fastapi.responses import RedirectResponse

from ..db import log, tx
from ..engine.planner import read
from ..security import require_auth

router = APIRouter(prefix="/keywords")


def prepare_keywords(lines, country, lang, defaults):
    country = (country.strip() or defaults["country"]).lower()
    lang = (lang.strip() or defaults["lang"]).lower()
    if not all(fullmatch("[a-z]{2}", value) for value in (country, lang)):
        raise ValueError("locale")
    queries = dict.fromkeys(" ".join(line.split()) for line in lines if line.strip())
    if not queries:
        raise ValueError("empty")
    return queries, country, lang


def _add(site_id: int, lines: list[str], country: str, lang: str, priority: str, cap: str = "0"):
    url = f"/sites/{site_id}"
    try:
        number = float(priority)
        cap_n = int(cap or 0)
    except ValueError:
        return RedirectResponse(url + "?notice=priority", 303)
    if not isfinite(number) or number <= 0 or cap_n < 0:
        return RedirectResponse(url + "?notice=priority", 303)
    with tx() as c:
        if not c.execute("SELECT 1 FROM sites WHERE id=?", (site_id,)).fetchone():
            return RedirectResponse("/sites", 303)
        defaults = read(c)
        try:
            queries, country, lang = prepare_keywords(lines, country, lang, defaults)
        except ValueError as error:
            return RedirectResponse(url + f"?notice={error}", 303)
        cur = c.executemany(
            "INSERT INTO keywords(site_id, query, country, lang, priority, daily_cap) "
            "VALUES (?,?,?,?,?,?) ON CONFLICT(site_id, query, country) DO NOTHING",
            ((site_id, q, country, lang, number, cap_n or None) for q in queries),
        )
        added = cur.rowcount
    if not added:
        return RedirectResponse(url + "?notice=duplicate", 303)
    log("info", f"{added} kelime eklendi (site {site_id})", "keywords")
    return RedirectResponse(url, 303)


@router.post("")
def create(
    site_id: int = Form(...),
    query: str = Form(""),
    country: str = Form(""),
    lang: str = Form(""),
    priority: str = Form("1"),
    daily_cap: str = Form("0"),
    _: str = Depends(require_auth),
):
    return _add(site_id, [query], country, lang, priority, daily_cap)


@router.post("/bulk")
def bulk(
    site_id: int = Form(...),
    queries: str = Form(""),
    country: str = Form(""),
    lang: str = Form(""),
    _: str = Depends(require_auth),
):
    return _add(site_id, queries.splitlines(), country, lang, "1")


@router.post("/{kw_id}/toggle")
def toggle(kw_id: int, _: str = Depends(require_auth)):
    with tx() as c:
        row = c.execute("SELECT site_id FROM keywords WHERE id=?", (kw_id,)).fetchone()
        c.execute("UPDATE keywords SET active = 1 - active WHERE id=?", (kw_id,))
    return RedirectResponse(f"/sites/{row['site_id']}" if row else "/sites", 303)


@router.post("/{kw_id}/delete")
def delete(kw_id: int, _: str = Depends(require_auth)):
    with tx() as c:
        row = c.execute("SELECT site_id FROM keywords WHERE id=?", (kw_id,)).fetchone()
        c.execute("DELETE FROM keywords WHERE id=?", (kw_id,))
    return RedirectResponse(f"/sites/{row['site_id']}" if row else "/sites", 303)
