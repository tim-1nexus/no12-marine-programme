import datetime as dt, json, os, shutil, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import events_pipeline as P

NOW = dt.datetime(2026, 12, 14, 18, 0, tzinfo=P.LON)
def at(y, m, d, h=12, mi=0): return dt.datetime(y, m, d, h, mi, tzinfo=P.LON)

# ---------- fixtures that reproduce the source markup ----------
def ordinal(n): return f"{n}{'th' if 11 <= n % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"
def dtext(date):
    d = dt.date.fromisoformat(date); return f"{P.DAYS[d.weekday()]} {ordinal(d.day)} {P.MONTHS[d.month - 1]} {d.year}"
def rtext(s, e=None): return dtext(s) if not e or e == s else f"{dtext(s)} - {dtext(e)}"
def box(path, title, s, e=None, time=None, venue="Strawberry Tree"):
    t = f'<div class="listingbox-time"><i class="fa fa-clock-o"></i>{time}</div>' if time else ""
    v = f'<div class="event-venue">{venue}</div>' if venue else ""
    return (f'<div class="4u"><div class="listingbox-container events-by-date"><div class="listingbox"><a href="{path}"><div class="listingbox-img"></div><div class="listingbox-text">'
            f'<strong>{title}</strong><div class="listingbox-size">{rtext(s, e)}</div>{t}{v}<div class="listingbox-button"><a class="button" href="{path}">Full details</a></div></div></div></a></div></div>')
def listing(boxes, months=("december", "january")):
    nav = "".join(f'<a href="/events/{m}">{m.title()}</a>' for m in months)
    return f"<html><body>{nav}<div class='row'>{''.join(boxes)}</div></body></html>"
def detail(title, dates=(), venue="Strawberry Tree, Lyme Regis", website=None, cancelled=None, related=True):
    boxes = "".join(f'<div class="event-details-dates-box">' + (f'<div class="event-details-location"><a href="/v">{venue}</a></div>' if i == 0 else "") +
                    f'<div class="event-details-dates">{rtext(s, e)}</div>' + (f'<div class="event-time"><i></i> {t}</div>' if t else "") + "</div>" for i, (s, e, t) in enumerate(dates))
    undated = "" if dates else "Dates for next event to be confirmed"
    web = f'<div class="event-website"><a class="button" href="{website}">View event website</a></div>' if website else ""
    rel = '<div class="directorylist"><div class="listingbox-container"><strong>Last year</strong><div class="listingbox-size"><i></i> Monday 16th June 2025</div></div></div>' if related else ""
    c = f'<div class="event-cancelled">{cancelled}</div>' if cancelled else ""
    return (f'<html><body><div class="event-wrapper"><div class="event-header container">{c}<h1>{title}</h1></div><div class="event-dates">{boxes}{undated}</div>'
            f'<script type="application/ld+json">{{"startDate":"2025-06-16"}}</script><div class="container wrapper"><div class="event-description"><p>Original source prose that must never be copied.</p></div>{web}</div>{rel}</body></html>')

class FakeSource:
    def __init__(self, pages, links_ok=True): self.pages, self.links_ok, self.calls = pages, links_ok, []
    def get(self, url):
        self.calls.append(url); p = url.replace(P.BASE, "")
        if p in self.pages:
            v = self.pages[p]
            if isinstance(v, Exception): raise v
            return v
        raise IOError("404 " + p)
    def check_link(self, url): return self.links_ok if isinstance(self.links_ok, bool) else url in self.links_ok

def site(events, extra_listing=(), months=None, az=None, details=None):
    """events: list of (path,title,start,end,time,venue,detail_dates,website,cancelled)"""
    boxes = []; dets = {}
    for e in events:
        path, title, s, en, t, v = e[:6]; dd = e[6] if len(e) > 6 else [(s, en, None)]; web = e[7] if len(e) > 7 else None; canc = e[8] if len(e) > 8 else None
        boxes.append(box(path, title, s, en, t, v))
        dets.setdefault(path, detail(title, dd, v or "Strawberry Tree", web, canc))
    pages = {"/events": listing(boxes + list(extra_listing)), "/events/all": "<html>" + "".join(f'<a href="{p}">x</a>' for p in sorted(dets)) + "</html>"}
    for m in (months or []): pages[f"/events/{m}"] = listing([])
    pages.update(dets); pages.update(details or {})
    return pages

class T(unittest.TestCase):
    def setUp(self): self.d = tempfile.mkdtemp(); self.store = P.Store(self.d)
    def tearDown(self): shutil.rmtree(self.d, ignore_errors=True)
    def collect(self, pages, now=NOW, curated=None, **kw): return P.collect(now, FakeSource(pages, **kw), curated)
    def propose(self, pages, now=NOW, curated=None, **kw): return P.cmd_propose(self.store, now, FakeSource(pages, **kw), curated)
    def seed(self, n=8, now=NOW):
        ev = [(f"/events/e{i}", f"Event {i}", (now.date() + dt.timedelta(days=5 + i)).isoformat(), None, "11:00", "Hall") for i in range(n)]
        r = self.propose(site(ev), now); a = P.cmd_approve(self.store, now, r["proposal_id"]); self.assertEqual(a["status"], "approved_local_version"); return ev

    # ---- parsing
    def test_01_date_and_time_parsing(self):
        self.assertEqual(P.parse_dates("Friday 1st January 2027"), (dt.date(2027, 1, 1), dt.date(2027, 1, 1)))
        self.assertEqual(P.parse_dates("Saturday 12th June 2027 - Sunday 13th June 2027"), (dt.date(2027, 6, 12), dt.date(2027, 6, 13)))
        self.assertEqual(P.parse_dates("Sunday 2nd May 2027"), (dt.date(2027, 5, 2),) * 2); self.assertEqual(P.parse_dates("Wednesday 23rd June 2027")[0], dt.date(2027, 6, 23))
        self.assertIsNone(P.parse_dates("Dates for next event to be confirmed")); self.assertIsNone(P.parse_dates("Monday 5th May 2027 - Monday 1st May 2027"))
        self.assertEqual(P.parse_time("11:00 - 14:30"), ("11:00", "14:30")); self.assertEqual(P.parse_time("9:05"), ("09:05", None)); self.assertEqual(P.parse_time("25:00"), (None, None)); self.assertEqual(P.parse_time("All day"), (None, None))
    def test_02_listing_boxes_are_parsed_with_time_and_venue(self):
        b = P.parse_listing(listing([box("/events/a", "A &amp; B", "2027-01-01", None, "12:00", "Windsor Terrace"), box("/events/b", "Fossil", "2027-06-12", "2027-06-13", None, None)]))
        self.assertEqual((b[0]["title"], b[0]["time"], b[0]["venue"], b[0]["path"]), ("A & B", "12:00", "Windsor Terrace", "/events/a")); self.assertEqual((b[1]["range"][1], b[1]["time"], b[1]["venue"]), (dt.date(2027, 6, 13), None, None))
    # ---- recurring dates
    def test_03_one_source_url_with_several_dates_gives_separate_occurrences(self):
        dates = ["2027-01-31", "2027-02-28", "2027-04-04", "2027-05-23"]
        pages = site([("/events/tapas", "Classic tapas", d, None, "11:00", "Strawberry Tree", [(x, x, "11:00 - 14:30") for x in dates]) for d in dates])
        recs, f = self.collect(pages); self.assertEqual([r["start_date"] for r in recs], dates); self.assertEqual(len({r["id"] for r in recs}), 4); self.assertEqual(len({r["key"] for r in recs}), 4)
        self.assertEqual({r["end_time"] for r in recs}, {"14:30"}); self.assertEqual(f["conflicts"], [])
    def test_04_dates_in_related_articles_are_never_extracted(self):
        pages = site([("/events/fossil", "Fossil Festival", "2027-06-12", "2027-06-13", None, "Lyme Regis", [("2027-06-12", "2027-06-13", None)])])
        pages["/events/fossil"] = pages["/events/fossil"].replace("Last year", "Fossil Festival 2025"); recs, _ = self.collect(pages)
        self.assertEqual([(r["start_date"], r["end_date"]) for r in recs], [("2027-06-12", "2027-06-13")])
        self.assertNotIn("2025-06-16", [o["start"].isoformat() for o in P.parse_detail(pages["/events/fossil"])["occurrences"]])
    def test_05_same_occurrence_on_overview_and_month_pages_is_collected_once_and_month_extras_are_flagged(self):
        e = ("/events/a", "Event A", "2027-01-20", None, "10:00", "Hall"); pages = site([e], months=["january"])
        pages["/events/january"] = listing([box("/events/a", "Event A", "2027-01-20", None, "10:00", "Hall"), box("/events/b", "Event B", "2027-01-22", None, "10:00", "Hall")], months=())
        pages["/events/b"] = detail("Event B", [("2027-01-22", "2027-01-22", "10:00")]); pages["/events"] = pages["/events"].replace("</body>", "<a href='/events/january'>January</a></body>")
        recs, f = self.collect(pages); self.assertEqual(len([r for r in recs if r["path"] == "/events/a"]), 1); self.assertTrue(any("Event B" in x for x in f["month_vs_overview"]))
    # ---- exclusions / editorial
    def test_06_editorial_and_marine_exclusions(self):
        ev = [("/events/allwrappedup", "All Wrapped Up : Artists, Makers &amp; Creators Exhibition", "2026-12-05", "2027-01-03", "10:00", "The Malthouse Gallery"),
              ("/marinetheatre", "Marine Theatre: Music, comedy, theatre &amp; cinema", "2026-09-01", "2027-02-28", None, "Marine Theatre"),
              ("/events/keep", "Keep me", "2027-01-05", None, "10:00", "Hall")]
        recs, f = self.collect(site(ev)); self.assertEqual([r["title"] for r in recs], ["Keep me"]); self.assertEqual(len(f["excluded"]), 2)
    def test_07_descriptions_are_original_and_never_copy_source_prose(self):
        r = P.public_event(self.collect(site([("/events/a", "Spring Fair", "2027-03-06", None, "11:00", "Hall")]))[0][0])
        self.assertIn("Spring Fair is listed at Hall on Saturday 6 March 2027, starting at 11am.", r["summary"]); self.assertNotIn("Original source prose", json.dumps(r))
    # ---- statuses
    def test_08_explicit_status_from_banner_or_title_only(self):
        pages = site([("/events/a", "Sea swim", "2027-07-04", None, "10:00", "Beach", [("2027-07-04", "2027-07-04", "10:00")], None, "Event cancelled"),
                      ("/events/b", "POSTPONED: Fair", "2027-07-05", None, "10:00", "Hall"), ("/events/c", "Fun day", "2027-07-06", None, "10:00", "Hall")])
        recs, _ = self.collect(pages); st = {r["path"]: (r["status"], r["title"]) for r in recs}
        self.assertEqual(st["/events/a"], ("cancelled", "Sea swim")); self.assertEqual(st["/events/b"], ("postponed", "Fair")); self.assertEqual(st["/events/c"], (None, "Fun day"))
        self.assertEqual(P.status_from_title("Sold out - Gala"), "sold_out"); self.assertIsNone(P.status_from_title("Cancel culture talk"))
    # ---- time rules
    def test_09_expiry_multi_day_runs_to_end_of_final_local_day(self):
        r = {"start_date": "2027-07-30", "end_date": "2027-08-07", "start_time": None, "end_time": None}
        self.assertFalse(P.is_expired(r, at(2027, 8, 7, 23, 59))); self.assertTrue(P.is_expired(r, at(2027, 8, 8, 0, 0)))
        r2 = dict(r, start_time="09:00", end_time="17:00"); self.assertFalse(P.is_expired(r2, at(2027, 8, 7, 22, 0)))                 # a daily finish time does not shorten a multi-day run
    def test_10_single_day_uses_reliable_finish_time_else_end_of_day(self):
        a = {"start_date": "2027-02-01", "end_date": "2027-02-01", "start_time": "11:00", "end_time": "14:30"}; b = dict(a, end_time=None)
        self.assertFalse(P.is_expired(a, at(2027, 2, 1, 14, 29))); self.assertTrue(P.is_expired(a, at(2027, 2, 1, 14, 30))); self.assertFalse(P.is_expired(b, at(2027, 2, 1, 23, 59))); self.assertTrue(P.is_expired(b, at(2027, 2, 2, 0, 0)))
    def test_11_daylight_saving_offsets_are_baked_into_cutoffs(self):
        c = lambda s, e, t=None: P.cutoff({"start_date": s, "end_date": e, "end_time": t}).isoformat()
        self.assertEqual(c("2027-03-27", "2027-03-27"), "2027-03-28T00:00:00+00:00"); self.assertEqual(c("2027-03-28", "2027-03-28"), "2027-03-29T00:00:00+01:00")
        self.assertEqual(c("2027-10-30", "2027-10-30"), "2027-10-31T00:00:00+01:00"); self.assertEqual(c("2027-10-31", "2027-10-31"), "2027-11-01T00:00:00+00:00"); self.assertEqual(c("2027-03-28", "2027-03-28", "16:00"), "2027-03-28T16:00:00+01:00")
        self.assertTrue(P.local_dt(dt.date(2027, 3, 28), "01:30")[1]); self.assertFalse(P.local_dt(dt.date(2027, 3, 28), "02:30")[1])
        r = {"id": "x", "key": "k", "title": "t", "url": "https://lovelymeregis.co.uk/x", "start_date": "2027-03-28", "end_date": "2027-03-28", "start_time": "01:30", "end_time": None, "origin": "source", "organiser_url": None, "status": None, "venue": "v"}
        self.assertTrue([w for w in P.validate([r], NOW, {})[1] if "does not exist" in w])
    def test_12_overlap_cross_month_and_year_boundaries(self):
        r = {"start_date": "2027-07-30", "end_date": "2027-08-07"}; self.assertTrue(P.overlaps(r, dt.date(2027, 7, 1), dt.date(2027, 7, 31))); self.assertTrue(P.overlaps(r, dt.date(2027, 8, 1), dt.date(2027, 8, 31))); self.assertFalse(P.overlaps(r, dt.date(2027, 9, 1), dt.date(2027, 9, 30)))
        ny = {"start_date": "2026-12-30", "end_date": "2027-01-02"}; self.assertTrue(P.overlaps(ny, dt.date(2027, 1, 1), dt.date(2027, 1, 31))); self.assertFalse(P.overlaps({"start_date": "2026-12-30", "end_date": "2026-12-31"}, dt.date(2027, 1, 1), dt.date(2027, 12, 31)))
        e = P.public_event(self.collect(site([("/events/ny", "Year end", "2027-12-30", "2028-01-02", None, "Hall")]), now=at(2027, 12, 1))[0][0]); self.assertEqual((e["start_date"], e["end_date"]), ("2027-12-30", "2028-01-02"))
    def test_13_display_helpers_match_the_existing_style(self):
        r = lambda s, e: {"start_date": s, "end_date": e}
        self.assertEqual(P.fmt_range(r("2027-02-17", "2027-02-20")), "17\u201320 February"); self.assertEqual(P.fmt_range(r("2027-07-30", "2027-08-07")), "30 July\u20137 August"); self.assertEqual(P.fmt_range(r("2027-01-01", "2027-01-01")), "1 January")
        self.assertEqual([P.time_word(t) for t in ("12:00", "13:00", "19:30", "11:00", "00:00")], ["12 noon", "1pm", "7.30pm", "11am", "midnight"])
    # ---- window
    def test_14_rolling_400_day_window_edges(self):
        last = (NOW.date() + dt.timedelta(days=400)).isoformat(); over = (NOW.date() + dt.timedelta(days=401)).isoformat()
        ev = [("/events/in1", "Inside", "2027-12-20", None, "10:00", "H"), ("/events/in2", "Edge", last, None, "10:00", "H"), ("/events/out", "Beyond", over, None, "10:00", "H"), ("/events/past", "Finished", "2026-12-10", None, "10:00", "H")]
        recs, f = self.collect(site(ev)); self.assertEqual([r["title"] for r in recs], ["Inside", "Edge"]); self.assertEqual(f["outside_window"], 2); self.assertEqual(P.WINDOW_DAYS, 400)
    def test_15_ongoing_event_that_started_earlier_is_kept_until_it_ends(self):
        recs, _ = self.collect(site([("/events/walks", "Fossil walks", "2026-09-01", "2026-12-31", None, "Museum")])); self.assertEqual(len(recs), 1)
    # ---- missing / conflicting data
    def test_16_missing_data_is_never_invented(self):
        pages = site([("/events/a", "No time", "2027-03-01", None, None, None, [("2027-03-01", "2027-03-01", None)])]); r = self.collect(pages)[0][0]
        self.assertIsNone(r["start_time"]); self.assertIn("time-not-published", r["flags"]); e = P.public_event(r); self.assertNotIn("starting at", e["summary"]); self.assertNotIn("7pm", e["summary"])
    def test_17_undated_pages_are_skipped_and_counted(self):
        pages = site([("/events/a", "Dated", "2027-03-01", None, "10:00", "H")]); pages["/events/old"] = detail("Old", []); pages["/events/all"] = pages["/events/all"].replace("</html>", '<a href="/events/old">x</a></html>')
        recs, f = self.collect(pages); self.assertEqual(len(recs), 1); self.assertEqual(f["undated_pages"], 1)
    def test_18_listing_detail_conflicts_are_flagged_and_unverified_times_withheld(self):
        pages = site([("/events/a", "Clash", "2027-03-01", None, "10:00", "H", [("2027-03-01", "2027-03-01", "11:00")]), ("/events/b", "Moved", "2027-03-02", None, "10:00", "H", [("2027-03-09", "2027-03-09", "10:00")])])
        recs, f = self.collect(pages); a = next(r for r in recs if r["path"] == "/events/a"); self.assertIsNone(a["start_time"]); self.assertIn("time-conflict", a["flags"]); self.assertEqual(len(f["conflicts"]), 2)
        self.assertTrue(any(r["start_date"] == "2027-03-09" and "detail-page-only" in r["flags"] for r in recs)); self.assertTrue(f["detail_only"])
    def test_19_organiser_link_must_be_https_and_answer(self):
        ev = [("/events/a", "Has site", "2027-03-01", None, "10:00", "H", [("2027-03-01", "2027-03-01", "10:00")], "https://organiser.example/a"),
              ("/events/b", "Dead site", "2027-03-02", None, "10:00", "H", [("2027-03-02", "2027-03-02", "10:00")], "https://dead.example/b"), ("/events/c", "Plain http", "2027-03-03", None, "10:00", "H", [("2027-03-03", "2027-03-03", "10:00")], "http://insecure.example/c")]
        recs, f = self.collect(site(ev), links_ok={"https://organiser.example/a"}); m = {r["title"]: r for r in recs}
        self.assertEqual(m["Has site"]["organiser_url"], "https://organiser.example/a"); self.assertIsNone(m["Dead site"]["organiser_url"]); self.assertIsNone(m["Plain http"]["organiser_url"]); self.assertTrue(f["organiser_unverified"])
        self.assertIsNone(P.public_event(dict(m["Dead site"], organiser_verified=False, organiser_url="https://dead.example/b"))["organiser_url"])
    def test_20_curated_events_are_included_flagged_and_surface_limited(self):
        cur = {"events": [{"title": "Folk Weekend", "start_date": "2027-08-27", "end_date": "2027-08-30", "venue": "Lyme Regis", "url": "https://www.lymefolk.com/", "surfaces": ["year"], "meta": "Check the organiser"}]}
        recs, _ = self.collect(site([("/events/a", "A", "2027-03-01", None, "10:00", "H")]), curated=cur); c = next(r for r in recs if r["origin"] == "curated"); e = P.public_event(c)
        self.assertEqual((e["surfaces"], e["link_kind"], e["meta"]), (["year"], "organiser", "Check the organiser")); self.assertIn("curated", c["flags"])
    # ---- failures protect the approved feed
    def test_21_source_failure_keeps_approved_feed_byte_identical(self):
        self.seed(); before = open(self.store.p("published", "approved.json"), "rb").read(); cur = self.store.current_id()
        for pages in ({"/events": IOError("down")}, {"/events": "<html><body>nothing here</body></html>"}, {}):
            r = self.propose(pages); self.assertEqual(r["status"], "failed"); self.assertTrue(r["approved_feed_unchanged"])
        self.assertEqual(open(self.store.p("published", "approved.json"), "rb").read(), before); self.assertEqual(self.store.current_id(), cur); self.assertTrue(os.path.exists(self.store.p("failures.log")))
    def test_22_many_detail_failures_abort_the_run(self):
        ev = [(f"/events/e{i}", f"E{i}", f"2027-03-{i + 1:02d}", None, "10:00", "H") for i in range(10)]; pages = site(ev)
        for i in range(6): pages[f"/events/e{i}"] = IOError("500")
        self.assertEqual(self.propose(pages)["status"], "failed")
    def test_23_sharp_reduction_is_blocked_not_approved(self):
        ev = self.seed(10); r = self.propose(site(ev[:3])); self.assertEqual(r["status"], "failed"); self.assertTrue(any("Suspicious reduction" in e for e in r["errors"])); self.assertEqual(len(os.listdir(self.store.p("proposals"))), 1)
    def test_24_empty_collection_is_a_failure(self):
        self.assertEqual(self.propose({"/events": listing([]), "/events/all": "<html></html>"})["status"], "failed")
    def test_25_unchanged_collection_creates_no_proposal(self):
        ev = self.seed(); n = len(os.listdir(self.store.p("proposals"))); r = self.propose(site(ev), now=NOW + dt.timedelta(days=1)); self.assertEqual(r["status"], "no_changes"); self.assertEqual(len(os.listdir(self.store.p("proposals"))), n)
        self.assertEqual(self.propose(site(ev), now=NOW + dt.timedelta(days=2))["status"], "no_changes")
    def test_26_changes_create_a_reviewable_proposal_only(self):
        ev = self.seed(); cur = self.store.current_id(); ev2 = ev + [("/events/new", "Brand new", "2027-02-02", None, "10:00", "Hall")]; ev2[0] = (ev[0][0], ev[0][1], ev[0][2], None, "12:30", "Hall")
        r = self.propose(site(ev2), now=NOW + dt.timedelta(days=1)); self.assertEqual((r["status"], r["added"], r["changed"]), ("pending_review", 1, 1)); self.assertEqual(self.store.current_id(), cur)
        rep = open(r["report"]).read(); self.assertIn("Brand new", rep); self.assertIn("start_time", rep)
    def test_27_source_disappearance_is_reviewable_not_cancellation_and_dropped_after_two_runs(self):
        ev = self.seed(8); gone = ev[:7]; day = NOW + dt.timedelta(days=1)
        r1 = self.propose(site(gone), now=day); self.assertEqual(r1["status"], "pending_review"); self.assertEqual(r1["missing_future"], 1); P.cmd_approve(self.store, day, r1["proposal_id"])
        kept = [r for r in self.store.current_records() if r["title"] == "Event 7"][0]; self.assertIsNone(kept["status"]); self.assertEqual(kept["missing_runs"], 1)
        day2 = day + dt.timedelta(days=1); r2 = self.propose(site(gone), now=day2); self.assertEqual(r2["status"], "pending_review"); P.cmd_approve(self.store, day2, r2["proposal_id"])
        self.assertFalse([r for r in self.store.current_records() if r["title"] == "Event 7"])
    # ---- approval, versions, rollback
    def test_28_approval_is_bound_to_the_reviewed_proposal(self):
        ev = [("/events/a", "A", "2027-03-01", None, "10:00", "H")]; r = self.propose(site(ev)); pf = self.store.p("proposals", r["proposal_id"], "proposal.json")
        self.assertEqual(P.cmd_approve(self.store, NOW, "nope")["status"], "rejected")
        d = json.load(open(pf)); d["records"][0]["title"] = "Tampered"; P.atomic_write(pf, json.dumps(d)); self.assertIn("changed", P.cmd_approve(self.store, NOW, r["proposal_id"])["reason"])
        r2 = self.propose(site(ev)); self.assertIn("older", P.cmd_approve(self.store, NOW + dt.timedelta(hours=73), r2["proposal_id"])["reason"])
        a = P.cmd_approve(self.store, NOW, r2["proposal_id"]); self.assertEqual(a["status"], "approved_local_version"); r3 = self.propose(site(ev + [("/events/b", "B", "2027-03-02", None, "10:00", "H")]), now=NOW + dt.timedelta(days=1))
        P.cmd_approve(self.store, NOW + dt.timedelta(days=1), r3["proposal_id"]); self.assertIn("stale", P.cmd_approve(self.store, NOW, r2["proposal_id"])["reason"])
    def test_29_feed_records_collection_time_separately_from_approval_time(self):
        r = self.propose(site([("/events/a", "A", "2027-03-01", None, "10:00", "H")]), now=NOW); later = NOW + dt.timedelta(hours=5); P.cmd_approve(self.store, later, r["proposal_id"])
        feed = json.load(open(self.store.p("published", "approved.json"))); self.assertEqual(feed["source_checked_at"], NOW.isoformat()); self.assertEqual(feed["approved_at"], later.isoformat()); self.assertNotEqual(feed["source_checked_at"], feed["approved_at"])
        self.assertEqual((feed["schema"], feed["feed"], feed["window"]["days"]), (1, "no12-lyme-events", 400)); self.assertEqual(set(feed["events"][0]), {"id", "key", "title", "url", "link_kind", "organiser_url", "venue", "start_date", "end_date", "start_time", "end_time", "cutoff", "status", "summary", "meta", "origin", "surfaces"})
    def test_30_expired_events_are_dropped_at_approval_time(self):
        ev = [("/events/a", "Soon", "2026-12-15", None, "10:00", "H"), ("/events/b", "Later", "2027-02-02", None, "10:00", "H")]; r = self.propose(site(ev)); P.cmd_approve(self.store, at(2026, 12, 17), r["proposal_id"])
        self.assertEqual([e["title"] for e in json.load(open(self.store.p("published", "approved.json")))["events"]], ["Later"])
    def test_31_versions_and_exact_rollback(self):
        ev = self.seed(); v1 = self.store.current_id(); b1 = open(self.store.p("published", "approved.json"), "rb").read(); day = NOW + dt.timedelta(days=1)
        r = self.propose(site(ev + [("/events/n", "N", "2027-02-02", None, "10:00", "H")]), now=day); v2 = P.cmd_approve(self.store, day, r["proposal_id"])["version"]; self.assertNotEqual(open(self.store.p("published", "approved.json"), "rb").read(), b1)
        self.assertEqual(P.cmd_rollback(self.store, day, v1)["status"], "exact_rollback"); self.assertEqual(open(self.store.p("published", "approved.json"), "rb").read(), b1); self.assertEqual([v["version"] for v in P.list_versions(self.store)], sorted([v1, v2]))
        open(self.store.p("versions", v2, "approved.json"), "a").write(" "); self.assertIn("integrity", P.cmd_rollback(self.store, day, v2)["reason"]); self.assertEqual(P.cmd_rollback(self.store, day, "x")["status"], "rejected")
    def test_32_freshness_alert_uses_last_success_not_last_attempt(self):
        self.seed(); self.assertEqual(P.cmd_check_stale(self.store, NOW + dt.timedelta(hours=10))["status"], "fresh"); self.assertEqual(P.cmd_check_stale(self.store, NOW + dt.timedelta(hours=40))["status"], "stale")
        self.propose({}, now=NOW + dt.timedelta(hours=40)); self.assertEqual(P.cmd_check_stale(self.store, NOW + dt.timedelta(hours=41))["status"], "stale")
    def test_33_validation_rejects_bad_records(self):
        base = {"id": "x", "key": "k", "title": "t", "url": "https://lovelymeregis.co.uk/x", "start_date": "2027-03-02", "end_date": "2027-03-01", "start_time": None, "end_time": None, "origin": "source", "organiser_url": None, "status": None, "venue": "v"}
        for patch, word in [({}, "before it starts" if False else "finishes before"), ({"end_date": "2027-03-02", "url": "http://lovelymeregis.co.uk/x"}, "https source-site"), ({"end_date": "2027-03-02", "url": "https://evil.example/x"}, "https source-site"),
                            ({"end_date": "2027-03-02", "status": "odd"}, "unknown status"), ({"end_date": "2027-03-02", "start_time": "7pm"}, "bad start_time"), ({"end_date": "2027-03-02", "organiser_url": "http://x.example"}, "organiser URL"), ({"end_date": "2025-01-01", "start_date": "2025-01-01"}, "already finished"), ({"start_date": "2030-01-01", "end_date": "2030-01-02"}, "beyond")]:
            self.assertTrue([e for e in P.validate([dict(base, **patch)], NOW, {})[0] if word in e], (patch, word))
    def test_34_no_bare_collection_publishes(self):
        self.propose(site([("/events/a", "A", "2027-03-01", None, "10:00", "H")])); self.assertFalse(os.path.exists(self.store.p("published", "approved.json"))); self.assertIsNone(self.store.current_id())
if __name__ == "__main__": unittest.main(verbosity=2)


