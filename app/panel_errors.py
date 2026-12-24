"""Safe diagnostics for panel requests, authentication and database failures."""
from __future__ import annotations

import ipaddress
import logging
from pathlib import Path
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from .config import settings

APP_DIR = Path(__file__).resolve().parent
LOGGER = logging.getLogger("uvicorn.error")
AUTH_ROUTES = {"/login", "/logout", "/settings/password"}
# Exception messages, SQL, headers and user input must not enter the log.
SQLITE_ERRORS = {
    "database is locked": "Veritabanı kilitli",
    "database table is locked": "Tablo kilitli",
    "readonly database": "Veritabanı salt okunur",
    "unable to open database file": "Veritabanı dosyası açılamadı",
    "disk i/o error": "Disk okuma veya yazma hatası",
    "database or disk is full": "Veritabanı veya disk dolu",
    "database disk image is malformed": "Veritabanı yapısı bozuk",
    "no such table": "Tablo bulunamadı",
    "no such column": "Sütun bulunamadı",
    "no column named": "Sütun bulunamadı",
    "cannot rollback": "Geri alınabilecek işlem yok",
    "unique constraint failed": "Benzersiz kayıt kısıtı ihlal edildi",
    "foreign key constraint failed": "İlişkili kayıt kısıtı ihlal edildi",
    "not null constraint failed": "Zorunlu alan boş",
    "syntax error": "SQL sözdizimi hatası",
}


def _details(exc):
    parts = [type(exc).__name__]
    if isinstance(exc, sqlite3.Error):
        text = str(exc).lower()
        reason = next((label for key, label in SQLITE_ERRORS.items() if key in text), None)
        if reason:
            parts.append(reason)
        code = getattr(exc, "sqlite_errorcode", None)
        if isinstance(code, int):
            parts.append(f"SQLite {code}")
    elif isinstance(exc, KeyError) and exc.args == ("login_hours",):
        parts.append("Oturum süresi ayarı eksik (login_hours)")
    elif isinstance(exc, OSError) and isinstance(exc.errno, int):
        parts.append(f"İşletim sistemi hata kodu {exc.errno}")

    locations = []
    tb = exc.__traceback__
    while tb:
        code = tb.tb_frame.f_code
        file = Path(code.co_filename)
        if file.is_relative_to(APP_DIR):
            path = file.relative_to(APP_DIR)
            if path.parts[0] != "engine" and path.name != "panel_errors.py":
                locations.append(f"{path}:{tb.tb_lineno} ({code.co_name})")
        tb = tb.tb_next
    if locations:
        parts.append(" → ".join(locations[-3:]))
    return parts


def record(scope, reason, *, request=None, status=None, exc=None, address=None):
    """Best effort only. Never recurse through the application's database logger."""
    try:
        parts = [datetime.now(ZoneInfo(settings.tz)).strftime("%H:%M:%S %z"), reason]
        if request is not None:
            # Matched route templates contain no query, submitted values or IDs.
            path = getattr(request.scope.get("route"), "path", None)
            if not path and request.url.path in AUTH_ROUTES:
                path = request.url.path
            method = request.method if request.method in {"GET", "POST", "HEAD"} else "HTTP"
            parts.append(f"{method} {path or 'panel'}")
            if path in AUTH_ROUTES:
                scope = "auth"
        if status:
            parts.append(f"HTTP {status}")
        if address and "%" not in address:
            try:
                parts.append(f"IP {ipaddress.ip_address(address)}")
            except ValueError:
                pass
        if exc is not None:
            # SQLite may raise a second error while rolling back a failed BEGIN.
            if isinstance(exc, sqlite3.Error):
                scope = "database"
                if isinstance(exc.__context__, sqlite3.Error):
                    parts.extend(_details(exc.__context__))
                    parts.append("Ardından")
            parts.extend(_details(exc))
        message = " · ".join(parts)[:1000]
        level = "error" if exc is not None or (status or 0) >= 500 else "warn"
        try:
            # Never create a missing DB, retry a locked DB, or wait on a failed transaction.
            uri = settings.db_path.absolute().as_uri() + "?mode=rw"
            c = sqlite3.connect(uri, uri=True, timeout=0, isolation_level=None)
            try:
                c.execute("INSERT INTO events(level,scope,message) VALUES(?,?,?)",
                          (level, scope, message))
            finally:
                c.close()
        except (OSError, sqlite3.Error) as failure:
            LOGGER.error("Panel kaydı yazılamadı [%s] %s · %s",
                         scope, message, " · ".join(_details(failure)))
        else:
            if level == "error":
                LOGGER.error("[%s] %s", scope, message)
    except Exception:
        LOGGER.error("Panel hata kaydı oluşturulamadı")


async def panel_errors(request, call_next):
    if request.scope.get("path", "").startswith(("/engine/", "/runs/", "/proxies/")):
        return await call_next(request)
    try:
        response = await call_next(request)
    except Exception as exc:
        record("panel", "İstek işlenemedi", request=request, status=500, exc=exc)
        raise
    status = response.status_code
    if status in (400, 422) or status >= 500:
        reason = "İstek doğrulanamadı" if status < 500 else "Sunucu hatası"
        record("panel", reason, request=request, status=status)
    return response
