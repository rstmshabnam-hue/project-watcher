#!/usr/bin/env python3
"""Project watcher (rebuilt 22 Dec 2026).

Every 30 minutes: read the newest ads on Ponisha, Karlancer and Parscoders, drop only what can't be
delivered, let Claude judge the rest, and
  1) keep every accepted ad in seen.json under "__inbox"  (Claude reads it every hour and writes the proposals)
  2) send only failure alerts to Telegram; the ads themselves stay out of it (Shabnam, 23 Dec 2026: she had muted
     the chat because of them and missed important news). Set ANNOUNCE_ADS = True to bring them back.
Rules in plain words: RULES.md
"""
import json, os, re, sys, time, html, math, urllib.request, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(HERE, "seen.json")
CONFIG_FILE = os.path.join(HERE, "config.json")
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
ANNOUNCE_ADS = False  # new ads to Telegram
INBOX_DAYS = 4      # how long an ad stays in "__inbox"
MAX_AI = 45         # Claude calls per run; the rest wait for the next run
FIT_MIN = 5         # below this (0-10) the ad is dropped

# ---------------- hard exclusions: only work that can't be delivered, or must not be ----------------
# checked anywhere in the ad
EXCLUDE_ANYWHERE = [
    "ثبت سایت در", "ثبت در سایت های", "ثبت آگهی", "ثبت کسب و کار", "ثبت نظر", "ثبت لوکیشن",
    "فریلنسر انتخاب شد", "مجری انتخاب شد", "پیشنهاد ثبت نکنید", "پیشنهاد ندهید", "پیشنهاد نفرستید",
    "پیشنهاد ارسال نکنید", "انجام دهنده انتخاب شد", "به توافق رسیدیم", "پروژه واگذار شد",
]
# checked as whole words in the title
EXCLUDE_TITLE = [
    # video, 3D, voice, photo
    "تدوین ویدیو", "تدوین ویدئو", "تدوین ریلز", "تدوین حرفه ای", "موشن", "موشن گرافی", "موشن گرافیک", "انیمیشن", "انیمیت",
    "سه بعدی", "3d", "رندر", "رندرینگ", "بلندر", "مایا", "گوینده", "گویندگی", "نریشن", "دوبله", "صداگذاری", "عکاسی",
    "فیلمبرداری", "فیلم", "زیرنویس", "ادیت", "ساخت ویدیو", "ساخت ویدئو", "تیزر", "کلیپ", "ویدئو", "ویدیو", "ویدئوی", "ویدیوی",
    "ویدئوهای", "ویدیوهای",
    # engineering, architecture, hardware
    "کتیا", "catia", "solidworks", "سالیدورک", "انسیس", "ansys", "ltspice", "متره", "معماری ساختمان", "معمار", "پلان",
    "نقشه کشی", "ماکت", "revit", "رویت", "اتوکد", "autocad", "طراحی نما", "طراحی قطعه", "تابلو برق", "مدار", "الکترونیک", "ژئوتکنیک",
    # graphic design only
    "لوگو", "لوگوی", "لیبل", "طراحی جعبه", "طراحی بسته بندی", "کارت ویزیت", "سربرگ", "ایلوستریتور", "illustrator",
    # mobile, games, hiring, commission sales
    "اندروید", "android", "ios", "flutter", "فلاتر", "اپ موبایل", "اپلیکیشن موبایل", "بازی موبایل", "یونیتی", "unity", "ماینکرفت",
    "استخدام", "تمام وقت", "حضوری", "ویزیتور", "بازاریاب", "پورسانتی", "پورسانت", "کال سنتر",
    # page admin
    "ادمین اینستاگرام", "ادمین پیج", "ادمین کانال", "ادمین تلگرام", "ادمین گروه",
    # not allowed / risky
    "هک", "هکر", "بازیابی حساب", "بازیابی اکانت", "خریدار جیمیل", "ممبر", "عضو گیر", "عضوگیر", "سکه جمع کن",
    "ربات ترید", "معامله گر", "معاملاتی", "متاتریدر", "اندیکاتور", "صرافی",
    # sitting an exam / doing the homework for someone
    "امتحان", "آزمون آنلاین", "حل تمرین", "تکلیف", "تکالیف", "پایان ترم", "میان ترم", "کوییز",
]
# translation jobs: never (Shabnam, 23 Dec 2026). A title that also names a technical product goes on to Claude.
TRANSLATION = ("ترجمه", "مترجم", "translation", "translate", "translator")
TRANSLATION_TECH = ("سایت", "وبسایت", "افزونه", "پلاگین", "قالب", "وردپرس", "ربات", "بات", "پنل", "سامانه", "نرم افزار",
                    "اتوماسیون", "برنامه نویسی", "plugin", "wordpress", "bot", "api")


def to_int(v):
    try:
        return int(float(str(v).replace(",", "").strip() or 0))
    except Exception:
        return 0


def norm(s):
    s = (s or "").lower().replace("ي", "ی").replace("ك", "ک").replace("‌", " ")
    return " " + re.sub(r"[\s\-_،,.:؛()\[\]/]+", " ", s) + " "


STOP = set("و در به از با برای که را این یک می ها های تا یا هم بر سایت پروژه نیاز داریم دارم انجام لطفا میخواهیم میخوام".split())


def stem(w):
    for suf in ("های", "ها", "ی"):
        if len(w) > len(suf) + 2 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def words(s):
    return {stem(w) for w in norm(s).split() if len(w) > 1 and w not in STOP}


def sim(a, b, jac=False):
    if not a or not b:
        return 0.0
    return len(a & b) / (len(a | b) if jac else min(len(a), len(b)))


def is_repeat(p, sent_map, days=21):
    """Same ad re-posted, or the same ad on both sites: very similar title, or similar title + similar description."""
    cutoff = time.time() - days * 86400
    tw, dw = words(p["title"]), words(p["description"][:400])
    for v in sent_map.values():
        if v.get("t", 0) < cutoff:
            continue
        if v.get("url") == p["url"]:
            return True
        ts = sim(tw, words(v.get("title", "")), jac=True)
        ds = sim(dw, set(v.get("d", "").split())) if v.get("d") else 0
        if (ts >= 0.8 and len(tw) >= 2) or (ts >= 0.4 and ds >= 0.6) or (ds >= 0.85 and len(dw) >= 10):
            return True
    return False


def has_word(text, w):
    return (" " + norm(w).strip() + " ") in text


def excluded(p):
    title = norm(p["title"])
    full = norm(p["title"] + " " + p["description"])
    for w in EXCLUDE_ANYWHERE:
        if norm(w).strip() in full:
            return w
    for w in EXCLUDE_TITLE:
        if has_word(title, w):
            return w
    if any(has_word(title, w) for w in TRANSLATION) and not any(has_word(title, w) for w in TRANSLATION_TECH):
        return "ترجمه"
    return ""


# ---------------- http ----------------
def get(url, as_json=False, timeout=25, tries=3):
    host = urllib.parse.urlsplit(url)
    headers = {"User-Agent": UA, "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
               "Accept": "application/json, text/plain, */*" if as_json else "text/html,*/*",
               "Referer": f"{host.scheme}://{host.netloc}/search"}
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read().decode("utf-8", "replace")
            return json.loads(body) if as_json else body
        except Exception as ex:
            last = ex
            if hasattr(ex, "read"):
                try:
                    print("http error body:", url, ex.read()[:300])
                except Exception:
                    pass
            time.sleep(5 * (i + 1))
    raise last


def post_json(url, payload, headers=None, timeout=60):
    data = json.dumps(payload).encode()
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


# ---------------- sources ----------------
def fetch_ponisha(pages=3):
    out = []
    for page in range(1, pages + 1):
        page_html = get(f"https://ponisha.ir/search/projects?page={page}")
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page_html, re.S)
        if not m:
            raise RuntimeError("ponisha: __NEXT_DATA__ not found")
        queries = json.loads(m.group(1))["props"]["pageProps"]["dehydratedState"]["queries"]
        q = next(x for x in queries if x["queryKey"][0] == "search")
        for p in q["state"]["data"]["data"]:
            out.append({
                "site": "پونیشا", "key": "ponisha:" + str(p["id"]), "title": p.get("title", ""),
                "description": p.get("description", ""), "skills": [s.get("title", "") for s in p.get("skills") or []],
                "budget_min": to_int(p.get("amount_min")), "budget_max": to_int(p.get("amount_max")),
                "days": None, "bids": p.get("project_bids_count"), "posted": to_int(p.get("approved_at")) // 1000,
                "url": f"https://ponisha.ir/project/{p['id']}/" + urllib.parse.quote(p.get("slug", "")),
            })
    return out


def fetch_karlancer(pages=3):
    out = []
    for page in range(1, pages + 1):
        j = get(f"https://www.karlancer.com/api/publics/category-page?order=newest&page={page}", as_json=True)
        for p in j["data"]["projects"]["data"]:
            if p.get("is_expired") or p.get("is_onsite") or p.get("is_fulltime"):
                continue
            out.append({
                "site": "کارلنسر", "key": "karlancer:" + str(p["id"]), "title": p.get("title", ""),
                "description": p.get("description", ""), "skills": [s.get("name", "") for s in p.get("skills") or []],
                "budget_min": to_int(p.get("min_budget")), "budget_max": to_int(p.get("max_budget")),
                "days": p.get("job_duration"), "bids": None, "posted": 0, "cost": to_int(p.get("token")),
                "low_hire": bool(p.get("low_hire")), "client_reviews": to_int(p.get("rate_num")),
                "url": "https://www.karlancer.com/projects/" + urllib.parse.quote(p.get("url", "")),
            })
    return out


def fetch_parscoders():
    page = get("https://parscoders.com/project")
    parts = re.split(r'<div[^>]*id="project_(\d+)_row"', page)
    if len(parts) < 3:
        raise RuntimeError("parscoders: project rows not found")
    text = lambda h: re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", h or ""))).strip()
    fa = str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")
    out = []
    for pid, row in zip(parts[1::2], parts[2::2]):
        t = re.search(r'<a[^>]*project--link[^>]*>(.*?)</a>', row, re.S)
        if not t:
            continue
        d = re.search(r'project-text[^>]*>(.*?)</div>', row, re.S)
        plain = text(row).translate(fa)
        b = re.search(r"حداکثر بودجه:\s*([\d,]+)", plain)
        n = re.search(r"با\s+(\d+)\s+پیشنهاد", plain)
        skills = [text(x) for x in re.findall(r'<a[^>]*btn-outline-secondary[^>]*>(.*?)</a>', row, re.S)]
        out.append({
            "site": "پارس‌کدرز", "key": "parscoders:" + pid, "title": text(t.group(1)),
            "description": text(d.group(1)) if d else "", "skills": list(dict.fromkeys(x for x in skills if x)),
            "budget_min": 0, "budget_max": to_int(b.group(1)) if b else 0,
            "days": None, "bids": to_int(n.group(1)) if n else 0, "posted": 0,
            "url": f"https://parscoders.com/project/{pid}",
        })
    return out


# ---------------- Claude: is it deliverable, what kind, how many hours ----------------
PROMPT = """تو آگهی‌های فریلنسری رو برای شبنم غربال می‌کنی. هدف فعلی: گرفتن اولین نظرها و ستاره‌ها. قیمت کم یا زیاد هیچ‌وقت دلیل رد یا کم کردن امتیاز نیست.

کارهایی که تحویل میده:
- ربات (تلگرام، بله، روبیکا، واتساپ)، اتوماسیون، n8n، اتصال API، اسکرپ، پنل، داشبورد، سامانه‌ی تحت وب، CRM/ERP، Power BI
- اکسل، گوگل شیت، ماکرو و VBA، پاک‌سازی و پردازش داده، گزارش‌گیری
- سایت و لندینگ (وردپرس، ووکامرس، Next.js)، رفع خطا، سرعت سایت، سئوی فنی، ورود انبوه محصول، UI/UX وب
- پژوهشی: تحلیل آماری، SPSS، پرسشنامه، جستجوی منابع، کمک به مرور ادبیات، ویراستاری، فرمت‌بندی، ارائه، آموزش تخصصی، کدنویسی پژوهشی، اپلای
- متن و کسب‌وکار: ویراستاری انگلیسی/فارسی، تحقیق بازار، پروفایل شرکت در سایت‌های خارجی، لیست مشتری B2B، بیزینس پلن، KPI و سیستم‌سازی، سناریو و محتوای متنی

ok=false فقط برای این‌ها:
- هر آگهی‌ای که کار اصلیش ترجمه‌ی متنه (سند، مقاله، کتاب، زیرنویس، از هر زبانی به هر زبانی، با هر قیمتی). سایت یا ربات یا پنل چندزبانه ترجمه حساب نمی‌شه.
- چیزی بیرون از کارهای بالا، کار حضوری، استخدام، پورسانتی، اپ موبایل، ویدیو، سه‌بعدی، نقشه، گرافیک خالص، مدیریت روزانه‌ی پیج
- انجام کامل کار نمره‌دار به جای دانشجو (امتحان، تمرین، نوشتن کل پایان‌نامه/مقاله/پروژه‌ی درسی)، داده‌سازی، دور زدن تشخیص سرقت ادبی. دانشجو بودن کارفرما به‌تنهایی دلیل رد نیست.
- غیرقانونی یا خلاف قوانین: هک، ساخت یا خرید اکانت، ممبر و نظر جعلی، پیام انبوه، ربات ترید، فروش کانفیگ یا CP، تأیید هویت بدون مدرک
- سرویس گوگل برای کسب‌وکار ایرانی، تضمین رتبه یا فروش، سئوی بلندمدت، کار رایگان
- آگهی‌ای که اصلاً معلوم نیست خروجیش چیه، یا مجری انتخاب شده
کلمه‌ی منفی به‌تنهایی دلیل رد نیست؛ معنی آگهی رو بسنج.

خروجی فقط JSON:
{"ok": true/false, "fit": تناسب با کارهای بالا ۰ تا ۱۰, "clear": وضوح شرح و خروجی ۰ تا ۱۰, "hours": ساعت واقعی کار شامل هماهنگی و تست و اصلاح, "core": true اگر ربات/اتوماسیون/پنل/داشبورد/داده یا سایت است، وگرنه false, "why": "حداکثر ۱۰ کلمه‌ی فارسی"}"""


def assess(p, cfg):
    """One small Claude call. None = no answer (the ad still goes to the inbox, marked unscored)."""
    key = cfg.get("ANTHROPIC_API_KEY")
    if not key:
        return None
    ad = (f"سایت: {p['site']}\nعنوان: {p['title']}\nبودجه: {p['budget_min']:,} تا {p['budget_max']:,} تومان\n"
          f"مهارت‌ها: {'، '.join(p['skills'])}\nشرح:\n{p['description'][:2500]}")
    r = post_json("https://api.anthropic.com/v1/messages", {
        "model": cfg.get("MODEL", "claude-sonnet-5-5"), "max_tokens": 900, "system": PROMPT,
        "messages": [{"role": "user", "content": ad}],
    }, headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
    m = re.search(r"\{.*\}", "".join(b.get("text", "") for b in r.get("content", [])), re.S)
    if not m:
        raise RuntimeError(f"no JSON in answer (stop={r.get('stop_reason')}, types={[b.get('type') for b in r.get('content', [])]})")
    d = json.loads(m.group(0), strict=False)
    return {"ok": bool(d.get("ok", True)), "fit": to_int(d.get("fit")), "clear": to_int(d.get("clear")),
            "hours": max(1, to_int(d.get("hours"))), "core": bool(d.get("core")), "why": str(d.get("why", ""))[:120]}


# ---------------- priority, price, days (agreed with GPT, 22 Dec 2026; 7-day test) ----------------
#            fit fresh rivals clear hours client token
W_OTHER = (25, 25, 20, 20, 10, 0, 0)
W_KARL = (25, 15, 10, 10, 5, 25, 10)
RIVALS = {"پونیشا": (10, 80), "پارس‌کدرز": (5, 40)}   # (full points up to, zero points from)


def ramp(v, best, worst):
    return max(0.0, min(1.0, (worst - v) / (worst - best)))


def priority(p, d):
    age = (time.time() - p["posted"]) / 3600 if p.get("posted") else 0.5
    lo, hi = RIVALS.get(p["site"], (10, 80))
    client = 0.0 if p.get("low_hire") else (1.0 if p.get("client_reviews") else 0.5)
    parts = (d["fit"] / 10, ramp(age, 1, 48), 0.5 if p["bids"] is None else ramp(p["bids"], lo, hi),
             d["clear"] / 10, ramp(d["hours"], 4, 60), client, ramp(p.get("cost") or 0, 1, 10))
    return round(sum(w * x for w, x in zip(W_KARL if p["key"].startswith("karlancer") else W_OTHER, parts)))


def tag(d):
    return "QUICK" if d["hours"] <= 4 else ("CORE" if d["core"] else "TEST")


def price(p, quick):
    """Client's floor + 25% of the range; quick-review jobs at the floor. Parscoders only shows a maximum."""
    lo, hi = p["budget_min"], p["budget_max"]
    if not hi:
        return 0
    if not lo:
        v = hi * (0.5 if quick else 0.7)
    else:
        v = lo if quick else lo + 0.25 * (hi - lo)
    # round prices only (Shabnam, 25 Dec 2026): 100K steps under 2M, 500K up to 10M, 1M above
    step = 100_000 if v < 2_000_000 else (500_000 if v <= 10_000_000 else 1_000_000)
    return int(min(hi, max(lo, math.ceil(v / step) * step)))


def min_days(hours):
    return max(1, math.ceil(hours * 1.3 / 6))


# ---------------- telegram ----------------
def tg_send(cfg, text):
    url = f"https://api.telegram.org/bot{cfg['TELEGRAM_TOKEN']}/sendMessage"
    try:
        post_json(url, {"chat_id": cfg["TELEGRAM_CHAT_ID"], "text": text[:4000],
                        "parse_mode": "HTML", "disable_web_page_preview": True})
    except Exception as ex:
        # fall back to plain text if Telegram rejects the formatting
        print("telegram html failed, sending plain:", ex)
        plain = re.sub(r"<[^>]+>", "", text)
        post_json(url, {"chat_id": cfg["TELEGRAM_CHAT_ID"], "text": html.unescape(plain)[:4000],
                        "disable_web_page_preview": True})


def quiet_now():
    """Telegram stays silent 00:00-09:00 Istanbul; the inbox is always updated at once."""
    return 0 <= time.gmtime(time.time() + 3 * 3600).tm_hour < 9


def announce(cfg, seen):
    """Send everything not yet announced, in as few messages as possible."""
    if not ANNOUNCE_ADS:
        seen["__unsent"] = []
        return
    todo = seen.get("__unsent") or []
    if not todo or quiet_now() or not cfg.get("TELEGRAM_TOKEN"):
        return
    icon = {"QUICK": "⚡️", "CORE": "⭐️", "TEST": "🧪"}
    blocks = []
    for it in sorted(todo, key=lambda x: -(x["score"] or 0)):
        bids = f" | {it['bids']} پیشنهاد" if it["bids"] is not None else ""
        bud = f"{it['bmin']:,} تا {it['bmax']:,}" if it["bmax"] else "بودجه نامشخص"
        blocks.append(f"{icon.get(it['tag'], '❔')} <b>#{it['n']}</b> <a href=\"{html.escape(it['url'])}\">{html.escape(it['title'][:90])}</a>\n"
                      f"{it['site']} | {bud}{bids}")
    msg = f"🆕 {len(todo)} پروژه‌ی تازه"
    for b in blocks:
        if len(msg) + len(b) > 3800:
            tg_send(cfg, msg)
            msg = ""
        msg += ("\n\n" if msg else "") + b
    tg_send(cfg, msg)
    seen["__unsent"] = []


def load_cfg():
    cfg = {}
    if os.path.exists(CONFIG_FILE):
        cfg = json.load(open(CONFIG_FILE, encoding="utf-8"))
    for k in ("TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID", "ANTHROPIC_API_KEY", "MODEL"):
        if os.environ.get(k):
            cfg[k] = os.environ[k]
    return cfg


def load(path, default):
    try:
        return json.load(open(path, encoding="utf-8"))
    except FileNotFoundError:
        return default


SITES = (("ponisha", fetch_ponisha), ("karlancer", fetch_karlancer), ("parscoders", fetch_parscoders))


def main():
    cfg = load_cfg()
    dry = "--dry" in sys.argv
    seen = load(STATE_FILE, {})
    inbox = seen.get("__inbox") or {"items": []}
    if cfg.get("TELEGRAM_TOKEN") and not cfg.get("TELEGRAM_CHAT_ID"):
        cfg["TELEGRAM_CHAT_ID"] = seen.get("__chat")
    now = int(time.time())
    projects, errors, counts = [], [], {}
    for name, fn in SITES:
        try:
            got = fn()
            counts[name] = len(got)
            projects += got
        except Exception as ex:
            errors.append(f"{name}: {ex}")
    if "__inbox" not in seen:
        # first run of the new rules: judge the ads that are on the sites now once more (sent ones are skipped by is_repeat)
        for p in projects:
            seen.pop(p["key"], None)
    sent, calls, added = seen.setdefault("__sent", {}), 0, 0
    for p in projects:
        if p["key"] in seen:
            seen[p["key"]] = now
            continue
        why = excluded(p)
        if why or is_repeat(p, sent):
            seen[p["key"]] = now
            if dry:
                print("SKIP", why or "repeat", "|", p["title"])
            continue
        if calls >= MAX_AI:
            continue  # not marked as seen: next run takes it
        calls += 1
        d = None
        try:
            d = assess(p, cfg)
        except Exception as ex:
            errors.append(f"claude: {ex}")
        seen[p["key"]] = now
        if d and (not d["ok"] or d["fit"] < FIT_MIN):
            seen.setdefault("__ai_rejected", {})[p["key"]] = now
            print("REJECT", d["fit"], d["why"], "|", p["title"])
            continue
        n = seen.get("__n", 0) + 1
        seen["__n"] = n
        t = tag(d) if d else "CHECK"
        item = {"n": n, "key": p["key"], "site": p["site"], "title": p["title"], "url": p["url"], "t": now, "tag": t,
                "score": priority(p, d) if d else None, "why": d["why"] if d else "", "hours": d["hours"] if d else None,
                "price": price(p, t == "QUICK"), "min_days": min_days(d["hours"]) if d else None,
                "bmin": p["budget_min"], "bmax": p["budget_max"], "client_days": p["days"], "bids": p["bids"],
                "token": p.get("cost"), "low_hire": p.get("low_hire"), "skills": p["skills"][:8],
                "desc": "" if p["key"].startswith("ponisha") else p["description"][:1500]}
        inbox["items"].append(item)
        seen.setdefault("__unsent", []).append({k: item[k] for k in ("n", "site", "title", "url", "tag", "score", "bmin", "bmax", "bids")})
        sent[str(n)] = {"site": p["site"], "title": p["title"], "url": p["url"], "t": now, "p": t == "CORE",
                        "d": " ".join(sorted(words(p["description"][:400])))}
        added += 1
        if dry:
            print("ADD", item["score"], t, item["price"], item["min_days"], "|", p["title"])
    print(f"checked={len(projects)} added={added} ai={calls} errors={errors}")
    if dry:
        return
    try:
        announce(cfg, seen)
    except Exception as ex:
        errors.append(f"telegram: {ex}")
    fails = seen.get("__fails") if isinstance(seen.get("__fails"), dict) else {}
    fails = {k: v for k, v in fails.items() if k in dict(SITES)}
    for name, _ in SITES:
        fails[name] = 0 if name in counts else fails.get(name, 0) + 1
    seen["__fails"] = fails
    if any(c >= 6 for c in fails.values()) and cfg.get("TELEGRAM_TOKEN") and now - seen.get("__err", 0) > 12 * 3600:
        try:
            tg_send(cfg, "⚠️ ربات چند ساعته به این سایت‌ها نمی‌رسه:\n<code>" + html.escape("\n".join(errors))[:1500] + "</code>")
            seen["__err"] = now
        except Exception as ex:
            errors.append(f"telegram: {ex}")
    old = now - 30 * 86400
    seen = {k: v for k, v in seen.items() if k.startswith("__") or v > old}
    seen["__sent"] = {k: v for k, v in seen["__sent"].items() if v["t"] > old}
    seen["__ai_rejected"] = {k: v for k, v in seen.get("__ai_rejected", {}).items() if v > old}
    for k in ("__digest", "__dsent", "__day", "__weekly", "__queue"):
        seen.pop(k, None)
    seen["__inbox"] = {"updated": now, "checked": counts, "errors": [e[:200] for e in errors][:5],
                       "items": [i for i in inbox["items"] if i["t"] > now - INBOX_DAYS * 86400]}
    json.dump(seen, open(STATE_FILE, "w"))


if __name__ == "__main__":
    main()
