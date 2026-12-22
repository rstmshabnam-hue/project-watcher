#!/usr/bin/env python3
"""Project watcher: checks Ponisha + Karlancer for new projects, filters them,
asks Claude whether each one fits (and drafts a proposal), and sends matches to Telegram.

Run every 30 minutes (cron / launchd / GitHub Actions).
Config comes from config.json next to this file (or env vars of the same names).
No third-party packages needed.
"""
import json, os, re, sys, time, html, urllib.request, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(HERE, "seen.json")
CONFIG_FILE = os.path.join(HERE, "config.json")
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")

# ---------------- filters (her standing rules) ----------------
MIN_BUDGET = 5_000_000  # toman, for non-automation work only; automation/dashboards have no minimum (see CORE)

# never send - checked anywhere in title/description/skills (directory work, already-assigned ads)
EXCLUDE_ANYWHERE = [
    "ثبت سایت در", "ثبت در سایت های", "ثبت آگهی", "ثبت کسب و کار", "دایرکتوری", "ثبت نظر", "ثبت لوکیشن",
    # client already chose someone
    "فریلنسر انتخاب شد", "مجری انتخاب شد", "پیشنهاد ثبت نکنید", "پیشنهاد ندهید", "پیشنهاد نفرستید",
    "پیشنهاد ارسال نکنید", "انجام دهنده انتخاب شد", "به توافق رسیدیم", "پروژه واگذار شد",
]
# never send - checked as whole words in the TITLE only (work we can't deliver)
EXCLUDE_TITLE = [
    "تدوین", "موشن", "انیمیشن", "سه بعدی", "سه‌بعدی", "3d", "کتیا", "catia", "رندر", "بلندر", "ماکت",
    "گوینده", "گویندگی", "نریشن", "دوبله", "صداگذاری", "عکاسی", "فیلمبرداری", "حضوری", "ویزیتور",
    "پلان", "نقشه کشی", "ادیت ویدیو", "ادیت ویدئو", "ساخت ویدیو", "ساخت ویدئو",
    "ویدیو تبلیغاتی", "ویدئو تبلیغاتی", "تیزر", "کلیپ", "رندرینگ", "solidworks", "fusion",
    "ادمین اینستاگرام", "ادمین پیج", "ادمین کانال", "ادمین تلگرام", "ادمین گروه", "ترب",
    # packaging/print design and hiring posts
    "طراحی جعبه", "طراحی بسته بندی", "طراحی لیبل", "طراحی کارت ویزیت",
    "استخدام", "ارشد", "senior", "تمام وقت", "حضوری",
    # mobile apps / games (no tools for these) and commission sales roles
    "اندروید", "android", "ios", "flutter", "فلاتر", "اپلیکیشن موبایل", "اپ موبایل", "یونیتی", "unity", "بازی",
    "بازاریاب", "پورسانتی", "پورسانت", "فیلم", "زیرنویس",
    "هک", "هکر", "steam", "استیم", "بازیابی حساب", "بازیابی اکانت",
    # video work (After Effects / Premiere / AI video) — not ours even if the title says «سایت»
    "ویدئو", "ویدیو", "ویدئویی", "ویدیویی", "ویرایش کلیپ",
]
# non-priority projects pass only if title/skills hit one of her other services
SERVICES = [
    "محتوا", "اینستاگرام", "سوشال", "social", "ریلز", "کپشن", "سناریو", "پیج", "مقاله", "وبلاگ",
    "دیجیتال مارکتینگ", "مارکتینگ", "marketing", "تبلیغات", "کمپین", "گوگل ادز", "ads", "برندینگ",
    "ui", "ux", "رابط کاربری", "تجربه کاربری", "figma", "فیگما", "پاورپوینت", "powerpoint", "ارائه", "پرزنتیشن",
    "بنر", "canva", "کانوا", "تحقیق بازار", "بیزینس پلن", "طرح کسب و کار", "طرح توجیهی", "مدل مالی",
    "تحلیل داده", "داده", "spss", "پرسشنامه", "نرم افزار تحت وب", "وب اپ", "web app", "اتسی", "etsy",
]
# under 5M these never pass (cheap content work)
LOW_BUDGET_BLOCK = ["محتوا", "مقاله", "پاورپوینت", "ترجمه", "تایپ"]
# website + automation -> starred; these may also pass with a budget from 3M (flagged)
PRIORITY = [
    "سایت", "وب", "وردپرس", "ووکامرس", "لندینگ", "صفحه فرود", "فروشگاه اینترنتی", "فروشگاهی",
    "اتوماسیون", "n8n", "make.com", "zapier", "ربات", "bot", "api", "اسکریپت",
    "پایتون", "python", "گوگل شیت", "google sheet", "اکسل", "داشبورد", "پنل", "crm", "erp",
    "خودکار", "اسکرپ", "scrap", "یکپارچه", "سئو", "seo", "سرعت سایت", "هوش مصنوعی", "chatbot",
    "laravel", "لاراول", "مارکت پلیس", "مارکت‌پلیس", "پلتفرم", "پورتال", "react", "next", "node", "django", "php",
]
LOW_BUDGET_FOR_PRIORITY = 3_000_000

# ---- scoring (5 Dec 2026): automation/panel first, plain sites only with a big budget ----
AUTO = [
    "ربات", "bot", "بات", "اتوماسیون", "خودکار", "n8n", "make.com", "zapier", "api", "وب سرویس", "اسکریپت",
    "پایتون", "python", "داشبورد", "پنل", "crm", "erp", "سامانه", "نرم افزار تحت وب", "وب اپ", "web app",
    "اکسل", "excel", "گوگل شیت", "google sheet", "اسکرپ", "scrap", "چت بات", "chatbot", "یکپارچه سازی",
    "اتصال", "هوش مصنوعی", "ai", "next", "react", "node", "django", "لاراول", "laravel", "مدیریت موجودی",
    "حسابداری", "انبارداری", "سیستم مدیریت", "نرم افزار مدیریت", "پرایس", "قیمت گذاری خودکار",
]
# 22 Dec 2026: focus on automation + dashboards at ANY budget (no minimum price for these)
CORE = [
    "ربات", "روبات", "bot", "بات", "چت بات", "چتبات", "chatbot", "ایجنت", "agent", "اتوماسیون", "اتومات", "automation",
    "خودکار", "n8n", "make.com", "zapier", "api", "وب سرویس", "وبسرویس", "webhook", "اسکریپت", "script",
    "اسکرپ", "scrap", "کرالر", "crawler", "یکپارچه سازی", "یکپارچه", "اتصال", "همگام سازی", "هوشمند", "هوش مصنوعی", "ai",
    "داشبورد", "dashboard", "power bi", "پاور بی آی", "پنل", "crm", "erp", "سامانه", "سیستم مدیریت",
    "نرم افزار مدیریت", "نرم افزار تحت وب", "وب اپ", "web app", "گزارش گیری", "گزارش ساز",
    "اکسل", "excel", "گوگل شیت", "google sheet", "اپ اسکریپت", "apps script", "مدیریت موجودی", "انبارداری",
]
# skills are noisier than titles: only clear automation/dashboard skills count there
CORE_SKILL = [
    "ربات", "bot", "چت بات", "chatbot", "اتوماسیون", "automation", "n8n", "make.com", "zapier", "اسکرپ", "scrap",
    "داشبورد", "dashboard", "power bi", "پنل", "crm", "erp", "گوگل شیت", "google sheet", "اکسل", "excel",
]
# typing / data entry is not automation, even when it is "in Excel"
NOT_CORE_TITLE = ["تایپ", "تایپیست", "ورود اطلاعات", "ورود داده", "دیتا انتری", "data entry", "ترجمه", "مقاله", "پاورپوینت"]

SITE = [
    "سایت", "وبسایت", "وب سایت", "وردپرس", "ووکامرس", "لندینگ", "صفحه فرود", "فروشگاه اینترنتی",
    "فروشگاهی", "مارکت پلیس", "پلتفرم", "پورتال", "سئو", "seo",
]
SITE_MIN = 15_000_000   # plain website projects need at least this max budget
DAILY_MAX = 5           # individual Telegram messages per day; the rest go to the evening digest
DIGEST_HOUR = 20        # Istanbul time

def _hit(text, ws):
    return any((has_word(text, w) if len(w) <= 4 else norm(w).strip() in text) for w in ws)

def is_core(p):
    """Automation / dashboard project: title decides; skills count only when the title isn't a plain website."""
    title = norm(p["title"])
    if _hit(title, NOT_CORE_TITLE):
        return False
    if _hit(title, CORE):
        return True
    return not _hit(title, SITE) and _hit(norm(" ".join(p["skills"])), CORE_SKILL)


def score(p, why):
    """3 = automation/dashboard, any budget (sent one by one), 2 = other good work (evening digest only), 0 = drop."""
    if is_core(p):
        return 3
    if why in ("apply", "acad"):
        return 2
    head = norm(" ".join([p["title"], " ".join(p["skills"])]))
    body = norm(p["description"])
    if _hit(head, SITE) or _hit(body, SITE):
        return 2 if to_int(p.get("budget_max")) >= SITE_MIN else 0
    return 2 if _hit(head, AUTO) or _hit(body, AUTO) else 0

def ist_now():
    return time.gmtime(time.time() + 3 * 3600)

def digest(cfg, seen):
    items = seen.get("__digest") or []
    now = ist_now()
    today = time.strftime("%Y-%m-%d", now)
    if not items or now.tm_hour < DIGEST_HOUR or seen.get("__dsent") == today:
        return
    lines = ["🗂 بقیه‌ی پروژه‌های امروز (برای پیشنهاد، شماره رو بفرست):", ""]
    for it in sorted(items, key=lambda x: (not x.get("p"), not x.get("a")))[:40]:
        b = to_int(it.get("b"))
        bud = f" — {b // 1_000_000} م" if b else ""
        star = "⭐️ " if it.get("p") else ("📚 " if it.get("a") else "")
        fit = f" 🤖{it['f']}" if it.get("f") is not None else ""
        lines.append(f'{star}#{it["n"]} <a href="{html.escape(it["url"])}">{html.escape(it["title"][:90])}</a>{bud}{fit}')
    send_or_queue(cfg, "\n".join(lines)[:3900], seen)
    seen["__digest"] = []
    seen["__dsent"] = today

# ---- academic / research support (22 Dec 2026) ----
# A student client is no reason to drop a project: Claude judges the requested service itself.
ACAD_MIN = 2_000_000    # toman; ads without a stated budget also pass
ACAD_FIT_MIN = 7        # 7+ = own Telegram message, 6 = evening digest
ACAD_DAILY = 3          # individual academic messages per day, separate from the automation slots
ACAD_STRONG = [
    "دانشجو", "دانشجویی", "دانشگاه", "دانشگاهی", "پایان نامه", "پایاننامه", "رساله", "پروپوزال", "پژوهش", "پژوهشی",
    "آکادمیک", "academic", "thesis", "dissertation", "isi", "اسکوپوس", "scopus", "مقاله علمی", "مقاله پژوهشی",
    "مرور ادبیات", "پیشینه تحقیق", "مرور نظام مند", "مرور سیستماتیک", "متاآنالیز", "فراتحلیل", "literature review",
]
ACAD_SERVICE = [
    "spss", "تحلیل آماری", "آمار", "آماری", "رگرسیون", "معادلات ساختاری", "smartpls", "pls", "amos", "لیزرل", "stata", "eviews",
    "مینی تب", "minitab", "پرسشنامه", "تحلیل داده", "پردازش داده", "پاکسازی داده", "داده کاوی", "تحلیل کیفی", "maxqda", "nvivo",
    "جستجوی منابع", "جستجوی مقاله", "منابع علمی", "رفرنس", "رفرنس نویسی", "endnote", "اندنوت", "mendeley", "zotero",
    "ویراستاری", "ویرایش متن", "ویرایش مقاله", "پروف ریدینگ", "proofreading", "فرمت بندی", "فرمت دهی", "صفحه آرایی",
    "لاتک", "latex", "پاورپوینت", "powerpoint", "اسلاید", "پرزنتیشن", "طراحی ارائه", "متلب", "matlab",
    "تدریس", "آموزش", "آموزش خصوصی", "تحقیق",
]
# sitting an exam or doing the homework for someone: never, whatever the budget
ACAD_BLOCK_TITLE = ["امتحان", "آزمون آنلاین", "حل تمرین", "تکلیف", "تکالیف", "پایان ترم", "میان ترم", "کوییز"]
ACAD_TITLE_OK = ["ارشد", "تدوین"]  # normal words in academic ads; blocked elsewhere


# study-abroad / apply services -> tagged, allowed from 3M, academic "proposal" words not excluded
APPLY = [
    "اپلای", "apply", "لیست اساتید", "لیست استاد", "استاد راهنما", "ایمیل به استاد", "مکاتبه با استاد",
    "پذیرش تحصیلی", "اخذ پذیرش", "پذیرش دکتری", "پذیرش ارشد", "پذیرش phd", "فاند", "fund", "بورسیه",
    "sop", "انگیزه نامه", "انگیزه‌نامه", "motivation letter", "cover letter", "رزومه تحصیلی", "cv آکادمیک",
    "مهاجرت تحصیلی", "phd position", "اساتید", "استاد دانشگاه",
]
APPLY_ALLOWED = ["پروپوزال"]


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


def _words(text, ws):
    return any(has_word(text, w) for w in ws)


def is_academic(p):
    """Student / research-support ad. A website or automation title keeps its own category."""
    title = norm(p["title"])
    head = norm(" ".join([p["title"], " ".join(p["skills"])]))
    if _words(title, ACAD_STRONG):
        return True
    if _hit(title, SITE) or is_core(p):
        return False
    return _words(head, ACAD_STRONG + ACAD_SERVICE) or _words(norm(p["description"]), ACAD_STRONG)


def mentions_academic(p):
    return _words(norm(" ".join([p["title"], p["description"], " ".join(p["skills"])])), ACAD_STRONG)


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


def judge(p):
    """Return (ok, priority, low_budget, reason)."""
    title = norm(p["title"])
    full = norm(" ".join([p["title"], p["description"], " ".join(p["skills"])]))
    apply = any(has_word(full, w) if len(w) <= 4 else norm(w).strip() in full for w in APPLY)
    acad = not apply and is_academic(p)
    if _words(title, ACAD_BLOCK_TITLE):
        return False, False, False, "exam/homework"
    for w in EXCLUDE_ANYWHERE:
        if apply and w in APPLY_ALLOWED:
            continue
        if norm(w).strip() in full:
            return False, False, False, "excluded:" + w
    for w in EXCLUDE_TITLE:
        if acad and w in ACAD_TITLE_OK:
            continue
        if has_word(title, w):
            return False, False, False, "title:" + w
    if (has_word(title, "اپلیکیشن") or has_word(title, "اپ")) and not any(has_word(title, x) for x in ("وب", "web", "pwa")):
        return False, False, False, "mobile app"
    head = norm(" ".join([p["title"], " ".join(p["skills"])]))
    hit = lambda text: any(has_word(text, w) if len(w) <= 4 else norm(w).strip() in text for w in PRIORITY)
    core = is_core(p)
    if acad and not core:
        if p["budget_max"] and p["budget_max"] < ACAD_MIN:
            return False, False, False, "budget"
        return True, False, bool(p["budget_max"]) and p["budget_max"] < MIN_BUDGET, "acad"
    pri = apply or core or hit(head)
    if not pri and not any(has_word(head, w) if len(w) <= 4 else norm(w).strip() in head for w in SERVICES):
        return False, False, False, "not our service"
    low = False
    if p["budget_max"] and p["budget_max"] < MIN_BUDGET:
        cheap = any(norm(w).strip() in title for w in LOW_BUDGET_BLOCK)
        if core:
            low = True  # automation/dashboard: any price
        elif (apply or hit(title)) and not cheap and p["budget_max"] >= LOW_BUDGET_FOR_PRIORITY:
            low = True
        else:
            return False, False, False, "budget"
    return True, pri, low, ("apply" if apply else "")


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
        data = json.loads(m.group(1))
        queries = data["props"]["pageProps"]["dehydratedState"]["queries"]
        q = next(x for x in queries if x["queryKey"][0] == "search")
        for p in q["state"]["data"]["data"]:
            out.append({
                "site": "پونیشا",
                "key": "ponisha:" + str(p["id"]),
                "title": p.get("title", ""),
                "description": p.get("description", ""),
                "skills": [s.get("title", "") for s in p.get("skills", [])],
                "budget_min": to_int(p.get("amount_min")),
                "budget_max": to_int(p.get("amount_max")),
                "days": None,
                "bids": p.get("project_bids_count"),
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
                "site": "کارلنسر",
                "key": "karlancer:" + str(p["id"]),
                "title": p.get("title", ""),
                "description": p.get("description", ""),
                "skills": [s.get("name", "") for s in p.get("skills", [])],
                "budget_min": to_int(p.get("min_budget")),
                "budget_max": to_int(p.get("max_budget")),
                "days": p.get("job_duration"),
                "bids": None,
                "cost": p.get("token") or p.get("tokens"),
                "url": "https://www.karlancer.com/projects/" + urllib.parse.quote(p.get("url", "")),
            })
    return out


# ---------------- Claude: fit check + proposal draft (one call) ----------------
KARL_FIT_MIN = 7  # Karlancer bids cost tokens, so it needs a slightly better fit than Ponisha
FIT_MIN = 6  # projects Claude rates below this (0-10) are not sent at all

STYLE = """تو دستیار شبنم هستی. شبنم فریلنسره و روی پونیشا و کارلنسر پروژه می‌گیره.
کار تو دو بخش داره: اول بگی این آگهی به درد شبنم می‌خوره یا نه، بعد اگه می‌خوره از زبان خودش (اول شخص) پیشنهاد بنویسی.

## چیزهایی که شبنم انجام میده (تخصص اصلیش)
اتوماسیون و ربات (تلگرام، بله، واتساپ، n8n، اتصال API)، پنل ادمین و داشبورد و سیستم مدیریت (Next.js، گوگل شیت، اکسل)، اسکرپ و یکپارچه‌سازی، لندینگ و سایت وردپرس/ووکامرس، سئوی تکنیکال و سرعت سایت، تحلیل داده و مدل مالی، کمک به اپلای تحصیلی.
خدمات دانشگاهی و پژوهشی: تحلیل آماری و SPSS، پردازش و پاک‌سازی داده، جستجوی منابع، کمک به مرور ادبیات، ویراستاری، فرمت‌بندی و رفرنس، طراحی ارائه، آموزش تخصصی، برنامه‌نویسی و پشتیبانی پژوهشی.
تمرکز روی اتوماسیون و داشبورد/پنله، با هر قیمتی: برای این کارها بودجه اصلا مهم نیست و کم بودنش نباید امتیاز رو پایین بیاره. سایت ساده فقط وقتی بودجه‌ش خوبه.

## امتیاز fit از ۰ تا ۱۰
- ۸ تا ۱۰: اتوماسیون، ربات، پنل، داشبورد یا اتصال API با هر بودجه‌ای (حتی خیلی کم)، که دقیق و کامل قابل تحویله.
- ۶ تا ۷: سایت با بودجه‌ی خوب، یا کار مرتبط و قابل تحویل ولی معمولی یا پررقابت.
- زیر ۶ (نفرست): هر کدوم از اینا:
  • انجام کامل کار نمره‌دار به جای دانشجو: حل تکلیف، شرکت در امتحان، نوشتن کامل پایان‌نامه یا پروپوزال یا مقاله یا پروژه‌ی درسی برای تحویل به اسم خودش، داده‌سازی، دور زدن تشخیص سرقت ادبی یا هوش مصنوعی
  • اپ موبایل یا بازی، کار ویدیویی و موشن و سه‌بعدی، عکاسی، کار حضوری یا تمام‌وقت یا استخدام
  • ثبت در سایت‌های معرفی مشاغل، گوگل‌مپ و هر سرویس گوگل برای کسب‌وکار ایرانی
  • کار غیرقانونی یا دور زدن قوانین (مثلاً تأیید بیزینس متا بدون مدرک واقعی، هک، بازیابی اکانت دیگران)
  • فقط مدیریت پیج و تولید محتوای اینستاگرام، تایپ و ورود اطلاعات، ترجمه (ارزون بودن به تنهایی دلیل رد نیست)
  • آگهی مبهم و کم‌جزئیات که معلوم نیست چی می‌خواد، یا کارفرما گفته کسی انتخاب شده
  • فروش و بازاریابی پورسانتی

## پروژه‌های دانشگاهی، دانشجویی و پژوهشی
دانشجو بودن کارفرما به‌تنهایی دلیل رد نیست. خود خدمتی که خواسته رو بسنج و fit رو از جمع این پنج تا بده:
۱) شرح خدمات: پشتیبانیه (تحلیل داده‌ی خود کارفرما، منابع، ویراستاری، فرمت، ارائه، آموزش، کدنویسی پژوهشی) یا انجام کامل کار نمره‌دار؟ دومی همیشه زیر ۶.
۲) قابلیت اجرا: از راه دور، با شرح مشخص و داده‌ی موجود، دقیق قابل تحویله؟
۳) زمان: چند ساعت کار واقعی می‌بره؟
۴) درآمد: بودجه نسبت به ساعت کار می‌ارزه؟ پول کم برای کار زیاد زیر ۶.
۵) اتوماسیون: چقدرش با اسکریپت و هوش مصنوعی انجام میشه؟ هر چی بیشتر، امتیاز بالاتر.
توی متن پیشنهاد این‌ها بگو کمک می‌کنی کارشون رو جلو ببرن، نه اینکه به جاشون می‌نویسی. نتیجه‌ی آماری خاص، نمره، قبولی یا چاپ مقاله قول نده.

## قوانین متن پیشنهاد (خیلی مهم)
- همیشه با «سلام، وقت بخیر» شروع کن. هیچ امضا، «با احترام» یا اسم در آخر نذار.
- فارسی محاوره‌ای و صمیمی ولی با «شما» (بگین، ببینین، بفرستین). نه رسمی، نه «تو».
- خیلی کوتاه: ۴ تا ۶ خط.
- پاراگراف اول رو با اشاره به یک کار مرتبطی که شبنم قبلاً انجام داده شروع کن. هیچ‌وقت با گفتن مشکل یا «معمولاً این کارها خراب میشه» شروع نکن.
- روی هدف کارفرما تمرکز کن: نتیجه‌ای که براش داره. توضیح فنی ریز نده.
- به جای لیست «این کارو می‌کنم، اون کارو می‌کنم»، مراحل کوتاه به شکل «N روز: ...» بنویس (حداکثر دو یا سه مرحله).
- زمان تحویل کوتاه. زمان رو بر اساس چیزهایی که از کارفرما لازمه (دسترسی، اکانت، اطلاعات) بگو، نه زمان واقعی کار.
- فقط یک سؤال کوتاه و دقیق، اونم جایی که آگهی مبهمه.
- اغراق نکن، کلیشه‌ی تبلیغاتی ننویس، چیزی که مطمئن نیستی قول نده.
- نیم‌فاصله‌ی اضافه نذار: فعل‌ها سرهم (میدم، میشه، میفرستم، میخوام). نیم‌فاصله فقط بعد از ه/ی آخر کلمه با پسوند (ثانیه‌ای، حرفه‌ای) و در کلمه‌های مرکب.
- درباره‌ی اتسی فقط بگو «سابقه مدیریت اتسی».

## سوابق قابل اشاره
اول نوع پروژه رو مشخص کن، بعد فقط یک یا دو سابقه‌ای رو بیار که از همه به همون آگهی نزدیک‌تره. سابقه‌ی نامربوط، فهرست بلند و چیزی بیرون از این فهرست ننویس. اگه هیچ‌کدوم دقیقاً نمی‌خوره، نزدیک‌ترین رو صادقانه بگو.
- ربات: ربات فروش تلگرام و بله، ربات واتساپ.
- اتوماسیون و اتصال API: اتوماسیون n8n، گزارش هفتگی خودکار، سیستم مدیریت قیمت و موجودی متصل به API دیجیکالا و تکنولایف.
- داشبورد، پنل و سیستم مدیریت: چندین پنل ادمین با Next.js برای کارفرماها، داشبورد گوگل شیت.
- سایت و سئو: سایت شرکتی وردپرس، فروشگاه ووکامرس، لندینگ سه‌زبانه، بهینه‌سازی سرعت وردپرس، سئوی تکنیکال ووکامرس.
سابقه‌ی دانشگاهی رو توی پیشنهاد ربات، داشبورد و سایت نیار، مگر کار خودش پژوهشی باشه.
برای آگهی‌های دانشگاهی و پژوهشی: کارشناسی ارشد علوم شناختی از دانشگاه تهران، دانشجوی دکترای مدیریت کسب‌وکار، سابقه‌ی انتشار مقاله و همکاری پژوهشی با استادهای دانشگاه. تجربه‌ی کار با نرم‌افزار خاصی رو ادعا نکن.
فقط برای آگهی‌های اپلای تحصیلی این جمله رو بیار: «من خودم این مسیر رو رفتم: برای دکترای دانشگاه تورنتو به مرحله‌ی نهایی دعوت شدم، از دانشگاه ترنتو ایتالیا پذیرش گرفتم و با استادهایی از دانشگاه تورنتو و دانشگاه پارمای ایتالیا روی تحقیقاتشون کار کردم.»

## خروجی
فقط JSON، بدون هیچ متن دیگه:
{"fit": عدد ۰ تا ۱۰, "why": "دلیل در حداکثر ۱۰ کلمه", "hours": تخمین ساعت کار واقعی, "auto": درصد قابل اتوماسیون از ۰ تا ۱۰۰, "amount": مبلغ پیشنهادی به تومان داخل بازه‌ی بودجه, "days": تعداد روز, "text": "متن پیشنهاد"}
اگه fit زیر ۶ بود، amount و days رو 0 و text رو "" بذار."""


def assess(p, cfg):
    """One Claude call: returns dict with fit/why/amount/days/text, or None if no key / bad output."""
    key = cfg.get("ANTHROPIC_API_KEY")
    if not key:
        return None
    ad = (f"سایت: {p['site']}\nعنوان: {p['title']}\nبودجه: {p['budget_min']:,} تا {p['budget_max']:,} تومان\n"
          f"مدت کارفرما: {p['days'] or 'نامشخص'} روز\nتعداد پیشنهادها تا الان: {p['bids'] if p['bids'] is not None else 'نامشخص'}\n"
          f"مهارت‌ها: {'، '.join(p['skills'])}\nشرح:\n{p['description'][:3000]}")
    r = post_json("https://api.anthropic.com/v1/messages", {
        "model": cfg.get("MODEL", "claude-sonnet-5-5"),
        "max_tokens": 1200,
        "system": STYLE,
        "messages": [{"role": "user", "content": ad}],
    }, headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
    txt = "".join(b.get("text", "") for b in r.get("content", []))
    m = re.search(r"\{.*\}", txt, re.S)
    if not m:
        return None
    d = json.loads(m.group(0), strict=False)
    d["fit"] = to_int(d.get("fit", 10))
    return d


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


def fmt(p, pri, d, num=None, low=False):
    e = html.escape
    budget = f"{p['budget_min']:,} تا {p['budget_max']:,} تومان" if p["budget_max"] else "بودجه نامشخص"
    tag = "🎓 " if p.get("apply") else ("⭐ " if pri else ("📚 " if p.get("acad") else ""))
    if pri and p.get("bids") is not None and to_int(p["bids"]) <= 3:
        tag = "🔥 " + tag
    lines = [(f"<b>#{num}</b>  " if num else "") + tag + f"<b>{e(p['title'])}</b>",
             f"{p['site']} | {budget}" + (f" | {p['days']} روز" if p["days"] else "")
             + (f" | {p['bids']} پیشنهاد" if p["bids"] is not None else "")
             + (f" | 🪙 {p['cost']} توکن" if p.get("cost") else "")
             + (" | زیر ۵ میلیون" if low else "")]
    if d and d.get("why"):
        lines.append(f"🤖 تناسب {d.get('fit')}/10 — {e(str(d['why']))}")
        if to_int(d.get("hours")):
            lines.append(f"⏱ حدود {to_int(d['hours'])} ساعت کار | ⚙️ {to_int(d.get('auto'))}٪ قابل اتوماسیون")
    lines += ["",
              e(p["description"][:450]) + ("…" if len(p["description"]) > 450 else ""),
              "",
              f"<a href=\"{e(p['url'])}\">باز کردن پروژه</a>"]
    if d and d.get("text"):
        lines += ["", "— پیش‌نویس پیشنهاد —",
                  f"مبلغ برای فرم:\n<code>{to_int(d.get('amount'))}</code>",
                  f"تعداد روز:\n<code>{to_int(d.get('days'))}</code>",
                  "", e(str(d.get("text", "")))]
    return "\n".join(lines)


# ---------------- main ----------------
def quiet_now():
    """No Telegram messages 00:00-09:00 Istanbul; they are queued and sent in the morning."""
    h = time.gmtime(time.time() + 3 * 3600).tm_hour
    return 0 <= h < 9


def send_or_queue(cfg, msg, seen):
    if quiet_now():
        seen.setdefault("__queue", []).append(msg)
        return
    tg_send(cfg, msg)


def flush_queue(cfg, seen):
    q = seen.get("__queue") or []
    if not q or quiet_now() or not cfg.get("TELEGRAM_TOKEN"):
        return
    seen["__queue"] = []
    tg_send(cfg, f"☀️ {len(q)} پروژه‌ی تازه از شب گذشته:")
    for m in q:
        tg_send(cfg, m)
        time.sleep(1)


def weekly(cfg, seen):
    """Sunday evening: what the bot sent this week, per site and how many were starred."""
    now = time.time()
    local = time.gmtime(now + 3 * 3600)
    if local.tm_wday != 6 or local.tm_hour < 18 or now - seen.get("__weekly", 0) < 5 * 86400:
        return
    items = [v for v in seen.get("__sent", {}).values() if v.get("t", 0) > now - 7 * 86400]
    seen["__weekly"] = int(now)
    if not items or not cfg.get("TELEGRAM_TOKEN"):
        return
    by_site = {}
    for v in items:
        by_site[v.get("site", "?")] = by_site.get(v.get("site", "?"), 0) + 1
    star = sum(1 for v in items if v.get("p"))
    lines = ["📊 گزارش هفتگی ربات پروژه‌یاب", ""] + [f"{s}: {n}" for s, n in by_site.items()]
    lines += [f"⭐ اولویت‌دار: {star}", f"کل: {len(items)}"]
    rej = seen.get("__ai_rejected", {})
    week_rej = sum(1 for t in rej.values() if t > now - 7 * 86400)
    if week_rej:
        lines.append(f"🤖 ردشده توسط Claude: {week_rej}")
    tg_send(cfg, "\n".join(lines))


def load_cfg():
    cfg = {}
    if os.path.exists(CONFIG_FILE):
        cfg = json.load(open(CONFIG_FILE, encoding="utf-8"))
    for k in ("TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID", "ANTHROPIC_API_KEY", "MODEL"):
        if os.environ.get(k):
            cfg[k] = os.environ[k]
    return cfg


def setup(cfg):
    """Print the chat id after the user has sent /start to the bot."""
    j = get(f"https://api.telegram.org/bot{cfg['TELEGRAM_TOKEN']}/getUpdates", as_json=True)
    ids = {u["message"]["chat"]["id"] for u in j.get("result", []) if "message" in u}
    print("chat ids:", ids or "none yet - send /start to the bot first")


def main():
    cfg = load_cfg()
    if "--setup" in sys.argv:
        return setup(cfg)
    dry = "--dry" in sys.argv
    seen = json.load(open(STATE_FILE)) if os.path.exists(STATE_FILE) else {}
    known_sites = {k.split(":")[0] for k in seen if not k.startswith("__")}
    first_run = not known_sites
    if cfg.get("TELEGRAM_TOKEN") and not cfg.get("TELEGRAM_CHAT_ID"):
        if seen.get("__chat"):
            cfg["TELEGRAM_CHAT_ID"] = seen["__chat"]
        else:
            j = get(f"https://api.telegram.org/bot{cfg['TELEGRAM_TOKEN']}/getUpdates", as_json=True)
            ids = [u["message"]["chat"]["id"] for u in j.get("result", []) if "message" in u]
            if not ids:
                print("no chat yet: send any message to the bot first")
                return
            cfg["TELEGRAM_CHAT_ID"] = seen["__chat"] = ids[-1]
    projects, errors = [], []
    for name, fn in (("ponisha", fetch_ponisha), ("karlancer", fetch_karlancer)):
        try:
            projects += fn()
        except Exception as ex:
            errors.append(f"{name}: {ex}")
    try:
        flush_queue(cfg, seen)
    except Exception as ex:
        errors.append(f"queue: {ex}")
    sent = rejected = 0
    for p in projects:
        if p["key"] in seen:
            seen[p["key"]] = int(time.time())
            continue
        seen[p["key"]] = int(time.time())
        if p["key"].split(":")[0] not in known_sites and not dry:
            continue  # first run only records what exists; no flood
        try:
            ok, pri, low, why = judge(p)
        except Exception as ex:
            errors.append(f"judge: {ex}")
            continue
        p["apply"] = why == "apply"
        p["acad"] = why == "acad"
        if not ok:
            if dry:
                print("SKIP", why, "|", p["title"])
            continue
        sent_map = seen.setdefault("__sent", {})
        if is_repeat(p, sent_map):
            if dry:
                print("REPEAT |", p["title"])
            continue
        sc = score(p, why)
        if sc < 2:
            if dry:
                print("LOWSCORE |", p["title"])
            continue
        pri = sc >= 3
        # Claude decides whether it really fits (and drafts the proposal in the same call)
        d = None
        try:
            d = assess(p, cfg)
        except Exception as ex:
            errors.append(f"claude: {ex}")
        if d is None and (p["acad"] or p["apply"] or mentions_academic(p)):
            # these need Claude's judgement (support work vs. doing graded work): retry next run
            seen.pop(p["key"], None)
            if dry:
                print("NEEDS-AI |", p["title"])
            continue
        if d and d.get("fit", 10) < FIT_MIN:
            rejected += 1
            seen.setdefault("__ai_rejected", {})[p["key"]] = int(time.time())
            print("AI-REJECT", d.get("fit"), d.get("why"), "|", p["title"])
            continue
        fit = d.get("fit") if d else None
        # 22 Dec 2026: tokens bought - Karlancer is back to individual messages, only for the focus areas
        karl = p["key"].startswith("karlancer")
        if karl and (fit is None or fit < KARL_FIT_MIN or not (pri or p["acad"] or p["apply"])):
            if dry:
                print("KARL-SKIP", fit, "|", p["title"])
            continue
        today = time.strftime("%Y-%m-%d", ist_now())
        dc = seen.get("__day") if isinstance(seen.get("__day"), dict) else {}
        if dc.get("d") != today:
            dc = {"d": today, "n": 0}
        acad_now = p["acad"] and (fit or 0) >= ACAD_FIT_MIN and dc.get("a", 0) < ACAD_DAILY
        if not ((pri and dc["n"] < DAILY_MAX) or acad_now):
            num = seen.get("__n", 0) + 1
            seen["__n"] = num
            sent_map[str(num)] = {"site": p["site"], "title": p["title"], "url": p["url"], "t": int(time.time()),
                                  "d": " ".join(sorted(words(p["description"][:400]))), "p": bool(pri)}
            seen.setdefault("__digest", []).append({"n": num, "title": p["title"], "url": p["url"],
                                                    "b": p.get("budget_max", 0), "p": bool(pri), "a": p["acad"], "f": fit})
            seen["__day"] = dc
            if dry:
                print("DIGEST", p["title"])
            continue
        k = "a" if p["acad"] else "n"
        dc[k] = dc.get(k, 0) + 1
        seen["__day"] = dc
        num = seen.get("__n", 0) + 1
        seen["__n"] = num
        sent_map[str(num)] = {"site": p["site"], "title": p["title"], "url": p["url"], "t": int(time.time()),
                              "d": " ".join(sorted(words(p["description"][:400])))}
        sent_map[str(num)]["p"] = bool(pri)
        msg = fmt(p, pri, d, num, low)
        if dry:
            print("SEND", "*" if pri else " ", fit, p["title"], p["budget_max"])
        else:
            try:
                send_or_queue(cfg, msg, seen)
            except Exception as ex:
                errors.append(f"telegram: {ex}")
            json.dump(seen, open(STATE_FILE, "w"))
            time.sleep(1)
        sent += 1
    # keep the state small: forget items older than 30 days
    cutoff = time.time() - 30 * 86400
    seen = {k: v for k, v in seen.items() if k.startswith("__") or v > cutoff}
    if "__sent" in seen:
        seen["__sent"] = {k: v for k, v in seen["__sent"].items() if v["t"] > cutoff}
    if "__ai_rejected" in seen:
        seen["__ai_rejected"] = {k: v for k, v in seen["__ai_rejected"].items() if v > cutoff}
    if not dry:
        json.dump(seen, open(STATE_FILE, "w"))
        if first_run and projects and cfg.get("TELEGRAM_TOKEN"):
            tg_send(cfg, f"✅ ربات پروژه‌یاب فعال شد. {len(projects)} پروژه‌ی فعلی ثبت شد؛ از این به بعد فقط پروژه‌های تازه‌ی مناسب میاد.")
        fails = seen.get("__fails", {}) if isinstance(seen.get("__fails"), dict) else {}
        for name in ("ponisha", "karlancer"):
            fails[name] = fails.get(name, 0) + 1 if any(e.startswith(name) for e in errors) else 0
        seen["__fails"] = fails
        try:
            weekly(cfg, seen)
            digest(cfg, seen)
        except Exception as ex:
            errors.append(f"weekly: {ex}")
        bad = [f"{n}: {c}" for n, c in fails.items() if c >= 6]
        if bad and cfg.get("TELEGRAM_TOKEN") and time.time() - seen.get("__err", 0) > 6 * 3600:
            tg_send(cfg, "⚠️ ربات پروژه‌یاب چند ساعته به این سایت‌ها نمی‌رسه:\n<code>" + html.escape("\n".join(errors))[:1500] + "</code>")
            seen["__err"] = int(time.time())
        json.dump(seen, open(STATE_FILE, "w"))
    print(f"checked={len(projects)} sent={sent} ai_rejected={rejected} first_run={first_run} errors={errors}")


if __name__ == "__main__":
    main()
