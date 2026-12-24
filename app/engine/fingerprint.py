from __future__ import annotations
import random

GEO = {"tr": ("Europe/Istanbul", "tr-TR", "tr"), "de": ("Europe/Berlin", "de-DE", "de"),
       "nl": ("Europe/Amsterdam", "nl-NL", "nl"), "us": ("America/New_York", "en-US", "en"),
       "gb": ("Europe/London", "en-GB", "en"), "fr": ("Europe/Paris", "fr-FR", "fr")}
DESKTOP = [("Win32", "Windows NT 10.0; Win64; x64"), ("MacIntel", "Macintosh; Intel Mac OS X 10_15_7"),
           ("Linux x86_64", "X11; Linux x86_64")]
MOBILE = [("Linux armv8l", "Linux; Android 13; SM-A536B"), ("Linux armv8l", "Linux; Android 14; Pixel 8"),
          ("iPhone", "iPhone; CPU iPhone OS 17_4 like Mac OS X")]
CHROME = ["126.0.0.0", "127.0.0.0", "128.0.0.0", "129.0.0.0", "130.0.0.0"]
VIEWPORTS = [(1920, 1080), (1600, 900), (1536, 864), (1440, 900), (1366, 768)]

def build(country, mobile_ratio=45):
    tz, locale, lang = GEO.get((country or "tr").lower(), GEO["tr"])
    mobile = random.randrange(100) < mobile_ratio
    ver = random.choice(CHROME)
    if mobile:
        platform, frag = random.choice(MOBILE)
        ua = f"Mozilla/5.0 ({frag}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{ver} Mobile Safari/537.36"
        w, h = random.choice([(390, 844), (412, 915), (360, 800)])
        scale, cores, mem = random.choice([2.625, 2.75, 3.0]), random.choice([4, 6, 8]), random.choice([3, 4, 6])
    else:
        platform, frag = random.choice(DESKTOP)
        ua = f"Mozilla/5.0 ({frag}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{ver} Safari/537.36"
        w, h = random.choice(VIEWPORTS)
        scale, cores, mem = 1.0, random.choice([4, 8, 12, 16]), random.choice([4, 8, 16])
    return {"ua": ua, "viewport": {"width": w, "height": h}, "locale": locale, "lang": lang,
            "timezone": tz, "platform": platform, "is_mobile": mobile, "has_touch": mobile,
            "scale": scale, "cores": cores, "memory": mem}

STEALTH = """
Object.defineProperty(navigator,'webdriver',{get:()=>undefined});
Object.defineProperty(navigator,'platform',{get:()=>'%s'});
Object.defineProperty(navigator,'hardwareConcurrency',{get:()=>%d});
Object.defineProperty(navigator,'deviceMemory',{get:()=>%d});
Object.defineProperty(navigator,'languages',{get:()=>['%s','en']});
window.chrome = window.chrome || {runtime:{}};
const _c=HTMLCanvasElement.prototype.toDataURL;
HTMLCanvasElement.prototype.toDataURL=function(){const x=this.getContext('2d');
if(x){x.fillStyle='rgba(0,0,0,0.01)';x.fillRect(0,0,1,1);} return _c.apply(this,arguments);};
"""

def stealth_script(fp):
    return STEALTH % (fp["platform"], fp["cores"], fp["memory"], fp["lang"])
