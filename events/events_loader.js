/* No12 town events loader (progressive enhancement of the EXISTING event listings).
   One script, two page types. Per page, only the SCOPE line below differs:
     annual hub : var SCOPE = {kind:"year", year:2027, rootId:"no12-events-content"};
     month page : var SCOPE = {kind:"month", year:2027, month:1, rootId:"jm-events"};
   The page ships a complete static listing. With JavaScript this script (1) removes occurrences whose end has passed,
   (2) when an approved feed is configured and valid, reconciles the listing with it, reusing the existing cards
   (new events are drawn with the same markup and classes), and (3) repeats every 5 minutes while the page is open.
   Any failure leaves the static listing in place. Text is only ever set as text; links must be https. No cookies, storage or analytics. */
(function (g) {
  var FEED_URL = "";                                        // Set to the approved HTTPS feed address after deployment. Empty = static listing + expiry only.
  var SCOPE = {kind: "year", year: 2027, rootId: "no12-events-content"};
  var FEED_NAME = "no12-lyme-events", TIMEOUT_MS = 8000, TICK_MS = 300000;
  var MONTHS = ["January","February","March","April","May","June","July","August","September","October","November","December"];
  var DAYS = ["Sunday","Monday","Tuesday","Wednesday","Thursday","Friday","Saturday"];
  var STATUS = {cancelled: "Cancelled - please check the event listing", postponed: "Postponed - please check the event listing for new dates", sold_out: "Sold out, according to the event listing"};
  var HUB = "https://stayatno12.co.uk/lyme-regis-events-2027", SOURCE_PAGE = "https://lovelymeregis.co.uk/events";

  function https(u) { return typeof u === "string" && /^https:\/\/[a-z0-9.\-]+(?::\d+)?(?:[\/?#]|$)/i.test(u) && u.length < 600; }
  function srcHost(u) { return https(u) && /^https:\/\/(www\.)?lovelymeregis\.co\.uk(?:[\/?#]|$)/i.test(u); }
  function isStr(x, n) { return typeof x === "string" && x.length > 0 && x.length <= n; }
  function okDate(s) { if (!/^\d{4}-\d\d-\d\d$/.test(s || "")) return false; var p = s.split("-"), d = new Date(Date.UTC(+p[0], +p[1] - 1, +p[2])); return d.getUTCMonth() === +p[1] - 1 && d.getUTCDate() === +p[2]; }
  function validate(feed) {
    if (!feed || feed.schema !== 1 || feed.feed !== FEED_NAME || !Array.isArray(feed.events) || feed.events.length > 2000) return null;
    var seen = {};
    for (var i = 0; i < feed.events.length; i++) {
      var e = feed.events[i];
      if (!e || !isStr(e.id, 60) || !isStr(e.key, 300) || !isStr(e.title, 300) || !https(e.url) || !isStr(e.summary, 700)) return null;
      if (e.origin === "source" && !srcHost(e.url)) return null;
      if (e.link_kind !== "source" && e.link_kind !== "organiser") return null;
      if (!okDate(e.start_date) || !okDate(e.end_date) || e.end_date < e.start_date || isNaN(Date.parse(e.cutoff))) return null;
      if (!(e.start_time == null || /^([01]\d|2[0-3]):[0-5]\d$/.test(e.start_time)) || !(e.end_time == null || /^([01]\d|2[0-3]):[0-5]\d$/.test(e.end_time))) return null;
      if (e.status != null && !STATUS[e.status]) return null;
      if (e.surfaces != null && (!Array.isArray(e.surfaces) || e.surfaces.some(function (x) { return x !== "year" && x !== "month"; }))) return null;
      if (!(e.venue == null || isStr(e.venue, 200)) || !(e.meta == null || isStr(e.meta, 300)) || !(e.organiser_url == null || https(e.organiser_url))) return null;
      if (seen[e.key]) return null; seen[e.key] = 1;
    }
    return feed.events;
  }

  function surfaceOk(e, s) { return !e.surfaces || e.surfaces.indexOf(s) >= 0; }
  function parts(s) { var p = s.split("-"); return {y: +p[0], m: +p[1], d: +p[2]}; }
  function pad(n) { return n < 10 ? "0" + n : "" + n; }
  function dow(s) { var p = parts(s); return DAYS[new Date(Date.UTC(p.y, p.m - 1, p.d)).getUTCDay()]; }
  function lastDay(y, m) { return new Date(Date.UTC(y, m, 0)).getUTCDate(); }
  function monthBounds(y, m) { return [y + "-" + pad(m) + "-01", y + "-" + pad(m) + "-" + pad(lastDay(y, m))]; }
  function overlap(e, first, last) { return e.start_date <= last && e.end_date >= first; }
  function timeWord(t) { var h = +t.slice(0, 2), m = +t.slice(3); if (h === 12 && m === 0) return "12 noon"; if (h === 0 && m === 0) return "midnight"; return ((h % 12) || 12) + (m ? "." + pad(m) : "") + (h < 12 ? "am" : "pm"); }
  function rangeText(e) {
    var s = parts(e.start_date), f = parts(e.end_date);
    if (e.start_date === e.end_date) return s.d + " " + MONTHS[s.m - 1];
    if (s.y === f.y && s.m === f.m) return s.d + "\u2013" + f.d + " " + MONTHS[s.m - 1];
    return s.d + " " + MONTHS[s.m - 1] + (s.y === f.y ? "" : " " + s.y) + "\u2013" + f.d + " " + MONTHS[f.m - 1] + (s.y === f.y ? "" : " " + f.y);
  }
  function londonToday(env) {
    if (env.today) return env.today();
    try { return new Intl.DateTimeFormat("en-CA", {timeZone: "Europe/London", year: "numeric", month: "2-digit", day: "2-digit"}).format(new Date(env.now())); } catch (x) { return new Date(env.now()).toISOString().slice(0, 10); }
  }

  function init(env) {
    var doc = env.document, root = doc.getElementById(SCOPE.rootId);
    if (!root || root.getAttribute("data-ev-ready") === "true") return; root.setAttribute("data-ev-ready", "true");
    var st = {events: null};
    function el(tag, cls, text) { var n = doc.createElement(tag); if (cls) n.setAttribute("class", cls); if (text != null) n.textContent = text; return n; }
    function link(href, text) { var a = el("a", null, text); a.setAttribute("href", href); return a; }
    function liveNow() { return env.now(); }
    // Feed-managed fields on EXISTING cards are kept in step with the approved feed: title, dates, times, venue, link, status and the
    // expiry attributes. The curated editorial paragraph on an existing card is never touched. A paragraph this script created itself
    // is marked data-ev-summary="feed" and is the only description that follows the feed. Markup, classes and motion are unchanged.
    function setText(n, t) { if (n && n.textContent !== t) n.textContent = t; }
    function setAttr(n, k, v) { if (n && n.getAttribute(k) !== v) n.setAttribute(k, v); }
    // Each card carries a stamp of the feed values it was last reconciled with (data-ev-t title, -v venue and note, -w dates and time, -u link).
    // A field is rewritten only when the feed value differs from its stamp, so curated wording on an unchanged field stays exactly as written.
    function sigV(e) { return (e.venue || "") + "|" + (e.meta || ""); }
    function sigW(e) { return e.start_date + "|" + e.end_date + "|" + (e.start_time || ""); }
    function sigU(e) { return e.url + "|" + e.link_kind; }
    function stamp(n, e) { n.setAttribute("data-ev-t", e.title); n.setAttribute("data-ev-v", sigV(e)); n.setAttribute("data-ev-w", sigW(e)); n.setAttribute("data-ev-u", sigU(e)); }
    function changed(n, k, v) { if (n.getAttribute(k) === v) return false; n.setAttribute(k, v); return true; }
    function syncLink(a, e) { if (!a) return; setAttr(a, "href", e.url); setText(a, e.link_kind === "organiser" ? "Event details from the official organiser \u2192" : "Event details on Love Lyme Regis \u2192"); }
    function keep(e) { return Date.parse(e.cutoff) > liveNow(); }

    // ---------- annual hub ----------
    function liFor(e) {
      var li = el("li"); li.setAttribute("data-ev-key", e.key); li.setAttribute("data-ev-cutoff", e.cutoff); stamp(li, e);
      var d = el("div", "ev-date"), t = el("time", null, rangeText(e)); t.setAttribute("datetime", e.start_date); d.appendChild(t); li.appendChild(d);
      var b = el("div"); b.appendChild(el("strong", null, e.title));
      var meta = e.meta || [e.venue, e.start_time ? e.start_time : "Check listing for times"].filter(Boolean).join(" \u00b7 ");
      b.appendChild(el("p", "ev-meta", meta));
      if (e.status) { var s = el("p", "ev-meta", STATUS[e.status]); s.setAttribute("data-ev-status", e.status); b.appendChild(s); }
      b.appendChild(link(e.url, e.link_kind === "organiser" ? "Event details from the official organiser \u2192" : "Event details on Love Lyme Regis \u2192")); li.appendChild(b); return li;
    }
    function metaText(e) { return e.meta || [e.venue, e.start_time ? e.start_time : "Check listing for times"].filter(Boolean).join(" \u00b7 "); }
    function syncLi(li, e) {
      setAttr(li, "data-ev-cutoff", e.cutoff);
      if (changed(li, "data-ev-t", e.title)) setText(li.querySelector("strong"), e.title);
      var cv = changed(li, "data-ev-v", sigV(e)), cw = changed(li, "data-ev-w", sigW(e));
      if (cw) { var t = li.querySelector("time"); setText(t, rangeText(e)); setAttr(t, "datetime", e.start_date); }
      if (cv || cw) setText(li.querySelectorAll("p.ev-meta").filter(function (p) { return !p.getAttribute("data-ev-status"); })[0], metaText(e));
      if (changed(li, "data-ev-u", sigU(e))) syncLink(li.querySelector("a"), e);
      syncStatusLi(li, e);
    }
    function syncStatusLi(li, e) {
      var cur = li.querySelector("p[data-ev-status]"); if ((cur ? cur.getAttribute("data-ev-status") : null) === (e.status || null)) return;
      if (cur) cur.parentNode.removeChild(cur);
      if (e.status) { var s = el("p", "ev-meta", STATUS[e.status]); s.setAttribute("data-ev-status", e.status); var a = li.querySelector("a"); a.parentNode.insertBefore(s, a); }
    }
    function emptyMessage(y, m, today) {
      var first = monthBounds(y, m)[0];
      return first > today ? ["Dates awaiting announcement", MONTHS[m - 1] + " " + y + " listings have not been announced yet. Please check back soon, or see the latest town listings."] : ["No further listed events this month", "Everything listed for " + MONTHS[m - 1] + " has now finished."];
    }
    function renderList(ul, items, key, y, m, today, fallbackExpire) {
      var existing = {}, order = [], i;
      var kids = ul.children.slice ? ul.children.slice() : Array.prototype.slice.call(ul.children);
      kids.forEach(function (li) { if (li.getAttribute("data-ev-empty")) { ul.removeChild(li); return; } var k = li.getAttribute("data-ev-key"); if (k) existing[k] = li; });
      if (items) {
        var want = {}; items.forEach(function (e) { want[e.key] = 1; });
        kids.forEach(function (li) { var k = li.getAttribute("data-ev-key"); if (k && !want[k] && li.parentNode === ul) ul.removeChild(li); });
        items.forEach(function (e) { var li = existing[e.key] || liFor(e); if (existing[e.key]) syncLi(li, e); order.push(li); });
        order.forEach(function (li) { ul.appendChild(li); });          // appendChild moves existing nodes: order follows the feed, markup is untouched
      } else {                                                          // no usable feed: only expire cards that carry a cutoff
        kids.forEach(function (li) { var c = li.getAttribute("data-ev-cutoff"); if (c && Date.parse(c) <= liveNow() && li.parentNode === ul) ul.removeChild(li); });
      }
      if (!ul.children.length && m) {
        var msg = emptyMessage(y, m, today), li = el("li"); li.setAttribute("data-ev-empty", "true"); li.appendChild(el("div", "ev-date"));
        var b = el("div"); b.appendChild(el("strong", null, msg[0])); b.appendChild(el("p", "ev-meta", msg[1])); b.appendChild(link(SOURCE_PAGE, "Check the latest town listings \u2192")); li.appendChild(b); ul.appendChild(li);
      }
    }
    function renderYear(today) {
      var y = SCOPE.year, evs = st.events ? st.events.filter(keep).filter(function (e) { return surfaceOk(e, "year"); }) : null;
      root.querySelectorAll("section.ev-month").forEach(function (sec) {
        var id = sec.getAttribute("id") || "", mm = /^ev-(\d{1,2})$/.exec(id); if (!mm) return;
        var ul = sec.querySelector("ul.ev-list"); if (!ul) return; var m = +mm[1], b = monthBounds(y, m);
        renderList(ul, evs && evs.filter(function (e) { return overlap(e, b[0], b[1]); }), null, y, m, today);
      });
      var anchor = doc.getElementById("ev-12"); var tail = anchor && anchor.nextElementSibling;       // the existing "September to December" holding section
      if (tail && evs) {
        var host = tail.querySelectorAll("div")[1], ul = host && host.querySelector("ul.ev-list"), items = evs.filter(function (e) { return overlap(e, y + "-09-01", y + "-12-31"); });
        if (host && items.length) { if (!ul) { ul = el("ul", "ev-list"); host.insertBefore(ul, host.firstChild); } renderList(ul, items, null, y, 0, today); }
        else if (ul) ul.parentNode.removeChild(ul);
      }
    }

    // ---------- month page ----------
    function numberText(e, b) {
      var s = e.start_date < b[0] ? b[0] : e.start_date, f = e.end_date > b[1] ? b[1] : e.end_date;
      return s === f ? pad(parts(s).d) : pad(parts(s).d) + "\u2013" + pad(parts(f).d);
    }
    function dateLine(e, b) {
      var s = parts(e.start_date), f = parts(e.end_date), t = e.start_time ? " \u00b7 " + timeWord(e.start_time) : "";
      if (e.start_date === e.end_date) return dow(e.start_date) + " " + s.d + " " + MONTHS[s.m - 1] + t;
      if (e.start_date < b[0]) { var endD = parts(e.end_date > b[1] ? b[1] : e.end_date).d, bm = parts(b[0]).m; return "Continues " + (endD === 1 ? "1" : "1\u2013" + endD) + " " + MONTHS[bm - 1] + " \u00b7 begins " + s.d + " " + MONTHS[s.m - 1]; }
      if (s.m === f.m && s.y === f.y) return dow(e.start_date) + " " + s.d + "\u2013" + dow(e.end_date) + " " + f.d + " " + MONTHS[s.m - 1];
      return dow(e.start_date) + " " + s.d + " " + MONTHS[s.m - 1] + "\u2013" + dow(e.end_date) + " " + f.d + " " + MONTHS[f.m - 1];
    }
    function cardFor(e, b) {
      var a = el("article", "jm-event ev-reveal"); a.setAttribute("data-ev-key", e.key); a.setAttribute("data-ev-cutoff", e.cutoff); a.setAttribute("data-ev-start", e.start_date); stamp(a, e);
      var l = el("div"), n = el("div", "jm-number", numberText(e, b)); l.appendChild(n); l.appendChild(el("p", "ev-kicker", (MONTHS[SCOPE.month - 1] + " " + SCOPE.year).toUpperCase())); a.appendChild(l);
      var r = el("div"); r.appendChild(el("p", "ev-date", dateLine(e, b))); r.appendChild(el("h3", null, e.title));
      if (e.venue) { var p = el("p"); p.appendChild(el("strong", null, e.venue)); r.appendChild(p); }
      var sm = el("p", null, e.summary); sm.setAttribute("data-ev-summary", "feed"); r.appendChild(sm);
      if (e.status) { var s = el("p", "ev-small", STATUS[e.status]); s.setAttribute("data-ev-status", e.status); r.appendChild(s); }
      r.appendChild(el("p", "ev-small", "Please check the organiser or the event listing for current times, tickets and access before you travel."));
      r.appendChild(link(e.url, e.link_kind === "organiser" ? "Event details from the official organiser \u2192" : "Event details on Love Lyme Regis \u2192")); a.appendChild(r); return a;
    }
    function syncCard(card, e, b) {
      setAttr(card, "data-ev-cutoff", e.cutoff); setAttr(card, "data-ev-start", e.start_date);
      if (changed(card, "data-ev-t", e.title)) setText(card.querySelector("h3"), e.title);
      if (changed(card, "data-ev-w", sigW(e))) { setText(card.querySelector(".jm-number"), numberText(e, b)); setText(card.querySelector("p.ev-date"), dateLine(e, b)); }
      if (changed(card, "data-ev-v", sigV(e)) && e.venue) setText(card.querySelector("p strong"), e.venue);
      var sm = card.querySelector("p[data-ev-summary]"); if (sm) setText(sm, e.summary);          // curated paragraphs carry no marker and are left alone
      if (changed(card, "data-ev-u", sigU(e))) syncLink(card.querySelector("a"), e);
      syncStatusCard(card, e);
    }
    function syncStatusCard(card, e) {
      var cur = card.querySelector("p[data-ev-status]"); if ((cur ? cur.getAttribute("data-ev-status") : null) === (e.status || null)) return;
      if (cur) cur.parentNode.removeChild(cur);
      if (e.status) { var s = el("p", "ev-small", STATUS[e.status]); s.setAttribute("data-ev-status", e.status); var a = card.querySelector("a"); a.parentNode.insertBefore(s, a); }
    }
    function renderMonth(today) {
      var wrap = root.querySelector(".ev-wrap") || root, anchor = wrap.querySelector("p.ev-note"), b = monthBounds(SCOPE.year, SCOPE.month);
      var cards = wrap.querySelectorAll("article.jm-event"), existing = {}, unkeyed = [];
      cards.forEach(function (c) { var k = c.getAttribute("data-ev-key"); if (k) existing[k] = c; else unkeyed.push(c); });
      var old = wrap.querySelector("p[data-ev-empty]"); if (old) old.parentNode.removeChild(old);
      var evs = st.events ? st.events.filter(keep).filter(function (e) { return surfaceOk(e, "month") && overlap(e, b[0], b[1]); }) : null;
      if (evs) {
        var want = {}; evs.forEach(function (e) { want[e.key] = 1; });
        cards.forEach(function (c) { var k = c.getAttribute("data-ev-key"); if (k && !want[k]) c.parentNode.removeChild(c); });
        evs.forEach(function (e) { var c = existing[e.key] || cardFor(e, b); if (existing[e.key]) syncCard(c, e, b); wrap.insertBefore(c, anchor || null); });
        unkeyed.forEach(function (c) { var ct = c.getAttribute("data-ev-cutoff"); if (ct && Date.parse(ct) <= liveNow()) c.parentNode.removeChild(c); else wrap.insertBefore(c, anchor || null); });
      } else {
        cards.forEach(function (c) { var ct = c.getAttribute("data-ev-cutoff"); if (ct && Date.parse(ct) <= liveNow()) c.parentNode.removeChild(c); });
      }
      if (!wrap.querySelectorAll("article.jm-event").length) {
        var msg = emptyMessage(SCOPE.year, SCOPE.month, today), p = el("p"); p.setAttribute("data-ev-empty", "true");
        p.appendChild(el("strong", null, msg[0] + ". ")); p.appendChild(doc.createTextNode(msg[1] + " ")); p.appendChild(link(HUB, "See all " + SCOPE.year + " events \u2192"));
        wrap.insertBefore(p, anchor || null);
      }
    }
    function render() { try { var today = londonToday(env); if (SCOPE.kind === "year") renderYear(today); else renderMonth(today); root.setAttribute("data-ev-load", st.events ? "feed" : (root.getAttribute("data-ev-load") || "static")); } catch (x) { root.setAttribute("data-ev-load", "render-failed-static-kept"); } }

    render();
    if (env.setInterval) env.setInterval(render, TICK_MS);
    var f = env.fetch, url = env.feedUrl;
    if (!f || !url || !/^https:\/\//i.test(url)) return;
    var done = false, timer = env.setTimeout(function () { if (!done) { done = true; root.setAttribute("data-ev-load", "timeout-static-kept"); } }, TIMEOUT_MS);
    f(url, {credentials: "omit", cache: "no-cache"}).then(function (r) { if (!r.ok) throw new Error("http"); return r.json(); }).then(function (feed) {
      if (done) return; done = true; env.clearTimeout(timer);
      var evs = validate(feed); if (!evs) { root.setAttribute("data-ev-load", "feed-invalid-static-kept"); return; }
      st.events = evs; render();
    }).catch(function () { if (!done) { done = true; env.clearTimeout(timer); } if (root.getAttribute("data-ev-load") !== "timeout-static-kept") root.setAttribute("data-ev-load", "feed-failed-static-kept"); });
  }
  if (g.__NO12_EV_TEST__) { g.__ev = {init: init, validate: validate}; }
  else if (g.document) {
    var go = function () { init({document: g.document, feedUrl: FEED_URL, fetch: g.fetch ? g.fetch.bind(g) : null, now: function () { return Date.now(); }, setTimeout: g.setTimeout.bind(g), clearTimeout: g.clearTimeout.bind(g), setInterval: g.setInterval.bind(g)}); };
    if (g.document.readyState === "loading") g.document.addEventListener("DOMContentLoaded", go); else go();
  }
})(typeof window !== "undefined" ? window : this);


