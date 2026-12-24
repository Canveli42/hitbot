from pathlib import Path

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from ..db import get_db, log, tx
from ..engine.planner import read
from ..engine.session import normalize_url
from .keywords import prepare_keywords
from ..security import require_auth

router = APIRouter(prefix="/sites")
templates = Jinja2Templates(directory=str(Path(__file__).parent.parent / "templates"))


@router.get("", response_class=HTMLResponse)
def index(request: Request, _: str = Depends(require_auth)):
    with get_db() as c:
        defaults = read(c)
        rows = c.execute(
            "SELECT s.*, COUNT(k.id) kc, COALESCE(SUM(k.active), 0) enabled_count "
            "FROM sites s LEFT JOIN keywords k ON k.site_id=s.id GROUP BY s.id ORDER BY s.id DESC"
        ).fetchall()
    return templates.TemplateResponse("sites.html", {"request": request, "defaults": defaults, "sites": rows})


@router.post("")
def create(
    domain: str = Form(""),
    queries: str = Form(""),
    notes: str = Form(""),
    country: str = Form(""),
    lang: str = Form(""),
    _: str = Depends(require_auth),
):
    try:
        host = normalize_url(domain.strip())
    except ValueError:
        return RedirectResponse("/sites?notice=invalid", status_code=303)
    with tx() as c:
        defaults = read(c)
        try:
            words, country, lang = prepare_keywords(queries.splitlines(), country, lang, defaults)
        except ValueError as error:
            return RedirectResponse(f"/sites?notice={error}", status_code=303)
        cur = c.execute(
            "INSERT INTO sites(domain, notes) VALUES (?,?) ON CONFLICT(domain) DO NOTHING",
            (host, notes.strip()),
        )
        if not cur.rowcount:
            return RedirectResponse("/sites?notice=duplicate", status_code=303)
        site_id = cur.lastrowid
        c.executemany(
            "INSERT INTO keywords(site_id, query, country, lang) VALUES (?,?,?,?)",
            ((site_id, word, country, lang) for word in words),
        )
    log("info", f"Site eklendi (#{site_id}, {len(words)} kelime)", "sites")
    return RedirectResponse("/sites", status_code=303)


@router.post("/{site_id}/toggle")
def toggle(site_id: int, _: str = Depends(require_auth)):
    with tx() as c:
        c.execute("UPDATE sites SET active = 1 - active WHERE id=?", (site_id,))
    return RedirectResponse("/sites", status_code=303)


@router.post("/{site_id}/delete")
def delete(site_id: int, _: str = Depends(require_auth)):
    with tx() as c:
        c.execute("DELETE FROM sites WHERE id=?", (site_id,))
    return RedirectResponse("/sites", status_code=303)


@router.get("/{site_id}", response_class=HTMLResponse)
def detail(request: Request, site_id: int, _: str = Depends(require_auth)):
    with get_db() as c:
        defaults = read(c)
        site = c.execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone()
        if not site:
            return RedirectResponse("/sites", status_code=303)
        kws = c.execute(
            """SELECT k.*, r.id AS run_id, r.found_rank, r.result
               FROM keywords k
               LEFT JOIN runs r ON r.id=(
                   SELECT MAX(x.id) FROM runs x WHERE x.keyword_id=k.id
               )
               WHERE k.site_id=? ORDER BY k.priority DESC, k.id DESC""",
            (site_id,),
        ).fetchall()
    return templates.TemplateResponse("site.html", {"request": request, "defaults": defaults, "site": site, "keywords": kws})
