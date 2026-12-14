"""Loader tests: the REAL page blocks (templates) + the REAL built replacement script, run in V8 with a small DOM simulation.
These are simulated tests, not browser tests: they prove the script's logic against the real markup, not real-browser layout, scrolling, fonts, focus or GHL behaviour."""
import copy, datetime as dt, json, os, re, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
from lxml import html as LH
from py_mini_racer import MiniRacer
import events_pipeline as P, events_blocks as B

BASE = json.load(open(os.path.join(HERE, "fixtures", "baseline-feed.json")))
TPL = {n: open(os.path.join(ROOT, "templates", n + ".html"), encoding="utf-8").read() for n in B.PAGES}
BUILD_NOW = dt.datetime(2026, 12, 14, 18, 0, tzinfo=P.LON)
NOW = "2026-12-14T19:00:00Z"
def ms(iso): return int(dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000)

SHIM = r"""
var g=this; g.__NO12_EV_TEST__=true; var TIMERS=[], INTERVALS=[];
function N(t){this.tag=t;this.attrs={};this.kids=[];this.parent=null;this.text=null;}
function T(x){var n=new N('#text');n.text=x;return n;}
function fromJ(j,parent){ if(j.x!==undefined){var t=T(j.x);t.parent=parent;return t;} var n=new N(j.t); for(var k in j.a) n.attrs[k]=j.a[k]; n.parent=parent; (j.c||[]).forEach(function(c){n.kids.push(fromJ(c,n));}); return n; }
N.prototype={
 get children(){return this.kids.filter(function(k){return k.tag!=='#text';});},
 get firstChild(){return this.kids[0]||null;},
 get parentNode(){return this.parent;},
 get nextElementSibling(){ if(!this.parent) return null; var s=this.parent.children, i=s.indexOf(this); return s[i+1]||null; },
 get textContent(){ return this.tag==='#text'? this.text : this.kids.map(function(k){return k.textContent;}).join(''); },
 set textContent(v){ var self=this; this.kids.forEach(function(k){k.parent=null;}); this.kids=[]; if(v!==''&&v!=null){var t=T(String(v)); t.parent=self; this.kids.push(t);} },
 setAttribute:function(k,v){this.attrs[k]=String(v);}, getAttribute:function(k){return k in this.attrs?this.attrs[k]:null;},
 _detach:function(){ if(this.parent){var i=this.parent.kids.indexOf(this); if(i>=0) this.parent.kids.splice(i,1); this.parent=null;} },
 appendChild:function(c){ c._detach(); c.parent=this; this.kids.push(c); return c; },
 insertBefore:function(c,ref){ c._detach(); c.parent=this; if(!ref){this.kids.push(c);} else {var i=this.kids.indexOf(ref); if(i<0) throw new Error('ref not child'); this.kids.splice(i,0,c);} return c; },
 removeChild:function(c){ if(c.parent!==this) throw new Error('not a child'); c._detach(); return c; },
 querySelectorAll:function(sel){ var chain=sel.trim().split(/\s+/).map(parseSel), out=[]; walk(this,function(n){ if(matchChain(n,chain,this_root)) out.push(n);}); return out; },
 querySelector:function(s){ return this.querySelectorAll(s)[0]||null; }
};
var this_root=null;
function walk(n,f){ n.kids.forEach(function(k){ if(k.tag==='#text') return; f(k); walk(k,f); }); }
function parseSel(s){ var m=/^([a-z0-9]*)((?:[#.][\w\-]+|\[[\w\-]+(?:=[^\]]+)?\])*)$/i.exec(s); if(!m) throw new Error('unsupported selector '+s); var c={tag:m[1]||null,id:null,cls:[],attrs:[]}; (m[2].match(/[#.][\w\-]+|\[[^\]]+\]/g)||[]).forEach(function(p){ if(p[0]==='#') c.id=p.slice(1); else if(p[0]==='.') c.cls.push(p.slice(1)); else { var a=/^\[([\w\-]+)(?:=(.+))?\]$/.exec(p); c.attrs.push([a[1],a[2]===undefined?null:a[2].replace(/^["']|["']$/g,'')]); } }); return c; }
function matchC(n,c){ if(c.tag&&n.tag!==c.tag) return false; if(c.id&&n.attrs.id!==c.id) return false; var cl=(' '+(n.attrs['class']||'')+' '); for(var i=0;i<c.cls.length;i++) if(cl.indexOf(' '+c.cls[i]+' ')<0) return false; for(var j=0;j<c.attrs.length;j++){ var a=c.attrs[j]; if(!(a[0] in n.attrs)) return false; if(a[1]!==null&&n.attrs[a[0]]!==a[1]) return false;} return true; }
function matchChain(n,chain,root){ if(!matchC(n,chain[chain.length-1])) return false; var i=chain.length-2, p=n.parent; while(i>=0){ while(p&&!matchC(p,chain[i])) p=p.parent; if(!p) return false; p=p.parent; i--; } return true; }
function mkDoc(j){ var root=fromJ(j,null); var d={root:root, getElementById:function(id){ var f=null; (function w(n){ if(f) return; if(n.attrs&&n.attrs.id===id){f=n;return;} n.kids.forEach(function(k){ if(k.tag!=='#text') w(k); }); })(root); return f; }, createElement:function(t){return new N(t);}, createTextNode:function(x){return T(x);} }; return d; }
function esc(s){return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}
function ser(n,skip){ if(n.tag==='#text') return esc(n.text); var a=''; Object.keys(n.attrs).forEach(function(k){ if(skip&&skip.indexOf(k)>=0) return; a+=' '+k+'="'+n.attrs[k].replace(/"/g,'&quot;')+'"'; }); return '<'+n.tag+a+'>'+n.kids.map(function(k){return ser(k,skip);}).join('')+'</'+n.tag+'>'; }
function skel(n){ if(n.tag==='#text') return ''; return n.tag+(n.attrs['class']?'.'+n.attrs['class'].split(' ').join('.'):'')+'['+n.children.map(skel).join(',')+']'; }
function run(D, o){ g.__ev.init({document:D, feedUrl:o.url, fetch:o.fetch||null, now:function(){return o.now;}, setTimeout:function(f){TIMERS.push(f);return TIMERS.length;}, clearTimeout:function(){}, setInterval:function(f){INTERVALS.push(f);return INTERVALS.length;}}); }
function okFetch(obj){ return function(){ return Promise.resolve({ok:true,json:function(){return Promise.resolve(obj);}}); }; }
function texts(D,sel){ return D.root.querySelectorAll(sel).map(function(e){return e.textContent;}); }
"""

def to_json(el):
    if isinstance(el, str): return {"x": el}
    if el.tag == "noscript": return {"t": "noscript", "a": dict(el.attrib), "c": [{"x": "".join(LH.tostring(c, encoding="unicode") for c in el)}]}
    node = {"t": el.tag, "a": dict(el.attrib), "c": []}
    if el.tag in ("script", "style"): return node
    if el.text: node["c"].append({"x": el.text})
    for c in el:
        if not isinstance(c.tag, str): continue
        node["c"].append(to_json(c))
        if c.tail: node["c"].append({"x": c.tail})
    return node

def loader_text(html): return re.search(r"<script>\n(.*?)\n</script>\s*$", html, re.S).group(1)

class Page:
    def __init__(self, name, feed=None, now=NOW, url="https://feed.example/events/approved.json", fetch=None, stamp_feed=None, template=None):
        self.name = name; stamp = stamp_feed or BASE
        self.html, self.report = B.build_block(name, template or TPL[name], stamp, BUILD_NOW, url)
        self.ctx = MiniRacer(); self.ctx.eval(SHIM); self.ctx.eval(loader_text(self.html))
        frag = LH.fragment_fromstring("<div id=\"__top\">" + self.html + "</div>")
        self.ctx.eval("var D=mkDoc(%s);" % json.dumps(to_json(frag)))
        self.now, self.url = ms(now), url
        self.before = self.js("return ser(D.root, ['data-ev-ready','data-ev-load'])")
        self.fetch = fetch
    def start(self, feed=None, fetch=None, now=None, url=None):
        if feed is not None: self.ctx.eval("var FEED=%s;" % json.dumps(feed))
        f = "okFetch(FEED)" if feed is not None and fetch is None else (fetch or "null")
        self.ctx.eval("run(D,{url:%s,fetch:%s,now:%d});" % (json.dumps(self.url if url is None else url), f, self.now if now is None else ms(now))); self.settle(); return self
    def settle(self): self.ctx.eval("0")
    def js(self, code):
        r = self.ctx.eval("(function(){var __r=(function(){" + code + "})(); return __r===undefined?'null':JSON.stringify(__r)})()"); return json.loads(r)
    def after(self): return self.js("return ser(D.root, ['data-ev-ready','data-ev-load'])")
    def load(self): return self.js("return D.root.querySelector('#%s').getAttribute('data-ev-load')" % ("no12-events-content" if self.name.startswith("annual") else "jm-events"))
    def titles(self): return self.js("return D.root.querySelectorAll('%s').map(function(e){return e.textContent;})" % ("li strong" if self.name.startswith("annual") else "article h3"))
    def keys(self): return self.js("return D.root.querySelectorAll('[data-ev-key]').map(function(e){return e.getAttribute('data-ev-key');})")

def feed_with(events=None, drop=(), edit=None):
    f = copy.deepcopy(BASE); evs = [e for e in f["events"] if e["key"] not in drop]
    for e in evs:
        for k, v in (edit or {}).get(e["key"], {}).items(): e[k] = v
    f["events"] = sorted(evs + (events or []), key=lambda e: (e["start_date"], e["end_date"], e["title"].lower(), e["key"])); return f

def new_event(key, title, s, e=None, time=None, venue="Town Hall", status=None, surfaces=None, url="https://lovelymeregis.co.uk/events/new-thing"):
    e = e or s; cut = P.cutoff({"start_date": s, "end_date": e, "end_time": None}).isoformat()
    return {"id": "ev-" + key[-6:], "key": key, "title": title, "url": url, "link_kind": "source", "organiser_url": None, "venue": venue, "start_date": s, "end_date": e, "start_time": time, "end_time": None,
            "cutoff": cut, "status": status, "summary": f"{title} is listed at {venue}.", "meta": None, "origin": "source", "surfaces": surfaces or ["year", "month"]}

ALL = list(B.PAGES)

class T(unittest.TestCase):
    # ---- the design is preserved
    def test_01_build_only_adds_attributes_noscript_and_the_loader(self):
        for n in ALL:
            html, rep = B.build_block(n, TPL[n], BASE, BUILD_NOW, "")
            stripped = re.sub(r' data-ev-(?:key|cutoff|start|t|v|w|u)="[^"]*"', "", html); stripped = re.sub(r"<noscript>.*?</noscript>", "", stripped, flags=re.S); stripped = re.sub(r"\n<script>\n.*\n</script>\n$", "", stripped, flags=re.S)
            self.assertEqual(stripped, TPL[n].rstrip("\n"), n)                       # byte-identical apart from the additions
            self.assertEqual(rep["unmatched_static"], [], n)
    def test_02_rendering_the_unchanged_feed_leaves_every_page_identical(self):
        for n in ALL:
            p = Page(n).start(BASE); self.assertEqual(p.after(), p.before, n); self.assertEqual(p.load(), "feed", n)
    # ---- expiry
    def test_03_static_listing_expires_without_any_feed(self):
        p = Page("annual-2027").start(None, now="2027-02-10T12:00:00Z", url=""); t = p.titles()
        self.assertNotIn("Lyme Lunge", t); self.assertNotIn("Seafood paella class, olive oil tasting &amp; lunch" if False else "Seafood paella class, olive oil tasting & lunch", p.js("return D.root.querySelector('#ev-2').querySelectorAll('li strong').map(function(e){return e.textContent;})")); self.assertIn("Lyme Regis Panto - Beauty and the Beast", t)
        self.assertIn("No further listed events this month", p.js("return D.root.querySelector('#ev-1').textContent"))                    # January is over
    def test_04_multi_day_event_stays_until_the_end_of_its_last_day_in_every_month_it_spans(self):
        for now, shown in [("2027-08-07T22:59:00Z", True), ("2027-08-07T23:00:01Z", False)]:           # 00:00 BST on 8 August == 23:00 UTC
            for n in ("annual-2027", "month-2027-07", "month-2027-08"):
                p = Page(n).start(BASE, now=now); self.assertEqual("Lyme Regis Regatta and Carnival Week" in " ".join(p.titles()) or "Lyme Regis Regatta &amp; Carnival Week" in " ".join(p.titles()) or any("Carnival Week" in x for x in p.titles()), shown, (n, now))
    def test_06_ticking_removes_an_event_that_ends_while_the_page_is_open(self):
        p = Page("month-2027-03"); p.ctx.eval("var CL=%d; g.__ev.init({document:D,feedUrl:'',fetch:null,now:function(){return CL;},setTimeout:function(){},clearTimeout:function(){},setInterval:function(f){INTERVALS.push(f);}});" % ms("2027-03-14T14:00:00Z"))
        before = p.titles(); p.ctx.eval("CL=%d; INTERVALS[0]();" % ms("2027-03-14T15:00:01Z")); after = p.titles()
        self.assertEqual((len(before), len(after)), (3, 2)); self.assertIn("Sherry tasting & tapas lunch with Antonio Morenés", before); self.assertNotIn("Sherry tasting & tapas lunch with Antonio Morenés", after)     # 7 March was already gone; the 14 March lunch finishes at 15:00
    def test_07_clocks_changing_do_not_break_expiry(self):
        p = Page("month-2027-03").start(BASE, now="2027-03-28T14:59:00Z"); self.assertTrue(any("Easter Bonnet" in x for x in p.titles()))     # 15:59 BST: parade starts 15:00 BST, finishes at end of day
        p = Page("month-2027-03").start(BASE, now="2027-03-28T22:59:59Z"); self.assertTrue(any("Easter Bonnet" in x for x in p.titles())); p = Page("month-2027-03").start(BASE, now="2027-03-28T23:00:00Z"); self.assertFalse(any("Easter Bonnet" in x for x in p.titles()))
    # ---- new / changed / removed events use the existing design
    def test_08_new_annual_card_has_the_same_markup_skeleton_and_chronological_position(self):
        e = new_event("/events/new-thing|2027-03-10", "Harbour quiz night", "2027-03-10", time="19:30", venue="Cobb Arms"); p = Page("annual-2027").start(feed_with([e]), now=NOW)
        sk = p.js("var ul=D.root.querySelector('#ev-3').querySelector('ul.ev-list'); return ul.children.map(function(li){return [li.getAttribute('data-ev-key'), skel(li)];})")
        self.assertEqual(len({s for _, s in sk}), 1); self.assertEqual([k.split('|')[1] for k, _ in sk], ["2027-03-07", "2027-03-10", "2027-03-14", "2027-03-21", "2027-03-28"])
        li = p.js("return ser(D.root.querySelector('[data-ev-key=\"/events/new-thing|2027-03-10\"]'))"); self.assertIn('<time datetime="2027-03-10">10 March</time>', li); self.assertIn('<p class="ev-meta">Cobb Arms \u00b7 19:30</p>', li); self.assertIn('Event details on Love Lyme Regis \u2192', li)
        self.assertEqual(p.js("return D.root.querySelector('#ev-3').querySelectorAll('li').length"), 5)
    def test_09_new_monthly_card_matches_the_existing_card_skeleton(self):
        e = new_event("/events/new-thing|2027-03-10", "Harbour quiz night", "2027-03-10", time="19:30", venue="Cobb Arms"); p = Page("month-2027-03").start(feed_with([e]))
        sk = p.js("return D.root.querySelectorAll('article.jm-event').map(function(a){return skel(a);})"); self.assertEqual(len(sk), 5); self.assertEqual(len(set(sk)), 1)
        card = p.js("return ser(D.root.querySelector('article[data-ev-key=\"/events/new-thing|2027-03-10\"]'))")
        for frag in ('<div class="jm-number">10</div>', '<p class="ev-kicker">MARCH 2027</p>', '<p class="ev-date">Wednesday 10 March \u00b7 7.30pm</p>', '<h3>Harbour quiz night</h3>', '<strong>Cobb Arms</strong>', '<p data-ev-summary="feed">Harbour quiz night is listed at Cobb Arms.</p>'): self.assertIn(frag, card)
        order = p.js("return D.root.querySelectorAll('article.jm-event h3').map(function(h){return h.textContent;})"); self.assertEqual(order[1], "Harbour quiz night"); self.assertLess(order.index("Seafood tapas class & lunch"), order.index("Harbour quiz night"))
    def test_10_existing_editorial_cards_are_never_rewritten(self):
        p = Page("month-2027-02"); cards = p.js("return D.root.querySelectorAll('article.jm-event').map(function(a){return ser(a);})"); p.start(feed_with([new_event("/events/z|2027-02-24", "Extra", "2027-02-24")]))
        after = p.js("return D.root.querySelectorAll('article.jm-event').map(function(a){return ser(a);})"); [self.assertIn(c, after) for c in cards]; self.assertEqual(len(after), len(cards) + 1)
    def test_11_event_removed_from_the_approved_feed_disappears_and_month_message_is_honest(self):
        k = [e["key"] for e in BASE["events"] if "2027-04" in e["start_date"]]; p = Page("month-2027-04").start(feed_with(drop=k), now="2027-02-01T12:00:00Z")
        self.assertEqual(p.titles(), []); txt = p.js("return D.root.querySelector('p[data-ev-empty]').textContent"); self.assertIn("awaiting announcement", txt); self.assertNotIn("no events", txt.lower()); self.assertIn("See all 2027 events", txt)
        p = Page("month-2027-04").start(feed_with(drop=k), now="2027-04-20T12:00:00Z"); self.assertIn("No further listed events this month", p.js("return D.root.querySelector('p[data-ev-empty]').textContent"))
        pa = Page("annual-2027").start(feed_with(drop=k), now="2027-02-01T12:00:00Z"); self.assertIn("Dates awaiting announcement", pa.js("return D.root.querySelector('#ev-4').textContent"))
    def test_12_cross_month_year_boundary_and_september_to_december_holding_section(self):
        ny = new_event("/events/ny|2026-12-30", "New year festival", "2026-12-30", "2027-01-02"); p = Page("month-2027-01").start(feed_with([ny]))
        self.assertIn("Continues 1\u20132 January \u00b7 begins 30 December", p.js("return ser(D.root.querySelector('article[data-ev-key=\"/events/ny|2026-12-30\"]'))")); self.assertIn("01\u201302", p.js("return D.root.querySelector('article[data-ev-key=\"/events/ny|2026-12-30\"] .jm-number').textContent"))
        pa = Page("annual-2027").start(feed_with([ny])); self.assertEqual(pa.js("return D.root.querySelector('#ev-1').querySelectorAll('[data-ev-key=\"/events/ny|2026-12-30\"]').length"), 1); self.assertIn("30 December 2026\u20132 January 2027", pa.js("return D.root.querySelector('[data-ev-key=\"/events/ny|2026-12-30\"]').textContent"))
        sep = new_event("/events/sep|2027-09-11", "Harvest fair", "2027-09-11"); pa = Page("annual-2027").start(feed_with([sep]))
        self.assertTrue(pa.js("var t=D.getElementById('ev-12').nextElementSibling; return !!t.querySelector('ul.ev-list') && t.textContent.indexOf('Harvest fair')>=0 && t.textContent.indexOf('More monthly guides to follow')>=0"))
        pa = Page("annual-2027").start(feed_with()); self.assertFalse(pa.js("return !!D.getElementById('ev-12').nextElementSibling.querySelector('ul.ev-list')"))
        spill = new_event("/events/dec|2026-12-29", "Ends in 2026", "2026-12-29", "2026-12-31"); self.assertNotIn("Ends in 2026", Page("annual-2027").start(feed_with([spill])).titles())
    def test_13_july_august_event_appears_on_both_months_and_the_annual_page_lists_it_twice(self):
        for n in ("month-2027-07", "month-2027-08"): self.assertTrue(any("Carnival Week" in x for x in Page(n).start(BASE).titles()), n)
        self.assertEqual(sum("Carnival Week" in x for x in Page("annual-2027").start(BASE).titles()), 2)
        self.assertIn("Continues 1\u20137 August", Page("month-2027-08").start(BASE).js("return D.root.querySelector('article p.ev-date').textContent"))
    def test_14_statuses_are_shown_in_existing_styles_and_cleared_again(self):
        key = next(e["key"] for e in BASE["events"] if "Easter Bonnet" in e["title"]); p = Page("month-2027-03").start(feed_with(edit={key: {"status": "cancelled"}}))
        self.assertIn('<p class="ev-small" data-ev-status="cancelled">Cancelled - please check the event listing</p>', p.js("return ser(D.root.querySelector('article[data-ev-key=\"%s\"]'))" % key.replace('"', '\\"')))
        pa = Page("annual-2027").start(feed_with(edit={key: {"status": "postponed"}})); self.assertIn("Postponed", pa.js("return D.root.querySelector('[data-ev-key=\"%s\"]').textContent" % key))
        p2 = Page("month-2027-03"); p2.start(feed_with(edit={key: {"status": "cancelled"}})); p2.ctx.eval("D.getElementById('jm-events').setAttribute('data-ev-ready','false'); FEED2=%s;" % json.dumps(BASE)); p2.ctx.eval("run(D,{url:'https://feed.example/x',fetch:okFetch(FEED2),now:%d});" % p2.now); p2.settle()
        self.assertEqual(p2.js("return D.root.querySelectorAll('p[data-ev-status]').length"), 0)
    # ---- reliability
    def test_15_bad_or_unavailable_feeds_leave_the_static_listing_untouched(self):
        bad = {"reject": "function(){return Promise.reject(new Error('x'))}", "http": "function(){return Promise.resolve({ok:false,json:function(){return Promise.resolve({})}})}", "schema": "okFetch({schema:2,events:[]})",
               "notjson": "function(){return Promise.resolve({ok:true,json:function(){return Promise.reject(new Error('bad json'))}})}", "wrongfeed": "okFetch({schema:1,feed:'other',events:[]})"}
        evil = {"badhost": {"url": "https://evil.example/x"}, "js": {"url": "javascript:alert(1)"}, "status": {"status": "weird"}, "date": {"end_date": "2020-01-01"}, "surface": {"surfaces": ["x"]}, "time": {"start_time": "7pm"}, "organiser": {"organiser_url": "http://x.example"}}
        for n in ("annual-2027", "month-2027-02"):
            for name, f in bad.items():
                p = Page(n).start(None, fetch=f); self.assertEqual(p.after(), p.before, (n, name)); self.assertTrue(p.load().endswith("static-kept"), (n, name, p.load()))
            for name, patch in evil.items():
                f = feed_with(); f["events"][3].update(patch); p = Page(n).start(f); self.assertEqual(p.after(), p.before, (n, name)); self.assertEqual(p.load(), "feed-invalid-static-kept")
            f = feed_with(); f["events"].append(dict(f["events"][0])); p = Page(n).start(f); self.assertEqual(p.load(), "feed-invalid-static-kept")             # duplicate key
    def test_16_empty_but_valid_feed_is_authoritative_and_every_month_says_something_honest(self):
        p = Page("annual-2027").start(feed_with(drop=[e["key"] for e in BASE["events"]]), now="2027-02-01T12:00:00Z")
        msgs = p.js("return D.root.querySelectorAll('li[data-ev-empty] strong').map(function(e){return e.textContent;})")
        self.assertEqual(len(msgs), 8); self.assertEqual(msgs.count("No further listed events this month"), 2); self.assertEqual(msgs.count("Dates awaiting announcement"), 6)      # January is over and February has begun; March onward are not announced
        self.assertEqual(p.js("return D.root.querySelectorAll('li[data-ev-key]').length"), 0)
    def test_17_timeout_keeps_static_and_a_late_feed_is_ignored(self):
        p = Page("month-2027-03"); p.ctx.eval("var RES; var D2=D;"); p.start(None, fetch="function(){return new Promise(function(r){RES=r;})}"); p.ctx.eval("TIMERS[0]();"); self.assertEqual(p.load(), "timeout-static-kept")
        p.ctx.eval("RES({ok:true,json:function(){return Promise.resolve(%s)}});" % json.dumps(feed_with([new_event("/events/late|2027-03-30", "Late arrival", "2027-03-30")]))); p.settle(); self.assertNotIn("Late arrival", p.titles()); self.assertEqual(p.load(), "timeout-static-kept")
    def test_18_duplicate_initialisation_does_not_duplicate_listings(self):
        p = Page("annual-2027").start(BASE); p.ctx.eval("run(D,{url:'https://feed.example/x',fetch:okFetch(FEED),now:%d});" % p.now); p.settle(); self.assertEqual(p.after(), p.before); self.assertEqual(p.js("return INTERVALS.length"), 1)
        e = new_event("/events/new-thing|2027-03-10", "Harbour quiz night", "2027-03-10"); p = Page("month-2027-03").start(feed_with([e])); p.ctx.eval("run(D,{url:'https://feed.example/x',fetch:okFetch(FEED),now:%d});" % p.now); p.settle(); self.assertEqual(p.titles().count("Harbour quiz night"), 1)
    def test_19_hostile_text_is_only_ever_text(self):
        e = new_event("/events/x|2027-03-10", "<img src=x onerror=alert(1)>", "2027-03-10", venue="<b>Hall</b>"); e["summary"] = "<script>alert(1)</script>"; p = Page("month-2027-03").start(feed_with([e]))
        self.assertIn("<img src=x onerror=alert(1)>", p.titles()); self.assertEqual(p.js("return D.root.querySelectorAll('script').length"), 1); self.assertNotIn("<script>alert", re.sub(r"&lt;script&gt;", "", p.after()))
    def test_20_surfaces_keep_curated_year_only_items_off_the_month_pages(self):
        e = new_event("curated|abc", "Lyme Folk Weekend", "2027-08-27", "2027-08-30", surfaces=["year"], url="https://www.lymefolk.com/"); e["origin"] = "curated"; e["link_kind"] = "organiser"; e["meta"] = "Lyme Regis \u00b7 Check the organiser"
        self.assertTrue(any("Lyme Folk Weekend" in t for t in Page("annual-2027").start(feed_with([e])).titles())); self.assertFalse(any("Lyme Folk" in t for t in Page("month-2027-08").start(feed_with([e])).titles()))
        self.assertIn("Event details from the official organiser", Page("annual-2027").start(feed_with([e])).js("return D.root.querySelector('[data-ev-key=\"curated|abc\"]').textContent"))
    def test_21_loader_source_hygiene(self):
        src = open(os.path.join(ROOT, "events_loader.js")).read()
        for bad in ("innerHTML", "outerHTML", "document.write", "eval(", "localStorage", "sessionStorage", "document.cookie", "XMLHttpRequest", "gtag", "fbq", "insertAdjacentHTML"): self.assertNotIn(bad, src, bad)
        self.assertEqual(sorted(set(re.findall(r"https://[a-zA-Z0-9.\-/]+", src))), ["https://lovelymeregis.co.uk/events", "https://stayatno12.co.uk/lyme-regis-events-2027"]); self.assertIn('var FEED_URL = "";', src)
    def test_22_every_page_gets_its_own_scope_and_one_loader(self):
        for n in ALL:
            html, _ = B.build_block(n, TPL[n], BASE, BUILD_NOW, "https://tim-1nexus.github.io/no12-marine-programme/events/approved.json"); kind, month, *_ = B.PAGES[n]
            self.assertEqual(html.count("<script>"), 1); self.assertIn('var FEED_URL = "https://tim-1nexus.github.io/no12-marine-programme/events/approved.json";', html)
            self.assertIn('var SCOPE = {kind: "year", year: 2027, rootId: "no12-events-content"};' if kind == "year" else 'var SCOPE = {kind: "month", year: 2027, month: %d, rootId: "jm-events"};' % month, html); self.assertEqual(html.count("<noscript>"), 1)
    def test_23_dated_statements_outside_the_listings_are_flagged_not_rewritten(self):
        rep = B.build_block("month-2027-02", TPL["month-2027-02"], BASE, BUILD_NOW, "")[1]["statements"]; self.assertTrue(any("Listings checked 11 December 2026" in s for s in rep)); self.assertTrue(any("Beauty and the Beast" in s and "17\u201320 February" in s for s in rep)); self.assertTrue(any("FOUR REASONS" in s or "Four reasons" in s or "three Sunday" in s for s in rep))
        html = B.build_block("month-2027-02", TPL["month-2027-02"], BASE, BUILD_NOW, "")[0]; self.assertIn("Listings checked 11 December 2026", html)
    def test_24_builder_refuses_when_anchors_are_missing(self):
        with self.assertRaises(ValueError): B.build_block("month-2027-02", TPL["month-2027-02"].replace('<p class="ev-note">', '<p class="x">'), BASE, BUILD_NOW, "")
        with self.assertRaises(ValueError): B.build_block("annual-2027", TPL["annual-2027"].replace("Multi-day events may have different sessions and opening times.", ""), BASE, BUILD_NOW, "")
    # ---- existing cards follow the feed-managed fields (regression tests for review finding 1)
    def edit_for(self):
        bl = next(e for e in BASE["events"] if "Blessing of the Boats" in e["title"]); ea = next(e for e in BASE["events"] if "Easter Bonnet" in e["title"])
        cut = P.cutoff({"start_date": "2027-05-02", "end_date": "2027-05-03", "end_time": None}).isoformat()
        return bl, ea, {bl["key"]: {"title": "Blessing of the Boats and Harbour Walk", "venue": "Harbour Beach", "end_date": "2027-05-03", "cutoff": cut, "url": "https://lovelymeregis.co.uk/events/blessing_new"},
                        ea["key"]: {"start_time": "14:30", "venue": "Broad Street Gardens", "title": "Lyme Regis Easter Bonnet Parade 2027"}}, cut
    def q(self, p, key, sel): return p.js("var c=D.root.querySelector('[data-ev-key=\"%s\"]'); return c?c.querySelector('%s').textContent:null" % (key, sel))
    def test_25_annual_existing_cards_follow_title_venue_time_dates_link_and_expiry(self):
        bl, ea, edit, cut = self.edit_for(); p = Page("annual-2027").start(feed_with(edit=edit))
        li = p.js("return ser(D.root.querySelector('[data-ev-key=\"%s\"]'))" % bl["key"].replace('"', '')); self.assertIn("<strong>Blessing of the Boats and Harbour Walk</strong>", li); self.assertIn("2\u20133 May", li); self.assertIn('datetime="2027-05-02"', li)
        self.assertIn("Harbour Beach", li); self.assertIn('href="https://lovelymeregis.co.uk/events/blessing_new"', li); self.assertIn('data-ev-cutoff="%s"' % cut, li); self.assertNotIn("RNLI", li)
        li2 = p.js("return ser(D.root.querySelector('[data-ev-key=\"%s\"]'))" % ea["key"]); self.assertIn("Broad Street Gardens \u00b7 14:30", li2); self.assertIn("Lyme Regis Easter Bonnet Parade 2027", li2)
        self.assertEqual(p.js("return skel(D.root.querySelector('[data-ev-key=\"%s\"]'))" % bl["key"]), Page("annual-2027").js("return skel(D.root.querySelector('[data-ev-key=\"%s\"]'))" % bl["key"]))            # same markup, only text changed
    def test_26_monthly_existing_cards_follow_feed_fields_but_keep_curated_description(self):
        bl, ea, edit, cut = self.edit_for(); desc = "return D.root.querySelector('[data-ev-key=\"%s\"]').querySelectorAll('p').filter(function(p){return !p.getAttribute('class')&&!p.querySelector('strong')})[0].textContent"
        pm = Page("month-2027-05"); before = pm.js(desc % bl["key"]); sk = pm.js("return skel(D.root.querySelector('[data-ev-key=\"%s\"]'))" % bl["key"]); edit[bl["key"]]["summary"] = "Feed summary that must NOT replace curated text."; pm.start(feed_with(edit=edit))
        self.assertEqual(self.q(pm, bl["key"], "h3"), "Blessing of the Boats and Harbour Walk"); self.assertEqual(self.q(pm, bl["key"], "p.ev-date"), "Sunday 2\u2013Monday 3 May"); self.assertEqual(self.q(pm, bl["key"], ".jm-number"), "02\u201303"); self.assertEqual(self.q(pm, bl["key"], "p strong"), "Harbour Beach")
        card = pm.js("return ser(D.root.querySelector('[data-ev-key=\"%s\"]'))" % bl["key"]); self.assertIn('href="https://lovelymeregis.co.uk/events/blessing_new"', card); self.assertIn('data-ev-cutoff="%s"' % cut, card)
        self.assertEqual(pm.js(desc % bl["key"]), before); self.assertNotIn("Feed summary", card); self.assertEqual(pm.js("return skel(D.root.querySelector('[data-ev-key=\"%s\"]'))" % bl["key"]), sk)
        m3 = Page("month-2027-03").start(feed_with(edit=edit)); self.assertEqual(self.q(m3, ea["key"], "p.ev-date"), "Sunday 28 March \u00b7 2.30pm"); self.assertEqual(self.q(m3, ea["key"], "h3"), "Lyme Regis Easter Bonnet Parade 2027"); self.assertEqual(self.q(m3, ea["key"], "p strong"), "Broad Street Gardens")
    def test_27_a_changed_end_date_moves_the_expiry_for_existing_cards(self):
        bl, ea, edit, cut = self.edit_for(); late = "2027-05-03T10:00:00Z"                      # after the old cutoff (midnight 3 May), before the new one (midnight 4 May)
        for n in ("annual-2027", "month-2027-05"):
            p = Page(n).start(feed_with(edit=edit), now="2027-05-02T12:00:00Z"); self.assertIn("Harbour", p.js("return D.root.querySelector('[data-ev-key=\"%s\"]').textContent" % bl["key"]))
            p = Page(n).start(feed_with(edit=edit), now=late); self.assertTrue(any("Blessing of the Boats and Harbour Walk" in x for x in p.titles()), n)
            p = Page(n).start(feed_with(edit=edit), now="2027-05-04T00:00:01+01:00"); self.assertFalse(any("Harbour Walk" in x or x == "Blessing of the Boats" for x in p.titles()), n)
    def test_28_a_removed_status_disappears_from_existing_cards_on_both_page_types(self):
        ea = next(e for e in BASE["events"] if "Easter Bonnet" in e["title"])
        for n in ("annual-2027", "month-2027-03"):
            p = Page(n).start(feed_with(edit={ea["key"]: {"status": "cancelled"}})); self.assertEqual(p.js("return D.root.querySelectorAll('[data-ev-status]').length"), 1)
            p.ctx.eval("D.getElementById('%s').setAttribute('data-ev-ready','false'); FEED2=%s;" % ("no12-events-content" if n.startswith("annual") else "jm-events", json.dumps(BASE))); p.ctx.eval("run(D,{url:'https://feed.example/x',fetch:okFetch(FEED2),now:%d});" % p.now); p.settle()
            self.assertEqual(p.js("return D.root.querySelectorAll('[data-ev-status]').length"), 0, n); self.assertEqual(p.after(), Page(n).start(BASE).after(), n)           # back to exactly the unchanged rendering
    def test_29_only_cards_the_script_created_follow_the_feed_description(self):
        e = new_event("/events/new-thing|2027-03-10", "Harbour quiz night", "2027-03-10", venue="Cobb Arms"); p = Page("month-2027-03").start(feed_with([e])); k = e["key"]
        self.assertEqual(p.js("return D.root.querySelector('[data-ev-key=\"%s\"] p[data-ev-summary]').getAttribute('data-ev-summary')" % k), "feed")
        e2 = dict(e, summary="Updated factual sentence from the feed."); p.ctx.eval("D.getElementById('jm-events').setAttribute('data-ev-ready','false'); FEED3=%s;" % json.dumps(feed_with([e2]))); p.ctx.eval("run(D,{url:'https://feed.example/x',fetch:okFetch(FEED3),now:%d});" % p.now); p.settle()
        self.assertEqual(p.js("return D.root.querySelector('[data-ev-key=\"%s\"] p[data-ev-summary]').textContent" % k), "Updated factual sentence from the feed."); self.assertEqual(p.js("return D.root.querySelectorAll('p[data-ev-summary]').length"), 1)
        self.assertEqual(Page("month-2027-03").js("return D.root.querySelectorAll('p[data-ev-summary]').length"), 0)                     # no static (curated) paragraph carries the marker
if __name__ == "__main__": unittest.main(verbosity=2)


