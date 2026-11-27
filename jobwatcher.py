#!/usr/bin/env python3
"""Job watcher: checks LinkedIn (guest search) and Kariyer.net for new job ads
that fit Shabnam's targeting, and sends them to Telegram numbered J1, J2, ...

Runs inside the project-watcher workflow (every 30 min) but only does real
work every RUN_EVERY_MIN minutes. State lives in jobs_seen.json.
First run only records what exists (no flood), later runs send new ads.
Standard library only.
"""
import json, os, re, sys, time, html, urllib.parse, urllib.request
from datetime import datetime, timezone, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "jobs_seen.json")
RUN_EVERY_MIN = 120
IST = timezone(timedelta(hours=3))
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

# ---- targeting (from her rules) -------------------------------------------
LINKEDIN_QUERIES = [
    "business development OR partnerships OR partnership manager",
    "key account manager OR account manager OR account executive",
    "sales operations OR commercial specialist OR B2B sales",
    "growth marketing OR performance marketing OR trade marketing",
    "export sales OR market research OR customer success",
    "persian OR farsi OR farsça",
]
LINKEDIN_REMOTE_QUERIES = [  # remote roles open to Turkey
    "business development OR partnerships OR account executive OR growth marketing",
]
TIME_BUDGET_SEC = 150  # never slow down the project watcher
# Kariyer.net blocks GitHub servers (403), so it is off here.
KARIYER_ENABLED = False
KARIYER_QUERIES = [
    "business development", "iş geliştirme", "key account", "account manager",
    "ihracat", "dış ticaret", "export", "partnership", "growth",
    "performans pazarlama", "satış operasyon", "pazar araştırma", "farsça",
]
EXCLUDE_TITLE = re.compile(
    r"(direct(or|ör)|direkt(ö|o)r|head of|chief|\bvp\b|vice president|"
    r"assistant|asistan|intern\b|stajyer|staj\b|call ?cent|çağrı merkezi|"
    r"muhasebe|accountant|accounting|finans uzman|developer|engineer|mühendis|"
    r"yazılım geliştir|teknisyen|technician|driver|şoför|depo|warehouse|"
    r"garson|kasiyer|cashier|tele ?sales|telesatış|hemşire|nurse|doktor)",
    re.I)
EXCLUDE_COMPANY = re.compile(r"(mastercard)", re.I)
# company + role words she was already rejected for (don't re-surface)
BLOCKED_PAIRS = [
    ("binance", "partnerships"), ("trendyol", "insurance"), ("visa", "client consulting manager"),
    ("dp world", "sales manager"), ("metlife", "business development senior"),
    ("metlife", "growth marketing deputy"), ("codeway", "associate growth"),
    ("eskimi", ""), ("armut", "performance marketing manager"), ("softwareone", "senior account"),
    ("pepsico", "eb2b"), ("johnson controls", "hvac"), ("ge aerospace", "supplier"),
    ("teltonika", ""), ("grand games", "growth"), ("peak", "marketing specialist"),
    ("digify", ""), ("colgate", "customer development"), ("novonesis", "baking"),
    ("orka gemi", ""), ("optimum7", ""), ("zen media", ""), ("sure secured", ""),
]
ASIAN_SIDE = re.compile(r"(asya|anadolu|kadıköy|ataşehir|ümraniye|üsküdar|maltepe|"
                        r"kartal|pendik|tuzla|sancaktepe|çekmeköy|beykoz|sultanbeyli)", re.I)


def get(url, timeout=15, tries=1):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA, "Accept-Language": "en-US,en;q=0.9,tr;q=0.8",
                "Accept": "text/html,application/xhtml+xml,*/*"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa
            last = e
            time.sleep(3 + i * 4)
    raise last


def clean(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def fetch_linkedin(query, remote=False):
    params = {"keywords": query, "f_TPR": "r86400", "sortBy": "DD", "start": "0"}
    if remote:
        params.update({"location": "Turkey", "f_WT": "2"})
    else:
        params.update({"location": "Istanbul, Turkey"})
    url = ("https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?"
           + urllib.parse.urlencode(params))
    raw = get(url)
    out = []
    for li in re.split(r"<li[ >]", raw)[1:]:
        m = re.search(r"jobPosting:(\d+)", li)
        if not m:
            continue
        jid = m.group(1)
        title = clean((re.search(r'base-search-card__title[^>]*>(.*?)</h3>', li, re.S) or [None, ""])[1])
        company = clean((re.search(r'base-search-card__subtitle[^>]*>(.*?)</h4>', li, re.S) or [None, ""])[1])
        loc = clean((re.search(r'job-search-card__location[^>]*>(.*?)</span>', li, re.S) or [None, ""])[1])
        out.append({"key": "li:" + jid, "source": "LinkedIn" + (" remote" if remote else ""),
                    "title": title, "company": company, "location": loc,
                    "url": "https://www.linkedin.com/jobs/view/" + jid})
    return out


def fetch_kariyer(query):
    url = ("https://www.kariyer.net/is-ilanlari/istanbul?"
           + urllib.parse.urlencode({"kw": query}))
    raw = get(url)
    out, seen = [], set()
    for m in re.finditer(r'<a[^>]+href="(/is-ilani/([a-z0-9-]+)-(\d{6,8}))"[^>]*>(.*?)</a>', raw, re.S):
        path, slug, jid, inner = m.groups()
        if jid in seen:
            continue
        seen.add(jid)
        text = clean(inner).replace("Sponsorlu İlan", "").strip()
        out.append({"key": "kr:" + jid, "source": "Kariyer", "title": text[:140] or slug.replace("-", " "),
                    "company": "", "location": "Asya" if "(Asya)" in text else "",
                    "url": "https://www.kariyer.net" + path})
    return out


def ok(job):
    t, c = job["title"].lower(), job["company"].lower()
    if not t or EXCLUDE_TITLE.search(t) or EXCLUDE_COMPANY.search(c + " " + t):
        return False
    for comp, role in BLOCKED_PAIRS:
        if comp in (c + " " + t) and role in t:
            return False
    return True


def chat_id():
    c = os.environ.get("TELEGRAM_CHAT_ID")
    if c:
        return c
    try:  # the project watcher stores the chat id in seen.json
        return json.load(open(os.path.join(HERE, "seen.json"))).get("__chat")
    except Exception:
        return None


def tg_send(text):
    token, chat = os.environ.get("TELEGRAM_TOKEN"), chat_id()
    if not token or not chat:
        print("no telegram config; message:\n" + text)
        return
    data = urllib.parse.urlencode({"chat_id": chat, "text": text,
                                   "disable_web_page_preview": "true"}).encode()
    urllib.request.urlopen("https://api.telegram.org/bot%s/sendMessage" % token, data, timeout=30).read()


INBOX = os.path.join(HERE, "jobs_inbox.md")


def write_inbox(sent, now, note=""):
    """Jobs go to jobs_inbox.md (last 7 days), not Telegram (Shabnam, 27 Nov 2026):
    Claude reads this file when she asks for jobs."""
    ist = lambda t: datetime.fromtimestamp(t, IST).strftime("%Y-%m-%d %H:%M")
    out = ["# LinkedIn jobs inbox (last 7 days, newest first)", "updated: %s Istanbul" % ist(now)]
    if note:
        out.append("note: " + note)
    for j in reversed([j for j in sent if j.get("t", now) >= now - 7 * 86400]):
        out += ["", "## %s %s%s" % (j["num"], j["title"], " (Asian side)" if j.get("asian") else ""),
                "- %s | %s | %s | found %s" % (j.get("company", ""), j.get("location", ""), j["source"], ist(j.get("t", now))),
                "- url: " + j["url"]]
    open(INBOX, "w").write("\n".join(out) + "\n")


def main():
    st = {"seen": {}, "counter": 0, "last_run": 0, "initialized": False}
    if os.path.exists(STATE):
        st.update(json.load(open(STATE)))
    now = time.time()
    force = "--force" in sys.argv
    if not force and now - st.get("last_run", 0) < RUN_EVERY_MIN * 60 - 120:
        print("jobwatcher: not due yet")
        return
    found, errors = [], []
    t0 = time.time()
    plan = [(fetch_linkedin, q, False) for q in LINKEDIN_QUERIES]
    plan += [(fetch_linkedin, q, True) for q in LINKEDIN_REMOTE_QUERIES]
    if KARIYER_ENABLED:
        plan += [(fetch_kariyer, q, None) for q in KARIYER_QUERIES]
    for fn, q, remote in plan:
        if time.time() - t0 > TIME_BUDGET_SEC:
            errors.append("time budget reached, skipped the rest")
            break
        try:
            found += fn(q, remote) if remote is not None else fn(q)
        except Exception as e:
            errors.append("%s '%s': %s" % (fn.__name__, q, str(e)[:80]))
            if "429" in str(e):
                time.sleep(15)
        time.sleep(6)

    new, keys = [], set()
    for j in found:
        if j["key"] in st["seen"] or j["key"] in keys:
            continue
        keys.add(j["key"])
        st["seen"][j["key"]] = int(now)
        if ok(j):
            new.append(j)

    by_src = {}
    for j in found:
        by_src[j["source"]] = by_src.get(j["source"], 0) + 1
    print("jobwatcher: fetched", by_src, "new matches", len(new), "errors", len(errors))
    for e in errors[:10]:
        print("  ", e)

    if not st.get("initialized"):
        st["initialized"] = True  # first run: just remember what exists
        print("jobwatcher: first run, seeded", len(st["seen"]))
    elif new:
        for j in new[:40]:
            st["counter"] += 1
            j["num"] = "J%d" % st["counter"]
        st.setdefault("sent", []).extend(
            dict({k: j[k] for k in ("num", "title", "company", "source", "url", "location")}, t=int(now),
                 asian=bool(ASIAN_SIDE.search(j["location"] + " " + j["title"]))) for j in new[:40])
        st["sent"] = st["sent"][-300:]
    write_inbox(st.get("sent", []), now,
                "no site answered: " + "; ".join(errors[:3]) if errors and not found else "")

    # forget ads older than 45 days
    cutoff = now - 45 * 86400
    st["seen"] = {k: v for k, v in st["seen"].items() if v >= cutoff}
    st["last_run"] = now
    json.dump(st, open(STATE, "w"), ensure_ascii=False, indent=0)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # never break the project watcher workflow
        print("jobwatcher crashed:", e)
