from __future__ import annotations
import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

def _s(k, d=""): return os.environ.get(k, d).strip()
def _i(k, d):
    try: return int(_s(k, str(d)))
    except ValueError: return d
def _f(k, d):
    try: return float(_s(k, str(d)))
    except ValueError: return d
def _b(k, d): return _s(k, "1" if d else "0").lower() in {"1","true","yes","on"}
def _l(k): return tuple(p.strip() for p in _s(k).split(",") if p.strip())

@dataclass(frozen=True)
class Settings:
    host: str = _s("HB_HOST", "127.0.0.1")
    port: int = _i("HB_PORT", 8080)
    secret: str = _s("HB_SECRET")
    admin_username: str = _s("HB_ADMIN_USERNAME", "admin")
    public_origin: str = _s("HB_PUBLIC_ORIGIN").rstrip("/")
    allowed_origins: tuple[str, ...] = (
        (public_origin,) if public_origin else ("http://localhost:8080", "http://127.0.0.1:8080")
    )
    admin_password: str = _s("HB_ADMIN_PASSWORD")
    ip_allowlist: tuple = _l("HB_IP_ALLOWLIST")
    trust_proxy: bool = _b("HB_TRUST_PROXY", False)
    secure_cookies: bool = _b("HB_SECURE_COOKIES", False)
    db_path: Path = Path(_s("HB_DB_PATH", str(BASE_DIR / "data" / "hitbot.db")))
    data_dir: Path = Path(_s("HB_DATA_DIR", str(BASE_DIR / "data")))
    tz: str = _s("HB_TZ", "Europe/Istanbul")
    def ensure_dirs(self):
        for p in (self.data_dir, self.data_dir / "profiles", self.data_dir / "screenshots", self.db_path.parent):
            p.mkdir(parents=True, exist_ok=True)

settings = Settings()
