import datetime as dt, json, os, re, shutil, subprocess, sys, tempfile, unittest, threading
import pipeline as P
L = P.LON
def at(y, mo, d, h=11, mi=0): return dt.datetime(y, mo, d, h, mi, tzinfo=L)
NOW = at(2026, 12, 14, 7, 0)

def page(title, date_str, starts="7:00 P.M.", doors="6:30 P.M.", excerpt="A show.", tickets=("https://www.ticketsource.co.uk/booking/t-abc",), nav="", cat="Theatre", free=False, content="body", price=False):
    rows = (f"<tr><th>Bar opens</th><td>{doors}</td></tr>" if doors else "") + (f"<tr><th>Starts</th><td>{starts}</td></tr>" if starts else "") + ("<tr><th>Standard</th><td>\u00a312.00</td></tr>" if price else "")
    tk = "".join(f'<a class="btn" href="{u}">Book</a>' for u in tickets)
    return (f'{nav}<div class="event__meta"><p class="event__category"><a href="x">{cat}</a></p><h1 class="event__title">{title}</h1><p class="event__date">{date_str}</p></div>'
            f'<p class="event__excerpt d-lg-none">{excerpt}</p><div class="event__booking col-4"><table class="event__booking-table">{rows}</table>{"<p><strong>Free entry - no tickets</strong></p>" if free else ""}{tk}</div><main class="event__content">{content}</main>')

def post(i, date, title="Show", link=None, mod="2026-11-01T10:00:00"):
    return {"id": i, "date": date, "modified": mod, "link": link or f"https://www.marinetheatre.com/show-{i}/", "title": {"rendered": title}, "categories": [5], "status": "publish"}

class Fake:
    def __init__(self, posts, pages, tiles=(), fail=()):
        self.posts, self.pages, self.tiles, self.fail, self.calls = posts, pages, tiles, set(fail), []
    def get(self, url):
        self.calls.append(url)
        if url in self.fail: raise IOError("boom")
        if "/posts?" in url: return json.dumps(self.posts), {"X-WP-TotalPages": "1"}
        if "/categories" in url: return json.dumps([{"id": 5, "name": "Theatre"}, {"id": 4, "name": "Music"}]), {}
        if url.endswith("/whats-on/"): return "".join(f'<h3 class="event-tile__title"><a href="{t}">x</a></h3>' for t in self.tiles), {}
        if url in self.pages: return self.pages[url], {}
        raise IOError("404")

def fixture(n=3, day=18):
    posts = [post(100 + i, f"2026-12-{day+i}T19:00:00", f"Show {i}") for i in range(n)]
    pages = {p["link"]: page(f"Show {i}", dt.date(2026, 12, day + i).strftime("%A %d %B %Y")) for i, p in enumerate(posts)}
    return posts, pages

class T(unittest.TestCase):
    def setUp(self): self.d = tempfile.mkdtemp(); self.store = P.Store(self.d)
    def tearDown(self): shutil.rmtree(self.d, ignore_errors=True)
    def propose(self, src, now=NOW): return P.cmd_propose(self.store, now, src)
    def approve(self, pid, now=NOW): return P.cmd_approve(self.store, now, pid)

    # 1 ---- dates/times
    def test_01_time_and_date_verified_from_event_page(self):
        posts, pages = fixture(); recs, f = P.collect(NOW, Fake(posts, pages))
        r = recs[0]; self.assertEqual((r["date_check"], r["time_check"], r["time_status"], r["start_time"]), ("match", "match", "verified", "19:00")); self.assertEqual(r["doors"], "6:30 P.M.")
    def test_02_time_mismatch_flagged_and_rendered_tba(self):
        posts, pages = fixture(1); pages[posts[0]["link"]] = page("Show 0", "Friday 18 December 2026", starts="8:00 P.M.")
        recs, f = P.collect(NOW, Fake(posts, pages)); r = recs[0]
        self.assertEqual((r["time_check"], r["time_status"], r["start_time"]), ("mismatch", "tba", None)); self.assertEqual(len(f["time_mismatches"]), 1)
        self.assertIn("Time to be announced", P.render_html(recs, NOW.isoformat(), NOW))
    def test_03_date_mismatch_flagged_event_page_authoritative(self):
        posts, pages = fixture(1); pages[posts[0]["link"]] = page("Show 0", "Saturday 19 December 2026")
        recs, f = P.collect(NOW, Fake(posts, pages)); r = recs[0]
        self.assertEqual((r["start_date"], r["date_check"], r["time_status"]), ("2026-12-19", "mismatch", "tba")); self.assertEqual(len(f["date_mismatches"]), 1)
    def test_04_no_starts_row_means_time_unknown(self):
        posts, pages = fixture(1); pages[posts[0]["link"]] = page("Show 0", "Friday 18 December 2026", starts=None, doors=None)
        r = P.collect(NOW, Fake(posts, pages))[0][0]; self.assertEqual(r["time_status"], "tba")
    def test_05_wp_publication_date_before_performance_is_still_found(self):
        old = post(9, "2026-12-01T10:00:00", "Backfilled show", link="https://www.marinetheatre.com/backfill/")     # WP date earlier than performance date
        pages = {old["link"]: page("Backfilled show", "Friday 18 December 2026", starts="7:00 P.M.")}
        f = Fake([old], pages); recs, facts = P.collect(NOW, f)
        self.assertEqual(recs[0]["start_date"], "2026-12-18"); self.assertEqual(recs[0]["date_check"], "mismatch")
        self.assertTrue(any("after=2026-11-14" in c for c in f.calls), "lower bound must reach back BACKFILL_DAYS")
        _, warn = P.validate(recs, [], NOW, facts); self.assertTrue(any("DATE MISMATCH" in w for w in warn))
    def test_05b_finished_and_beyond_window_events_fetched_for_discovery_but_not_stored(self):
        past = post(1, "2026-12-01T19:00:00", "Past", link="https://www.marinetheatre.com/past/"); far = post(2, "2028-09-01T19:00:00", "Far", link="https://www.marinetheatre.com/far/")
        pages = {past["link"]: page("Past", "Tuesday 01 December 2026"), far["link"]: page("Far", "Friday 01 September 2028")}
        recs, f = P.collect(NOW, Fake([past, far], pages)); self.assertEqual(recs, []); self.assertEqual(f["outside_window"], 2)
    def test_06_whats_on_tile_missing_from_feed_is_flagged(self):
        posts, pages = fixture(1); f = Fake(posts, pages, tiles=["https://www.marinetheatre.com/not-in-feed/"])
        _, facts = P.collect(NOW, f); self.assertEqual(facts["tile_crosscheck"], ["https://www.marinetheatre.com/not-in-feed/"])
    def test_07_dst_gap_and_fold_flagged(self):
        self.assertIn("nonexistent", P.local_start("2027-03-28", "01:30")[1]); self.assertIn("ambiguous", P.local_start("2027-10-31", "01:30")[1])
        iso, prob = P.local_start("2027-07-01", "19:30"); self.assertIsNone(prob); self.assertTrue(iso.endswith("+01:00"))
        self.assertTrue(P.local_start("2027-01-10", "19:30")[0].endswith("+00:00"))

    # 2 ---- detail failures
    def test_08_detail_failure_surfaced_not_verified(self):
        posts, pages = fixture(2); bad = posts[1]["link"]; recs, f = P.collect(NOW, Fake(posts, pages, fail=[bad]))
        r = [x for x in recs if x["url"] == bad][0]; self.assertIsNotNone(r["detail_error"]); self.assertEqual((r["verification"], r["time_status"]), ("feed-only", "tba"))
        self.assertEqual(len(f["detail_failures"]), 1)
        _, warn = P.validate(recs, [], NOW, f); self.assertTrue(any("NOT fully verified" in w for w in warn))
    def test_09_previously_verified_fields_carried_forward_with_timestamp(self):
        posts, pages = fixture(1); recs, _ = P.collect(at(2026, 12, 7, 7), Fake(posts, pages)); first_check = recs[0]["fields_verified_at"]
        r2, f2 = P.collect(NOW, Fake(posts, pages, fail=[posts[0]["link"]]), recs)
        r = r2[0]; self.assertEqual((r["verification"], r["start_time"], r["time_check"]), ("carried-forward", "19:00", "match")); self.assertEqual(r["fields_verified_at"], first_check)
    def test_09b_ticketsource_preferred_over_site_links_and_site_links_never_used(self):
        posts, pages = fixture(1); u = posts[0]["link"]
        pages[u] = page("Show 0", "Friday 18 December 2026", tickets=("https://www.marinetheatre.com/your-visit/", "https://www.ticketsource.co.uk/booking/t-real"))
        self.assertEqual(P.collect(NOW, Fake(posts, pages))[0][0]["booking_url"], "https://www.ticketsource.co.uk/booking/t-real")
        pages[u] = page("Show 0", "Friday 18 December 2026", tickets=("https://www.marinetheatre.com/your-visit/",))
        r = P.collect(NOW, Fake(posts, pages))[0][0]; self.assertIsNone(r["booking_url"])
        self.assertNotIn("your-visit", P.render_html([r], NOW.isoformat(), NOW)); self.assertNotIn('class="no12-marine-btn" href', P.render_html([r], NOW.isoformat(), NOW))
        bad = dict(r, id="z", booking_url="https://www.marinetheatre.com/your-visit/"); self.assertTrue(any("booking URL" in e for e in P.validate([bad], [], NOW, {"detail_failures": [], "date_mismatches": [], "time_mismatches": [], "dst_issues": [], "tile_crosscheck": []})[0]))
    def test_10b_feed_title_change_to_cancelled_with_detail_failure_is_not_overwritten(self):
        posts, pages = fixture(1); prev, _ = P.collect(at(2026, 12, 7, 7), Fake(posts, pages)); self.assertIsNone(prev[0]["status"]); self.assertTrue(prev[0]["booking_url"])
        posts[0]["title"]["rendered"] = "CANCELLED: Show 0"                      # same date, same modified stamp; only the title changed
        r = P.collect(NOW, Fake(posts, pages, fail=[posts[0]["link"]]), prev)[0][0]
        self.assertEqual((r["status"], r["verification"]), ("cancelled", "feed-only")); self.assertIsNone(r["booking_url"])
        h = P.render_html([r], NOW.isoformat(), NOW); self.assertNotIn("ticketsource", h); self.assertIn("Cancelled", h)
    def test_10c_modified_timestamp_change_blocks_carry_forward(self):
        posts, pages = fixture(1); prev, _ = P.collect(at(2026, 12, 7, 7), Fake(posts, pages)); posts[0]["modified"] = "2026-12-10T09:00:00"
        r = P.collect(NOW, Fake(posts, pages, fail=[posts[0]["link"]]), prev)[0][0]; self.assertEqual((r["verification"], r["time_status"], r["booking_url"]), ("feed-only", "tba", None))
    def test_10d_unchanged_entry_still_carries_forward_including_existing_status(self):
        posts, pages = fixture(1); pages[posts[0]["link"]] = page("Show 0", "Friday 18 December 2026", excerpt="Unfortunately, this event has been cancelled.")
        prev, _ = P.collect(at(2026, 12, 7, 7), Fake(posts, pages)); self.assertEqual(prev[0]["status"], "cancelled")
        r = P.collect(NOW, Fake(posts, pages, fail=[posts[0]["link"]]), prev)[0][0]; self.assertEqual((r["verification"], r["status"]), ("carried-forward", "cancelled"))
    def test_10_changed_feed_entry_is_not_carried_forward(self):
        posts, pages = fixture(1); recs, _ = P.collect(at(2026, 12, 7, 7), Fake(posts, pages)); posts[0]["date"] = "2026-12-18T20:00:00"
        r = P.collect(NOW, Fake(posts, pages, fail=[posts[0]["link"]]), recs)[0][0]; self.assertEqual((r["verification"], r["time_status"]), ("feed-only", "tba"))

    # 3 ---- approval & expiry
    def test_11_approval_regenerates_and_drops_expired(self):
        posts, pages = fixture(3, 15); out = self.propose(Fake(posts, pages)); self.assertEqual(out["status"], "pending_review")
        later = at(2026, 12, 16, 21, 0)             # 62h later: Show 0 (15th) and Show 1 (16th 19:00) have passed
        res = P.cmd_approve(self.store, later, out["proposal_id"]); self.assertEqual(res["status"], "approved_local_version")
        h = self.store.load_version(res["version"])["html"].decode(); self.assertNotIn("Show 0", h); self.assertNotIn("Show 1", h); self.assertIn("Show 2", h); self.assertEqual(len(res["expired_since_proposal"]), 2)
    def test_12_old_proposal_rejected(self):
        posts, pages = fixture(); out = self.propose(Fake(posts, pages)); r = P.cmd_approve(self.store, NOW + dt.timedelta(hours=73), out["proposal_id"])
        self.assertEqual(r["status"], "rejected"); self.assertIn("older than", r["reason"])
    def test_13_approval_refused_if_everything_expired(self):
        posts, pages = fixture(1, 15); out = self.propose(Fake(posts, pages)); r = P.cmd_approve(self.store, at(2026, 12, 16, 2), out["proposal_id"])
        self.assertEqual(r["status"], "rejected"); self.assertIn("no unexpired", r["reason"]); self.assertIsNone(self.store.current_id())
    def test_14_approval_is_bound_to_a_specific_proposal_and_base_version(self):
        posts, pages = fixture(); a = self.propose(Fake(posts, pages)); b = self.propose(Fake(posts, pages))
        self.assertEqual(self.approve(a["proposal_id"])["status"], "approved_local_version")
        r = self.approve(b["proposal_id"]); self.assertEqual(r["status"], "rejected"); self.assertIn("stale", r["reason"])
        self.assertEqual(self.approve("nope")["status"], "rejected")
    def test_15_tampered_proposal_rejected(self):
        posts, pages = fixture(); out = self.propose(Fake(posts, pages)); f = self.store.p("proposals", out["proposal_id"], "proposal.json")
        d = json.load(open(f)); d["records"][0]["title"] = "Tampered"; open(f, "w").write(json.dumps(d))
        self.assertIn("changed since", self.approve(out["proposal_id"])["reason"])
    def test_16_between_updates_staleness_detected(self):
        posts, pages = fixture(2); out = self.propose(Fake(posts, pages)); self.approve(out["proposal_id"])
        self.assertEqual(P.cmd_check_stale(self.store, NOW + dt.timedelta(hours=20))["status"], "fresh")
        s = P.cmd_check_stale(self.store, at(2026, 12, 18, 21)); self.assertEqual(s["status"], "stale"); self.assertEqual(len(s["expired_but_still_in_static_snapshot"]), 1)
        self.assertEqual(P.cmd_check_stale(self.store, at(2026, 12, 30))["status"], "stale")           # missed runs
    def test_17_date_only_and_multiday_retention(self):
        r = {"id": "x", "start_date": "2026-12-14", "start": None, "end": None}; self.assertFalse(P.is_expired(r, at(2026, 12, 14, 23, 30))); self.assertTrue(P.is_expired(r, at(2026, 12, 15, 0, 1)))
        m = {"id": "y", "start_date": "2026-12-14", "start": "2026-12-14T10:00:00+00:00", "end": "2026-12-16"}; self.assertFalse(P.is_expired(m, at(2026, 12, 16, 22))); self.assertTrue(P.is_expired(m, at(2026, 12, 17, 0, 5)))
        t = {"id": "z", "start_date": "2026-12-14", "start": "2026-12-14T19:00:00+00:00", "end": None}; self.assertFalse(P.is_expired(t, at(2026, 12, 14, 18))); self.assertTrue(P.is_expired(t, at(2026, 12, 14, 19, 1)))

    # 4 ---- versions / rollback / atomicity / locking
    def test_18_exact_rollback_is_byte_identical_and_regenerate_is_new_version(self):
        posts, pages = fixture(3); a = self.propose(Fake(posts, pages)); v1 = self.approve(a["proposal_id"])["version"]; h1 = self.store.load_version(v1)["html"]
        posts2 = posts + [post(200, "2026-12-30T19:00:00", "Show New", link="https://www.marinetheatre.com/new/")]; pages["https://www.marinetheatre.com/new/"] = page("Show New", "Wednesday 30 December 2026")
        b = self.propose(Fake(posts2, pages)); v2 = self.approve(b["proposal_id"])["version"]; self.assertNotEqual(v1, v2)
        r = P.cmd_rollback(self.store, at(2026, 12, 19, 21), v1); self.assertEqual(r["status"], "exact_rollback"); self.assertEqual(self.store.current_id(), v1)
        self.assertEqual(open(self.store.p("versions", v1, "listings.html"), "rb").read(), h1)
        g = P.cmd_regenerate(self.store, at(2026, 12, 19, 21), v1); self.assertEqual(g["status"], "regenerated_new_version"); self.assertNotEqual(g["version"], v1)
        man = self.store.load_version(g["version"])["manifest"]; self.assertTrue(man["kind"].startswith("regenerated-from-")); self.assertNotIn("Show 0", self.store.load_version(g["version"])["html"].decode())
        self.assertEqual(P.cmd_rollback(self.store, NOW, "missing")["status"], "rejected")
    def test_19_rollback_detects_corrupted_snapshot(self):
        posts, pages = fixture(); v = self.approve(self.propose(Fake(posts, pages))["proposal_id"])["version"]; open(self.store.p("versions", v, "listings.html"), "a").write("x")
        self.assertIn("integrity", P.cmd_rollback(self.store, NOW, v)["reason"])
    def test_20_atomic_write_keeps_original_on_failure(self):
        f = os.path.join(self.d, "a.txt"); P.atomic_write(f, "old")
        class Boom:
            def __bytes__(s): raise RuntimeError
        orig = os.replace
        os.replace = lambda *a: (_ for _ in ()).throw(OSError("disk full"))
        try:
            with self.assertRaises(OSError): P.atomic_write(f, "new")
        finally: os.replace = orig
        self.assertEqual(open(f).read(), "old"); self.assertEqual([x for x in os.listdir(self.d) if x.startswith(".tmp-")], [])
    def test_21_overlapping_runs_refused(self):
        with P.Lock(self.d):
            with self.assertRaises(RuntimeError): P.Lock(self.d).__enter__()
        with P.Lock(self.d): pass
    def test_22_stale_lock_reclaimed(self):
        lk = os.path.join(self.d, ".lock"); open(lk, "w").write("1"); old = P.time.time() - P.LOCK_STALE_S - 5; os.utime(lk, (old, old))
        with P.Lock(self.d): pass

    # 5 ---- validation / change tracking
    def test_23_duplicates_removed_distinct_kept(self):
        a = {"id": "a", "url": "u", "start_date": "2026-12-18", "start_time": "19:00", "title": "T"}; b = dict(a, id="b"); c = dict(a, id="c", start_time="14:00")
        out, d = P.dedupe([a, b, c]); self.assertEqual([r["id"] for r in out], ["a", "c"]); self.assertEqual(d[0]["dropped"], "b")
    def test_24_changed_at_preserved_when_unchanged_and_summary_changes_reported(self):
        posts, pages = fixture(2); a = self.propose(Fake(posts, pages), at(2026, 12, 7, 7)); self.approve(a["proposal_id"], at(2026, 12, 7, 8))
        pages[posts[0]["link"]] = page("Show 0", "Friday 18 December 2026", free=True, tickets=())       # summary now includes "Free entry." and booking link gone
        b = self.propose(Fake(posts, pages)); prop = json.load(open(self.store.p("proposals", b["proposal_id"], "proposal.json")))
        by = {r["id"]: r for r in prop["records"]}; self.assertEqual(by["mt-101"]["changed_at"], "2026-12-07T07:00:00+00:00"); self.assertEqual(by["mt-100"]["changed_at"], NOW.isoformat())
        ch = [c for c in prop["diff"]["changed"] if c["id"] == "mt-100"][0]["changes"]; self.assertIn("summary", ch); self.assertIn("booking_url", ch)
        self.assertIn("summary", open(self.store.p("proposals", b["proposal_id"], "review-report.md")).read())
    def test_25_expired_vs_unexpectedly_missing(self):
        old = [{"id": "gone-past", "title": "Past", "start_date": "2026-12-10", "start": "2026-12-10T19:00:00+00:00", "end": None}, {"id": "gone-future", "title": "Future", "start_date": "2026-12-28", "start": "2026-12-28T19:00:00+00:00", "end": None}]
        d = P.diff(old, [], NOW); self.assertEqual([r["id"] for r in d["expired_normally"]], ["gone-past"]); self.assertEqual([r["id"] for r in d["missing_future"]], ["gone-future"])
    def test_26_missing_future_not_labelled_cancelled_kept_one_run_dropped_after_two(self):
        posts, pages = fixture(3); self.approve(self.propose(Fake(posts, pages), at(2026, 12, 7, 7))["proposal_id"], at(2026, 12, 7, 8))
        p2 = self.propose(Fake(posts[:2], pages), at(2026, 12, 8, 7)); prop = json.load(open(self.store.p("proposals", p2["proposal_id"], "proposal.json")))
        miss = [r for r in prop["records"] if r["id"] == "mt-102"][0]; self.assertIsNone(miss["status"]); self.assertEqual(miss["missing_runs"], 1); self.assertTrue(any("MISSING FUTURE" in w for w in prop["warnings"]))
        self.approve(p2["proposal_id"], at(2026, 12, 8, 9)); p3 = self.propose(Fake(posts[:2], pages), at(2026, 12, 9, 7)); prop = json.load(open(self.store.p("proposals", p3["proposal_id"], "proposal.json")))
        self.assertEqual(P.visible([r for r in prop["records"]], at(2026, 12, 9, 8))[-1]["id"], "mt-101")
    def test_27_empty_and_failed_collection_preserve_published_version(self):
        posts, pages = fixture(); v = self.approve(self.propose(Fake(posts, pages))["proposal_id"])["version"]; h = open(self.store.p("versions", v, "listings.html"), "rb").read()
        class Down:
            def get(s, u): raise IOError("503")
        self.assertEqual(self.propose(Down())["stage"], "retrieval"); self.assertEqual(self.propose(Fake([], {}))["stage"], "validation")
        self.assertEqual(self.store.current_id(), v); self.assertEqual(open(self.store.p("versions", v, "listings.html"), "rb").read(), h); self.assertIn("RETRIEVAL FAILED", open(self.store.p("failures.log")).read())
    def test_28_url_allowlist_and_redirect_check(self):
        self.assertFalse(P.okurl("http://www.marinetheatre.com/x", P.SOURCE_HOSTS)); self.assertFalse(P.okurl("https://evil.example/x", P.SOURCE_HOSTS)); self.assertFalse(P.okurl("javascript:alert(1)")); self.assertTrue(P.okurl("https://www.marinetheatre.com/x", P.SOURCE_HOSTS))
        with self.assertRaises(ValueError): P.Source(0).get("https://evil.example/")
        import urllib.request as U
        h = P._Redirect(P.SOURCE_HOSTS)
        with self.assertRaises(Exception): h.redirect_request(U.Request("https://www.marinetheatre.com/a"), None, 302, "x", {}, "https://evil.example/")
        posts, pages = fixture(1); pages[posts[0]["link"]] = page("Show 0", "Friday 18 December 2026", tickets=("https://evil.example/buy",)); r = P.collect(NOW, Fake(posts, pages))[0][0]; self.assertIsNone(r["booking_url"])
    def test_29_html_is_escaped_and_valid_css(self):
        rec = {"id": "a", "title": "<script>alert(1)</script>&\"", "url": "https://www.marinetheatre.com/a/", "start_date": "2026-12-18", "start_time": "19:00", "start": "2026-12-18T19:00:00+00:00", "end": None, "summary": "<img src=x onerror=1>", "category": "<b>x</b>", "status": None, "booking_url": "https://www.ticketsource.co.uk/b", "doors": None}
        h = P.render_html([rec], NOW.isoformat(), NOW); self.assertNotIn("<script>alert", h); self.assertNotIn("<img", h); self.assertNotRegex(h, r"font-family:\s*inherit\s*,"); self.assertNotIn("@import", h); self.assertNotIn("application/ld+json", h)
        self.assertIn('<section id="no12-marine-listings" aria-labelledby="no12-marine-listings-title">', h); self.assertIn("Programme last checked: 14 December 2026", h); self.assertNotIn("stayatno12.co.uk/book", h); self.assertNotIn("data-no12-book", h)
        for sel in re.findall(r"(?m)^([^{}@<\n][^{}]*)\{", h): self.assertTrue(sel.strip().startswith("#no12-marine-listings"), sel)
    def test_30_unknown_cli_action_rejected(self):
        r = subprocess.run([sys.executable, "pipeline.py", "--state", self.d, "frobnicate"], capture_output=True, text=True); self.assertEqual(r.returncode, 2)
        r = subprocess.run([sys.executable, "pipeline.py", "--state", self.d, "rollback"], capture_output=True, text=True); self.assertEqual(r.returncode, 2)

    # 6 ---- status
    def test_31_status_scoped_to_event_not_navigation_or_other_events(self):
        nav = '<nav><a>CANCELLED: Other Show</a><p>Sold out! Postponed events</p></nav>'
        p = P.parse_event_page(page("Normal Show", "Friday 18 December 2026", nav=nav, excerpt="Join us for a lovely evening.")); self.assertEqual(P.detect_status(p["title"], p["excerpt"]), (None, None))
        self.assertEqual(P.detect_status("CANCELLED: Big Show", ""), ("cancelled", "title-prefix")); self.assertEqual(P.detect_status("POSTPONED - Big Show", "")[0], "postponed"); self.assertEqual(P.detect_status("FULLY BOOKED: Elf", "")[0], "sold_out")
        self.assertEqual(P.detect_status("Show", "Unfortunately, this event has been cancelled. We apologise.")[0], "cancelled"); self.assertEqual(P.detect_status("Show", "This event has been postponed until spring.")[0], "postponed")
        self.assertEqual(P.detect_status("The Cancelled Heart", "A play about a sold out theatre.")[0], None)
    def test_32_cancelled_and_postponed_suppress_ticket_cta_and_show_status(self):
        base = {"url": "https://www.marinetheatre.com/a/", "start_date": "2026-12-18", "start_time": "19:00", "start": "2026-12-18T19:00:00+00:00", "end": None, "summary": "s", "category": "Theatre", "booking_url": "https://www.ticketsource.co.uk/b", "doors": None}
        for st in ("cancelled", "postponed", "sold_out"):
            h = P.render_html([dict(base, id=st, title="T " + st, status=st)], NOW.isoformat(), NOW); self.assertNotIn("ticketsource", h); self.assertIn("no12-marine-status", h); self.assertIn("Official event information", h)
        h = P.render_html([dict(base, id="ok", title="OK", status=None)], NOW.isoformat(), NOW); self.assertIn("ticketsource", h); self.assertIn("not included in a Stay at No.12 booking", h)
    def test_33_cancelled_event_end_to_end_through_collect(self):
        posts = [post(7, "2026-12-18T19:00:00", "CANCELLED: Big Show")]; pages = {posts[0]["link"]: page("CANCELLED: Big Show", "Friday 18 December 2026", excerpt="Unfortunately, this event has been cancelled.")}
        r = P.collect(NOW, Fake(posts, pages))[0][0]; self.assertEqual((r["status"], r["status_source"]), ("cancelled", "title-prefix"))
    def test_34_empty_listing_fallback_links_to_official_programme(self):
        h = P.render_html([], NOW.isoformat(), NOW); self.assertIn("official Marine Theatre programme", h); self.assertIn("https://www.marinetheatre.com/", h)

class T2(unittest.TestCase):
    def setUp(self): self.d = tempfile.mkdtemp(); self.store = P.Store(self.d)
    def tearDown(self): shutil.rmtree(self.d, ignore_errors=True)
    def test_35_unchanged_daily_run_creates_no_proposal_and_records_success(self):
        posts, pages = fixture(2); out = P.cmd_propose(self.store, NOW, Fake(posts, pages)); P.cmd_approve(self.store, NOW, out["proposal_id"])
        r = P.cmd_propose(self.store, NOW + dt.timedelta(hours=24), Fake(posts, pages)); self.assertEqual(r["status"], "no_changes")
        self.assertEqual(P.cmd_check_stale(self.store, NOW + dt.timedelta(hours=40))["status"], "fresh"); self.assertEqual(P.cmd_check_stale(self.store, NOW + dt.timedelta(hours=24 + 37))["status"], "stale")
    def test_36_new_content_never_auto_published_by_daily_run(self):
        posts, pages = fixture(2); out = P.cmd_propose(self.store, NOW, Fake(posts, pages)); v = P.cmd_approve(self.store, NOW, out["proposal_id"])["version"]
        posts.append(post(300, "2026-12-30T19:00:00", "Brand New", link="https://www.marinetheatre.com/bn/")); pages["https://www.marinetheatre.com/bn/"] = page("Brand New", "Wednesday 30 December 2026")
        r = P.cmd_propose(self.store, NOW + dt.timedelta(hours=24), Fake(posts, pages)); self.assertEqual((r["status"], r["added"]), ("pending_review", 1))
        self.assertEqual(self.store.current_id(), v); self.assertNotIn("Brand New", open(self.store.p("published", "approved.json")).read())
    def test_37_published_files_are_exact_copies_and_cutoff_present(self):
        posts, pages = fixture(2); out = P.cmd_propose(self.store, NOW, Fake(posts, pages)); v = P.cmd_approve(self.store, NOW, out["proposal_id"])["version"]
        self.assertEqual(open(self.store.p("published", "listings.html"), "rb").read(), open(self.store.p("versions", v, "listings.html"), "rb").read())
        feed = json.load(open(self.store.p("published", "approved.json"))); self.assertEqual(feed["version"], v); self.assertEqual(len(feed["productions"]), 2); self.assertIn("data-no12-cutoff", open(self.store.p("published", "listings.html")).read())
        self.assertNotIn("wp_date", json.dumps(feed)); self.assertEqual(feed["productions"][0]["performances"][0]["cutoff"], "2026-12-18T19:00:00+00:00")
    def test_38_rollback_restores_published_feed_exactly(self):
        posts, pages = fixture(2); v1 = P.cmd_approve(self.store, NOW, P.cmd_propose(self.store, NOW, Fake(posts, pages))["proposal_id"])["version"]; f1 = open(self.store.p("published", "approved.json"), "rb").read()
        posts.append(post(300, "2026-12-30T19:00:00", "Brand New", link="https://www.marinetheatre.com/bn/")); pages["https://www.marinetheatre.com/bn/"] = page("Brand New", "Wednesday 30 December 2026")
        P.cmd_approve(self.store, NOW, P.cmd_propose(self.store, NOW, Fake(posts, pages))["proposal_id"]); self.assertNotEqual(open(self.store.p("published", "approved.json"), "rb").read(), f1)
        P.cmd_rollback(self.store, NOW, v1); self.assertEqual(open(self.store.p("published", "approved.json"), "rb").read(), f1)
    def test_39_feed_suppresses_ticket_link_for_status_events(self):
        rec = {"id": "a", "title": "T", "url": "https://www.marinetheatre.com/a/", "start_date": "2026-12-18", "start_time": "19:00", "start": "2026-12-18T19:00:00+00:00", "end": None, "summary": "s", "category": "x", "status": "cancelled", "booking_url": "https://www.ticketsource.com/b", "doors": None}
        self.assertIsNone(P.public_feed([rec], NOW.isoformat(), NOW)["productions"][0]["performances"][0]["booking_url"])

LONG = "An evening of live theatre for all the family with a cast of local players and a live band, running about two hours with an interval. " * 2

def mkrec(i, title, date, time="19:00", gid=None, status=None, label="Theatre tickets", booking=True, category="Theatre"):
    d = dt.date.fromisoformat(date)
    return {"id": f"mt-{i}", "title": title, "title_base": P.strip_status(title), "url": f"https://www.marinetheatre.com/{i}/", "start_date": date, "start_time": time, "time_status": "verified" if time else "tba",
            "start": P.local_start(date, time)[0] if time else None, "end": None, "doors": "6:30 P.M.", "category": category, "summary": f"{category} at the Marine Theatre, Lyme Regis.", "status": status,
            "booking_url": f"https://www.ticketsource.com/booking/t-{i}" if booking else None, "booking_label": label if booking else None, "group_id": gid or f"mt-{i}", "missing_runs": 0}

class T3(unittest.TestCase):
    def setUp(self): self.d = tempfile.mkdtemp(); self.store = P.Store(self.d)
    def tearDown(self): shutil.rmtree(self.d, ignore_errors=True)
    def many(self, n=30):
        out = []
        for i in range(n):
            d = NOW.date() + dt.timedelta(days=4 + i * 5); out.append(mkrec(i, f"Show {i}", d.isoformat()))
        return out

    def test_40_full_programme_is_not_capped_anywhere(self):
        recs = self.many(30); prods = P.productions(recs, NOW); self.assertEqual(len(prods), 30)
        h = P.render_html(recs, NOW.isoformat(), NOW); self.assertEqual(h.count('class="no12-marine-card"'), 30)
        snap = json.loads(re.search(r'id="no12-marine-snapshot">(.*?)</script>', h, re.S).group(1)); self.assertEqual(sum(len(p["performances"]) for p in snap["productions"]), 30)
        self.assertEqual(len(P.public_feed(recs, NOW.isoformat(), NOW)["productions"]), 30)
        self.assertEqual(len(P.visible(recs, NOW)), 30)
        months = {x["date"][:7] for p in prods for x in p["performances"]}; self.assertGreaterEqual(len(months), 5)
        v = self.approve_recs(recs); feed = json.load(open(self.store.p("published", "approved.json"))); self.assertEqual(len(feed["productions"]), 30)
    def approve_recs(self, recs):
        # run the real propose/approve path on pre-built records
        class Src:
            pass
        prop = {"proposal_id": "p1", "base_version": None, "created_at": NOW.isoformat(), "expires_at": (NOW + dt.timedelta(hours=72)).isoformat(), "records": recs, "diff": P.diff([], recs, NOW), "warnings": [], "facts": {"detail_failures": [], "date_mismatches": [], "time_mismatches": [], "dst_issues": [], "tile_crosscheck": [], "feed_total": 0, "candidates": 0, "outside_window": 0}, "duplicates": [], "source_checked_at": NOW.isoformat()}
        prop["records_sha256"] = P.sha(P.jdump(recs)); P.atomic_write(self.store.p("proposals", "p1", "proposal.json"), P.jdump(prop)); return P.cmd_approve(self.store, NOW, "p1")

    def grouped_site(self, n=4, **kw):
        posts = [post(500 + i, f"2026-12-{18+i}T19:00:00", "Winter Panto", link=f"https://www.marinetheatre.com/winter-panto-{i+2}/") for i in range(n)]
        pages = {p["link"]: page("Winter Panto", dt.date(2026, 12, 18 + i).strftime("%A %d %B %Y"), tickets=(f"https://www.ticketsource.com/booking/t-wp{i}",), content=LONG, price=True) for i, p in enumerate(posts)}
        return posts, pages
    def test_41_same_production_grouped_keeping_every_date_and_link(self):
        posts, pages = self.grouped_site(4); recs, _ = P.collect(NOW, Fake(posts, pages)); self.assertEqual(len({r["group_id"] for r in recs}), 1)
        prods = P.productions(recs, NOW); self.assertEqual(len(prods), 1); ps = prods[0]["performances"]; self.assertEqual(len(ps), 4)
        self.assertEqual([x["date"] for x in ps], ["2026-12-18", "2026-12-19", "2026-12-20", "2026-12-21"])
        self.assertEqual([x["url"].rsplit("/", 2)[1] for x in ps], [f"winter-panto-{i}" for i in range(2, 6)]); self.assertEqual([x["booking_url"][-3:] for x in ps], ["wp0", "wp1", "wp2", "wp3"]); self.assertEqual({x["booking_label"] for x in ps}, {"Theatre tickets"})
    def test_42_similar_titles_are_not_merged(self):
        base = dict(tickets=("https://www.ticketsource.com/booking/t-x",))
        specs = [("Comedy Club", "comedy-club-1", LONG), ("Comedy Club", "comedy-club-2", LONG + " Tonight's headliner is a different comedian entirely."),   # same title+root, different description
                 ("Comedy Club", "late-comedy-club-3", LONG),                                                                                              # same title+description, different slug root
                 ("Comedy Club Live", "comedy-club-live-4", LONG), ("Tiny", "tiny-5", "short"), ("Tiny", "tiny-6", "short")]                               # near-title; and too little text to identify
        posts = [post(600 + i, f"2026-12-{18+i}T19:00:00", t, link=f"https://www.marinetheatre.com/{s}/") for i, (t, s, c) in enumerate(specs)]
        pages = {p["link"]: page(t, dt.date(2026, 12, 18 + i).strftime("%A %d %B %Y"), content=c, **base) for i, (p, (t, s, c)) in enumerate(zip(posts, specs))}
        recs, _ = P.collect(NOW, Fake(posts, pages)); self.assertEqual(len({r["group_id"] for r in recs}), 6)
    def test_43_failed_event_page_means_own_production(self):
        posts, pages = self.grouped_site(2); recs, _ = P.collect(NOW, Fake(posts, pages, fail=[posts[0]["link"]])); self.assertEqual(len({r["group_id"] for r in recs}), 2)
    def test_44_mixed_statuses_are_per_performance(self):
        recs = [mkrec(1, "Panto", "2026-12-18", gid="g"), mkrec(2, "CANCELLED: Panto", "2026-12-19", gid="g", status="cancelled"), mkrec(3, "Panto", "2026-12-20", gid="g"), mkrec(4, "POSTPONED: Panto", "2026-12-21", gid="g", status="postponed")]
        pr = P.productions(recs, NOW); self.assertEqual(len(pr), 1); self.assertEqual(pr[0]["title"], "Panto"); ps = pr[0]["performances"]
        self.assertEqual([bool(x["booking_url"]) for x in ps], [True, False, True, False]); self.assertEqual([x["status"] for x in ps], [None, "cancelled", None, "postponed"])
        h = P.render_html(recs, NOW.isoformat(), NOW); body = h.split('<section')[1].split('<script')[0]; self.assertEqual(body.count("Theatre tickets<span"), 2); self.assertEqual(body.count('class="no12-marine-status"'), 2)
    def test_45_cancelled_performance_without_matching_description_still_joins_its_production(self):
        posts, pages = self.grouped_site(3); u = posts[1]["link"]; posts[1]["title"]["rendered"] = "CANCELLED: Winter Panto"
        pages[u] = page("CANCELLED: Winter Panto", "Saturday 19 December 2026", excerpt="Unfortunately, this event has been cancelled. All ticket holders will be refunded.", content=LONG + " Please scroll to the bottom of this page to find out more.", tickets=("https://www.ticketsource.com/booking/t-wp1",), price=True)
        recs, _ = P.collect(NOW, Fake(posts, pages)); self.assertEqual(len({r["group_id"] for r in recs}), 1); ps = P.productions(recs, NOW)[0]["performances"]
        self.assertEqual([x["status"] for x in ps], [None, "cancelled", None]); self.assertEqual([bool(x["booking_url"]) for x in ps], [True, False, True])
    def test_46_production_spanning_months_keeps_all_dates(self):
        recs = [mkrec(1, "Tour", "2026-12-28", gid="g"), mkrec(2, "Tour", "2027-01-05", gid="g"), mkrec(3, "Tour", "2027-02-02", gid="g")]
        pr = P.productions(recs, NOW); self.assertEqual(len(pr), 1); self.assertEqual({x["date"][:7] for x in pr[0]["performances"]}, {"2026-12", "2027-01", "2027-02"})
    def test_47_free_or_unpriced_events_use_reservation_wording(self):
        posts, pages = self.grouped_site(1); u = posts[0]["link"]
        self.assertEqual(P.collect(NOW, Fake(posts, pages))[0][0]["booking_label"], "Theatre tickets")                                     # price shown on the page -> paid
        pages[u] = page("Winter Panto", "Friday 18 December 2026", content=LONG, price=False, tickets=("https://www.ticketsource.com/booking/t-wp0",)); self.assertEqual(P.collect(NOW, Fake(posts, pages))[0][0]["booking_label"], "Booking / reservation details")
        pages[u] = page("Winter Panto", "Friday 18 December 2026", content=LONG, free=True, tickets=("https://www.ticketsource.com/booking/t-wp0",)); self.assertEqual(P.collect(NOW, Fake(posts, pages))[0][0]["booking_label"], "Booking / reservation details")
        pages[u] = page("Winter Panto", "Friday 18 December 2026", content=LONG, tickets=()); self.assertIsNone(P.collect(NOW, Fake(posts, pages))[0][0]["booking_label"])
    def test_48_block_has_one_wrapper_one_component_one_loader_and_no_booking_panel(self):
        recs = self.many(8); block = P.render_block(P.render_html(recs, NOW.isoformat(), NOW), P.load_loader())
        from lxml import html as LH
        d = LH.fromstring("<body>" + block + "</body>"); ids = [e.get("id") for e in d.xpath("//*[@id]")]
        self.assertEqual(ids.count("mt-programme"), 1); self.assertEqual(ids.count("no12-marine-listings"), 1); self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(d.xpath('//script[not(@type)]')), 1); self.assertEqual(len(d.xpath('//script[@type="application/json"]')), 1); self.assertEqual(len(d.xpath("//script[@src]")), 0)
        self.assertEqual((len(d.xpath("//h1")), len(d.xpath("//h2")), len(d.xpath("//h3"))), (0, 1, 8)); self.assertEqual(block.count("data-no12-loader-ready"), 2)   # guard: one read, one write
        self.assertEqual(d.xpath('//*[@id="mt-programme"]')[0].get("class"), "no12-mt mt-pad"); self.assertIn("FIND YOUR NEXT EVENING OUT", block)
        for bad in ("stayatno12.co.uk/book", "ld+json", "<iframe", "<img", "@import", "<nav", "<footer", "gtag", "fbq", "REPLACE-WITH"): self.assertNotIn(bad, block, bad)
        self.assertIn('var FEED_URL = "";', block); self.assertIn("Programme last checked: 14 December 2026", block); self.assertIn('href="https://www.marinetheatre.com/"', block)
    def test_49_static_html_and_embedded_json_describe_the_same_programme(self):
        recs = [mkrec(1, "Panto", "2026-12-18", gid="g"), mkrec(2, "CANCELLED: Panto", "2026-12-19", gid="g", status="cancelled"), mkrec(3, "Solo", "2027-01-05", time=None, booking=False)]
        h = P.render_html(recs, NOW.isoformat(), NOW); from lxml import html as LH
        d = LH.fromstring("<body>" + h + "</body>"); snap = json.loads(d.xpath('//script[@type="application/json"]')[0].text)
        static = [(c.xpath("string(.//h3)"), [(x.xpath("string(.//time/@datetime)"), x.xpath("string(.//p[@class='no12-marine-when'])").split("·")[1].strip(), [a.get("href") for a in x.xpath(".//a")]) for x in c.xpath(".//li[@class='no12-marine-date']")]) for c in d.xpath("//li[@class='no12-marine-card']")]
        data = [(p["title"], [(x["date"], P.fmt_time(x["time"]), [x["url"]] + ([x["booking_url"]] if x["booking_url"] else [])) for x in p["performances"]]) for p in snap["productions"]]
        self.assertEqual(static, data); self.assertIn("Time to be announced", h)
    def test_50_hostile_text_cannot_break_out_of_the_json_script(self):
        recs = [mkrec(1, "</script><script>alert(1)</script><!--", "2026-12-18")]; block = P.render_block(P.render_html(recs, NOW.isoformat(), NOW), P.load_loader())
        from lxml import html as LH
        d = LH.fromstring("<body>" + block + "</body>"); self.assertEqual(len(d.xpath("//script")), 2); self.assertNotIn("<script>alert", block); self.assertIn("\\u003c/script\\u003e", block)
    def test_51_approval_stores_block_and_rollback_restores_it_exactly(self):
        recs = self.many(6); v1 = self.approve_recs(recs)["version"]; b1 = open(self.store.p("published", "block.html"), "rb").read(); self.assertEqual(b1, open(self.store.p("versions", v1, "block.html"), "rb").read())
        recs2 = self.many(7)
        prop = {"proposal_id": "p2", "base_version": v1, "created_at": NOW.isoformat(), "expires_at": (NOW + dt.timedelta(hours=72)).isoformat(), "records": recs2, "diff": P.diff(recs, recs2, NOW), "warnings": [], "facts": {}, "duplicates": [], "source_checked_at": NOW.isoformat(), "records_sha256": P.sha(P.jdump(recs2))}
        P.atomic_write(self.store.p("proposals", "p2", "proposal.json"), P.jdump(prop)); v2 = P.cmd_approve(self.store, NOW, "p2")["version"]; self.assertNotEqual(open(self.store.p("published", "block.html"), "rb").read(), b1)
        self.assertEqual(P.cmd_rollback(self.store, NOW, v1)["status"], "exact_rollback"); self.assertEqual(open(self.store.p("published", "block.html"), "rb").read(), b1)
        open(self.store.p("versions", v1, "block.html"), "a").write("x"); self.assertIn("block failed", P.cmd_rollback(self.store, NOW, v1)["reason"])
    def test_52_approval_refused_if_loader_missing(self):
        old = P.LOADER_FILE; P.LOADER_FILE = os.path.join(self.d, "nope.js")
        try: self.assertIn("loader.js", self.approve_recs(self.many(3))["reason"])
        finally: P.LOADER_FILE = old
    def test_53_report_lists_coverage_groups_and_kept_separate_titles(self):
        recs = [mkrec(1, "Panto", "2026-12-18", gid="g"), mkrec(2, "Panto", "2027-01-19", gid="g"), mkrec(3, "Comedy Club", "2027-02-01"), mkrec(4, "Comedy Club", "2027-03-01")]
        prop = {"proposal_id": "p", "base_version": None, "created_at": NOW.isoformat(), "expires_at": NOW.isoformat(), "records": recs, "diff": P.diff([], recs, NOW), "warnings": [], "facts": {"detail_failures": [], "date_mismatches": [], "time_mismatches": [], "dst_issues": [], "tile_crosscheck": [], "feed_total": 4, "candidates": 4, "outside_window": 0}, "duplicates": []}
        r = P.build_report(prop); self.assertIn("2 productions" if False else "3 productions, 4 performances", r); self.assertIn("January 2027: 1", r); self.assertIn("Panto: 2 performances", r); self.assertIn("Same title kept SEPARATE", r); self.assertIn("Comedy Club: 2 separate cards", r)
    def test_54_expired_performances_leave_a_multi_date_production_but_not_the_production(self):
        recs = [mkrec(1, "Panto", "2026-12-14", time="06:00", gid="g"), mkrec(2, "Panto", "2026-12-20", gid="g")]
        pr = P.productions(recs, NOW); self.assertEqual([x["date"] for x in pr[0]["performances"]], ["2026-12-20"]); self.assertEqual(P.productions(recs, at(2027, 1, 1)), [])

if __name__ == "__main__": unittest.main(verbosity=2)
