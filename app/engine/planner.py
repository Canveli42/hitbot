from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from ..config import settings

TZ = ZoneInfo(settings.tz)
# Values are user-defined except booleans, clock hours and percentages.
NUMBERS = {
    'engine_enabled':(0,0,1), 'plan_hour':(6,0,23), 'quiet_start':(2,0,23),
    'quiet_end':(7,0,23), 'default_daily_cap':(1,1,None), 'max_concurrency':(1,1,None),
    'interval_s':(180,1,None), 'session_timeout_s':(45,1,None), 'manual_limit':(5,1,None),
    'block_assets':(1,0,1), 'mobile_ratio':(0,0,100), 'proxy_id':(0,0,None),
    'proxy_checks':(2,1,None), 'proxy_timeout_s':(15,1,None), 'login_hours':(24,1,None),
    'proxy_batch':(200,1,None), 'browse_enabled':(1,0,1), 'browse_pages':(3,1,None),
    'browse_wait_s':(2,0,None)
}
DEFAULTS = {key:v[0] for key,v in NUMBERS.items()} | {'country':'tr','lang':'tr'}

def now():
    return datetime.now(TZ)

def day_start():
    return now().replace(hour=0,minute=0,second=0,microsecond=0).astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')

def local_stamp(value):
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc).astimezone(TZ).strftime('%d.%m.%Y %H:%M:%S')

def read(c):
    vals = dict(DEFAULTS)
    for row in c.execute('SELECT key,value FROM settings'):
        key=row['key']
        if key in vals:
            vals[key]=int(row['value']) if key in NUMBERS else row['value']
    return vals

def build(c, date, cap):
    # Never reset today's counters when rebuilding the plan.
    c.execute("""INSERT INTO plans(run_date,site_id,keyword_id,daily_target)
         SELECT ?,k.site_id,k.id,? FROM keywords k JOIN sites s ON s.id=k.site_id
         WHERE s.active=1 AND k.active=1 AND trim(k.query)<>''
         ON CONFLICT(run_date,keyword_id) DO UPDATE SET daily_target=excluded.daily_target
         WHERE plans.daily_target<>excluded.daily_target""",(date,cap))
    return c.execute('SELECT changes()').fetchone()[0]

ACTIVE = """ FROM plans p JOIN keywords k ON k.id=p.keyword_id AND k.site_id=p.site_id
             JOIN sites s ON s.id=p.site_id WHERE s.active=1 AND k.active=1 AND trim(k.query)<>'' AND p.run_date=?"""

def total(c, date):
    rows=c.execute("SELECT max(p.daily_target,p.sent),p.sent"+ACTIVE,(date,))
    planned=sent=0
    for target,count in rows:
        planned+=target
        sent+=count
    return planned,sent

def quiet(h,vals):
    a,b=vals['quiet_start'],vals['quiet_end']
    return a<=h<b if a<=b else h>=a or h<b

def auto_due(t,vals):
    if not vals['engine_enabled'] or t.hour<vals['plan_hour'] or quiet(t.hour,vals):
        return 0
    minutes=[h for h in range(vals['plan_hour'],24) if not quiet(h,vals)]
    elapsed=minutes.index(t.hour)*60+t.minute
    return 1+elapsed*vals['default_daily_cap']//(len(minutes)*60)
