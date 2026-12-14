"""No.12 town events collector (source: Love Lyme Regis /events).

Self-contained and deliberately separate from the Marine Theatre pipeline: its own state directory, its own
feed schema ("no12-lyme-events", schema 1), nothing imported from the Marine code.
Collection is automatic; publication always needs an approved version.  Python 3.9+, requires lxml.
"""
import datetime as dt, hashlib, html as H, json, os, re, sys, time, urllib.request, urllib.error
from urllib.parse import urlsplit, urljoin
from zoneinfo import ZoneInfo
from lxml import html as LH

VERSION = "events-1.0"
BASE = "https://lovelymeregis.co.uk"
SOURCE_HOSTS = {"lovelymeregis.co.uk", "www.lovelymeregis.co.uk"}
LON = ZoneInfo("Europe/London")
WINDOW_DAYS = 400                     # rolling window: today .. today + 400 days (Europe/London dates)
MAX_PROPOSAL_AGE_H = 72
STALE_AFTER_H = 36
REDUCTION_FLOOR = 0.5                 # an approved feed may not lose more than half its active events in one run
MIN_FLOOR_BASE = 6                    # ...once it holds at least this many
FEED_NAME = "no12-lyme-events"
MARINE_GUIDE = "https://stayatno12.co.uk/marine-theatre-lyme-regis"
EXCLUDED_TITLES = {"all wrapped up artists makers creators exhibition"}          # editorial exclusion (normalised title)
EXCLUDED_PATHS = {"/events/allwrappedup", "/marinetheatre"}                     # + the Marine Theatre series entry: individual performances are NOT imported
USER_AGENT = "No12-events-bot/1.0 (+mailto:mail@stayatno12.co.uk)"
STATUSES = ("cancelled", "postponed", "sold_out")
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
DATE_RE = re.compile(r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\s+(\d{1,2})(?:st|nd|rd|th)\s+(" + "|".join(MONTHS) + r")\s+(\d{4})")
TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})(?:\s*[-\u2013]\s*(\d{1,2}):(\d{2}))?$")

# ------------------------------------------------------------------ small utilities
def sha(b): return hashlib.sha256(b if isinstance(b, bytes) else b.encode("utf-8")).hexdigest()
def jdump(o): return json.dumps(o, ensure_ascii=False, sort_keys=True, indent=1) + "\n"
def clean(s): return re.sub(r"\s+", " ", H.unescape(s or "")).replace("\u00a0", " ").strip()
def norm(s): return re.sub(r"[^a-z0-9 ]+", "", clean(s).lower()).strip()

def atomic_write(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf-8")); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, path)

class Lock:
    def __init__(self, root): self.p = os.path.join(root, "lock")
    def __enter__(self):
        os.makedirs(os.path.dirname(self.p), exist_ok=True)
        try: self.fd = os.open(self.p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if time.time() - os.path.getmtime(self.p) > 1800: os.remove(self.p); self.fd = os.open(self.p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            else: raise RuntimeError("another run holds the lock")
        return self
    def __exit__(self, *a):
        os.close(self.fd)
        try: os.remove(self.p)
        except OSError: pass

def https_ok(u, hosts=None):
    try: s = urlsplit(u)
    except Exception: return False
    return s.scheme == "https" and bool(s.hostname) and not s.username and (hosts is None or s.hostname.lower() in hosts)

# ------------------------------------------------------------------ source access
class Source:
    """Polite HTTP access: identified user agent, spacing between requests, small retry budget."""
    def __init__(self, delay=0.6): self.delay, self.last = delay, 0.0
    def _open(self, req):
        wait = self.delay - (time.time() - self.last)
        if wait > 0: time.sleep(wait)
        try: return urllib.request.urlopen(req, timeout=30)
        finally: self.last = time.time()
    def get(self, url):
        err = None
        for _ in range(3):
            try:
                with self._open(urllib.request.Request(url, headers={"User-Agent": USER_AGENT})) as r: return r.read().decode("utf-8", "replace")
            except urllib.error.HTTPError as e:
                if e.code < 500: raise
                err = e
            except Exception as e: err = e
            time.sleep(2)
        raise err
    def check_link(self, url):
        """True if the organiser URL answers with a 2xx/3xx. Never raises."""
        for method in ("HEAD", "GET"):
            try:
                with self._open(urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT})) as r:
                    if r.status < 400: return True
            except urllib.error.HTTPError as e:
                if e.code < 400: return True
            except Exception: pass
        return False

# ------------------------------------------------------------------ parsing
def parse_dates(text):
    """'Saturday 12th June 2027 - Sunday 13th June 2027' -> (2027-06-12, 2027-06-13); None when not exactly one or two dates."""
    ds = [dt.date(int(y), MONTHS.index(m) + 1, int(d)) for d, m, y in DATE_RE.findall(clean(text))]
    if len(ds) == 1: return ds[0], ds[0]
    if len(ds) == 2 and ds[0] <= ds[1]: return ds[0], ds[1]
    return None

def parse_time(text):
    m = TIME_RE.match(clean(text))
    if not m: return None, None
    a = f"{int(m.group(1)):02d}:{m.group(2)}"; b = f"{int(m.group(3)):02d}:{m.group(4)}" if m.group(3) else None
    ok = lambda t: t is None or (int(t[:2]) < 24 and int(t[3:]) < 60)
    return (a, b) if ok(a) and ok(b) else (None, None)

def path_of(href):
    u = urlsplit(urljoin(BASE + "/", href)); return u.path.rstrip("/") or "/"

def parse_listing(page):
    """Listing boxes -> [{path,title,start,end,time,venue}].  Works for /events and /events/<month>."""
    out = []
    for box in LH.fromstring(page).xpath("//div[contains(@class,'listingbox-container') and contains(@class,'events-by-date')]"):
        a = box.xpath(".//a[@href]"); size = box.xpath(".//div[contains(@class,'listingbox-size')]"); st = box.xpath(".//strong")
        if not (a and size and st): continue
        rng = parse_dates(size[0].text_content())
        t = box.xpath(".//div[contains(@class,'listingbox-time')]"); v = box.xpath(".//div[contains(@class,'event-venue')]")
        out.append({"path": path_of(a[0].get("href")), "title": clean(st[0].text_content()), "range": rng, "range_text": clean(size[0].text_content()),
                    "time": parse_time(t[0].text_content())[0] if t else None, "time_raw": clean(t[0].text_content()) if t else None, "venue": clean(v[0].text_content()) if v else None})
    return out

STATUS_CLASS = {"cancelled": "cancelled", "postponed": "postponed", "soldout": "sold_out", "sold-out": "sold_out", "sold_out": "sold_out"}
TITLE_STATUS = re.compile(r"^\s*(?:\(|\[)?\s*(cancelled|canceled|postponed|sold out)\s*(?:\)|\])?\s*[:\-\u2013\u2014]?\s+|\s*[\-\u2013\u2014(\[]\s*(cancelled|canceled|postponed|sold out)\s*[)\]]?\s*$", re.I)

def status_from_title(t):
    m = TITLE_STATUS.search(t or "")
    if not m: return None
    w = (m.group(1) or m.group(2)).lower().replace("canceled", "cancelled")
    return "sold_out" if w == "sold out" else w
def strip_status(t): return clean(TITLE_STATUS.sub("", t or "")) or clean(t)

def parse_detail(page):
    """Detail page -> dict.  Dates come ONLY from the event-dates block (never from related articles further down)."""
    d = LH.fromstring(page)
    h1 = d.xpath("//div[contains(@class,'event-header')]//h1")
    out = {"title": clean(h1[0].text_content()) if h1 else None, "status": None, "occurrences": [], "undated": False, "venue": None, "organiser": None, "parse_problems": []}
    for el in d.xpath("//div[contains(@class,'event-header')]//div[starts-with(@class,'event-')]"):
        cls = (el.get("class") or "").split()[0].replace("event-", "")
        if cls in STATUS_CLASS: out["status"] = STATUS_CLASS[cls]
    if not out["status"] and out["title"]: out["status"] = status_from_title(out["title"])
    block = d.xpath("//div[contains(@class,'event-dates')]")
    if not block: out["parse_problems"].append("no event-dates block"); return out
    block = block[0]
    loc = block.xpath(".//div[contains(@class,'event-details-location')]")
    if loc: out["venue"] = clean(loc[0].text_content())
    for box in block.xpath(".//div[contains(@class,'event-details-dates-box')]"):
        dd = box.xpath(".//div[contains(@class,'event-details-dates')]")
        rng = parse_dates(dd[0].text_content()) if dd else None
        tm = box.xpath(".//div[contains(@class,'event-time')]")
        raw = clean(tm[0].text_content()) if tm else None
        if not rng: out["parse_problems"].append(f"unreadable date {clean(dd[0].text_content())[:40]!r}" if dd else "date box without a date"); continue
        s, e = parse_time(raw) if raw else (None, None)
        if raw and s is None: out["parse_problems"].append(f"unreadable time {raw[:30]!r}")
        out["occurrences"].append({"start": rng[0], "end": rng[1], "start_time": s, "end_time": e})
    if not out["occurrences"]:
        out["undated"] = "to be confirmed" in clean(block.text_content()).lower() or not box_present(block)
    web = d.xpath("//div[contains(@class,'event-website')]//a[@href]")
    if web:
        u = web[0].get("href").strip()
        out["organiser"] = u if https_ok(u) else None
        if not https_ok(u): out["parse_problems"].append("organiser link is not https")
    return out
def box_present(block): return bool(block.xpath(".//div[contains(@class,'event-details-dates-box')]"))

def month_links(page):
    return sorted({m for m in re.findall(r'href="/events/(january|february|march|april|may|june|july|august|september|october|november|december)"', page)}, key=lambda m: MONTHS.index(m.capitalize()))
def az_links(page):
    return sorted({p for p in (path_of(h) for h in re.findall(r'<a href="(/events/[a-z0-9_\-]+)"', page)) if p != "/events/all"})

# ------------------------------------------------------------------ time rules
def local_dt(date, hhmm):
    t = dt.datetime.combine(date, dt.time(int(hhmm[:2]), int(hhmm[3:])), tzinfo=LON)
    back = t.astimezone(dt.timezone.utc).astimezone(LON)
    return t, (back.hour, back.minute) != (t.hour, t.minute)       # second value: the wall-clock time does not exist (DST gap)

def cutoff(r):
    """Instant at which the occurrence stops being 'upcoming' (kept while now < cutoff).
    Multi-day: end of the final local calendar day.  Single day with a reliable finish time: that finish.  Otherwise: end of that local day."""
    s, e = dt.date.fromisoformat(r["start_date"]), dt.date.fromisoformat(r["end_date"])
    if s == e and r.get("end_time"): return local_dt(e, r["end_time"])[0]
    return dt.datetime.combine(e + dt.timedelta(days=1), dt.time(0, 0), tzinfo=LON)
def is_expired(r, now): return now >= cutoff(r)

def overlaps(r, first, last):
    return dt.date.fromisoformat(r["start_date"]) <= last and dt.date.fromisoformat(r["end_date"]) >= first

# ------------------------------------------------------------------ collection
def occ_key(path, start): return f"{path}|{start}"
def occ_id(path, start, end, t): return "ev-" + sha(f"{path}|{start}|{end}|{t or ''}")[:12]

def excluded(path, title):
    return path in EXCLUDED_PATHS or norm(strip_status(title)) in EXCLUDED_TITLES or norm(title).startswith("marine theatre music comedy")

def collect(now, src, curated=None, prev_keys=None):
    """Return (records, facts).  now: tz-aware Europe/London.  Raises only for source-level failure."""
    today = now.date(); last_day = today + dt.timedelta(days=WINDOW_DAYS)
    facts = {"listing_boxes": 0, "listing_occurrences": 0, "month_pages": [], "az_links": 0, "detail_pages": 0, "detail_failures": [], "excluded": [], "undated_pages": 0,
             "outside_window": 0, "conflicts": [], "detail_only": [], "listing_only": [], "organiser_unverified": [], "month_vs_overview": [], "warnings_extra": [],
             "latest_source_date": None, "unparsed_listing_boxes": []}
    ov_html = src.get(BASE + "/events"); overview = parse_listing(ov_html)
    if not overview: raise RuntimeError("source structure changed: no listing boxes found on /events")
    listing = {}
    def take(boxes, where):
        for b in boxes:
            if not b["range"]: facts["unparsed_listing_boxes"].append(f"{b['title']} ({b['range_text']}) on {where}"); continue
            listing.setdefault((b["path"], b["range"][0], b["range"][1], b["time"]), b)
    take(overview, "/events"); facts["listing_boxes"] = len(overview)
    ov_keys = set(listing)
    for m in month_links(ov_html):                                       # follow every month page the site links to
        try: mp = parse_listing(src.get(f"{BASE}/events/{m}"))
        except Exception as e: facts["month_pages"].append(f"{m}: FAILED ({e})"); continue
        facts["month_pages"].append(f"{m}: {len(mp)} boxes")
        before = set(listing); take(mp, f"/events/{m}")
        extra = set(listing) - before
        for k in extra: facts["month_vs_overview"].append(f"on /events/{m} but not on the overview: {listing[k]['title']} {k[1]}")
    facts["listing_occurrences"] = len(listing)
    az = az_links(src.get(BASE + "/events/all")); facts["az_links"] = len(az)
    paths = sorted({k[0] for k in listing} | set(az))
    details = {}
    for p in paths:
        try: details[p] = parse_detail(src.get(BASE + p)); facts["detail_pages"] += 1
        except Exception as e: facts["detail_failures"].append({"path": p, "error": str(e)[:100]})
    if len(facts["detail_failures"]) > max(3, len(paths) // 5): raise RuntimeError(f"too many detail pages failed ({len(facts['detail_failures'])} of {len(paths)})")
    recs = {}
    def add(path, title, venue, s, e, st, et, status, det, flags, origin="source"):
        if e < today or s > last_day: facts["outside_window"] += 1; return
        t = strip_status(title)
        if excluded(path, title): facts["excluded"].append(f"{t} ({path}) {s}"); return
        key = occ_key(path, s.isoformat())
        r = {"id": occ_id(path, s.isoformat(), e.isoformat(), st), "key": key, "origin": origin, "path": path, "url": BASE + path, "title": t, "venue": venue,
             "start_date": s.isoformat(), "end_date": e.isoformat(), "start_time": st, "end_time": et, "status": status, "organiser_url": None, "organiser_verified": False,
             "flags": sorted(set(flags)), "missing_runs": 0}
        if det and det.get("organiser"):
            if src.check_link(det["organiser"]): r["organiser_url"], r["organiser_verified"] = det["organiser"], True
            else: facts["organiser_unverified"].append(f"{t}: {det['organiser']}")
        recs[key] = r if key not in recs else recs[key]
    for (path, s, e, lt), b in sorted(listing.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        det = details.get(path); status = (det or {}).get("status") or status_from_title(b["title"]); flags = []
        st, et = lt, None; venue = b["venue"] or (det or {}).get("venue")
        if det:
            m = [o for o in det["occurrences"] if o["start"] == s and o["end"] == e]
            if not m:
                facts["conflicts"].append(f"{b['title']}: listing shows {b['range_text']} but its detail page does not list that date"); flags.append("date-not-on-detail-page")
            else:
                o = m[0]
                if lt and o["start_time"] and lt != o["start_time"]:
                    facts["conflicts"].append(f"{b['title']} {s}: listing time {lt} vs detail page {o['start_time']} (time withheld)"); st = None; flags.append("time-conflict")
                elif not lt and o["start_time"]: st = o["start_time"]
                et = o["end_time"]
            if det["title"] and norm(strip_status(det["title"])) != norm(strip_status(b["title"])): facts["conflicts"].append(f"title differs: listing {b['title']!r} vs detail {det['title']!r}"); flags.append("title-differs")
            if det["parse_problems"]: flags.append("detail-parse-problem")
        else: flags.append("detail-unchecked")
        if not st and "time-conflict" not in flags: flags.append("time-not-published")
        add(path, b["title"], venue, s, e, st, et, status, det, flags)
    listed = {(k[0], k[1], k[2]) for k in listing}
    for path, det in details.items():
        if det["undated"]: facts["undated_pages"] += 1
        for o in det["occurrences"]:
            if (path, o["start"], o["end"]) not in listed:
                title = det["title"] or path
                before = len(recs); add(path, title, det["venue"], o["start"], o["end"], o["start_time"], o["end_time"], det["status"], det, ["detail-page-only"])
                if len(recs) > before: facts["detail_only"].append(f"{strip_status(title)} {o['start']} (on its detail page but not on any listing page)")
    for c in (curated or {}).get("events", []):
        s, e = dt.date.fromisoformat(c["start_date"]), dt.date.fromisoformat(c.get("end_date") or c["start_date"])
        if e < today or s > last_day: continue
        key = "curated|" + sha(c["title"] + c["start_date"])[:10]
        r = {"id": "cur-" + sha(c["title"] + c["start_date"])[:12], "key": key, "origin": "curated", "path": None, "url": c["url"], "title": c["title"], "venue": c.get("venue"), "start_date": s.isoformat(),
             "end_date": e.isoformat(), "start_time": c.get("start_time"), "end_time": c.get("end_time"), "status": c.get("status"), "organiser_url": c["url"], "organiser_verified": src.check_link(c["url"]),
             "flags": ["curated"], "missing_runs": 0, "meta": c.get("meta"), "summary": c.get("summary"), "surfaces": c.get("surfaces")}
        if not r["organiser_verified"]: facts["organiser_unverified"].append(f"{c['title']} (curated): {c['url']}")
        recs[key] = r
    out = sorted(recs.values(), key=order_key)
    facts["latest_source_date"] = max((r["end_date"] for r in out), default=None)
    return out, facts

def order_key(r): return (r["start_date"], r.get("start_time") or "99:99", r["end_date"], r["title"].lower(), r["key"])

# ------------------------------------------------------------------ validation
def validate(recs, now, facts, prev_active=None):
    err, warn = [], []
    if not recs: err.append("Empty collection: no upcoming events found")
    seen = set()
    for r in recs:
        who = f"{r.get('title')} {r.get('start_date')}"
        for f in ("id", "key", "title", "url", "start_date", "end_date"):
            if not r.get(f): err.append(f"{who}: missing {f}")
        try:
            s, e = dt.date.fromisoformat(r["start_date"]), dt.date.fromisoformat(r["end_date"])
            if e < s: err.append(f"{who}: finishes before it starts")
            if e < now.date(): err.append(f"{who}: already finished")
            if s > now.date() + dt.timedelta(days=WINDOW_DAYS): err.append(f"{who}: starts beyond the {WINDOW_DAYS}-day window")
        except Exception: err.append(f"{who}: unreadable date"); continue
        if r["key"] in seen: err.append(f"{who}: duplicate occurrence key")
        seen.add(r["key"])
        if r.get("origin") == "source" and not https_ok(r["url"], SOURCE_HOSTS): err.append(f"{who}: source URL not an https source-site URL")
        if r.get("organiser_url") and not https_ok(r["organiser_url"]): err.append(f"{who}: organiser URL not https")
        if r.get("status") not in (None,) + STATUSES: err.append(f"{who}: unknown status")
        for tf in ("start_time", "end_time"):
            if r.get(tf) and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", r[tf]): err.append(f"{who}: bad {tf}")
        if r.get("start_time") and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", r["start_time"]):
            if local_dt(s, r["start_time"])[1]: warn.append(f"{who}: start time does not exist (clocks go forward)")
        if not r.get("venue"): warn.append(f"{who}: no venue published")
    for k in ("conflicts", "detail_only", "month_vs_overview", "organiser_unverified", "unparsed_listing_boxes"):
        for x in facts.get(k, []): warn.append(f"{k.replace('_', ' ')}: {x}")
    for f in facts.get("detail_failures", []): warn.append(f"detail page failed {f['path']}: {f['error']}")
    if prev_active is not None and len(prev_active) >= MIN_FLOOR_BASE and len([r for r in recs if r["origin"] == "source"]) < REDUCTION_FLOOR * len([r for r in prev_active if r["origin"] == "source"]):
        err.append(f"Suspicious reduction: {len(recs)} events now vs {len(prev_active)} in the approved feed (more than {int((1 - REDUCTION_FLOOR) * 100)}% fewer). Not proposed.")
    return err, warn

# ------------------------------------------------------------------ public feed
def fmt_range(r, with_year=False):
    s, e = dt.date.fromisoformat(r["start_date"]), dt.date.fromisoformat(r["end_date"])
    y = f" {s.year}" if with_year else ""
    if s == e: return f"{s.day} {MONTHS[s.month - 1]}{y}"
    if (s.year, s.month) == (e.year, e.month): return f"{s.day}\u2013{e.day} {MONTHS[s.month - 1]}{y}"
    return f"{s.day} {MONTHS[s.month - 1]}{'' if s.year == e.year else ' ' + str(s.year)}\u2013{e.day} {MONTHS[e.month - 1]} {e.year}" if (s.year != e.year or with_year) else f"{s.day} {MONTHS[s.month - 1]}\u2013{e.day} {MONTHS[e.month - 1]}"
def long_date(d): d = dt.date.fromisoformat(d) if isinstance(d, str) else d; return f"{DAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]} {d.year}"
def time_word(t):
    h, m = int(t[:2]), int(t[3:])
    if (h, m) == (12, 0): return "12 noon"
    if (h, m) == (0, 0): return "midnight"
    return f"{(h % 12) or 12}{'' if m == 0 else '.%02d' % m}{'am' if h < 12 else 'pm'}"

def describe(r):
    """Brief ORIGINAL factual description built from published facts only; source prose is never copied."""
    if r.get("summary"): return r["summary"]
    s, e = dt.date.fromisoformat(r["start_date"]), dt.date.fromisoformat(r["end_date"])
    when = f"on {long_date(s)}" if s == e else f"from {long_date(s)} to {long_date(e)}"
    at = f" at {r['venue']}" if r.get("venue") else ""
    t = f", starting at {time_word(r['start_time'])}" if r.get("start_time") else ""
    return f"{r['title']} is listed{at} {when}{t}."

def public_event(r):
    link_kind = "organiser" if r["origin"] == "curated" else "source"
    return {"id": r["id"], "key": r["key"], "title": r["title"], "url": r["url"], "link_kind": link_kind,
            "organiser_url": r["organiser_url"] if r.get("organiser_verified") else None, "venue": r.get("venue"),
            "start_date": r["start_date"], "end_date": r["end_date"], "start_time": r.get("start_time"), "end_time": r.get("end_time"),
            "cutoff": cutoff(r).isoformat(), "status": r.get("status"), "summary": describe(r), "meta": r.get("meta"), "origin": r["origin"],
            "surfaces": r.get("surfaces") or ["year", "month"]}

def active(recs, now): return [r for r in recs if not is_expired(r, now)]

def build_feed(recs, checked_iso, now, vid=None, approved_at=None):
    ev = [public_event(r) for r in active(recs, now)]
    ev.sort(key=order_key)
    return {"schema": 1, "feed": FEED_NAME, "version": vid, "source_checked_at": checked_iso, "generated_at": now.isoformat(), "approved_at": approved_at,
            "window": {"from": now.date().isoformat(), "to": (now.date() + dt.timedelta(days=WINDOW_DAYS)).isoformat(), "days": WINDOW_DAYS}, "events": ev}

# ------------------------------------------------------------------ comparison
COMPARE = ("surfaces", "title", "venue", "start_date", "end_date", "start_time", "end_time", "status", "organiser_url", "url", "origin")
def diff(old, new, now):
    o = {r["key"]: r for r in old}; n = {r["key"]: r for r in new}
    d = {"added": [], "changed": [], "missing_future": [], "expired_normally": []}
    for k, r in n.items():
        if k not in o: d["added"].append(r)
        else:
            ch = {f: (o[k].get(f), r.get(f)) for f in COMPARE if o[k].get(f) != r.get(f)}
            if ch: d["changed"].append({"key": k, "title": r["title"], "changes": ch})
    for k, r in o.items():
        if k in n: continue
        (d["expired_normally"] if is_expired(r, now) else d["missing_future"]).append(r)
    return d

def carry_missing(old, new, now):
    """Source disappearance is a reviewable change, not proof of cancellation: a missing future source event is kept for one run, dropped after two."""
    keys = {r["key"] for r in new}; kept = []
    for r in old:
        if r["key"] in keys or is_expired(r, now) or r["origin"] != "source": continue
        miss = r.get("missing_runs", 0) + 1
        if miss < 2: kept.append(dict(r, missing_runs=miss, flags=sorted(set(r.get("flags", [])) | {"missing-from-source"})))
    return sorted(new + kept, key=order_key), kept

# ------------------------------------------------------------------ state: proposals + approved versions
class Store:
    def __init__(self, root): self.root = root
    def p(self, *a): return os.path.join(self.root, *a)
    def current_id(self):
        f = self.p("current.json"); return json.load(open(f))["version"] if os.path.exists(f) else None
    def set_current(self, vid, now, why):
        atomic_write(self.p("current.json"), jdump({"version": vid, "since": now.isoformat()}))
        hist = self.p("history.jsonl"); line = json.dumps({"at": now.isoformat(), "version": vid, "why": why}) + "\n"
        atomic_write(hist, (open(hist).read() if os.path.exists(hist) else "") + line)
        atomic_write(self.p("published", "approved.json"), open(self.p("versions", vid, "approved.json"), "rb").read())
    def load_version(self, vid):
        d = self.p("versions", vid)
        if not os.path.isdir(d): raise KeyError(f"unknown version {vid}")
        return {"manifest": json.load(open(f"{d}/manifest.json")), "dataset": json.load(open(f"{d}/dataset.json")), "feed_bytes": open(f"{d}/approved.json", "rb").read()}
    def write_version(self, kind, recs, feed, now, extra):
        vid = f"{now.astimezone(dt.timezone.utc):%Y%m%dT%H%M%S}-{sha(jdump(recs) + now.isoformat())[:6]}"
        feed = dict(feed, version=vid); fb = jdump(feed); data = jdump({"records": recs})
        d = self.p("versions", vid)
        man = {"version": vid, "kind": kind, "created_at": now.isoformat(), "dataset_sha256": sha(data), "feed_sha256": sha(fb), "events": len(feed["events"]), "published_to_pages": False, **extra}
        atomic_write(f"{d}/dataset.json", data); atomic_write(f"{d}/approved.json", fb); atomic_write(f"{d}/manifest.json", jdump(man))
        return vid, man
    def fail_log(self, now, msg):
        f = self.p("failures.log"); atomic_write(f, (open(f).read() if os.path.exists(f) else "") + f"{now.isoformat()} {msg}\n")
    def current_records(self):
        v = self.current_id(); return self.load_version(v)["dataset"]["records"] if v else []

def coverage_lines(recs, now, facts):
    by = {}
    for r in active(recs, now):
        s, e = dt.date.fromisoformat(r["start_date"]), dt.date.fromisoformat(r["end_date"]); y, m = s.year, s.month
        while (y, m) <= (e.year, e.month):
            by.setdefault((y, m), []).append(r); m += 1
            if m == 13: y, m = y + 1, 1
    rows = [f"- {MONTHS[m - 1]} {y}: {len(v)} event(s) overlap the month" for (y, m), v in sorted(by.items())]
    return rows or ["- none"]

def build_report(prop):
    d, w, f = prop["diff"], prop["warnings"], prop["facts"]; rows = lambda xs: "\n".join(xs) or "- none"
    now = dt.datetime.fromisoformat(prop["created_at"])
    nl = lambda r: f"- {r['title']} - {r['start_date']}{'' if r['start_date'] == r['end_date'] else ' to ' + r['end_date']} {r.get('start_time') or '(time not published)'} [{r['key']}]"
    L = ["# Town events - review report", f"Proposal `{prop['proposal_id']}` - based on version `{prop['base_version']}` - created {prop['created_at']}",
         f"Valid for approval until {prop['expires_at']}.", "",
         f"## Summary\n- {len(prop['records'])} upcoming occurrences collected (source listing occurrences: {f['listing_occurrences']}, detail pages read: {f['detail_pages']}, A-Z links: {f['az_links']}, undated pages skipped: {f['undated_pages']}).",
         f"- Added {len(d['added'])} - changed {len(d['changed'])} - missing from source (kept) {len(d['missing_future'])} - removed after two misses {len(d.get('removed', []))} - expired normally {len(d['expired_normally'])}.",
         f"- Excluded by editorial rule: {len(f['excluded'])}. Outside the {WINDOW_DAYS}-day window: {f['outside_window']}. Latest source date: {f['latest_source_date']}.", "",
         "## Needs attention", rows([f"- WARNING {x}" for x in w]), "",
         "## Added", rows([nl(r) for r in d["added"]]), "",
         "## Changed", rows([f"- {c['title']} [{c['key']}]: " + "; ".join(f"{k}: {a!r} -> {b!r}" for k, (a, b) in c["changes"].items()) for c in d["changed"]]), "",
         "## Missing from the source (NOT treated as cancelled; kept one run, dropped after two)", rows([nl(r) for r in d["missing_future"]]), "",
         "## Removed from the feed (absent from the source on two consecutive runs)", rows([nl(r) for r in d.get("removed", [])]), "",
         "## Expired normally", rows([nl(r) for r in d["expired_normally"]]), "",
         "## Explicit statuses", rows([f"- {r['title']} {r['start_date']}: **{r['status']}**" for r in prop["records"] if r.get("status")]), "",
         "## Excluded (editorial rule)", rows([f"- {x}" for x in f["excluded"]]), "",
         "## Coverage by month", *coverage_lines(prop["records"], now, f), "",
         "## Monthly pages (existing pages only)", "Events are shown on a month page when their dates overlap that month; multi-month events appear on each month."]
    return "\n".join(L) + "\n"

# ------------------------------------------------------------------ commands
def cmd_propose(store, now, src, curated=None):
    with Lock(store.root):
        try:
            prev = store.current_records(); prev_active = active(prev, now)
            recs, facts = collect(now, src, curated)
            err, warn = validate(recs, now, facts, prev_active if prev else None)          # judged BEFORE carrying anything forward
            recs, kept = carry_missing(prev, recs, now)
        except Exception as e:
            store.fail_log(now, f"collection failed: {e}"); return {"status": "failed", "reason": str(e)[:300], "approved_feed_unchanged": True}
        if err: store.fail_log(now, "validation failed: " + "; ".join(err)[:500]); return {"status": "failed", "reason": "validation failed", "errors": err[:20], "approved_feed_unchanged": True}
        atomic_write(store.p("last_success.json"), jdump({"at": now.isoformat(), "result": "collected"}))
        d = diff(prev, recs, now)
        base = store.current_id()
        d["removed"] = d["missing_future"]; d["missing_future"] = kept          # removed = absent for a second run in a row; kept = absent once (still shown)
        if base and not (d["added"] or d["changed"] or kept or d["removed"]): return {"status": "no_changes", "base_version": base}
        pid = f"{now.astimezone(dt.timezone.utc):%Y%m%dT%H%M%S}-{sha(jdump(recs))[:6]}"
        prop = {"proposal_id": pid, "base_version": base, "created_at": now.isoformat(), "expires_at": (now + dt.timedelta(hours=MAX_PROPOSAL_AGE_H)).isoformat(),
                "records": recs, "records_sha256": sha(jdump(recs)), "diff": d, "warnings": warn, "facts": facts, "source_checked_at": now.isoformat()}
        atomic_write(store.p("proposals", pid, "proposal.json"), jdump(prop)); atomic_write(store.p("proposals", pid, "review-report.md"), build_report(prop))
        return {"status": "pending_review", "proposal_id": pid, "report": store.p("proposals", pid, "review-report.md"), "added": len(d["added"]), "changed": len(d["changed"]),
                "missing_future": len(d["missing_future"]), "removed": len(d["removed"]), "expired_normally": len(d["expired_normally"]), "warnings": len(warn)}

def cmd_approve(store, now, pid):
    with Lock(store.root):
        f = store.p("proposals", pid, "proposal.json")
        if not os.path.exists(f): return {"status": "rejected", "reason": f"unknown proposal {pid}"}
        prop = json.load(open(f))
        if sha(jdump(prop["records"])) != prop["records_sha256"]: return {"status": "rejected", "reason": "proposal content changed since it was reviewed"}
        if prop["base_version"] != store.current_id(): return {"status": "rejected", "reason": "stale: the approved version changed since this proposal was made; run a fresh collection"}
        if now > dt.datetime.fromisoformat(prop["expires_at"]): return {"status": "rejected", "reason": f"proposal older than {MAX_PROPOSAL_AGE_H}h; run a fresh collection"}
        recs = prop["records"]
        err, _ = validate(active(recs, now), now, {"conflicts": [], "detail_only": [], "month_vs_overview": [], "organiser_unverified": [], "unparsed_listing_boxes": [], "detail_failures": []})
        err = [e for e in err if not e.startswith("Empty")]
        if err: return {"status": "rejected", "reason": "revalidation failed", "errors": err}
        if not active(recs, now): return {"status": "rejected", "reason": "nothing upcoming remains; refusing to replace the feed with an empty one"}
        feed = build_feed(recs, prop["source_checked_at"], now, approved_at=now.isoformat())
        vid, man = store.write_version("approved", recs, feed, now, {"proposal_id": pid, "base_version": prop["base_version"], "source_checked_at": prop["source_checked_at"], "approved_at": now.isoformat()})
        store.set_current(vid, now, f"approved proposal {pid}")
        return {"status": "approved_local_version", "version": vid, "events": man["events"], "note": "State only. The feed is live once the Pages deployment succeeds."}

def cmd_bootstrap(store, now, records, source_checked_at):
    """First approved version from a dataset that has been reviewed offline."""
    with Lock(store.root):
        if store.current_id(): return {"status": "rejected", "reason": "already initialised"}
        feed = build_feed(records, source_checked_at, now, approved_at=now.isoformat())
        vid, man = store.write_version("bootstrap", records, feed, now, {"source_checked_at": source_checked_at, "approved_at": now.isoformat()})
        store.set_current(vid, now, "bootstrap from reviewed collection")
        atomic_write(store.p("last_success.json"), jdump({"at": source_checked_at, "result": "bootstrap"}))
        return {"status": "bootstrapped", "version": vid, "events": man["events"]}

def cmd_rollback(store, now, vid):
    with Lock(store.root):
        try: v = store.load_version(vid)
        except KeyError as e: return {"status": "rejected", "reason": str(e)}
        if sha(v["feed_bytes"]) != v["manifest"]["feed_sha256"]: return {"status": "rejected", "reason": "version failed its integrity check"}
        store.set_current(vid, now, f"EXACT ROLLBACK to {vid}")
        return {"status": "exact_rollback", "version": vid, "feed_sha256": v["manifest"]["feed_sha256"], "note": "Byte-identical to the approved feed. It may list events that have since passed; the pages expire those themselves."}

def cmd_check_stale(store, now):
    f = store.p("last_success.json")
    if not os.path.exists(f): return {"status": "never_succeeded"}
    at = dt.datetime.fromisoformat(json.load(open(f))["at"]); age = (now - at).total_seconds() / 3600
    return {"status": "stale" if age > STALE_AFTER_H else "fresh", "last_success": at.isoformat(), "age_hours": round(age, 1)}

def list_versions(store):
    d = store.p("versions"); out = []
    for v in sorted(os.listdir(d)) if os.path.isdir(d) else []: out.append({"version": v, "current": v == store.current_id(), **{k: m for k, m in json.load(open(f"{d}/{v}/manifest.json")).items() if k in ("kind", "created_at", "events", "source_checked_at", "approved_at")}})
    return out

def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(); ap.add_argument("--state", default="events-state"); ap.add_argument("--curated", default="curated-events.json")
    ap.add_argument("cmd", choices=["propose", "approve", "rollback", "check-stale", "list-versions"]); ap.add_argument("--proposal"); ap.add_argument("--to")
    a = ap.parse_args(argv); store = Store(a.state); now = dt.datetime.now(LON)
    cur = json.load(open(a.curated)) if os.path.exists(a.curated) else {"events": []}
    res = (cmd_propose(store, now, Source(), cur) if a.cmd == "propose" else cmd_approve(store, now, a.proposal) if a.cmd == "approve" else
           cmd_rollback(store, now, a.to) if a.cmd == "rollback" else cmd_check_stale(store, now) if a.cmd == "check-stale" else list_versions(store))
    print(json.dumps(res, indent=1, default=str)); return 0 if not isinstance(res, dict) or res.get("status") not in ("failed", "rejected") else 2

if __name__ == "__main__": sys.exit(main())


