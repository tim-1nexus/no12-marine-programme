"""Builds the paste-ready replacement for ONLY the event-listing block of each existing page.

The live block is taken verbatim; the only edits are
  1. data-ev-key / data-ev-cutoff (and data-ev-start) attributes on the cards that are already there,
  2. one short <noscript> sentence in the existing note style,
  3. the loader script appended after the block (the one-line SCOPE and FEED_URL differ per page).
Editorial text, headings, FAQs, markup and classes are untouched.  Refuses to build if an expected anchor is missing.
"""
import datetime as dt, html as H, json, os, re, sys
import events_pipeline as P

LOADER_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "events_loader.js")
SCOPE_LINE = re.compile(r'  var SCOPE = \{[^\n]*\};')
FEED_LINE = '  var FEED_URL = "";'
NOSCRIPT_TEXT = "This listing was last refreshed on {d}. With JavaScript turned off it cannot update or remove finished events by itself, so please check Love Lyme Regis for the latest dates."

PAGES = {  # name: (kind, month, page id, public path)
    "annual-2027": ("year", None, "aouMUdFTLcBQy1wtsOgR", "/lyme-regis-events-2027"),
    **{f"month-2027-{m:02d}": ("month", m, pid, f"/lyme-regis-events-{P.MONTHS[m-1].lower()}-2027") for m, pid in
       [(1, "0fwEdrLBN35EcmMxpdJP"), (2, "0b7K5daYrkHtoaV9MrJ8"), (3, "kR4bBJSkWAgMhGTKrF9y"), (4, "MAG1AaazTXtTgI5oAKhv"), (5, "Ho3Z2lrZPk7oGxjXx7W2"), (6, "daRMYGzN7uHONWFiTIEJ"), (7, "aAT1oXT9mQOOZKTJDWF3"), (8, "QVLrrHZyvrqYaV761uLN")]},
}
YEAR = 2027

def loader_for(kind, month, feed_url, loader_text=None):
    src = loader_text if loader_text is not None else open(LOADER_FILE, encoding="utf-8").read()
    scope = ('  var SCOPE = {kind: "year", year: %d, rootId: "no12-events-content"};' % YEAR) if kind == "year" else ('  var SCOPE = {kind: "month", year: %d, month: %d, rootId: "jm-events"};' % (YEAR, month))
    if not SCOPE_LINE.search(src) or FEED_LINE not in src: raise ValueError("loader.js no longer has the expected SCOPE / FEED_URL lines")
    return SCOPE_LINE.sub(lambda m: scope, src, count=1).replace(FEED_LINE, '  var FEED_URL = "%s";' % feed_url, 1)

def by_url(feed_events):
    d = {}
    for e in feed_events: d.setdefault(e["url"], []).append(e)
    return d

def match_annual(url, start, idx):
    for e in idx.get(url, []):
        if e["start_date"] == start: return e
    return None

def match_month(url, number_text, month, idx):
    first, last = f"{YEAR}-{month:02d}-01", f"{YEAR}-{month:02d}-{P_last(month):02d}"
    cands = [e for e in idx.get(url, []) if e["start_date"] <= last and e["end_date"] >= first]
    if len(cands) == 1: return cands[0]
    m = re.match(r"(\d{1,2})", number_text or "")
    if m:
        day = int(m.group(1))
        pick = [e for e in cands if (int(e["start_date"][8:]) == day and e["start_date"] >= first) or (e["start_date"] < first and day == 1)]
        if len(pick) == 1: return pick[0]
    return None
def P_last(month): return (dt.date(YEAR + (month == 12), month % 12 + 1, 1) - dt.timedelta(days=1)).day

def add_attrs(tag_html, e, month=None):
    extra = f' data-ev-key="{H.escape(e["key"], quote=True)}" data-ev-cutoff="{e["cutoff"]}"' + (f' data-ev-start="{e["start_date"]}"' if month else "")
    q = lambda v: H.escape(v, quote=True)          # stamps of the feed values this card was reconciled with (the loader rewrites a field only when the feed moves on from its stamp)
    extra += f' data-ev-t="{q(e["title"])}" data-ev-v="{q((e.get("venue") or "") + "|" + (e.get("meta") or ""))}" data-ev-w="{e["start_date"]}|{e["end_date"]}|{e.get("start_time") or ""}" data-ev-u="{q(e["url"] + "|" + e["link_kind"])}"'
    return tag_html[:-1] + extra + ">"

TIME_WORD = re.compile(r"(\d{1,2}(?:\.\d{2})?(?:am|pm)|12 noon|midnight)")
def compare_annual(blk, e):
    meta = re.search(r'<p class="ev-meta">(.*?)</p>', blk, flags=re.S); txt = H.unescape(re.sub(r"<[^>]+>", "", meta.group(1))) if meta else ""
    page_t = re.search(r"\b(\d{2}:\d{2})\b", txt); diffs = []
    if (page_t.group(1) if page_t else None) != (e.get("start_time") if e.get("origin") != "curated" else None) and e["origin"] != "curated":
        diffs.append(f"time: page {page_t.group(1) if page_t else 'not given'} vs source {e.get('start_time') or 'not published'}")
    if e.get("venue") and e["origin"] != "curated" and e["venue"].lower() not in txt.lower(): diffs.append(f"venue: page '{txt[:60]}' vs source '{e['venue']}'")
    return diffs
def compare_month(blk, e):
    line = re.search(r'<p class="ev-date">(.*?)</p>', blk, flags=re.S); txt = H.unescape(re.sub(r"<[^>]+>", "", line.group(1))) if line else ""
    m = TIME_WORD.search(txt); want = P.time_word(e["start_time"]) if e.get("start_time") else None; diffs = []
    rng = re.search(r"(\d{1,2}(?:\.\d{2})?)\s*[\u2013-]\s*\d{1,2}(?:\.\d{2})?(am|pm)", txt)                      # "3\u20134pm": the start is 3pm
    got = (rng.group(1) + rng.group(2)) if rng else (m.group(1) if m else None)
    if got != want: diffs.append(f"time: page '{got or 'not given'}' vs source '{want or 'not published'}'")
    st = re.search(r"<strong>(.*?)</strong>", re.search(r"<h3>.*?</article>", blk, flags=re.S).group(0) if "<h3>" in blk else "", flags=re.S)
    if e.get("venue") and st and H.unescape(re.sub("<[^>]+>", "", st.group(1))).split(",")[0].split("/")[0].strip().lower()[:12] not in e["venue"].lower() and e["venue"].lower()[:12] not in H.unescape(st.group(1)).lower():
        diffs.append(f"venue: page '{H.unescape(st.group(1))[:50]}' vs source '{e['venue']}'")
    return diffs

def flag_statements(block_html):
    """Dated or count statements OUTSIDE the listings that could become inconsistent after a refresh. Reported, never rewritten."""
    body = re.sub(r"<script.*?</script>|<style.*?</style>", "", block_html, flags=re.S)
    body = re.sub(r"<(article class=\"jm-event|li><div class=\"ev-date).*?</(article|li)>", "", body, flags=re.S)
    out = []
    for m in re.finditer(r"<(p|h2|h3|figcaption|span|div)\b[^>]*>([^<]*(?:<(?:br|strong|em|a)\b[^>]*>[^<]*(?:</(?:strong|em|a)>[^<]*)?)*)</\1>", body, flags=re.S):
        t = re.sub(r"\s+", " ", H.unescape(re.sub(r"<[^>]+>", " ", m.group(2)))).strip()
        if len(t) < 12: continue
        if re.search(r"Listings checked|\b(one|two|three|four|five|six|seven|eight|nine|ten)\b.{0,40}\b(dates?|events?|listings?|reasons|classes|sessions)\b|\b\d{1,2}(?:\u2013\d{1,2})? (January|February|March|April|May|June|July|August|September|October|November|December)\b|THREE DATES|FOUR REASONS", t, re.I):
            out.append(t[:230])
    return list(dict.fromkeys(out))

def build_block(name, template, feed, now, feed_url="", loader_text=None):
    kind, month, pid, path = PAGES[name]; idx = by_url(feed["events"]); report = {"page": name, "path": path, "page_id": pid, "matched": [], "unmatched_static": [], "not_on_page": [], "statements": [], "field_diffs": []}
    out = template
    if kind == "year":
        def li(m):
            blk = m.group(0); href = re.search(r'<a href="([^"]+)"', blk); dtm = re.search(r'<time datetime="([^"]+)"', blk); title = re.search(r"<strong>(.*?)</strong>", blk)
            e = match_annual(H.unescape(href.group(1)), dtm.group(1), idx) if href and dtm else None
            label = H.unescape(title.group(1)) if title else "?"
            if not e: report["unmatched_static"].append(f"{label} ({dtm.group(1) if dtm else '?'}) is on the page but not in the approved feed"); return blk
            report["matched"].append(e["key"]); report["field_diffs"].extend(f"{label}: {d}" for d in compare_annual(blk, e)); return add_attrs("<li>", e) + blk[4:]
        out = re.sub(r'<li><div class="ev-date"><time datetime="[^"]+">.*?</li>', li, out, flags=re.S)
        first_anchor = "Multi-day events may have different sessions and opening times.</p>"
        if first_anchor not in out: raise ValueError(f"{name}: expected intro anchor not found; refusing to guess an insertion point")
        out = out.replace(first_anchor, first_anchor + '<noscript><p class="ev-small">' + NOSCRIPT_TEXT.format(d=f"{now.day} {P.MONTHS[now.month-1]} {now.year}") + "</p></noscript>", 1)
        first, last = f"{YEAR}-01-01", f"{YEAR}-12-31"
        shown = {m for m in report["matched"]}
        report["not_on_page"] = [f"{e['title']} {e['start_date']}" for e in feed["events"] if P_overlap(e, first, last) and e["key"] not in shown and "year" in (e.get("surfaces") or ["year", "month"])]
    else:
        def art(m):
            blk = m.group(0); href = re.search(r'<a href="([^"]+)">Event details', blk); num = re.search(r'class="jm-number">([^<]*)<', blk); title = re.search(r"<h3>(.*?)</h3>", blk)
            e = match_month(H.unescape(href.group(1)), H.unescape(num.group(1)) if num else "", month, idx) if href else None
            if not e: report["unmatched_static"].append(f"{H.unescape(title.group(1)) if title else '?'} is on the page but not in the approved feed"); return blk
            report["matched"].append(e["key"]); report["field_diffs"].extend(f"{H.unescape(title.group(1)) if title else '?'}: {d}" for d in compare_month(blk, e)); return add_attrs('<article class="jm-event ev-reveal">', e, month) + blk[len('<article class="jm-event ev-reveal">'):]
        out = re.sub(r'<article class="jm-event ev-reveal">.*?</article>', art, out, flags=re.S)
        note = re.search(r'<p class="ev-note">.*?</p>', out, flags=re.S)
        if not note: raise ValueError(f"{name}: expected attribution note not found; refusing to guess an insertion point")
        out = out[:note.end()] + '<noscript><p class="ev-note">' + NOSCRIPT_TEXT.format(d=f"{now.day} {P.MONTHS[now.month-1]} {now.year}") + "</p></noscript>" + out[note.end():]
        first, last = f"{YEAR}-{month:02d}-01", f"{YEAR}-{month:02d}-{P_last(month):02d}"
        shown = set(report["matched"])
        report["not_on_page"] = [f"{e['title']} {e['start_date']}" for e in feed["events"] if P_overlap(e, first, last) and e["key"] not in shown and "month" in (e.get("surfaces") or ["year", "month"])]
    report["statements"] = flag_statements(template)
    out = out.rstrip("\n") + "\n<script>\n" + loader_for(kind, month, feed_url, loader_text).strip() + "\n</script>\n"
    return out, report

def P_overlap(e, first, last): return e["start_date"] <= last and e["end_date"] >= first

def build_all(templates, feed, now, feed_url="", loader_text=None):
    return {n: build_block(n, templates[n], feed, now, feed_url, loader_text) for n in PAGES}


