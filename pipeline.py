#!/usr/bin/env python3
"""No12 Marine Theatre listings - v2 reference implementation.

Collect -> verify -> validate -> diff -> proposal -> approve (local artifact) -> rollback.
IMPORTANT: 'approve' creates an APPROVED LOCAL VERSION (files under the state dir).
It does NOT publish anything to GoHighLevel. Publishing is a separate, manual step today.
"""
import argparse, datetime as dt, hashlib, html, json, os, re, sys, tempfile, time, uuid
import urllib.request, urllib.error
from urllib.parse import urlparse, urljoin
from zoneinfo import ZoneInfo

LON = ZoneInfo("Europe/London")
BASE = "https://www.marinetheatre.com"
SOURCE_HOSTS = {"www.marinetheatre.com", "marinetheatre.com"}          # event pages / feed
BOOKING_HOSTS = {"www.ticketsource.co.uk", "ticketsource.co.uk", "www.ticketsource.com", "ticketsource.com"}   # official site links (e.g. /your-visit/) are never booking links
UA = {"User-Agent": "No12-listings-bot/2.0 (+mailto:mail@stayatno12.co.uk)"}
WINDOW_DAYS = 400
PAGE_SIZE = 6              # production cards revealed per step by the loader (display only; the data is never capped)
KICKER = "FIND YOUR NEXT EVENING OUT"
LOADER_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "loader.js")
BACKFILL_DAYS = 30            # WP post-date lower bound: catches posts whose publication date precedes the performance
MAX_PROPOSAL_AGE_H = 72
MAX_COLLECTION_AGE_H = 36   # daily collection: alert if the last successful collection is older than this
LOCK_STALE_S = 1800
REQUEST_DELAY_S = 0.6
MEANINGFUL = ("title", "url", "start_date", "start_time", "time_status", "doors", "status", "booking_url", "booking_label", "category", "summary", "group_id")

# ------------------------------------------------------------------ utilities
def atomic_write(path, data):
    """Write bytes/str atomically: temp file in same dir, fsync, os.replace."""
    if isinstance(data, str): data = data.encode("utf-8")
    d = os.path.dirname(path) or "."; os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp): os.remove(tmp)
        raise

def jdump(o): return json.dumps(o, indent=1, ensure_ascii=False, sort_keys=True, default=str)
def sha(b): return hashlib.sha256(b if isinstance(b, bytes) else b.encode()).hexdigest()
def okurl(u, hosts=None):
    try: p = urlparse(u or "")
    except Exception: return False
    return p.scheme == "https" and bool(p.hostname) and (hosts is None or p.hostname in hosts)

class Lock:
    """Single-writer lock (O_EXCL). Stale locks older than LOCK_STALE_S are reclaimed."""
    def __init__(self, state): self.path = os.path.join(state, ".lock")
    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY); os.write(fd, str(os.getpid()).encode()); os.close(fd); return self
            except FileExistsError:
                if time.time() - os.path.getmtime(self.path) > LOCK_STALE_S: os.remove(self.path); continue
                raise RuntimeError("another run holds the lock; refusing to overlap")
        raise RuntimeError("could not take lock")
    def __exit__(self, *a):
        if os.path.exists(self.path): os.remove(self.path)

# ------------------------------------------------------------------ source access
class _Redirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, hosts): self.hosts = hosts
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not okurl(newurl, self.hosts): raise urllib.error.URLError(f"redirect to disallowed URL blocked: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)

class Source:
    """Rate-limited fetcher restricted to the official host, with redirect validation."""
    def __init__(self, delay=REQUEST_DELAY_S): self.delay = delay; self.last = 0
    def get(self, url):
        if not okurl(url, SOURCE_HOSTS): raise ValueError(f"URL outside official source blocked: {url}")
        wait = self.delay - (time.time() - self.last)
        if wait > 0: time.sleep(wait)
        op = urllib.request.build_opener(_Redirect(SOURCE_HOSTS))
        try:
            r = op.open(urllib.request.Request(url, headers=UA), timeout=30); body = r.read().decode("utf-8", "replace")
            if not okurl(r.geturl(), SOURCE_HOSTS): raise ValueError("final URL outside official source")
            return body, dict(r.headers)
        finally: self.last = time.time()

# ------------------------------------------------------------------ parsing
TIME_RE = re.compile(r"(\d{1,2})(?::(\d\d))?\s*([AaPp])\.?\s*[Mm]\.?")
def parse_time(s):
    m = TIME_RE.search(s or "")
    if not m: return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3).lower()
    if not (1 <= h <= 12 and mi < 60): return None
    h = h % 12 + (12 if ap == "p" else 0); return f"{h:02d}:{mi:02d}"
def clean(s): return html.unescape(re.sub(r"<[^>]+>", " ", s or "")).replace("\xa0", " ").strip()
def clean1(s): return re.sub(r"\s+", " ", clean(s))

STATUS_PATTERNS = [("cancelled", r"\bcancell?ed\b"), ("postponed", r"\bpostponed\b"), ("sold_out", r"\b(sold out|fully booked)\b")]
def detect_status(title, excerpt):
    """Explicit status only, from the event's own h1 prefix or the opening sentence of its own excerpt."""
    t = title.strip()
    for s, pat in STATUS_PATTERNS:
        if re.match(r"^\W*(" + pat[2:-2] + r")\b\s*[:\-–—!]", t, re.I): return s, "title-prefix"
    first = re.split(r"(?<=[.!?])\s", (excerpt or "").strip(), 1)[0]
    for s, pat in STATUS_PATTERNS[:2]:
        if re.search(r"\b(this event|this performance|this show|the event|the performance)\b.{0,40}\b(has been|is|has)\b.{0,15}" + pat[2:-2] + "d?", first, re.I): return s, "excerpt"
    return None, None

def parse_event_page(body):
    """Extract only from the event's own header/booking panel - never from navigation or other events."""
    h1 = re.search(r'<h1 class="event__title">(.*?)</h1>', body, re.S)
    if not h1: raise ValueError("event page has no event title block")
    out = {"title": clean1(h1.group(1))}
    d = re.search(r'<p class="event__date">(.*?)</p>', body, re.S)
    out["date"] = None
    if d:
        try: out["date"] = dt.datetime.strptime(clean1(d.group(1)), "%A %d %B %Y").date().isoformat()
        except ValueError: pass
    ex = re.search(r'<p class="event__excerpt[^"]*">(.*?)</p>', body, re.S); out["excerpt"] = clean1(ex.group(1)) if ex else ""
    cat = re.search(r'<p class="event__category">(.*?)</p>', body, re.S)
    out["categories"] = [clean1(c) for c in re.findall(r"<a [^>]*>(.*?)</a>", cat.group(1), re.S)] if cat else []
    bs = body.find('class="event__booking'); be = body.find('class="event__content', bs if bs >= 0 else 0)
    panel = body[bs: be if be > bs else len(body)] if bs >= 0 else ""
    rows = {clean1(k).lower(): clean1(v) for k, v in re.findall(r"<th>(.*?)</th>\s*<td>(.*?)</td>", panel, re.S)}
    out["rows"] = rows
    out["doors"] = next((v for k, v in rows.items() if re.search(r"bar opens|doors", k)), None)
    out["starts"] = rows.get("starts")
    out["ends"] = next((v for k, v in rows.items() if re.match(r"(ends|finish)", k)), None)
    out["free"] = bool(re.search(r"free (entry|event)", panel, re.I))
    out["tickets"] = [u for u in re.findall(r'href="(https?://[^"]+)"', panel)]
    out["priced"] = "\u00a3" in panel
    mc = re.search(r'<main class="event__content">(.*?)</main>', body, re.S)
    out["content_text"] = re.sub(r"\s+", " ", clean(mc.group(1))).strip().lower() if mc else ""
    return out

def local_start(date_iso, hhmm):
    """Naive local -> aware Europe/London, detecting DST gaps/folds. Returns (iso, problem)."""
    naive = dt.datetime.fromisoformat(f"{date_iso}T{hhmm}:00")
    a0 = naive.replace(tzinfo=LON, fold=0); a1 = naive.replace(tzinfo=LON, fold=1)
    rt = a0.astimezone(dt.timezone.utc).astimezone(LON).replace(tzinfo=None)
    if rt != naive: return a0.isoformat(), "nonexistent local time (clocks go forward)"
    if a0.utcoffset() != a1.utcoffset(): return a0.isoformat(), "ambiguous local time (clocks go back)"
    return a0.isoformat(), None

STATUS_PREFIX = re.compile(r"^\W*(cancell?ed|postponed|sold out|fully booked)\s*[:\-\u2013\u2014!]\s*", re.I)
def strip_status(title): return STATUS_PREFIX.sub("", title).strip() or title

def content_fingerprint(ev):
    """Fingerprint of the event's own description text. Too little text = cannot identify reliably = None."""
    txt = ((ev or {}).get("excerpt", "") + " " + (ev or {}).get("content_text", "")).strip().lower()
    return hashlib.sha1(txt.encode()).hexdigest()[:16] if len(txt) >= 80 else None

def group_id_for(r, fp):
    """Same production ONLY IF slug root, normalised title and description fingerprint all agree. Otherwise its own production."""
    if not fp: return r["id"]
    root = re.sub(r"-\d+$", "", r["slug"]); norm = re.sub(r"[^a-z0-9]+", "", r["title_base"].lower())
    return "grp-" + hashlib.sha1(f"{root}|{norm}|{fp}".encode()).hexdigest()[:10]

def attach_status_performances(recs):
    """A cancelled/postponed performance usually carries a different notice, so its description fingerprint differs from its siblings.
    Join it to a production only when slug root and title match exactly ONE production already identified by description. Otherwise it stays separate."""
    key = lambda r: (re.sub(r"-\d+$", "", r.get("slug", "")), re.sub(r"[^a-z0-9]+", "", r.get("title_base", "").lower()))
    base = {}
    for r in recs:
        if r.get("status") not in ("cancelled", "postponed") and str(r.get("group_id", "")).startswith("grp-"): base.setdefault(key(r), set()).add(r["group_id"])
    for r in recs:
        if r.get("status") in ("cancelled", "postponed") and len(base.get(key(r), ())) == 1: r["group_id"] = next(iter(base[key(r)]))

# ------------------------------------------------------------------ collection
def collect(now, src, prev_records=None):
    """Return (records, report_facts). now must be tz-aware Europe/London."""
    today = now.date(); prev = {r["id"]: r for r in (prev_records or [])}
    facts = {"detail_failures": [], "date_mismatches": [], "time_mismatches": [], "dst_issues": [],
             "tile_crosscheck": [], "outside_window": 0, "feed_total": 0, "candidates": 0, "feed_note": []}
    after = (today - dt.timedelta(days=BACKFILL_DAYS)).isoformat() + "T00:00:00"
    before = (today + dt.timedelta(days=WINDOW_DAYS + 1)).isoformat() + "T00:00:00"
    posts, pg = [], 1
    while True:
        body, hdr = src.get(f"{BASE}/wp-json/wp/v2/posts?per_page=100&page={pg}&orderby=date&order=asc&after={after}&before={before}"
                            "&_fields=id,link,title,date,modified,categories,status")
        batch = json.loads(body); posts += batch
        total_pages = int({k.lower(): v for k, v in hdr.items()}.get("x-wp-totalpages", pg))
        if pg >= total_pages or not batch: break
        pg += 1
    facts["feed_total"] = len(posts)
    cats = {c["id"]: c["name"] for c in json.loads(src.get(f"{BASE}/wp-json/wp/v2/categories?per_page=100&_fields=id,name")[0])}
    tiles = re.findall(r'class="event-tile__title">\s*<a href="([^"]+)"', src.get(f"{BASE}/whats-on/")[0])
    feed_links = {p["link"] for p in posts}
    facts["tile_crosscheck"] = [u for u in tiles if u not in feed_links]
    posts = [p for p in posts if p.get("status") == "publish" and okurl(p.get("link"), SOURCE_HOSTS)]
    facts["candidates"] = len(posts)
    recs = []
    for p in posts:
        wp = dt.datetime.fromisoformat(p["date"]); wp_date, wp_time = wp.date().isoformat(), wp.strftime("%H:%M")
        r = {"id": f"mt-{p['id']}", "url": p["link"], "venue": "Marine Theatre, Lyme Regis", "wp_date": p["date"], "source_modified": p["modified"],
             "source_checked_at": now.isoformat(), "end": None, "detail_error": None, "date_check": "unverified", "time_check": "unverified",
             "verification": "feed-only"}
        title_feed = clean1(p["title"]["rendered"]); r["feed_title"] = title_feed
        ev = None
        try:
            ev = parse_event_page(src.get(p["link"])[0])
        except Exception as ex:
            r["detail_error"] = f"{type(ex).__name__}: {str(ex)[:160]}"
            facts["detail_failures"].append({"id": r["id"], "url": p["link"], "error": r["detail_error"]})
        r["title"] = (ev or {}).get("title") or title_feed
        names = (ev or {}).get("categories") or [cats[c] for c in p.get("categories", []) if c in cats]
        r["category"] = " / ".join(names) or None
        if ev:
            r["verification"] = "event-page"
            if ev["date"]:
                r["start_date"] = ev["date"]
                r["date_check"] = "match" if ev["date"] == wp_date else "mismatch"
                if r["date_check"] == "mismatch": facts["date_mismatches"].append({"id": r["id"], "title": r["title"], "event_page": ev["date"], "feed": wp_date})
            else:
                r["start_date"] = wp_date; r["date_check"] = "unverified"   # no readable date on page
            st = parse_time(ev["starts"]); r["doors"] = ev["doors"]
            if st and r["date_check"] != "mismatch":
                if st == wp_time: r["start_time"], r["time_check"] = st, "match"
                else:
                    r["start_time"], r["time_check"] = None, "mismatch"
                    facts["time_mismatches"].append({"id": r["id"], "title": r["title"], "event_page": st, "feed": wp_time})
            else:
                r["start_time"] = None
                if st and r["date_check"] == "mismatch": r["time_check"] = "unverified"
            r["status"], r["status_source"] = detect_status(ev["title"], ev["excerpt"])
            tk = [u for u in ev["tickets"] if okurl(u, BOOKING_HOSTS)]
            r["booking_url"] = tk[0] if tk else None
            free = ev["free"]; r["content_fp"] = content_fingerprint(ev)
            r["booking_label"] = None if not r["booking_url"] else ("Theatre tickets" if ev["priced"] else "Booking / reservation details")
        else:
            r["start_date"] = wp_date; r["start_time"] = None; r["doors"] = None
            r["status"], r["status_source"] = detect_status(title_feed, ""); r["booking_url"] = None; r["booking_label"] = None; r["content_fp"] = None; free = False
            old = prev.get(r["id"])        # preserve previously VERIFIED fields only if the WHOLE feed entry is unchanged
            unchanged = bool(old) and old.get("time_check") == "match" and old.get("wp_date") == p["date"] and old.get("source_modified") == p["modified"] and old.get("feed_title") == title_feed
            if unchanged:
                for k in ("start_time", "doors", "booking_url", "booking_label", "date_check", "time_check", "content_fp", "free"): r[k] = old.get(k)
                if r["status"] is None: r["status"], r["status_source"] = old.get("status"), old.get("status_source")   # a status in the current feed title always wins
                r["verification"] = "carried-forward"; r["fields_verified_at"] = old.get("fields_verified_at") or old.get("source_checked_at")
        r["slug"] = urlparse(p["link"]).path.strip("/").split("/")[-1]; r["title_base"] = strip_status(r["title"])
        r["group_id"] = group_id_for(r, r.get("content_fp"))
        if ev: r["fields_verified_at"] = now.isoformat()
        r.setdefault("fields_verified_at", None)
        r["time_status"] = "verified" if r.get("start_time") else "tba"
        r["free"] = bool(free) if ev else r.get("free", False)
        r["summary"] = f"{r['category'] or 'Event'} at the Marine Theatre, Lyme Regis." + (" Free entry." if r["free"] else "")
        if r["start_time"]:
            r["start"], prob = local_start(r["start_date"], r["start_time"])
            if prob: facts["dst_issues"].append({"id": r["id"], "title": r["title"], "problem": prob, "when": f"{r['start_date']} {r['start_time']}"})
        else: r["start"] = None
        if is_expired(r, now) or dt.date.fromisoformat(r["start_date"]) > today + dt.timedelta(days=WINDOW_DAYS):
            facts["outside_window"] += 1; continue          # fetched for discovery only; never stored or rendered
        recs.append(r)
    attach_status_performances(recs)
    return recs, facts

# ------------------------------------------------------------------ expiry / visibility
def cutoff(r):
    """Instant after which a record is no longer shown (local time)."""
    end = r.get("end")
    if end:
        e = dt.datetime.fromisoformat(end)
        return e if "T" in end else dt.datetime.combine(e.date(), dt.time(23, 59, 59), tzinfo=LON)
    if r.get("start"): return dt.datetime.fromisoformat(r["start"])
    return dt.datetime.combine(dt.date.fromisoformat(r["start_date"]), dt.time(23, 59, 59), tzinfo=LON)   # date-only / TBA time

def is_expired(r, now): return cutoff(r) < now
def sort_key(r): return (r["start_date"], r.get("start_time") or "99:99", r["id"])
def visible(recs, now):
    """Every unexpired, not-twice-missing performance, in date order. Deliberately uncapped."""
    return sorted([r for r in recs if not is_expired(r, now) and r.get("missing_runs", 0) < 2], key=sort_key)

# ------------------------------------------------------------------ validation / dedupe / diff
def dedupe(recs):
    seen, out, dups = {}, [], []
    for r in sorted(recs, key=lambda r: r["id"]):
        k = (r["url"], r["start_date"], r.get("start_time"))
        if k in seen: dups.append({"dropped": r["id"], "kept": seen[k], "title": r["title"]}); continue
        seen[k] = r["id"]; out.append(r)
    return out, dups

def validate(recs, prev, now, facts):
    err, warn = [], []
    if not recs: err.append("Empty programme: no performances collected")
    for r in recs:
        for f in ("id", "title", "url", "start_date"):
            if not r.get(f): err.append(f"{r.get('id')}: missing {f}")
        try:
            d = dt.date.fromisoformat(r["start_date"])
            if d < now.date() - dt.timedelta(days=1) or d > now.date() + dt.timedelta(days=WINDOW_DAYS + 2): warn.append(f"{r['id']} {r['title']}: date {d} outside the {WINDOW_DAYS}-day window")
        except Exception: err.append(f"{r.get('id')}: unparseable date {r.get('start_date')!r}")
        if not okurl(r.get("url"), SOURCE_HOSTS): err.append(f"{r['id']}: event URL is not an https official-site URL")
        if r.get("booking_url") and not okurl(r["booking_url"], BOOKING_HOSTS): err.append(f"{r['id']}: booking URL not on an allowed host")
        if r["time_status"] == "tba" and not r.get("detail_error") and r.get("time_check") != "mismatch": warn.append(f"{r['id']} {r['title']}: no start time published - will render 'Time to be announced'")
    for f in facts["detail_failures"]: warn.append(f"{f['id']}: event page could not be checked ({f['error']}) - NOT fully verified")
    for m in facts["date_mismatches"]: warn.append(f"DATE MISMATCH {m['id']} {m['title']}: event page {m['event_page']} vs feed {m['feed']} (event page used; time withheld)")
    for m in facts["time_mismatches"]: warn.append(f"TIME MISMATCH {m['id']} {m['title']}: event page {m['event_page']} vs feed {m['feed']} (time withheld -> 'Time to be announced')")
    for m in facts["dst_issues"]: warn.append(f"DST {m['id']} {m['title']}: {m['problem']} at {m['when']}")
    for u in facts["tile_crosscheck"]: warn.append(f"Listed on the official What's On page but not among feed candidates: {u}")
    if prev and len(prev) >= 10:
        live_prev = [p for p in prev if not is_expired(p, now)]
        if live_prev and len(recs) < 0.7 * len(live_prev): warn.append(f"SUBSTANTIAL REDUCTION: {len(live_prev)} unexpired listings before, {len(recs)} now")
    return err, warn

def diff(prev, new, now):
    o = {r["id"]: r for r in prev}; n = {r["id"]: r for r in new}
    added = [n[i] for i in n if i not in o]
    changed = []
    for i in n:
        if i in o:
            ch = {k: (o[i].get(k), n[i].get(k)) for k in MEANINGFUL if o[i].get(k) != n[i].get(k)}
            if ch: changed.append({"id": i, "title": n[i]["title"], "changes": ch})
    gone = [o[i] for i in o if i not in n]
    return {"added": added, "changed": changed,
            "expired_normally": [r for r in gone if is_expired(r, now)],
            "missing_future": [r for r in gone if not is_expired(r, now)]}

def carry_changed_at(prev, new, now):
    o = {r["id"]: r for r in prev}
    for r in new:
        old = o.get(r["id"])
        same = old and all(old.get(k) == r.get(k) for k in MEANINGFUL)
        r["changed_at"] = old["changed_at"] if same else now.isoformat()

# ------------------------------------------------------------------ rendering
CSS = """<style>
#no12-marine-listings{--no12-marine-charcoal:#222831;--no12-marine-turq:#00adb5;--no12-marine-off:#eeeeee;box-sizing:border-box;width:100%;max-width:none;margin:0;padding:0;background:transparent;color:var(--no12-marine-charcoal);font-family:'Montserrat',sans-serif;line-height:1.6}
#no12-marine-listings *{box-sizing:border-box}
#no12-marine-listings .no12-marine-title{font-family:'Montserrat Alternates','Montserrat',sans-serif;font-weight:600;font-size:clamp(30px,4vw,52px);line-height:1.15;letter-spacing:-.035em;margin:0 0 16px;color:var(--no12-marine-charcoal)}
#no12-marine-listings .no12-marine-meta{margin:0 0 20px;font-size:14px}
#no12-marine-listings .no12-marine-filters{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 16px;padding:0}
#no12-marine-listings .no12-marine-filter,#no12-marine-listings .no12-marine-more{font-family:'Montserrat',sans-serif;font-size:14px;font-weight:600;line-height:1.2;min-height:44px;max-width:100%;padding:10px 16px;border:2px solid var(--no12-marine-charcoal);border-radius:8px;background:#fff;color:var(--no12-marine-charcoal);cursor:pointer}
#no12-marine-listings .no12-marine-filter[aria-pressed="true"],#no12-marine-listings .no12-marine-more{background:var(--no12-marine-charcoal);color:#fff}
#no12-marine-listings .no12-marine-count{margin:0 0 16px;font-size:14px;min-height:1.6em}
#no12-marine-listings .no12-marine-list{list-style:none;margin:0 0 24px;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,320px),1fr));gap:24px}
#no12-marine-listings .no12-marine-card{min-width:0;margin:0;background:#fff;border-top:4px solid var(--no12-marine-turq);border-radius:8px;padding:24px;overflow-wrap:anywhere}
#no12-marine-listings .no12-marine-event-title{font-family:'Montserrat Alternates','Montserrat',sans-serif;font-weight:600;font-size:clamp(18px,2.2vw,22px);line-height:1.3;letter-spacing:-.02em;margin:0 0 8px;color:var(--no12-marine-charcoal)}
#no12-marine-listings .no12-marine-cat{margin:0 0 8px;font-size:12px;font-weight:600;letter-spacing:.08em;text-transform:uppercase}
#no12-marine-listings .no12-marine-summary{margin:0 0 12px;font-size:14px}
#no12-marine-listings .no12-marine-dates{list-style:none;margin:0;padding:0}
#no12-marine-listings .no12-marine-date{margin:0;padding:14px 0;border-top:1px solid #d9d9d9}
#no12-marine-listings .no12-marine-when{margin:0 0 8px;font-size:14px;font-weight:600}
#no12-marine-listings .no12-marine-badge{margin:0 0 8px}
#no12-marine-listings .no12-marine-status{display:inline-block;background:var(--no12-marine-charcoal);color:#fff;padding:3px 9px;border-radius:4px;font-size:13px;font-weight:700}
#no12-marine-listings .no12-marine-actions{display:flex;flex-wrap:wrap;gap:8px;margin:0}
#no12-marine-listings a.no12-marine-btn{display:inline-flex;align-items:center;justify-content:center;min-height:44px;max-width:100%;padding:10px 16px;border:2px solid var(--no12-marine-charcoal);border-radius:8px;background:var(--no12-marine-charcoal);color:#fff;font-size:14px;font-weight:600;text-align:center;text-decoration:none}
#no12-marine-listings a.no12-marine-btn-alt{background:#fff;color:var(--no12-marine-charcoal);border-color:var(--no12-marine-turq)}
#no12-marine-listings .no12-marine-more-wrap{margin:0 0 24px;text-align:center}
#no12-marine-listings .no12-marine-note,#no12-marine-listings .no12-marine-empty,#no12-marine-listings .no12-marine-refresh-note{margin:0 0 16px;font-size:14px}
#no12-marine-listings .no12-marine-note a,#no12-marine-listings .no12-marine-empty a{color:var(--no12-marine-charcoal);text-decoration:underline;text-underline-offset:4px}
#no12-marine-listings button:focus-visible,#no12-marine-listings a:focus-visible{outline:3px solid #00838b;outline-offset:3px}
#no12-marine-listings .no12-marine-event-title:focus{outline:3px solid #00838b;outline-offset:4px}
#no12-marine-listings .no12-marine-sr{position:absolute;width:1px;height:1px;margin:-1px;padding:0;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap;border:0}
@media(max-width:600px){#no12-marine-listings .no12-marine-list{grid-template-columns:1fr;gap:16px}#no12-marine-listings .no12-marine-card{padding:20px}#no12-marine-listings .no12-marine-filter{flex:1 1 auto}}
</style>"""
STATUS_TEXT = {"sold_out": "Sold out / fully booked, according to the Marine Theatre", "cancelled": "Cancelled", "postponed": "Postponed - see the Marine Theatre for new dates"}
MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
E = lambda x: html.escape(str(x), quote=True)

def fmt_date(iso):
    d = dt.date.fromisoformat(iso); return f"{d.strftime('%A')} {d.day} {MONTH_NAMES[d.month - 1]} {d.year}"
def fmt_time(t):
    if not t: return "Time to be announced"
    h, m = map(int, t.split(":")); return f"Starts {(h % 12) or 12}{'' if m == 0 else f':{m:02d}'}{'am' if h < 12 else 'pm'}"

def perf_dict(r):
    """One performance as published to the page/feed. Status is per performance; a status removes only THIS performance's ticket link."""
    st = r.get("status"); has = bool(r.get("booking_url")) and not st
    return {"id": r["id"], "url": r["url"], "date": r["start_date"], "time": r.get("start_time"), "doors": r.get("doors") if r.get("start_time") else None,
            "cutoff": cutoff(r).isoformat(), "status": st, "booking_url": r["booking_url"] if has else None,
            "booking_label": (r.get("booking_label") or "Booking / reservation details") if has else None}

def productions(recs, now):
    """Group unexpired performances into productions by the verified group_id. Full programme, no cap."""
    groups = {}
    for r in visible(recs, now): groups.setdefault(r.get("group_id") or r["id"], []).append(r)
    out = []
    for gid, rs in groups.items():
        f = rs[0]
        out.append({"id": gid, "title": f.get("title_base") or f["title"], "category": f.get("category"), "summary": f["summary"], "performances": [perf_dict(r) for r in rs]})
    out.sort(key=lambda p: (p["performances"][0]["date"], p["performances"][0]["time"] or "99:99", p["id"]))
    return out

def public_feed(recs, checked_iso, now, vid=None):
    """Public JSON (schema 2) used for the embedded snapshot AND the future hosted feed. Identical interface, full dataset."""
    return {"schema": 2, "version": vid, "source_checked_at": checked_iso, "generated_at": now.isoformat(), "productions": productions(recs, now)}

def json_for_script(o):
    return json.dumps(o, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")

def card_html(p):
    t = E(p["title"]); rows = []
    for x in p["performances"]:
        ds = fmt_date(x["date"]); who = f' for {t}, {E(ds)}'
        door = f" · Doors/bar {E(x['doors'])}" if x.get("doors") else ""
        badge = f'<p class="no12-marine-badge"><span class="no12-marine-status">{E(STATUS_TEXT[x["status"]])}</span></p>' if x["status"] else ""
        info = "Official event information" if x["status"] else "Event details"
        links = f'<a class="no12-marine-btn no12-marine-btn-alt" href="{E(x["url"])}" rel="noopener">{info}<span class="no12-marine-sr">{who}</span></a>'
        if x["booking_url"]:
            links += f'<a class="no12-marine-btn" href="{E(x["booking_url"])}" rel="noopener">{E(x["booking_label"])}<span class="no12-marine-sr">{who} (bought from the Marine Theatre; not included in a Stay at No.12 booking)</span></a>'
        rows.append(f'<li class="no12-marine-date" data-no12-cutoff="{E(x["cutoff"])}"><p class="no12-marine-when"><time datetime="{E(x["date"])}">{E(ds)}</time> · {E(fmt_time(x["time"]))}{door}</p>{badge}<p class="no12-marine-actions">{links}</p></li>')
    return (f'<li class="no12-marine-card" data-no12-group="{E(p["id"])}"><h3 class="no12-marine-event-title" tabindex="-1">{t}</h3>'
            + (f'<p class="no12-marine-cat">{E(p["category"])}</p>' if p.get("category") else "") + f'<p class="no12-marine-summary">{E(p["summary"])}</p><ul class="no12-marine-dates">{"".join(rows)}</ul></li>')

def render_html(recs, checked_iso, now):
    """Component: scoped CSS + the complete static snapshot (readable and linkable with no JavaScript) + the same data as JSON for the loader."""
    feed = public_feed(recs, checked_iso, now)
    prods = feed["productions"]
    body = (f'<ul class="no12-marine-list">{"".join(card_html(p) for p in prods)}</ul>' if prods else
            '<p class="no12-marine-empty">We could not verify any upcoming listings just now. Please see the <a href="https://www.marinetheatre.com/" rel="noopener">official Marine Theatre programme</a>.</p>')
    cd = dt.datetime.fromisoformat(checked_iso).astimezone(LON); cds = f"{cd.day} {MONTH_NAMES[cd.month - 1]} {cd.year}"
    return (CSS + '\n<section id="no12-marine-listings" aria-labelledby="no12-marine-listings-title">'
            '<h2 class="no12-marine-title" id="no12-marine-listings-title">Coming up at the Marine Theatre</h2>'
            f'<p class="no12-marine-meta">Programme last checked: {E(cds)}</p><div class="no12-marine-app">{body}</div>'
            '<p class="no12-marine-note">Dates and programmes can change. Please confirm details and tickets with the Marine Theatre. Theatre tickets are bought from the Marine Theatre and are not included in a Stay at No.12 booking.</p>'
            '<p class="no12-marine-note"><a href="https://www.marinetheatre.com/" rel="noopener">See the complete programme on the Marine Theatre website</a></p>'
            f'<script type="application/json" id="no12-marine-snapshot">{json_for_script(feed)}</script></section>\n')

def load_loader():
    with open(LOADER_FILE, encoding="utf-8") as f: return f.read()

def render_block(component_html, loader_text):
    """THE paste-ready replacement for the whole programme element: one #mt-programme wrapper, one component, one loader."""
    return ('<!-- Marine Theatre programme: replaces the ENTIRE existing mt-programme element. Do not nest it inside another mt-programme wrapper. -->\n'
            f'<section class="no12-mt mt-pad" id="mt-programme"><div class="mt-wrap"><p class="mt-kicker">{E(KICKER)}</p>\n{component_html}'
            f'<script>\n{loader_text.strip()}\n</script></div></section>\n')

# ------------------------------------------------------------------ state: proposals + versions
class Store:
    def __init__(self, root): self.root = root
    p = lambda self, *a: os.path.join(self.root, *a)
    def current_id(self):
        f = self.p("current.json"); return json.load(open(f))["version"] if os.path.exists(f) else None
    def load_version(self, vid):
        d = self.p("versions", vid)
        if not os.path.isdir(d): raise KeyError(f"unknown version {vid}")
        return {"dataset": json.load(open(f"{d}/dataset.json")), "html": open(f"{d}/listings.html", "rb").read(), "manifest": json.load(open(f"{d}/manifest.json"))}
    def current_records(self):
        c = self.current_id(); return self.load_version(c)["dataset"]["records"] if c else []
    def write_version(self, kind, records, html_text, now, extra, block_text=None):
        vid = now.strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]; d = self.p("versions", vid)
        atomic_write(f"{d}/approved.json", jdump(public_feed(records, extra.get("source_checked_at") or now.isoformat(), now, vid)))
        data = jdump({"records": records}); h = html_text.encode()
        man = {"version": vid, "kind": kind, "created_at": now.isoformat(), "dataset_sha256": sha(data), "html_sha256": sha(h), "published_to_ghl": False, **extra}
        if block_text is not None: atomic_write(f"{d}/block.html", block_text); man["block_sha256"] = sha(block_text)
        atomic_write(f"{d}/dataset.json", data); atomic_write(f"{d}/listings.html", h); atomic_write(f"{d}/manifest.json", jdump(man))
        return vid, man
    def set_current(self, vid, now, why):
        d = self.p("versions", vid)      # the files the website/loader serve: copied byte-for-byte from the chosen version
        atomic_write(self.p("published", "approved.json"), open(f"{d}/approved.json", "rb").read()); atomic_write(self.p("published", "listings.html"), open(f"{d}/listings.html", "rb").read())
        if os.path.exists(f"{d}/block.html"): atomic_write(self.p("published", "block.html"), open(f"{d}/block.html", "rb").read())
        atomic_write(self.p("current.json"), jdump({"version": vid, "set_at": now.isoformat(), "why": why}))
        hist = self.p("history.jsonl"); line = json.dumps({"at": now.isoformat(), "version": vid, "why": why}) + "\n"
        atomic_write(hist, (open(hist).read() if os.path.exists(hist) else "") + line)
    def fail_log(self, now, msg):
        f = self.p("failures.log"); atomic_write(f, (open(f).read() if os.path.exists(f) else "") + f"{now.isoformat()} {msg}\n")

def coverage_lines(prop):
    now = dt.datetime.fromisoformat(prop["created_at"]); prods = productions(prop["records"], now)
    perfs = [x for p in prods for x in p["performances"]]; months = {}
    for x in perfs: months[x["date"][:7]] = months.get(x["date"][:7], 0) + 1
    multi = [p for p in prods if len(p["performances"]) > 1]
    titles = {}
    for p in prods: titles.setdefault(re.sub(r"[^a-z0-9]+", "", p["title"].lower()), []).append(p)
    L = [f"- {len(prods)} productions, {len(perfs)} performances.", "- By month: " + ", ".join(f"{MONTH_NAMES[int(k[5:]) - 1]} {k[:4]}: {v}" for k, v in sorted(months.items())),
         f"- Productions grouped from several performances: {len(multi)}"]
    for p in multi: L.append(f"  - {p['title']}: {len(p['performances'])} performances ({p['performances'][0]['date']} to {p['performances'][-1]['date']}); statuses: " + ", ".join(sorted({x['status'] or 'on sale' for x in p['performances']})))
    sep = [v for v in titles.values() if len(v) > 1]
    L.append(f"- Same title kept SEPARATE because slug root or description differed (check these are not one show): {len(sep)}")
    for v in sep: L.append(f"  - {v[0]['title']}: {len(v)} separate cards")
    return L

def build_report(prop):
    d, w, f = prop["diff"], prop["warnings"], prop["facts"]; rows = lambda xs: "\n".join(xs) or "- none"
    nl = lambda r: f"- {r['title']} - {r['start_date']} {r.get('start_time') or '(time TBA)'} [{r['id']}]"
    L = [f"# Marine Theatre listings - review report", f"Proposal `{prop['proposal_id']}` · based on version `{prop['base_version']}` · created {prop['created_at']}",
         f"Valid for approval until {prop['expires_at']} (older proposals need a fresh collection).", "",
         f"## Summary\n- Collected {len(prop['records'])} performances ({f['feed_total']} feed entries, {f['candidates']} candidates fetched, {f.get('outside_window', 0)} already finished or beyond the {WINDOW_DAYS}-day window and not stored).\n- Added {len(d['added'])} · changed {len(d['changed'])} · expired normally {len(d['expired_normally'])} · **unexpectedly missing future {len(d['missing_future'])}**.\n- Event-page checks failed: {len(f['detail_failures'])} · date mismatches: {len(f['date_mismatches'])} · time mismatches: {len(f['time_mismatches'])} · duplicates dropped: {len(prop['duplicates'])}.", "",
         "## Needs attention", rows([f"- ⚠ {x}" for x in w]), "",
         "## Event-page failures (records NOT fully verified)", rows([f"- {x['id']} {x['url']}: {x['error']}" for x in f["detail_failures"]]), "",
         "## Added", rows([nl(r) for r in d["added"]]), "",
         "## Changed (dates, times, status, links, visitor-facing summary)", rows([f"- {c['title']} [{c['id']}]: " + "; ".join(f"{k}: {a!r} -> {b!r}" for k, (a, b) in c["changes"].items()) for c in d["changed"]]), "",
         "## Unexpectedly missing future performances (NOT treated as cancelled; kept for 1 run, dropped after 2 consecutive misses)", rows([nl(r) for r in d["missing_future"]]), "",
         "## Expired normally", rows([nl(r) for r in d["expired_normally"]]), "",
         "## Cancelled / postponed / sold out (explicit statements only)", rows([f"- {r['title']} {r['start_date']}: **{r['status']}** (from {r.get('status_source')})" for r in prop["records"] if r.get("status")]), "",
         "## Duplicates dropped", rows([f"- {x['dropped']} duplicates {x['kept']} ({x['title']})" for x in prop["duplicates"]]), "",
         "## Programme coverage (everything below is published; nothing is capped)", *coverage_lines(prop),
         "## Preview", "The complete programme as at proposal time is in `preview.html` beside this report. Approval re-renders at approval time and drops anything that has passed."]
    return "\n".join(L) + "\n"

# ------------------------------------------------------------------ commands
def cmd_propose(store, now, src):
    with Lock(store.root):
        prev = store.current_records(); base = store.current_id()
        try: recs, facts = collect(now, src, prev)
        except Exception as ex:
            store.fail_log(now, f"RETRIEVAL FAILED: {type(ex).__name__}: {str(ex)[:300]}")
            return {"status": "failed", "stage": "retrieval", "reason": str(ex)[:300], "published_version_unchanged": base}
        recs, dups = dedupe(recs)
        err, warn = validate(recs, prev, now, facts)
        if err:
            store.fail_log(now, "VALIDATION FAILED: " + " | ".join(err[:10])); return {"status": "failed", "stage": "validation", "reasons": err, "published_version_unchanged": base}
        d = diff(prev, recs, now)
        if prev and not (d["added"] or d["changed"] or d["missing_future"] or warn):
            atomic_write(store.p("last_success.json"), jdump({"at": now.isoformat(), "result": "no_changes", "base_version": base}))
            return {"status": "no_changes", "base_version": base, "expired_normally": len(d["expired_normally"]), "note": "Nothing new to review. Published content is unchanged."}
        for r in d["missing_future"]:      # carry forward, never label cancelled
            c = dict(r); c["missing_runs"] = r.get("missing_runs", 0) + 1
            if c["missing_runs"] < 2: recs.append(c)
            warn.append(f"MISSING FUTURE {r['id']} {r['title']} ({r['start_date']}): absent from this collection; missing_runs={c['missing_runs']} - not marked cancelled")
        for r in recs: r.setdefault("missing_runs", 0)
        carry_changed_at(prev, recs, now)
        pid = now.strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]
        prop = {"proposal_id": pid, "base_version": base, "created_at": now.isoformat(), "expires_at": (now + dt.timedelta(hours=MAX_PROPOSAL_AGE_H)).isoformat(),
                "records": recs, "diff": d, "warnings": warn, "facts": facts, "duplicates": dups, "source_checked_at": now.isoformat()}
        prop["records_sha256"] = sha(jdump(recs)); prev_html = render_html(recs, now.isoformat(), now)
        try: prev_html = render_block(prev_html, load_loader())
        except OSError: pass
        base_dir = store.p("proposals", pid)
        atomic_write(store.p("last_success.json"), jdump({"at": now.isoformat(), "result": "proposal", "proposal_id": pid, "base_version": base}))
        atomic_write(f"{base_dir}/proposal.json", jdump(prop)); atomic_write(f"{base_dir}/review-report.md", build_report(prop)); atomic_write(f"{base_dir}/preview.html", prev_html)
        return {"status": "pending_review", "proposal_id": pid, "base_version": base, "added": len(d["added"]), "changed": len(d["changed"]),
                "expired_normally": len(d["expired_normally"]), "missing_future": len(d["missing_future"]), "warnings": len(warn), "report": f"{base_dir}/review-report.md"}

def cmd_approve(store, now, pid):
    with Lock(store.root):
        f = store.p("proposals", pid, "proposal.json")
        if not os.path.exists(f): return {"status": "rejected", "reason": f"unknown proposal {pid}"}
        prop = json.load(open(f))
        if sha(jdump(prop["records"])) != prop["records_sha256"]: return {"status": "rejected", "reason": "proposal content changed since it was reviewed"}
        if prop["base_version"] != store.current_id(): return {"status": "rejected", "reason": "stale: the published version changed since this proposal was made; run a fresh collection"}
        if now > dt.datetime.fromisoformat(prop["expires_at"]): return {"status": "rejected", "reason": f"proposal older than {MAX_PROPOSAL_AGE_H}h; run a fresh collection"}
        recs = prop["records"]
        err, _ = validate(recs, [], now, {"detail_failures": [], "date_mismatches": [], "time_mismatches": [], "dst_issues": [], "tile_crosscheck": []})
        err = [e for e in err if not e.startswith("Empty")]
        shown = visible(recs, now)
        if err: return {"status": "rejected", "reason": "revalidation failed", "errors": err}
        if not shown: return {"status": "rejected", "reason": "no unexpired listings remain at approval time; refusing to replace working content with an empty section"}
        html_text = render_html(recs, prop["source_checked_at"], now)
        try: loader_text = load_loader()
        except OSError as e: return {"status": "rejected", "reason": f"loader.js not found next to the script: {e}"}
        block = render_block(html_text, loader_text)
        expired_since = [r["id"] for r in visible(recs, dt.datetime.fromisoformat(prop["created_at"])) if is_expired(r, now)]
        vid, man = store.write_version("approved", recs, html_text, now, {"proposal_id": pid, "base_version": prop["base_version"], "source_checked_at": prop["source_checked_at"], "rendered_at": now.isoformat(), "expired_since_proposal": expired_since, "shown_ids": [r["id"] for r in shown], "loader_sha256": sha(loader_text)}, block_text=block)
        store.set_current(vid, now, f"approved proposal {pid}")
        return {"status": "approved_local_version", "version": vid, "note": "Local artifact only. Nothing was published to GoHighLevel.", "expired_since_proposal": expired_since}

def cmd_rollback(store, now, vid):
    with Lock(store.root):
        try: v = store.load_version(vid)
        except KeyError as e: return {"status": "rejected", "reason": str(e)}
        if sha(v["html"]) != v["manifest"]["html_sha256"]: return {"status": "rejected", "reason": "snapshot HTML failed its integrity check"}
        bp = store.p("versions", vid, "block.html")
        if os.path.exists(bp) and sha(open(bp, "rb").read()) != v["manifest"].get("block_sha256"): return {"status": "rejected", "reason": "snapshot block failed its integrity check"}
        store.set_current(vid, now, f"EXACT ROLLBACK to {vid}")
        return {"status": "exact_rollback", "version": vid, "html_sha256": v["manifest"]["html_sha256"], "note": "Byte-identical to the approved snapshot. It may contain events that have since passed; use 'regenerate' for a fresh render."}

def cmd_regenerate(store, now, vid):
    with Lock(store.root):
        try: v = store.load_version(vid)
        except KeyError as e: return {"status": "rejected", "reason": str(e)}
        recs = v["dataset"]["records"]; shown = visible(recs, now)
        if not shown: return {"status": "rejected", "reason": "no unexpired listings in that dataset"}
        checked = v["manifest"].get("source_checked_at") or v["manifest"]["created_at"]
        comp = render_html(recs, checked, now)
        try: loader_text = load_loader()
        except OSError as e: return {"status": "rejected", "reason": f"loader.js not found next to the script: {e}"}
        new, man = store.write_version("regenerated-from-" + vid, recs, comp, now, {"regenerated_from": vid, "source_checked_at": checked, "rendered_at": now.isoformat(), "shown_ids": [r["id"] for r in shown], "loader_sha256": sha(loader_text)}, block_text=render_block(comp, loader_text))
        store.set_current(new, now, f"NEW VERSION regenerated from {vid} (not an exact rollback)")
        return {"status": "regenerated_new_version", "version": new, "from": vid}

def cmd_check_stale(store, now):
    c = store.current_id()
    if not c: return {"status": "no_published_version"}
    v = store.load_version(c); recs = v["dataset"]["records"]; shown = set(v["manifest"].get("shown_ids", []))
    gone = [r["title"] + " " + r["start_date"] for r in recs if r["id"] in shown and is_expired(r, now)]
    f = store.p("last_success.json"); last = json.load(open(f))["at"] if os.path.exists(f) else (v["manifest"].get("source_checked_at") or v["manifest"]["created_at"])
    hrs = round((now - dt.datetime.fromisoformat(last)).total_seconds() / 3600, 1)
    pend = [d for d in sorted(os.listdir(store.p("proposals"))) if os.path.isdir(store.p("proposals", d))] if os.path.isdir(store.p("proposals")) else []
    stale_collection = hrs > MAX_COLLECTION_AGE_H
    return {"status": "stale" if stale_collection else "fresh", "collection_stale": stale_collection, "hours_since_last_successful_collection": hrs,
            "expired_but_still_in_static_snapshot": gone, "note": "Expired items are removed in the browser by the loader; the static snapshot is only the no-JavaScript fallback.", "unapproved_proposals_on_disk": len(pend)}

def cmd_list(store):
    d = store.p("versions"); return [json.load(open(f"{d}/{v}/manifest.json")) for v in sorted(os.listdir(d))] if os.path.isdir(d) else []

def main(argv=None, now=None, src=None):
    ap = argparse.ArgumentParser(prog="pipeline.py"); ap.add_argument("--state", default="state")
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("propose"); a = sp.add_parser("approve"); a.add_argument("--proposal", required=True)
    r = sp.add_parser("rollback"); r.add_argument("--to", required=True)
    g = sp.add_parser("regenerate"); g.add_argument("--from", dest="frm", required=True)
    sp.add_parser("check-stale"); sp.add_parser("list-versions")
    ns = ap.parse_args(argv); now = now or dt.datetime.now(LON); store = Store(ns.state)
    out = (cmd_propose(store, now, src or Source()) if ns.cmd == "propose" else cmd_approve(store, now, ns.proposal) if ns.cmd == "approve"
           else cmd_rollback(store, now, ns.to) if ns.cmd == "rollback" else cmd_regenerate(store, now, ns.frm) if ns.cmd == "regenerate"
           else cmd_check_stale(store, now) if ns.cmd == "check-stale" else cmd_list(store))
    print(jdump(out)); return out

if __name__ == "__main__":
    try: main()
    except RuntimeError as e: print(json.dumps({"status": "refused", "reason": str(e)})); sys.exit(3)
