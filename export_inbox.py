#!/usr/bin/env python3
"""Small copy of the accepted ads for Shabnam's project page (29 Dec 2026).
Reads seen.json (written by watcher.py), writes inbox.json: the ads of the last 30 hours, and per Istanbul day how many ads were kept and how many the judge turned down.
Never fails the workflow: on any error the old inbox.json stays."""
import json, os, time, collections

HERE = os.path.dirname(os.path.abspath(__file__))
KEEP = ("n", "key", "site", "title", "url", "t", "tag", "score", "why", "price", "bmin", "bmax", "client_days", "bids", "token")


def day(t):
    return time.strftime("%Y-%m-%d", time.gmtime(t + 3 * 3600))


def main():
    seen = json.load(open(os.path.join(HERE, "seen.json"), encoding="utf-8"))
    box, now = seen["__inbox"], int(time.time())
    kept = collections.Counter(day(i["t"]) for i in box["items"])
    no = collections.Counter(day(t) for t in seen.get("__ai_rejected", {}).values() if t > now - 4 * 86400)
    items = []
    for i in box["items"]:
        if i["t"] > now - 30 * 3600:
            d = {k: i.get(k) for k in KEEP}
            d["desc"] = (i.get("desc") or "")[:400] if (i.get("price") or 0) >= 4000000 else ""
            items.append(d)
    out = {"updated": box["updated"], "checked": box.get("checked"), "errors": len(box.get("errors") or []),
           "days": {d: {"kept": kept[d], "rejected": no[d]} for d in sorted(set(kept) | set(no))[-4:]}, "items": items}
    json.dump(out, open(os.path.join(HERE, "inbox.json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print("inbox.json:", len(items), "ads")


if __name__ == "__main__":
    try:
        main()
    except Exception as ex:
        print("inbox.json not written:", ex)
