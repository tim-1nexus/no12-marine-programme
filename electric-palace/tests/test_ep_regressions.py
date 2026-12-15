import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo
import ep_pipeline as P

LON = ZoneInfo("Europe/London")


def at(value):
    return dt.datetime.fromisoformat(value + "T18:00:00").replace(tzinfo=LON)


def spec(title="Demo", date_text="Tue 22 December", ticket_id="22/12/26A", time="19:30",
         status="on-sale", slug="demo-a", detail_date=None, category="live"):
    return {"title": title, "date_text": date_text, "ticket_id": ticket_id,
            "time": time, "status": status, "slug": slug, "detail_date": detail_date, "category": category}


class MemorySource:
    def __init__(self, records):
        self.set_records(records)

    def set_records(self, records):
        self.records = [dict(r) for r in records]
        cards, self.pages, self.tickets = [], {}, set()
        for i, row in enumerate(self.records):
            url = P.BASE + "/events/event/" + row["slug"] + "/"
            href = f'<a href="{url}"><h3>{row["title"]}</h3></a>'
            cards.append(f'<div class="block item {row.get("category", "live")}"><h4>{row["date_text"]} {row["time"]}</h4>{href}</div>')
            ticket = (P.BASE + "/book/?webEventId=" + row["ticket_id"]) if row["ticket_id"] else None
            body_status = {"sold_out":"SOLD OUT", "cancelled":"CANCELLED", "postponed":"POSTPONED"}.get(row["status"], "")
            date_markup = f'<time datetime="{row["detail_date"]}"></time>' if row.get("detail_date") else ""
            link = f'<a href="{ticket}">Buy tickets</a>' if ticket else ""
            self.pages[url] = (f'<html><div class="event-info">{body_status}</div>{date_markup}'
                               f'<div class="event-content"><p>Test summary.</p></div>{link}</html>')
            if ticket: self.tickets.add(ticket)
        self.listing = '<html><div class="row list-wrapper">' + "".join(cards) + "</div></html>"

    def get(self, url):
        if url == P.LISTING_URL: return self.listing
        return self.pages[url]

    def verify_ticket(self, url):
        return url in self.tickets


def proposal(store, result):
    return json.loads(store.p(f"proposals/{result['proposal_id']}.json").read_text())


class DailyWorkflowRegressions(unittest.TestCase):
    def daily_baseline(self, store, when, source):
        first = P.cmd_propose(store, when, source)
        self.assertEqual("pending_review", first["status"])
        store.approve(first["proposal_id"], when + dt.timedelta(minutes=1))
        return first

    def test_identical_listing_next_day_has_no_proposal_or_review(self):
        from test_ep_pipeline import FixtureSource, BASE_NOW
        with tempfile.TemporaryDirectory() as tmp:
            store, source = P.Store(tmp), FixtureSource()
            first = self.daily_baseline(store, BASE_NOW, source)
            result = P.cmd_propose(store, BASE_NOW + dt.timedelta(days=1), source)
            self.assertEqual("unchanged", result["status"])
            self.assertEqual(1, len(list((Path(tmp) / "proposals").glob("*.json"))))

    def test_just_expired_earliest_performance_does_not_create_proposal(self):
        from test_ep_pipeline import FixtureSource, BASE_NOW
        with tempfile.TemporaryDirectory() as tmp:
            store, source = P.Store(tmp), FixtureSource()
            self.daily_baseline(store, BASE_NOW, source)
            next_evening = dt.datetime(2026, 12, 15, 20, 0, tzinfo=LON)
            result = P.cmd_propose(store, next_evening, source)
            self.assertEqual("unchanged", result["status"])
            self.assertEqual(1, len(list((Path(tmp) / "proposals").glob("*.json"))))

    def test_time_status_and_ticket_link_changes_are_described(self):
        when = at("2026-12-15")
        source = MemorySource([spec()])
        with tempfile.TemporaryDirectory() as tmp:
            store = P.Store(tmp)
            self.daily_baseline(store, when, source)
            source.set_records([spec(date_text="Wed 23 December", time="20:00", status="postponed", ticket_id="23/12/26B")])
            result = P.cmd_propose(store, when + dt.timedelta(days=1), source)
            self.assertEqual("pending_review", result["status"])
            report = Path(result["report"]).read_text()
            self.assertIn("time changed", report)
            self.assertIn("status changed", report)
            self.assertIn("ticket link changed", report)

    def test_removed_upcoming_performance_is_proposed(self):
        when = at("2026-12-15")
        source = MemorySource([
            spec(title="Festival", date_text="Fri 18 December", ticket_id="18/12/26F", slug="festival-one"),
            spec(title="Festival", date_text="Sat 19 December", ticket_id="19/12/26F", slug="festival-two"),
        ])
        with tempfile.TemporaryDirectory() as tmp:
            store = P.Store(tmp)
            self.daily_baseline(store, when, source)
            source.set_records([source.records[0]])
            result = P.cmd_propose(store, when + dt.timedelta(days=1), source)
            self.assertEqual("pending_review", result["status"])
            self.assertIn("Upcoming performance removed from Festival", Path(result["report"]).read_text())

    def test_title_and_category_change_create_removal_and_new_event_review(self):
        when = at("2026-12-15")
        source = MemorySource([spec(title="Old act", slug="same-show")])
        with tempfile.TemporaryDirectory() as tmp:
            store = P.Store(tmp)
            self.daily_baseline(store, when, source)
            source.set_records([spec(title="New act", category="film", slug="same-show")])
            result = P.cmd_propose(store, when + dt.timedelta(days=1), source)
            self.assertEqual("pending_review", result["status"])
            report = Path(result["report"]).read_text()
            self.assertIn("Upcoming event removed: Old act", report)
            self.assertIn("New upcoming event: New act", report)

    def test_new_event_is_proposed(self):
        when = at("2026-12-15")
        source = MemorySource([spec()])
        with tempfile.TemporaryDirectory() as tmp:
            store = P.Store(tmp)
            self.daily_baseline(store, when, source)
            source.set_records([spec(), spec(title="Added act", date_text="Fri 25 December",
                ticket_id="25/12/26B", slug="added-act")])
            result = P.cmd_propose(store, when + dt.timedelta(days=1), source)
            self.assertEqual("pending_review", result["status"])
            self.assertIn("New upcoming event: Added act", Path(result["report"]).read_text())

    def test_event_entering_when_window_end_advances_is_called_out(self):
        when = at("2026-12-14")
        source = MemorySource([spec(date_text="Tue 22 December 2026")])
        with tempfile.TemporaryDirectory() as tmp:
            store = P.Store(tmp)
            self.daily_baseline(store, when, source)
            source.set_records([spec(date_text="Tue 22 December 2026"), spec(title="Window entrant",
                date_text="19 January 2028", ticket_id="19/01/28W", time="19:30", slug="window-entrant")])
            result = P.cmd_propose(store, when + dt.timedelta(days=1), source)
            self.assertEqual("pending_review", result["status"])
            self.assertIn("entered the collection window because its end advanced", Path(result["report"]).read_text())

    def test_consecutive_days_across_dst_and_year_boundary_stay_unchanged(self):
        sequences = [
            ("2027-03-26", ["2027-03-26", "2027-03-27", "2027-03-28"], "10 April", "10/04/27M"),
            ("2027-10-30", ["2027-10-30", "2027-10-31", "2027-11-01"], "10 November", "10/11/27O"),
            ("2026-12-30", ["2026-12-30", "2026-12-31", "2027-01-01", "2027-01-02"], "10 January", "10/01/27Y"),
        ]
        for first_day, days, listing_date, booking_id in sequences:
            with self.subTest(first_day=first_day), tempfile.TemporaryDirectory() as tmp:
                source = MemorySource([spec(date_text=listing_date, ticket_id=booking_id)])
                store, start = P.Store(tmp), at(first_day)
                self.daily_baseline(store, start, source)
                for day in days[1:]:
                    result = P.cmd_propose(store, at(day), source)
                    self.assertEqual("unchanged", result["status"], day)
                self.assertEqual(1, len(list((Path(tmp) / "proposals").glob("*.json"))))

    def test_september_more_than_six_months_ahead_uses_booking_year_and_records_evidence(self):
        source = MemorySource([spec(date_text="1 September", ticket_id="01/09/27S", slug="september-show")])
        with tempfile.TemporaryDirectory() as tmp:
            store, when = P.Store(tmp), at("2026-12-15")
            result = P.cmd_propose(store, when, source)
            saved = proposal(store, result)
            performance = saved["feed"]["events"][0]["performances"][0]
            self.assertEqual("2027-09-01", performance["date"])
            self.assertIn("booking_event_id", performance["date_source"])

    def test_year_boundary_booking_evidence_in_both_directions(self):
        future = MemorySource([spec(date_text="Sunday 3 January", ticket_id="03/01/27A", slug="jan-show")])
        past = MemorySource([spec(date_text="Monday 28 December", ticket_id="28/12/26B", slug="dec-show")])
        with tempfile.TemporaryDirectory() as tmp:
            store, when = P.Store(tmp), at("2026-12-28")
            result = P.cmd_propose(store, when, future)
            self.assertEqual("2027-01-03", proposal(store, result)["feed"]["events"][0]["performances"][0]["date"])
        with tempfile.TemporaryDirectory() as tmp:
            store, when = P.Store(tmp), at("2027-01-03")
            result = P.cmd_propose(store, when, past)
            self.assertEqual("pending_review", result["status"])
            self.assertEqual([], proposal(store, result)["feed"]["events"])
            self.assertEqual([], proposal(store, result)["facts"]["date_issues"])

    def test_leap_day_2028_is_resolved_from_official_booking_date(self):
        source = MemorySource([spec(date_text="29 February", ticket_id="29/02/28L", slug="leap-show")])
        with tempfile.TemporaryDirectory() as tmp:
            store, when = P.Store(tmp), at("2027-12-15")
            result = P.cmd_propose(store, when, source)
            p = proposal(store, result)["feed"]["events"][0]["performances"][0]
            self.assertEqual("2028-02-29", p["date"])
            self.assertIn("booking_event_id", p["date_source"])

    def test_december_january_performances_group_in_chronological_order(self):
        source = MemorySource([
            spec(title="New Year Festival", date_text="31 December", ticket_id="31/12/26N", slug="nye-one"),
            spec(title="New Year Festival", date_text="1 January", ticket_id="01/01/27N", slug="nye-two"),
        ])
        with tempfile.TemporaryDirectory() as tmp:
            store, when = P.Store(tmp), at("2026-12-30")
            result = P.cmd_propose(store, when, source)
            events = proposal(store, result)["feed"]["events"]
            self.assertEqual(1, len(events))
            self.assertEqual(["2026-12-31", "2027-01-01"], [p["date"] for p in events[0]["performances"]])

    def test_weekday_uniquely_resolves_and_nonmatching_weekday_is_flagged(self):
        good = MemorySource([spec(date_text="Wednesday 1 September", ticket_id="EVENT", slug="weekday-good")])
        bad = MemorySource([spec(date_text="Tuesday 1 September", ticket_id="EVENT", slug="weekday-bad")])
        with tempfile.TemporaryDirectory() as tmp:
            store, when = P.Store(tmp), at("2026-12-15")
            result = P.cmd_propose(store, when, good)
            p = proposal(store, result)["feed"]["events"][0]["performances"][0]
            self.assertEqual("2027-09-01", p["date"])
            self.assertTrue(p["date_source"].startswith("weekday_match:"))
        with tempfile.TemporaryDirectory() as tmp:
            store, when = P.Store(tmp), at("2026-12-15")
            result = P.cmd_propose(store, when, bad)
            saved = proposal(store, result)
            self.assertEqual([], saved["feed"]["events"])
            self.assertEqual([2026, 2027], saved["facts"]["date_issues"][0]["candidate_years"])

    def test_machine_readable_date_is_authoritative(self):
        source = MemorySource([spec(date_text="1 September", ticket_id="EVENT", slug="machine-date",
                                    detail_date="2027-09-01")])
        with tempfile.TemporaryDirectory() as tmp:
            store, when = P.Store(tmp), at("2026-12-15")
            result = P.cmd_propose(store, when, source)
            p = proposal(store, result)["feed"]["events"][0]["performances"][0]
            self.assertEqual("2027-09-01", p["date"])
            self.assertIn("detail_datetime", p["date_source"])

    def test_ambiguous_date_is_reviewed_excluded_and_cannot_be_approved(self):
        source = MemorySource([spec(date_text="1 September", ticket_id="EVENT", slug="ambiguous-show")])
        with tempfile.TemporaryDirectory() as tmp:
            store, when = P.Store(tmp), at("2026-12-15")
            result = P.cmd_propose(store, when, source)
            saved = proposal(store, result)
            self.assertEqual([], saved["feed"]["events"])
            issue = saved["facts"]["date_issues"][0]
            self.assertEqual("needs_review/ambiguous_date", issue["flag"])
            self.assertEqual([2026, 2027], issue["candidate_years"])
            report = Path(result["report"]).read_text()
            self.assertIn("Needs review: ambiguous dates", report)
            self.assertIn("2026, 2027", report)
            with self.assertRaisesRegex(ValueError, "unresolved ambiguous dates"):
                store.approve(result["proposal_id"], when + dt.timedelta(minutes=1))

    def test_evidence_backed_override_resolves_date_for_followup_proposal(self):
        source = MemorySource([spec(date_text="1 September", ticket_id="EVENT", slug="override-show")])
        with tempfile.TemporaryDirectory() as tmp:
            store, when = P.Store(tmp), at("2026-12-15")
            first = P.cmd_propose(store, when, source)
            url = P.BASE + "/events/event/override-show/"
            overrides = {url: {"year": 2027, "evidence": "official event page confirms 1 September 2027"}}
            second = P.cmd_propose(store, when + dt.timedelta(minutes=2), source, overrides)
            saved = proposal(store, second)
            p = saved["feed"]["events"][0]["performances"][0]
            self.assertEqual("2027-09-01", p["date"])
            self.assertIn("review_override:2027", p["date_source"])
            self.assertEqual([], saved["facts"]["date_issues"])


if __name__ == "__main__":
    unittest.main()
