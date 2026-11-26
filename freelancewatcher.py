#!/usr/bin/env python3
"""Freelancer.com watcher: checks Freelancer's public project API for new
projects that fit Shabnam's services and writes them to freelance_inbox.md
(F1, F2, ...). No Telegram (Shabnam, 26 Nov 2026): Claude's 10:02 run reads
that file every morning instead of the site.

Runs inside the project-watcher workflow; does real work every RUN_EVERY_MIN.
State: freelance_seen.json. First run only records what exists (no flood).
Standard library only. Lock status ("select freelancers only") needs her login,
so it is checked by Claude when she sends the F-number.
"""
import json, os, re, sys, time, html, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "freelance_seen.json")
INBOX = os.path.join(HERE, "freelance_inbox.md")
KEEP_DAYS = 3
RUN_EVERY_MIN = 60
ACTIVE_UNTIL = "2026-12-31"   # she keeps Freelancer while Plus bids last
QUIET_FROM, QUIET_TO = 0, 9   # Istanbul hours with no messages
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
API = "https://www.freelancer.com/api/projects/0.1/projects/active/"

QUERIES = [
    "n8n", "automation", "zapier", "make.com", "ai chatbot", "ai agent", "api integration",
    "google sheets", "apps script", "excel", "dashboard", "data entry", "pdf to excel",
    "landing page", "one page website", "etsy", "shopify product upload",
    "market research", "business plan", "lead list", "crm", "canva", "powerpoint",
]
PRIORITY = re.compile(r"(n8n|automat|zapier|make\.com|chat ?bot|ai agent|\bapi\b|webhook|telegram bot|"
                      r"whatsapp|apps script|google sheet|excel|dashboard|spreadsheet|landing page|"
                      r"one[- ]page|html)", re.I)
EXCLUDE = re.compile(r"(wordpress|woocommerce|\bphp\b|laravel|react|angular|vue|flutter|android|\bios\b|"
                     r"mobile app|unity|game|video|animation|3d|logo design|tattoo|thesis|dissertation|"
                     r"assignment|homework|exam|essay writing|sales (rep|representative|agent)|"
                     r"cold call|telemarketing|appointment setter|commission only|translator|"
                     r"translation|onlyfans|crypto trading bot|captcha)", re.I)
TO_USD = {"USD": 1, "EUR": 1.08, "GBP": 1.27, "AUD": 0.65, "CAD": 0.73, "NZD": 0.6, "SGD": 0.74,
          "INR": 0.012, "HKD": 0.13, "PHP": 0.017, "MXN": 0.055, "SEK": 0.095, "PLN": 0.25, "JPY": 0.0066}
MIN_FIXED_USD, MIN_HOURLY_USD = 10, 5


def get_json(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def fetch(query):
    params = {"query": query, "limit": "30", "compact": "true", "job_details": "true",
              "upgrade_details": "true", "full_description": "false", "sort_field": "time_updated"}
    j = get_json(API + "?" + urllib.parse.urlencode(params))
    return (j.get("result") or {}).get("projects") or []


def usd(project, amount):
    code = ((project.get("currency") or {}).get("code") or "USD").upper()
    return (amount or 0) * TO_USD.get(code, 0)


def judge(p):
    up = p.get("upgrades") or {}
    if any(up.get(k) for k in ("recruiter", "featured", "assisted", "nonpublic", "sealed", "qualified")):
        return False, False
    text = " ".join([p.get("title") or "", p.get("preview_description") or "",
                     " ".join(j.get("name", "") for j in p.get("jobs") or [])])
    if EXCLUDE.search(text):
        return False, False
    b = p.get("budget") or {}
    mx = usd(p, b.get("maximum") or b.get("minimum"))
    hourly = (p.get("type") or "") == "hourly"
    if mx < (MIN_HOURLY_USD if hourly else MIN_FIXED_USD):
        return False, False
    return True, bool(PRIORITY.search(text))


def quiet_now():
    h = time.gmtime(time.time() + 3 * 3600).tm_hour
    return QUIET_FROM <= h < QUIET_TO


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
    data = urllib.parse.urlencode({"chat_id": chat, "text": text[:4000], "parse_mode": "HTML",
                                   "disable_web_page_preview": "true"}).encode()
    try:
        urllib.request.urlopen("https://api.telegram.org/bot%s/sendMessage" % token, data, timeout=30).read()
    except Exception:
        plain = urllib.parse.urlencode({"chat_id": chat, "text": html.unescape(re.sub(r"<[^>]+>", "", text))[:4000],
                                        "disable_web_page_preview": "true"}).encode()
        urllib.request.urlopen("https://api.telegram.org/bot%s/sendMessage" % token, plain, timeout=30).read()


def fmt(p, num, pri):
    e = html.escape
    b = p.get("budget") or {}
    cur = ((p.get("currency") or {}).get("sign") or "$")
    kind = "ساعتی" if (p.get("type") or "") == "hourly" else "ثابت"
    bids = (p.get("bid_stats") or {}).get("bid_count")
    hot = pri and bids is not None and bids <= 5
    tag = ("🔥 " if hot else "") + ("⭐ " if pri else "")
    skills = ", ".join(j.get("name", "") for j in (p.get("jobs") or [])[:6])
    url = "https://www.freelancer.com/projects/" + (p.get("seo_url") or str(p.get("id")))
    desc = (p.get("preview_description") or "")[:350]
    return "\n".join([
        "<b>F%d</b>  %s<b>%s</b>" % (num, tag, e(p.get("title") or "")),
        "Freelancer | %s%s–%s%s (%s)" % (cur, b.get("minimum") or "?", cur, b.get("maximum") or "?", kind) + (" | %s پیشنهاد" % bids if bids is not None else ""),
        e(skills), "", e(desc), "",
        '<a href="%s">باز کردن پروژه</a>' % e(url),
    ])


def entry(p, num, pri):
    b = p.get("budget") or {}
    cur = ((p.get("currency") or {}).get("code") or "USD")
    bids = (p.get("bid_stats") or {}).get("bid_count")
    return {"n": num, "t": int(time.time()), "pri": bool(pri),
            "hot": bool(pri and bids is not None and bids <= 5),
            "title": p.get("title") or "", "kind": (p.get("type") or "fixed"),
            "budget": "%s %s-%s" % (cur, b.get("minimum") or "?", b.get("maximum") or "?"),
            "bids": bids, "skills": ", ".join(j.get("name", "") for j in (p.get("jobs") or [])[:6]),
            "url": "https://www.freelancer.com/projects/" + (p.get("seo_url") or str(p.get("id"))),
            "desc": re.sub(r"\s+", " ", (p.get("preview_description") or ""))[:300]}


def write_inbox(items, note=""):
    ist = lambda t: time.strftime("%Y-%m-%d %H:%M", time.gmtime(t + 3 * 3600))
    out = ["# Freelancer inbox (last %d days, newest first)" % KEEP_DAYS,
           "updated: %s Istanbul" % ist(time.time())]
    if note:
        out.append("note: " + note)
    for e in sorted(items, key=lambda x: -x["n"]):
        mark = ("HOT " if e["hot"] else "") + ("STAR " if e["pri"] else "")
        out += ["", "## F%d %s%s" % (e["n"], mark, e["title"]),
                "- found: %s | %s %s | bids: %s" % (ist(e["t"]), e["budget"], e["kind"], e["bids"]),
                "- skills: " + e["skills"], "- url: " + e["url"], "- " + e["desc"]]
    open(INBOX, "w").write("\n".join(out) + "\n")


def main():
    if time.strftime("%Y-%m-%d") > ACTIVE_UNTIL:
        print("freelancewatcher: inactive")
        return
    st = {"seen": {}, "n": 0, "last_run": 0, "initialized": False, "queue": []}
    if os.path.exists(STATE):
        st.update(json.load(open(STATE)))
    now = time.time()
    st["queue"] = []
    st.setdefault("inbox", [])
    if "--force" not in sys.argv and now - st.get("last_run", 0) < RUN_EVERY_MIN * 60 - 120:
        json.dump(st, open(STATE, "w"), ensure_ascii=False)
        print("freelancewatcher: not due yet")
        return
    found, errors = {}, []
    t0 = time.time()
    for q in QUERIES:
        if time.time() - t0 > 90:
            errors.append("time budget reached")
            break
        try:
            for p in fetch(q):
                found[str(p.get("id"))] = p
        except Exception as ex:
            errors.append("%s: %s" % (q, str(ex)[:80]))
        time.sleep(1.5)
    sent = 0
    for pid, p in found.items():
        if pid in st["seen"]:
            continue
        st["seen"][pid] = int(now)
        if not st.get("initialized"):
            continue
        if now - (p.get("time_submitted") or now) > 2 * 86400:
            continue
        ok, pri = judge(p)
        if not ok:
            continue
        st["n"] = st.get("n", 0) + 1
        st["inbox"].append(entry(p, st["n"], pri))
        sent += 1
    if not st.get("initialized"):
        st["initialized"] = True
        print("freelancewatcher: first run, seeded", len(st["seen"]))
    st["inbox"] = [e for e in st["inbox"] if e["t"] >= now - KEEP_DAYS * 86400]
    write_inbox(st["inbox"], ("site not reachable: " + "; ".join(errors[:3])) if errors and not found else "")
    cutoff = now - 30 * 86400
    st["seen"] = {k: v for k, v in st["seen"].items() if v >= cutoff}
    st["last_run"] = now
    json.dump(st, open(STATE, "w"), ensure_ascii=False)
    print("freelancewatcher: fetched", len(found), "new", sent, "errors", errors[:5])


if __name__ == "__main__":
    try:
        main()
    except Exception as ex:  # never break the project watcher workflow
        print("freelancewatcher crashed:", ex)
