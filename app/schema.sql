PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS admin (id INTEGER PRIMARY KEY CHECK (id = 1), password_hash TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS auth_sessions (token TEXT PRIMARY KEY, created_at TEXT NOT NULL DEFAULT (datetime('now')), expires_at TEXT NOT NULL, ip TEXT, ua TEXT);
CREATE TABLE IF NOT EXISTS sites (id INTEGER PRIMARY KEY, domain TEXT NOT NULL UNIQUE, active INTEGER NOT NULL DEFAULT 1, notes TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS keywords (id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL REFERENCES sites(id) ON DELETE CASCADE, query TEXT NOT NULL, country TEXT NOT NULL DEFAULT 'tr', lang TEXT NOT NULL DEFAULT 'tr', priority REAL NOT NULL DEFAULT 1.0, active INTEGER NOT NULL DEFAULT 1, daily_cap INTEGER, UNIQUE (site_id, query, country));
CREATE INDEX IF NOT EXISTS idx_keywords_site ON keywords(site_id, active);
CREATE TABLE IF NOT EXISTS proxies (id INTEGER PRIMARY KEY, url TEXT NOT NULL UNIQUE, country TEXT, kind TEXT NOT NULL DEFAULT 'residential', health TEXT NOT NULL DEFAULT 'unknown', fail_count INTEGER NOT NULL DEFAULT 0, ok_count INTEGER NOT NULL DEFAULT 0, latency_ms INTEGER, last_checked TEXT, cooldown_until TEXT, active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE INDEX IF NOT EXISTS idx_proxies_pick ON proxies(active, health, cooldown_until);
CREATE TABLE IF NOT EXISTS profiles (id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL REFERENCES sites(id) ON DELETE CASCADE, label TEXT, cookie_jar TEXT NOT NULL DEFAULT '[]', fingerprint TEXT NOT NULL DEFAULT '{}', visits INTEGER NOT NULL DEFAULT 0, last_seen TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE INDEX IF NOT EXISTS idx_profiles_site ON profiles(site_id, last_seen);
CREATE TABLE IF NOT EXISTS position_history (id INTEGER PRIMARY KEY, keyword_id INTEGER NOT NULL REFERENCES keywords(id) ON DELETE CASCADE, date TEXT NOT NULL, position REAL, impressions INTEGER NOT NULL DEFAULT 0, clicks INTEGER NOT NULL DEFAULT 0, ctr REAL NOT NULL DEFAULT 0, UNIQUE (keyword_id, date));
CREATE TABLE IF NOT EXISTS ctr_curve (bucket INTEGER PRIMARY KEY, ctr REAL NOT NULL, samples INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL DEFAULT 'default', updated_at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS plans (id INTEGER PRIMARY KEY, run_date TEXT NOT NULL, site_id INTEGER NOT NULL REFERENCES sites(id) ON DELETE CASCADE, keyword_id INTEGER NOT NULL REFERENCES keywords(id) ON DELETE CASCADE, position REAL, impressions INTEGER NOT NULL DEFAULT 0, actual_ctr REAL, target_ctr REAL, daily_target INTEGER NOT NULL DEFAULT 0, sent INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL DEFAULT (datetime('now')), UNIQUE (run_date, keyword_id));
CREATE INDEX IF NOT EXISTS idx_plans_date ON plans(run_date, site_id);
CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY, plan_id INTEGER REFERENCES plans(id) ON DELETE SET NULL, profile_id INTEGER REFERENCES profiles(id) ON DELETE SET NULL, keyword_id INTEGER REFERENCES keywords(id) ON DELETE SET NULL, proxy_id INTEGER REFERENCES proxies(id) ON DELETE SET NULL, started_at TEXT NOT NULL DEFAULT (datetime('now')), ended_at TEXT, pages INTEGER NOT NULL DEFAULT 0, dwell_s REAL NOT NULL DEFAULT 0, bounced INTEGER NOT NULL DEFAULT 0, captcha INTEGER NOT NULL DEFAULT 0, found_rank INTEGER, result_url TEXT, result TEXT);
CREATE INDEX IF NOT EXISTS idx_runs_started ON runs(started_at DESC);
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, ts TEXT NOT NULL DEFAULT (datetime('now')), level TEXT NOT NULL DEFAULT 'info', scope TEXT, message TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts DESC);
CREATE INDEX IF NOT EXISTS idx_runs_keyword ON runs(keyword_id,id);
CREATE TABLE IF NOT EXISTS run_pages (
  run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  step INTEGER NOT NULL, path TEXT NOT NULL, PRIMARY KEY(run_id,step)
);
