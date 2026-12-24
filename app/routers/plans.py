from .paging import window,nav,SIZE
from pathlib import Path
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from ..db import get_db
from ..security import require_auth
from ..engine import planner
router = APIRouter(prefix="/plans")
templates = Jinja2Templates(directory=str(Path(__file__).parent.parent / "templates"))

@router.get("", response_class=HTMLResponse)
def index(request: Request, _: str = Depends(require_auth)):
    today=planner.now().date().isoformat()
    w=window(request)
    with get_db() as c:
        rows = c.execute("""SELECT p.*, k.query, k.priority, k.country, s.domain FROM plans p
             JOIN keywords k ON k.id=p.keyword_id JOIN sites s ON s.id=p.site_id
             WHERE k.active=1 AND s.active=1 ORDER BY p.run_date DESC,k.priority DESC,p.id LIMIT :count OFFSET :offset""",w).fetchall()
        total,sent=planner.total(c,today)
    return templates.TemplateResponse("plans.html",dict(request=request,plans=rows[:SIZE],pager=nav(w,rows),total=total,sent=sent,today=today))
