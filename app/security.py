from __future__ import annotations
import hashlib, hmac, os, secrets
from datetime import datetime, timedelta, timezone
from fastapi import Cookie, HTTPException, Request, status
from .config import settings
from .db import get_db, tx

COOKIE_NAME = "hb_session"
_N, _R, _P, _D = 2**14, 8, 1, 32


def hash_password(p):
    s = os.urandom(16)
    return f"scrypt${_N}${_R}${_P}${s.hex()}${hashlib.scrypt(p.encode(), salt=s, n=_N, r=_R, p=_P, dklen=_D).hex()}"


def verify_password(p, stored):
    try: algo, n, r, pp, sh, hh = stored.split("$")
    except ValueError: return False
    if algo != "scrypt": return False
    dk = hashlib.scrypt(p.encode(), salt=bytes.fromhex(sh), n=int(n), r=int(r), p=int(pp), dklen=len(hh)//2)
    return hmac.compare_digest(dk.hex(), hh)


def set_admin_password(p):
    with tx() as c:
        c.execute("INSERT INTO admin(id,password_hash) VALUES (1,?) ON CONFLICT(id) DO UPDATE SET password_hash=excluded.password_hash", (hash_password(p),))


def verify_admin_password(p):
    with get_db() as c:
        r = c.execute("SELECT password_hash FROM admin WHERE id=1").fetchone()
    return bool(r) and verify_password(p, r["password_hash"])


def ensure_admin():
    with get_db() as c:
        if c.execute("SELECT 1 FROM admin WHERE id=1").fetchone(): return None
    if settings.admin_password:
        set_admin_password(settings.admin_password); return None
    raise RuntimeError("Yönetici hesabı tanımlanmadı")


def client_ip(r: Request):
    if settings.trust_proxy:
        f = r.headers.get("x-forwarded-for")
        if f: return f.split(",")[0].strip()
    return r.client.host if r.client else ""


def _expired(stamp):
    try:
        return datetime.fromisoformat(stamp) < datetime.now(timezone.utc)
    except ValueError:
        return True


def create_auth_session(ip, ua, ttl):
    t = secrets.token_urlsafe(32)
    exp = (datetime.now(timezone.utc) + timedelta(hours=ttl)).isoformat()
    with tx() as c:
        c.execute("DELETE FROM auth_sessions WHERE datetime(expires_at) < datetime('now')")
        c.execute("INSERT INTO auth_sessions(token,expires_at,ip,ua) VALUES (?,?,?,?)", (t, exp, ip, ua[:300]))
    return t


def revoke_auth_session(t):
    with tx() as c: c.execute("DELETE FROM auth_sessions WHERE token=?", (t,))


def require_auth(request: Request, token: str | None = Cookie(default=None, alias=COOKIE_NAME)) -> str:
    if not token:
        raise HTTPException(status_code=status.HTTP_303_SEE_OTHER, headers={"Location": "/login"})
    with get_db() as c:
        r = c.execute("SELECT expires_at FROM auth_sessions WHERE token=?", (token,)).fetchone()
    if not r or _expired(r["expires_at"]):
        if r:
            with tx() as c:
                c.execute("DELETE FROM auth_sessions WHERE token=?", (token,))
        raise HTTPException(status_code=status.HTTP_303_SEE_OTHER, headers={"Location": "/login"})
    return token
