from .paging import window,nav,SIZE
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pathlib import Path
from ..db import tx, get_db
from ..engine.planner import local_stamp
from ..security import require_auth

router = APIRouter(prefix="/events")
templates = Jinja2Templates(directory=str(Path(__file__).parent.parent / "templates"))

@router.get("", response_class=HTMLResponse)
def index(request: Request, _: str = Depends(require_auth)):
    w=window(request)
    with get_db() as c:
        rows = c.execute("SELECT * FROM events ORDER BY id DESC LIMIT :count OFFSET :offset",w).fetchall()
    return templates.TemplateResponse("events.html", {"request": request, "pager":nav(w,rows), "events": [dict(e,ts=local_stamp(e["ts"])) for e in rows[:SIZE]]})

@router.post("/clear")
def clear(_: str = Depends(require_auth)):
    with tx() as c:
        c.execute("DELETE FROM events")
    return RedirectResponse("/events", status_code=303)
