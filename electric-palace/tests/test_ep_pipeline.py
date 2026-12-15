import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo
import ep_pipeline as P

HERE=Path(__file__).parent
FIX=HERE/"fixtures"
LON=ZoneInfo("Europe/London")
BASE_NOW=dt.datetime(2026,12,14,18,0,tzinfo=LON)


class FixtureSource:
    def __init__(self, fail_listing=False):
        self.listing=(FIX/"whats-on-2026-12-14.html").read_text(encoding="utf-8")
        self.index=json.loads((FIX/"fixture-index.json").read_text())
        self.pages={r["official_url"]:(FIX/r["fixture"]).read_text(encoding="utf-8") for r in self.index}
        self.links={r["official_url"]:r["booking_url"] for r in self.index}
        self.fail_listing=fail_listing
    def get(self,url):
        if url==P.LISTING_URL:
            if self.fail_listing: raise OSError("fixture source unavailable")
            return self.listing
        if url not in self.pages: raise OSError("no captured detail fixture")
        return self.pages[url]
    def listing_batch(self,url,page):
        # Captured first-page fixture is a deliberately bounded test programme.
        doc=P.LH.fromstring(self.listing)
        cards=doc.xpath('//div[contains(concat(" ",normalize-space(@class)," ")," item ")]')
        return {"success":True,"data":{"page":page,"total":len(cards),"has_more":False,
                "category":"","date":"","html":"".join(P.LH.tostring(c,encoding="unicode") for c in cards)}}
    def verify_ticket(self,url): return url in self.links.values()


class ElectricPalaceTests(unittest.TestCase):
    def setUp(self): self.src=FixtureSource()

    def test_server_rendered_listing_parses_full_card_set(self):
        rows=P.parse_listing(self.src.listing,BASE_NOW)
        self.assertEqual(25,len(rows))
        self.assertTrue(all(r["official_url"].startswith(P.BASE+"/events/event/") for r in rows))
        self.assertEqual("2026-12-15",rows[0]["date"])

    def test_multiple_performances_group_with_individual_links(self):
        feed,facts=P.collect(BASE_NOW,self.src)
        groups={e["title"]:e for e in feed["events"]}
        self.assertEqual(4,len(groups["BYP: Newsies"]["performances"]))
        self.assertEqual(5,len(groups["Santa Live!"]["performances"]))
        self.assertEqual(5,len({p["ticket_url"] for p in groups["Santa Live!"]["performances"]}))
        self.assertEqual(25,facts["upcoming_performances"])

    def test_status_keeps_sold_out_visible_but_no_ticket_cta(self):
        feed,_=P.collect(BASE_NOW,self.src)
        event=next(e for e in feed["events"] if "Wonderful Life" in e["title"])
        p=event["performances"][0]
        self.assertEqual("sold_out",p["status"])
        self.assertTrue(p["sold_out"])
        self.assertIsNone(p["ticket_url"])
        self.assertIsNone(event["ticket_url"])

    def test_cancelled_and_postponed_performances_suppress_booking_cta(self):
        for new_status in ("CANCELLED", "POSTPONED"):
            src=FixtureSource()
            src.listing=src.listing.replace("*SOLD OUT*",f"*{new_status}*")
            for url in list(src.pages):
                if "wonderful-life" in url:
                    src.pages[url]=src.pages[url].replace("*SOLD OUT*",f"*{new_status}*")
            feed,_=P.collect(BASE_NOW,src)
            event=next(e for e in feed["events"] if "Wonderful Life" in e["title"])
            performance=event["performances"][0]
            self.assertEqual(new_status.lower(),performance["status"])
            self.assertIsNone(performance["ticket_url"])
            self.assertIsNone(event["ticket_url"])

    def test_dst_cutoffs_before_after_2027_transitions(self):
        self.assertEqual("2027-03-27T18:30:00Z",P._cutoff(dt.date(2027,3,27),"18:30"))
        self.assertEqual("2027-03-28T17:30:00Z",P._cutoff(dt.date(2027,3,28),"18:30"))
        self.assertEqual("2027-10-30T18:30:00Z",P._cutoff(dt.date(2027,10,30),"19:30"))
        self.assertEqual("2027-10-31T19:30:00Z",P._cutoff(dt.date(2027,10,31),"19:30"))
        with self.assertRaises(ValueError): P._local_start(dt.date(2027,3,28),"01:30")

    def test_expiry_removes_started_performance_but_keeps_later_dates(self):
        now=dt.datetime(2026,12,15,20,0,tzinfo=LON)
        feed,_=P.collect(now,self.src)
        newsies=next(e for e in feed["events"] if e["title"]=="BYP: Newsies")
        self.assertEqual(3,len(newsies["performances"]))
        self.assertEqual("2026-12-16",newsies["performances"][0]["date"])

    def test_no_change_creates_no_second_proposal(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=P.Store(tmp)
            feed,facts=P.collect(BASE_NOW,self.src)
            first=store.propose(feed,facts,BASE_NOW)
            self.assertEqual("pending_review",first["status"])
            store.approve(first["proposal_id"],BASE_NOW+dt.timedelta(minutes=1))
            same,facts2=P.collect(BASE_NOW+dt.timedelta(minutes=2),self.src)
            result=store.propose(same,facts2,BASE_NOW+dt.timedelta(minutes=2))
            self.assertEqual("unchanged",result["status"])
            self.assertEqual(1,len(list((Path(tmp)/"proposals").glob("*.json"))))

    def test_failed_fetch_or_validation_leaves_approved_bytes_intact(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=P.Store(tmp)
            feed,facts=P.collect(BASE_NOW,self.src)
            proposal=store.propose(feed,facts,BASE_NOW)
            store.approve(proposal["proposal_id"],BASE_NOW+dt.timedelta(minutes=1))
            before=(Path(tmp)/"published/approved.json").read_bytes()
            bad=P.cmd_propose(store,BASE_NOW+dt.timedelta(minutes=2),FixtureSource(fail_listing=True))
            self.assertEqual("failed",bad["status"])
            self.assertEqual(before,(Path(tmp)/"published/approved.json").read_bytes())
            duplicate=json.loads(before)
            duplicate["events"].append(dict(duplicate["events"][0]))
            result=store.propose(duplicate,facts,BASE_NOW+dt.timedelta(minutes=2))
            self.assertEqual("failed",result["status"])
            self.assertTrue(any("duplicate" in e for e in P.validate_feed(duplicate,BASE_NOW)))
            self.assertEqual(before,(Path(tmp)/"published/approved.json").read_bytes())

    def test_rollback_restores_exact_prior_approved_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=P.Store(tmp)
            feed,facts=P.collect(BASE_NOW,self.src)
            one=store.propose(feed,facts,BASE_NOW)
            first=store.approve(one["proposal_id"],BASE_NOW+dt.timedelta(minutes=1))["version"]
            first_bytes=(Path(tmp)/f"versions/{first}/approved.json").read_bytes()
            changed=json.loads(first_bytes); changed["events"][0]["summary"]="Updated from captured detail facts"
            two=store.propose(changed,facts,BASE_NOW+dt.timedelta(minutes=2))
            store.approve(two["proposal_id"],BASE_NOW+dt.timedelta(minutes=3))
            result=store.rollback(first,BASE_NOW+dt.timedelta(minutes=4))
            self.assertEqual("exact_rollback",result["status"])
            self.assertEqual(first_bytes,(Path(tmp)/"published/approved.json").read_bytes())

    def test_schema_validation_and_deterministic_collection(self):
        a,_=P.collect(BASE_NOW,self.src); b,_=P.collect(BASE_NOW,FixtureSource())
        self.assertEqual(a,b)
        self.assertEqual([],P.validate_feed(a,BASE_NOW))
        bad=dict(a); bad["schema"]=9
        self.assertTrue(P.validate_feed(bad,BASE_NOW))

    def test_page_failure_does_not_create_partial_proposal(self):
        class Broken( FixtureSource ):
            def get(self,url):
                if url==P.LISTING_URL: return self.listing
                raise OSError("detail page unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            store=P.Store(tmp)
            result=P.cmd_propose(store,BASE_NOW,Broken())
            self.assertEqual("failed",result["status"])
            self.assertEqual([],list((Path(tmp)/"proposals").glob("*.json")))
            self.assertIsNone(store.current_id())


if __name__=="__main__": unittest.main()
