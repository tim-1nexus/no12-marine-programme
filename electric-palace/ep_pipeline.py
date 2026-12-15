"""Independent Electric Palace programme collector and review store.

Source is the server-rendered /whats-on/ listing and its official event pages.
Python 3.11+; runtime uses only the standard library and lxml.
"""
from __future__ import annotations
import datetime as dt
import hashlib
import html as H
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlencode
from zoneinfo import ZoneInfo
from lxml import html as LH

BASE = "https://www.electricpalace.org.uk"
LISTING_URL = BASE + "/whats-on/"
SOURCE_HOST = "www.electricpalace.org.uk"
TZ_NAME = "Europe/London"
LON = ZoneInfo(TZ_NAME)
FEED_NAME = "no12-electric-palace"
SCHEMA = 1
WINDOW_DAYS = 400
MAX_PROPOSAL_AGE_H = 72
USER_AGENT = "No12-Electric-Palace-collector/1.0 (read-only programme feed)"
MONTHS = {m.lower(): i for i, m in enumerate(("January February March April May June July August September October November December").split(), 1)}
DATE_RE = re.compile(r"(?:(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\w*\s+)?(\d{1,2})\s+([A-Za-z]+)(?:\s+(\d{4}))?", re.I)
TIME_RE = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
DATE_SUFFIX = re.compile(r"\s+\d{1,2}[./-]\d{1,2}[./-]\d{2,4}(?:\s+.*)?$")
CLOCK_SUFFIX = re.compile(r"\s+(?:\d{1,2}(?::\d{2})?\s*(?:am|pm)|\d{1,2}:\d{2})\s*$", re.I)
STATUS_RE = re.compile(r"(?:\*|\[|\()?\s*(sold\s*out|cancelled|canceled|postponed)\s*(?:\*|\]|\))?", re.I)
STATUSES = {"sold out": "sold_out", "cancelled": "cancelled", "canceled": "cancelled", "postponed": "postponed"}


def clean(value: str) -> str:
    return re.sub(r"\s+", " ", H.unescape(value or "")).replace("\xa0", " ").strip()


def sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def jdump(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"


def atomic_write(path: str | Path, content: str | bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}")
    data = content if isinstance(content, bytes) else content.encode("utf-8")
    with open(tmp, "wb") as f:
        f.write(data); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, path)


def https_source(url: str) -> bool:
    try:
        p = urlsplit(url)
        return p.scheme == "https" and p.hostname == SOURCE_HOST and not p.username
    except Exception:
        return False


class Source:
    """Polite serial fetcher: honest identity, low request rate, no browser execution."""
    def __init__(self, delay: float = 0.65):
        self.delay, self.last = delay, 0.0

    def get(self, url: str) -> str:
        if not https_source(url):
            raise ValueError("Refusing a non-official source page")
        wait = self.delay - (time.monotonic() - self.last)
        if wait > 0: time.sleep(wait)
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
        with urllib.request.urlopen(req, timeout=30) as res:
            self.last = time.monotonic()
            if res.status >= 400: raise RuntimeError(f"source page returned {res.status}")
            return res.read().decode("utf-8", "replace")

    def listing_batch(self, url: str, page: int) -> dict:
        if not https_source(url) or urlsplit(url).path != "/wp-admin/admin-ajax.php":
            raise ValueError("Unexpected programme endpoint")
        wait = self.delay - (time.monotonic() - self.last)
        if wait > 0: time.sleep(wait)
        data = urlencode({"action": "ep_event_listing", "category": "", "date": "", "page": page}).encode()
        req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as res:
                if not https_source(res.geturl()): raise ValueError("Unexpected programme redirect")
                return json.load(res)
        finally:
            self.last = time.monotonic()

    def verify_ticket(self, url: str) -> bool:
        """Only accept the venue's event-specific booking route; verify it responds."""
        p = urlsplit(url)
        if p.scheme != "https" or p.hostname != SOURCE_HOST or p.path != "/book/" or not p.query.startswith("webEventId="):
            return False
        wait = self.delay - (time.monotonic() - self.last)
        if wait > 0: time.sleep(wait)
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
        try:
            with urllib.request.urlopen(req, timeout=30) as res:
                self.last = time.monotonic()
                return res.status < 400 and urlsplit(res.geturl()).hostname == SOURCE_HOST
        except Exception:
            self.last = time.monotonic()
            return False


def _candidate_dates(day: int, month: str, now: dt.datetime) -> list[dt.date]:
    """Return plausible calendar dates around collection, without selecting a year."""
    m = MONTHS.get(month.lower())
    if not m: raise ValueError(f"unrecognised month {month!r}")
    today = now.astimezone(LON).date()
    lower, upper = today - dt.timedelta(days=WINDOW_DAYS), today + dt.timedelta(days=WINDOW_DAYS)
    out = []
    for year in range(lower.year, upper.year + 1):
        try: candidate = dt.date(year, m, day)
        except ValueError: continue
        if lower <= candidate <= upper: out.append(candidate)
    return out


def _date_for(day: int, month: str, explicit_year: str | None, now: dt.datetime,
              weekday: str | None = None) -> dt.date | None:
    """Resolve only explicit years or a unique weekday match in the forward collection window.

    A yearless date without a unique weekday match is deliberately unresolved; callers must
    obtain authoritative event evidence or surface it for review instead of guessing.
    """
    m = MONTHS.get(month.lower())
    if not m: raise ValueError(f"unrecognised month {month!r}")
    if explicit_year:
        return dt.date(int(explicit_year), m, day)
    if not weekday: return None
    today = now.astimezone(LON).date()
    upper = today + dt.timedelta(days=WINDOW_DAYS)
    candidates = []
    for year in range(today.year, upper.year + 1):
        try: candidate = dt.date(year, m, day)
        except ValueError: continue
        if today <= candidate <= upper and candidate.strftime("%A").lower().startswith(weekday.lower()[:3]):
            candidates.append(candidate)
    return candidates[0] if len(candidates) == 1 else None


def _date_evidence(day: int, month: str, detail_html: str, ticket_url: str | None,
                   event_url: str, override: dict | None = None) -> tuple[dt.date | None, str | None, list[int]]:
    """Find a year from source evidence; conflicts and missing evidence stay unresolved."""
    m = MONTHS.get(month.lower())
    if not m: raise ValueError(f"unrecognised month {month!r}")
    evidence = []
    doc = LH.fromstring(detail_html)
    # Explicit machine-readable values and date-labelled attributes take priority.
    for node in doc.xpath('//*[@datetime or @data-date or @itemprop="startDate"]'):
        for attr in ("datetime", "data-date", "content"):
            value = node.get(attr)
            parsed = _evidence_date_value(value, day, m)
            if parsed: evidence.append((parsed, f"detail_{attr}:{value}"))
    for script in doc.xpath('//script[@type="application/ld+json"]'):
        try: payload = json.loads(script.text or "")
        except Exception: continue
        for value in _jsonld_start_dates(payload):
            parsed = _evidence_date_value(value, day, m)
            if parsed: evidence.append((parsed, f"jsonld_startDate:{value}"))
    if ticket_url:
        query = urlsplit(ticket_url).query
        match = re.search(r"(?:webEventId=)(\d{1,2})/(\d{1,2})/(\d{2,4})", query, re.I)
        if match and int(match.group(1)) == day and int(match.group(2)) == m:
            year = _expand_year(match.group(3))
            evidence.append((dt.date(year, m, day), f"booking_event_id:{match.group(0)}"))
    slug = urlsplit(event_url).path
    match = re.search(r"(?:^|[-/])(\d{1,2})-(\d{1,2})-(\d{2,4})(?:[-/]|$)", slug)
    if match and int(match.group(1)) == day and int(match.group(2)) == m:
        year = _expand_year(match.group(3))
        evidence.append((dt.date(year, m, day), f"event_url_date:{match.group(0)}"))
    # A printed full year on the official detail page is also authoritative.
    text = clean(" ".join(doc.itertext()))
    for match in DATE_RE.finditer(text):
        if match.group(4) and int(match.group(2)) == day and MONTHS.get(match.group(3).lower()) == m:
            year = int(match.group(4))
            evidence.append((dt.date(year, m, day), f"detail_text:{match.group(0)}"))
    years = sorted({date.year for date, _ in evidence})
    if len(years) == 1:
        if override and int(override["year"]) != years[0]:
            return None, "conflicting_authoritative_evidence_and_override", sorted(set(years + [int(override["year"])]))
        chosen = next((item for item in evidence if item[0].year == years[0]), None)
        return chosen[0], chosen[1], years
    if len(years) > 1: return None, "conflicting_authoritative_evidence", years
    if override:
        year = int(override["year"])
        override_evidence = clean(override.get("evidence", ""))
        if not override_evidence: raise ValueError("date override requires its evidence")
        return dt.date(year, m, day), f"review_override:{year}; {override_evidence}", [year]
    return None, None, []


def _expand_year(value: str) -> int:
    year = int(value)
    if len(value) == 4: return year
    return 2000 + year if year < 70 else 1900 + year


def _evidence_date_value(value: str | None, day: int, month: int) -> dt.date | None:
    if not value: return None
    match = re.search(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)", value)
    if match:
        year, m, d = map(int, match.groups())
        return dt.date(year, m, d) if (d, m) == (day, month) else None
    match = re.search(r"(?<!\d)(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})(?!\d)", value)
    if match:
        d, m, y = match.groups()
        if (int(d), int(m)) == (day, month): return dt.date(_expand_year(y), int(m), int(d))
    return None


def _jsonld_start_dates(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "startDate" and isinstance(child, str): yield child
            else: yield from _jsonld_start_dates(child)
    elif isinstance(value, list):
        for child in value: yield from _jsonld_start_dates(child)


def _local_start(date: dt.date, clock: str) -> dt.datetime:
    hour, minute = map(int, clock.split(":"))
    local = dt.datetime.combine(date, dt.time(hour, minute), tzinfo=LON)
    roundtrip = local.astimezone(dt.timezone.utc).astimezone(LON)
    if roundtrip.replace(tzinfo=None) != local.replace(tzinfo=None):
        raise ValueError(f"nonexistent Europe/London time {date} {clock}")
    return local


def _cutoff(date: dt.date, clock: str) -> str:
    # Source gives start times but not reliable finish times. A show leaves the upcoming feed at start.
    return _local_start(date, clock).astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def _status(text: str) -> str:
    m = STATUS_RE.search(text or "")
    return STATUSES.get(re.sub(r"\s+", " ", m.group(1).lower()), "on-sale") if m else "on-sale"


def _category(card, title: str) -> str:
    tokens = set((card.get("class") or "").lower().split())
    if tokens.intersection({"film", "screenings", "cinema"}): return "film"
    if tokens.intersection({"theatre", "music", "concert", "comedy", "live", "dance"}): return "live"
    lowered = title.lower()
    if lowered.startswith(("screening", "rbo", "ntl ")): return "film"
    return "other"


def _base_title(title: str) -> str:
    title = clean(STATUS_RE.sub("", title))
    title = DATE_SUFFIX.sub("", title)
    title = CLOCK_SUFFIX.sub("", title)
    title = re.sub(r"\s+\*?(?:matinee|relaxed performance)\*?$", "", title, flags=re.I)
    return clean(title).rstrip(" -–:") or clean(title)


def _extract_ticket(detail_html: str, event_url: str) -> tuple[str | None, str | None]:
    doc = LH.fromstring(detail_html)
    candidates = []
    for a in doc.xpath('//a[@href]'):
        text = clean(" ".join(a.itertext()))
        href = urljoin(event_url, a.get("href", ""))
        if "buy tickets" in text.lower() and "/book/" in urlsplit(href).path:
            candidates.append(href)
    # Exactly one page-level Buy tickets target is expected; multiple differing targets are ambiguous.
    unique = sorted(set(candidates))
    return (unique[0], "official-event-booking") if len(unique) == 1 else (None, None)


def _summary(detail_html: str) -> str:
    doc = LH.fromstring(detail_html)
    paras = doc.xpath('//div[contains(@class,"event-content")]//p')
    for p in paras:
        text = clean(" ".join(p.itertext()))
        if text and not text.lower().startswith(("ticket booking line", "in person :", "do you have an event query", "box office")):
            if len(text) > 220: text = text[:217].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
            return text
    return ""


def parse_listing(page: str, now: dt.datetime) -> list[dict]:
    doc = LH.fromstring(page)
    cards = doc.xpath('//div[contains(concat(" ",normalize-space(@class)," ")," item ")]')
    if not cards:
        if not doc.xpath('//div[contains(@class,"row") and contains(@class,"list-wrapper")]'):
            raise ValueError("programme listing container not found")
    out = []
    for card in cards:
        event_links = [a for a in card.xpath('.//a[@href]') if "/events/event/" in a.get("href", "")]
        if not event_links: continue
        title_node = event_links[-1].xpath(".//h3")
        title = clean(" ".join(title_node[0].itertext())) if title_node else clean(" ".join(event_links[-1].itertext()))
        if not title: continue
        h4 = card.xpath(".//h4")
        date_text = clean(" ".join(h4[0].itertext())) if h4 else ""
        dm = DATE_RE.search(date_text)
        tm = TIME_RE.search(date_text)
        if not dm or not tm: raise ValueError(f"cannot parse date/time for {title!r}: {date_text!r}")
        weekday, day_text, month, explicit_year = dm.groups()
        day = int(day_text)
        date = _date_for(day, month, explicit_year, now, weekday)
        candidates = _candidate_dates(day, month, now)
        date_source = None
        if explicit_year: date_source = f"listing_explicit_year:{explicit_year}"
        elif date is not None: date_source = f"weekday_match:{weekday} {day} {month}"
        clock = f"{int(tm.group(1)):02d}:{tm.group(2)}"
        event_url = urljoin(LISTING_URL, event_links[-1].get("href"))
        if not https_source(event_url) or not urlsplit(event_url).path.startswith("/events/event/"):
            raise ValueError("unexpected event page destination")
        out.append({"title": title, "base_title": _base_title(title), "category": _category(card, title),
                    "date": date.isoformat() if date else None, "date_source": date_source,
                    "date_text": date_text, "weekday": weekday, "day": day, "month": month,
                    "candidate_years": sorted({d.year for d in candidates}), "time": clock,
                    "status": _status(title + " " + clean(" ".join(card.itertext()))),
                    "official_url": event_url})
    unique = {}
    for row in out:
        key = (row["official_url"], row["date"] or row["date_text"], row["time"])
        unique.setdefault(key, row)
    return sorted(unique.values(), key=lambda r: (r["date"] or "9999-99-99", r["time"], r["title"].lower(), r["official_url"]))


def collect_listing(source, now):
    page = source.get(LISTING_URL)
    doc = LH.fromstring(page)
    roots = doc.xpath('//*[@id="event-browser"]')
    if not roots:
        # Retain support for the original complete, unpaginated markup.
        if "data-ajax-url" in page or "data-pages" in page:
            raise ValueError("Unrecognised paginated programme")
        return parse_listing(page, now)
    root = roots[0]
    endpoint = urljoin(LISTING_URL, root.get("data-ajax-url", ""))
    if not https_source(endpoint) or urlsplit(endpoint).path != "/wp-admin/admin-ajax.php":
        raise ValueError("Missing or invalid programme endpoint")
    total = None
    cards = []
    seen = set()
    for number in range(1, 101):
        response = source.listing_batch(endpoint, number)
        data = response.get("data") if isinstance(response, dict) else None
        if (not isinstance(data, dict) or response.get("success") is not True
                or type(data.get("page")) is not int or data["page"] != number
                or type(data.get("total")) is not int or not 0 <= data["total"] <= 500
                or type(data.get("has_more")) is not bool or not isinstance(data.get("html"), str)
                or data.get("category") != "" or data.get("date") != ""):
            raise ValueError("Invalid programme batch")
        if total is None: total = data["total"]
        if total != data["total"]: raise ValueError("Programme changed during collection; retry required")
        fragment = '<div class="row list-wrapper">' + data["html"] + '</div>'
        raw = LH.fromstring(fragment).xpath('//div[contains(concat(" ",normalize-space(@class)," ")," item ")]')
        batch = parse_listing(fragment, now)
        if len(batch) != len(raw): raise ValueError("Unparsed or duplicate programme cards")
        for card in batch:
            key = (card["official_url"], card["date"] or card["date_text"], card["time"])
            if key in seen: raise ValueError("Repeated programme batch or performance")
            seen.add(key)
            cards.append(card)
        if len(cards) > total: raise ValueError("Programme count exceeds source total")
        if not data["has_more"]:
            if len(cards) != total: raise ValueError("Incomplete programme collection")
            return cards
        if not batch or len(cards) >= total: raise ValueError("Inconsistent programme pagination")
    raise ValueError("Programme pagination ceiling reached")


def collect(now: dt.datetime, source=None, date_overrides: dict | None = None) -> tuple[dict, dict]:
    if now.tzinfo is None: raise ValueError("now must be timezone-aware")
    source = source or Source()
    date_overrides = date_overrides or {}
    cards = collect_listing(source, now)
    if len(cards) > 500: raise ValueError("listing size exceeds safe ceiling")
    today = now.astimezone(LON).date()
    last_day = today + dt.timedelta(days=WINDOW_DAYS)
    rows, failures, ticket_unverified, date_issues = [], [], [], []
    for row in cards:
        try:
            detail = source.get(row["official_url"])
            ticket, kind = _extract_ticket(detail, row["official_url"])
            override = date_overrides.get(row["official_url"])
            evidence_date, evidence_source, evidence_years = _date_evidence(
                row["day"], row["month"], detail, ticket, row["official_url"], override)
            if row["date_source"] and row["date_source"].startswith("listing_explicit_year:"):
                listed_date = dt.date.fromisoformat(row["date"])
                if evidence_date and evidence_date != listed_date:
                    date_issues.append({"flag":"needs_review/ambiguous_date", "title":row["base_title"],
                        "date_text":row["date_text"], "candidate_years":sorted({listed_date.year,evidence_date.year}),
                        "official_url":row["official_url"], "evidence":[row["date_source"],evidence_source]})
                    continue
                date, date_source = listed_date, row["date_source"]
            elif evidence_date:
                date, date_source = evidence_date, evidence_source
            elif row["date"]:
                date, date_source = dt.date.fromisoformat(row["date"]), row["date_source"]
            else:
                candidate_years = sorted(set(row["candidate_years"] + evidence_years))
                date_issues.append({"flag":"needs_review/ambiguous_date", "title":row["base_title"],
                    "date_text":row["date_text"], "candidate_years":candidate_years,
                    "official_url":row["official_url"], "evidence":evidence_source or "no unique authoritative or weekday evidence"})
                continue
            row["date"], row["date_source"] = date.isoformat(), date_source
            if date < today or date > last_day or _local_start(date, row["time"]) <= now.astimezone(LON): continue
            if ticket and source.verify_ticket(ticket):
                row["ticket_url"], row["link_kind"] = ticket, kind
            else:
                row["ticket_url"], row["link_kind"] = None, None
                ticket_unverified.append(row["official_url"])
            body_status = _status(" ".join(LH.fromstring(detail).xpath('//div[contains(@class,"event-info")]//text()')))
            if body_status != "on-sale": row["status"] = body_status
            if row["status"] != "on-sale": row["ticket_url"], row["link_kind"] = None, None
            row["summary"] = _summary(detail)
            rows.append(row)
        except Exception as exc:
            failures.append({"url": row["official_url"], "reason": str(exc)[:160]})
    if failures:
        raise RuntimeError(f"official event pages failed ({len(failures)}): {failures[:4]}")
    grouped = {}
    for r in rows:
        group_key = re.sub(r"[^a-z0-9]+", "-", r["base_title"].lower()).strip("-") + "|" + r["category"]
        grouped.setdefault(group_key, []).append(r)
    events = []
    for key, group in sorted(grouped.items()):
        group.sort(key=lambda r: (r["date"], r["time"], r["official_url"]))
        statuses = {r["status"] for r in group}
        event_status = next(iter(statuses)) if len(statuses) == 1 else "on-sale"
        performances = []
        for r in group:
            date = dt.date.fromisoformat(r["date"])
            performances.append({"date": r["date"], "time": r["time"], "timezone": TZ_NAME,
                "status": r["status"], "ticket_url": r["ticket_url"], "link_kind": r["link_kind"],
                "sold_out": r["status"] == "sold_out", "cutoff_at": _cutoff(date, r["time"]),
                "official_url": r["official_url"], "date_source": r["date_source"]})
        first = group[0]
        event_ticket = next((p["ticket_url"] for p in performances if p["ticket_url"]), None)
        event_kind = "official-event-booking" if event_ticket else None
        events.append({"id": "ep-" + sha(key)[:14], "key": key, "title": first["base_title"],
            "start_date": min(r["date"] for r in group), "end_date": max(r["date"] for r in group),
            "performances": performances, "category": first["category"], "status": event_status,
            "official_url": first["official_url"], "ticket_url": event_ticket, "link_kind": event_kind,
            "summary": next((r.get("summary", "") for r in group if r.get("summary")), ""),
            "origin": LISTING_URL})
    feed = {"schema": SCHEMA, "feed": FEED_NAME, "version": None, "approved_at": None,
        "generated_at": now.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        "source_checked_at": now.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        "window": {"start_date": today.isoformat(), "end_date": last_day.isoformat(), "timezone": TZ_NAME},
        "events": events}
    facts = {"listing_cards": len(cards), "upcoming_performances": len(rows), "event_groups": len(events),
        "page_failures": failures, "ticket_links_unverified": ticket_unverified, "date_issues": date_issues}
    return feed, facts


def validate_feed(feed: dict, now: dt.datetime, allow_empty: bool = True) -> list[str]:
    errors = []
    if not isinstance(feed, dict): return ["feed is not an object"]
    if feed.get("schema") != SCHEMA or feed.get("feed") != FEED_NAME: errors.append("unexpected schema or feed name")
    if not isinstance(feed.get("events"), list): return errors + ["events must be an array"]
    if not feed["events"] and not allow_empty: errors.append("empty feed is not permitted for this operation")
    ids, keys = set(), set()
    for e in feed["events"]:
        if not isinstance(e, dict): errors.append("event is not an object"); continue
        for k in ("id", "key", "title", "start_date", "end_date", "category", "status", "official_url", "performances"):
            if not e.get(k): errors.append(f"event missing {k}")
        if e.get("id") in ids or e.get("key") in keys: errors.append("duplicate event id/key")
        ids.add(e.get("id")); keys.add(e.get("key"))
        if e.get("category") not in ("film", "live", "other"): errors.append("invalid event category")
        if e.get("status") not in ("on-sale", "sold_out", "cancelled", "postponed"): errors.append("invalid event status")
        if not https_source(e.get("official_url", "")): errors.append("event URL is not an official HTTPS event page")
        if not isinstance(e.get("performances"), list) or not e["performances"]: errors.append("event has no performances"); continue
        pkeys = set()
        for p in e["performances"]:
            try:
                d = dt.date.fromisoformat(p["date"]); start = _local_start(d, p["time"])
                if start <= now.astimezone(LON): errors.append("past performance in upcoming feed")
                if p["timezone"] != TZ_NAME: errors.append("incorrect local timezone")
                expected = _cutoff(d, p["time"])
                if p["cutoff_at"] != expected: errors.append("performance cutoff mismatch")
                u = p.get("ticket_url")
                if p.get("status") in ("cancelled", "postponed", "sold_out") and u: errors.append("non-sale status exposes booking URL")
                if u and (p.get("link_kind") != "official-event-booking" or not https_source(u) or urlsplit(u).path != "/book/"):
                    errors.append("invalid booking destination")
                pk = (p["date"], p["time"])
                if pk in pkeys: errors.append("duplicate performance")
                pkeys.add(pk)
            except Exception: errors.append("invalid performance date/time/cutoff")
    return errors


def _active_events(feed: dict, now: dt.datetime) -> list[dict]:
    """Canonicalize a feed for comparison at this collection instant, excluding expired shows."""
    active = []
    for source_event in feed.get("events", []):
        event = dict(source_event)
        event["_source_official_url"] = source_event.get("official_url")
        performances = []
        for source_perf in event.get("performances", []):
            try: cutoff = dt.datetime.fromisoformat(source_perf["cutoff_at"].replace("Z", "+00:00"))
            except Exception: cutoff = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
            if cutoff > now.astimezone(dt.timezone.utc): performances.append(dict(source_perf))
        if not performances: continue
        performances.sort(key=lambda p: (p["date"], p["time"], p["official_url"]))
        event["performances"] = performances
        event["start_date"] = min(p["date"] for p in performances)
        event["end_date"] = max(p["date"] for p in performances)
        event["official_url"] = performances[0].get("official_url", event.get("official_url"))
        statuses = {p["status"] for p in performances}
        event["status"] = next(iter(statuses)) if len(statuses) == 1 else "on-sale"
        first_ticket = next((p.get("ticket_url") for p in performances if p.get("ticket_url")), None)
        event["ticket_url"] = first_ticket
        event["link_kind"] = "official-event-booking" if first_ticket else None
        active.append(event)
    return sorted(active, key=lambda e: e.get("key", ""))


def substantive_changes(old: dict | None, new: dict, now: dt.datetime) -> list[str]:
    """Describe reviewer-relevant changes, ignoring rolling metadata and expired performances.

    Window dates and generated/source-check timestamps are mechanical. Each feed is projected
    onto performances whose cutoffs are still ahead at the new collection instant, so routine
    expiry does not create a proposal. New upcoming events/performances remain substantive;
    events that first fit after the rolling window end advances are called out explicitly.
    """
    if old is None: return ["Initial collection: review the full upcoming programme."]
    before, after = _active_events(old, now), _active_events(new, now)
    old_events = {e["key"]: e for e in before}
    new_events = {e["key"]: e for e in after}
    messages = []
    old_end = (old.get("window") or {}).get("end_date")
    new_end = (new.get("window") or {}).get("end_date")
    for key in sorted(new_events.keys() - old_events.keys()):
        event = new_events[key]
        if old_end and new_end and old_end < event["start_date"] <= new_end and old_end < new_end:
            messages.append(f"New event entered the collection window because its end advanced: {event['title']} ({event['start_date']}).")
        else: messages.append(f"New upcoming event: {event['title']} ({event['start_date']}).")
    for key in sorted(old_events.keys() - new_events.keys()):
        event = old_events[key]
        messages.append(f"Upcoming event removed: {event['title']} ({event['start_date']}).")
    fields = (("title", "title"), ("category", "category"), ("status", "status"),
              ("ticket_url", "event ticket link"), ("link_kind", "event ticket link type"))
    for key in sorted(old_events.keys() & new_events.keys()):
        a, b = old_events[key], new_events[key]
        label = b.get("title", key)
        for field, name in fields:
            if a.get(field) != b.get(field): messages.append(f"{label}: {name} changed.")
        if a.get("_source_official_url") == b.get("_source_official_url") and a.get("summary") != b.get("summary"):
            messages.append(f"{label}: summary changed.")
        old_ps, new_ps = a["performances"], b["performances"]
        old_by_url, new_by_url = {}, {}
        for p in old_ps: old_by_url.setdefault(p.get("official_url"), []).append(p)
        for p in new_ps: new_by_url.setdefault(p.get("official_url"), []).append(p)
        matched_old, matched_new = set(), set()
        for url in old_by_url.keys() & new_by_url.keys():
            if len(old_by_url[url]) == len(new_by_url[url]) == 1:
                op, np = old_by_url[url][0], new_by_url[url][0]
                matched_old.add(id(op)); matched_new.add(id(np))
                changes = []
                for field, name in (("date", "date"), ("time", "time"), ("status", "status"),
                                    ("ticket_url", "ticket link"), ("link_kind", "link type")):
                    if op.get(field) != np.get(field):
                        changes.append(f"{name} changed from {op.get(field)} to {np.get(field)}")
                if changes: messages.append(f"{label} performance ({np['date']}): " + "; ".join(changes) + ".")
        for p in old_ps:
            if id(p) not in matched_old and not any((p.get("date"),p.get("time"),p.get("official_url")) ==
                    (q.get("date"),q.get("time"),q.get("official_url")) for q in new_ps):
                messages.append(f"Upcoming performance removed from {label}: {p['date']} {p['time']}.")
        for p in new_ps:
            if id(p) not in matched_new and not any((p.get("date"),p.get("time"),p.get("official_url")) ==
                    (q.get("date"),q.get("time"),q.get("official_url")) for q in old_ps):
                messages.append(f"New upcoming performance for {label}: {p['date']} {p['time']}.")
    return messages


class Store:
    def __init__(self, root="electric-palace/state"):
        self.root = Path(root)
        for name in ("proposals", "versions", "history", "published"):
            (self.root / name).mkdir(parents=True, exist_ok=True)
        if not (self.root / "current.json").exists(): atomic_write(self.p("current.json"), jdump({"version": None}))
        if not (self.root / "last_success.json").exists(): atomic_write(self.p("last_success.json"), jdump({"at": None, "result": "uninitialised"}))

    def p(self, name: str) -> Path: return self.root / name
    def current_id(self):
        return json.loads(self.p("current.json").read_text()).get("version")
    def current_feed(self):
        vid = self.current_id()
        if not vid: return None
        f = self.p(f"versions/{vid}/approved.json")
        return json.loads(f.read_text()) if f.exists() else None
    def _id(self, now): return now.strftime("%Y%m%dT%H%M%S") + "-" + sha(now.isoformat())[:6]
    def propose(self, feed, facts, now):
        errors = validate_feed(feed, now)
        if errors: return {"status": "failed", "errors": errors}
        old = self.current_feed()
        changes = substantive_changes(old, feed, now)
        date_issues = facts.get("date_issues", [])
        if old is not None and not changes and not date_issues:
            atomic_write(self.p("last_success.json"), jdump({"at": now.isoformat(), "result": "no-change"}))
            return {"status": "unchanged", "events": len(feed["events"])}
        if date_issues:
            changes.append(f"{len(date_issues)} ambiguous date item(s) need review; unresolved items are excluded from the feed.")
        facts = dict(facts)
        facts["changes"] = changes
        pid = self._id(now)
        proposal = {"id": pid, "created_at": now.isoformat(), "base_version": self.current_id(), "feed": feed, "facts": facts}
        atomic_write(self.p(f"proposals/{pid}.json"), jdump(proposal))
        report = self.p(f"proposals/{pid}.md")
        lines = ["# Electric Palace programme proposal", "", f"Proposal: `{pid}`", "",
            f"Events: {len(feed['events'])}; performances: {facts.get('upcoming_performances', 0)}.", "",
            "## Substantive changes", ""]
        lines.extend(f"- {change}" for change in changes)
        if date_issues:
            lines.extend(["", "## Needs review: ambiguous dates", ""])
            for issue in date_issues:
                years = ", ".join(str(y) for y in issue.get("candidate_years", [])) or "none determined"
                lines.append(f"- **{issue.get('title','Untitled')} — {issue.get('date_text','date unavailable')}**: candidate years {years}; {issue.get('evidence','no unique evidence')}. This item is excluded from the approved feed until resolved.")
                lines.append(f"  Official event page: {issue.get('official_url')}")
        lines.extend(["", "Review all titles, dates, statuses and booking destinations against the official pages before approval.",
            "Unresolved ambiguous-date proposals cannot be approved. Resolve the year with source evidence, add an override in state/date-overrides.json, and collect again.", ""])
        report.write_text("\n".join(lines))
        atomic_write(self.p("last_success.json"), jdump({"at": now.isoformat(), "result": "pending_review", "proposal_id": pid}))
        return {"status": "pending_review", "proposal_id": pid, "events": len(feed["events"]), "report": str(report)}
    def approve(self, proposal_id, now):
        file = self.p(f"proposals/{proposal_id}.json")
        if not file.exists(): raise ValueError("proposal does not exist")
        p = json.loads(file.read_text())
        if p["base_version"] != self.current_id(): raise ValueError("proposal base version changed")
        if p.get("facts", {}).get("date_issues"):
            raise ValueError("proposal contains unresolved ambiguous dates; resolve them and collect again")
        created = dt.datetime.fromisoformat(p["created_at"])
        if now - created > dt.timedelta(hours=MAX_PROPOSAL_AGE_H): raise ValueError("proposal expired")
        f = p["feed"]
        f["version"] = self._id(now); f["approved_at"] = now.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")
        errs = validate_feed(f, now)
        if errs: raise ValueError("proposal no longer valid: " + "; ".join(errs))
        vid = f["version"]; vdir = self.p(f"versions/{vid}"); vdir.mkdir(parents=True, exist_ok=False)
        atomic_write(vdir / "approved.json", jdump(f)); atomic_write(self.p("published/approved.json"), jdump(f))
        atomic_write(self.p("current.json"), jdump({"version": vid, "approved_at": f["approved_at"]}))
        atomic_write(self.p(f"history/{now.strftime('%Y%m%dT%H%M%S')}.json"), jdump({"action":"approve", "version":vid, "proposal":proposal_id}))
        return {"status":"approved", "version":vid, "events":len(f["events"])}
    def rollback(self, version_id, now):
        src = self.p(f"versions/{version_id}/approved.json")
        if not src.exists(): raise ValueError("version does not exist")
        raw = src.read_bytes(); feed = json.loads(raw)
        # Rollback restores immutable approved bytes; consumers apply each performance cutoff.
        structural_time = dt.datetime(1970, 1, 1, tzinfo=LON)
        errors = validate_feed(feed, structural_time)
        if errors: raise ValueError("version is invalid: " + "; ".join(errors))
        atomic_write(self.p("published/approved.json"), raw)
        atomic_write(self.p("current.json"), jdump({"version":version_id, "approved_at":feed.get("approved_at"), "rolled_back_at":now.isoformat()}))
        atomic_write(self.p(f"history/{now.strftime('%Y%m%dT%H%M%S')}.json"), jdump({"action":"rollback", "version":version_id}))
        return {"status":"exact_rollback", "version":version_id}


def cmd_propose(store: Store, now: dt.datetime, source=None, date_overrides: dict | None = None):
    try:
        feed, facts = collect(now, source, date_overrides)
        return store.propose(feed, facts, now)
    except Exception as exc:
        return {"status":"failed", "reason":str(exc)[:500]}
