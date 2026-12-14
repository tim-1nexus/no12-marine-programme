
/* No12 Marine Theatre programme loader (progressive enhancement).
   The page ships the complete programme as static HTML plus the same data as JSON (#no12-marine-snapshot).
   With JavaScript this script adds month filters, grouped production cards, "Show more" and expiry removal.
   If a hosted feed address is set below, it is fetched and swapped in; any failure keeps the working snapshot.
   Data only: no cookies, no analytics, no storage, no third-party calls other than the one optional feed. */
(function (g) {
  var FEED_URL = ""; // Leave empty until the approved HTTPS feed exists. Empty means: never fetch.
  var PAGE = 6, TIMEOUT_MS = 8000;
  var MONTHS = ["January","February","March","April","May","June","July","August","September","October","November","December"];
  var DAYS = ["Sunday","Monday","Tuesday","Wednesday","Thursday","Friday","Saturday"];
  var STATUS = { sold_out: "Sold out / fully booked, according to the Marine Theatre", cancelled: "Cancelled", postponed: "Postponed - see the Marine Theatre for new dates" };
  var LABELS = { "Theatre tickets": 1, "Booking / reservation details": 1 };

  function hostOk(u, kind) {
    var m = /^https:\/\/([a-z0-9.-]+)(?::443)?(?:[\/?#]|$)/i.exec(String(u || ""));
    if (!m) return false;
    var h = m[1].toLowerCase();
    if (kind === "event") return h === "www.marinetheatre.com" || h === "marinetheatre.com";
    return h === "www.ticketsource.co.uk" || h === "ticketsource.co.uk" || h === "www.ticketsource.com" || h === "ticketsource.com";
  }
  function isStr(x, n) { return typeof x === "string" && x.length > 0 && x.length <= (n || 400); }
  function validate(feed) {
    if (!feed || feed.schema !== 2 || !Array.isArray(feed.productions) || feed.productions.length > 500) return null;
    var total = 0;
    for (var i = 0; i < feed.productions.length; i++) {
      var p = feed.productions[i];
      if (!p || !isStr(p.id, 60) || !isStr(p.title, 300) || !isStr(p.summary, 600) || !(p.category === null || p.category === undefined || isStr(p.category, 200)) || !Array.isArray(p.performances) || !p.performances.length || p.performances.length > 400) return null;
      for (var j = 0; j < p.performances.length; j++) {
        var e = p.performances[j]; total++;
        if (!e || !isStr(e.id, 60) || !hostOk(e.url, "event") || !/^\d{4}-\d\d-\d\d$/.test(e.date || "") || !(e.time === null || e.time === undefined || /^\d\d:\d\d$/.test(e.time)) || isNaN(Date.parse(e.cutoff))) return null;
        if (!(e.doors === null || e.doors === undefined || isStr(e.doors, 40))) return null;
        if (e.status !== null && e.status !== undefined && !STATUS[e.status]) return null;
        if (e.booking_url) { if (e.status || !hostOk(e.booking_url, "ticket") || !LABELS[e.booking_label]) return null; }
      }
      if (total > 4000) return null;
    }
    return feed.productions;
  }
  function pkey(e) { return e.date + (e.time || "99:99") + e.id; }
  function upcoming(prods, nowMs) {
    var out = [];
    prods.forEach(function (p) {
      var ps = p.performances.filter(function (e) { return Date.parse(e.cutoff) >= nowMs; }).sort(function (a, b) { return pkey(a) < pkey(b) ? -1 : 1; });
      if (ps.length) out.push({ p: p, perfs: ps });
    });
    return out;
  }
  function monthsOf(up) {
    var seen = {}; up.forEach(function (c) { c.perfs.forEach(function (e) { seen[e.date.slice(0, 7)] = 1; }); });
    return Object.keys(seen).sort();
  }
  function monthLabel(k) { return MONTHS[+k.slice(5) - 1] + " " + k.slice(0, 4); }
  function select(up, month) {
    var out = [];
    up.forEach(function (c) {
      var ps = month === "all" ? c.perfs : c.perfs.filter(function (e) { return e.date.slice(0, 7) === month; });
      if (ps.length) out.push({ p: c.p, perfs: ps });
    });
    return out.sort(function (a, b) { return pkey(a.perfs[0]) < pkey(b.perfs[0]) ? -1 : 1; });
  }
  function fmtDate(iso) { var q = iso.split("-"), d = new Date(Date.UTC(+q[0], +q[1] - 1, +q[2])); return DAYS[d.getUTCDay()] + " " + (+q[2]) + " " + MONTHS[+q[1] - 1] + " " + q[0]; }
  function fmtTime(t) { if (!t) return "Time to be announced"; var h = +t.slice(0, 2), m = +t.slice(3); return "Starts " + ((h % 12) || 12) + (m ? ":" + (m < 10 ? "0" : "") + m : "") + (h < 12 ? "am" : "pm"); }
  function fmtChecked(iso) {
    var d = new Date(iso); if (isNaN(d)) return null;
    try { return new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "Europe/London" }).format(d); } catch (x) { return d.getUTCDate() + " " + MONTHS[d.getUTCMonth()] + " " + d.getUTCFullYear(); }
  }

  function init(env) {
    var doc = env.document;
    var root = doc.getElementById("no12-marine-listings"); if (!root) return;
    if (root.getAttribute("data-no12-loader-ready") === "true") return; root.setAttribute("data-no12-loader-ready", "true");
    var host = root.querySelector(".no12-marine-app"), meta = root.querySelector(".no12-marine-meta");
    var state = { data: null, month: "all", shown: PAGE };
    function now() { return env.now ? env.now() : Date.now(); }
    function el(tag, cls, text) { var n = doc.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; }
    function a(cls, href, text, sr) { var n = el("a", cls, text); n.setAttribute("href", href); n.setAttribute("rel", "noopener"); if (sr) n.appendChild(el("span", "no12-marine-sr", sr)); return n; }

    function card(c) {
      var li = el("li", "no12-marine-card"); li.setAttribute("data-no12-group", c.p.id);
      var h = el("h3", "no12-marine-event-title", c.p.title); h.setAttribute("tabindex", "-1"); li.appendChild(h);
      if (c.p.category) li.appendChild(el("p", "no12-marine-cat", c.p.category));
      li.appendChild(el("p", "no12-marine-summary", c.p.summary));
      var ul = el("ul", "no12-marine-dates");
      c.perfs.forEach(function (e) {
        var row = el("li", "no12-marine-date"); row.setAttribute("data-no12-cutoff", e.cutoff);
        var ds = fmtDate(e.date), who = " for " + c.p.title + ", " + ds;
        var when = el("p", "no12-marine-when"); var t = el("time", null, ds); t.setAttribute("datetime", e.date); when.appendChild(t);
        when.appendChild(doc.createTextNode(" \u00b7 " + fmtTime(e.time) + (e.doors && e.time ? " \u00b7 Doors/bar " + e.doors : ""))); row.appendChild(when);
        if (e.status) { var b = el("p", "no12-marine-badge"); b.appendChild(el("span", "no12-marine-status", STATUS[e.status])); row.appendChild(b); }
        var act = el("p", "no12-marine-actions");
        act.appendChild(a("no12-marine-btn no12-marine-btn-alt", e.url, e.status ? "Official event information" : "Event details", who));
        if (!e.status && e.booking_url) act.appendChild(a("no12-marine-btn", e.booking_url, e.booking_label, who + " (bought from the Marine Theatre; not included in a Stay at No.12 booking)"));
        row.appendChild(act); ul.appendChild(row);
      });
      li.appendChild(ul); return li;
    }

    function render(focus) {
      var nowMs = now(), up = upcoming(state.data, nowMs), ms = monthsOf(up), note = null;
      if (state.month !== "all" && ms.indexOf(state.month) < 0) { state.month = "all"; note = "That month no longer has listings, so all upcoming performances are shown."; }
      var cards = select(up, state.month), shown = Math.min(state.shown, cards.length);
      var frag = [];
      if (ms.length) {
        var bar = el("div", "no12-marine-filters"); bar.setAttribute("role", "group"); bar.setAttribute("aria-label", "Filter the programme by month");
        [["all", "All upcoming"]].concat(ms.map(function (k) { return [k, monthLabel(k)]; })).forEach(function (f) {
          var b = el("button", "no12-marine-filter", f[1]); b.setAttribute("type", "button"); b.setAttribute("data-month", f[0]); b.setAttribute("aria-pressed", state.month === f[0] ? "true" : "false");
          b.addEventListener("click", function () { state.month = f[0]; state.shown = PAGE; render({ month: f[0] }); }); bar.appendChild(b);
        });
        frag.push(bar);
      }
      var cnt = el("p", "no12-marine-count", cards.length ? "Showing " + shown + " of " + cards.length + (cards.length === 1 ? " production" : " productions") + (state.month === "all" ? "" : " in " + monthLabel(state.month)) : "");
      cnt.setAttribute("role", "status"); cnt.setAttribute("aria-live", "polite"); frag.push(cnt);
      if (note) frag.push(el("p", "no12-marine-refresh-note", note));
      if (cards.length) {
        var ul = el("ul", "no12-marine-list"); cards.slice(0, shown).forEach(function (c) { ul.appendChild(card(c)); }); frag.push(ul);
        if (shown < cards.length) {
          var w = el("p", "no12-marine-more-wrap"), m = el("button", "no12-marine-more", "Show more"); m.setAttribute("type", "button");
          m.addEventListener("click", function () { var prev = state.shown; state.shown = prev + PAGE; render({ card: prev }); }); w.appendChild(m); frag.push(w);
        }
      } else {
        var em = el("p", "no12-marine-empty", "No upcoming performances match this view. "); em.appendChild(a(null, "https://www.marinetheatre.com/", "See the official Marine Theatre programme")); frag.push(em);
      }
      while (host.firstChild) host.removeChild(host.firstChild);
      frag.forEach(function (n) { host.appendChild(n); });
      if (focus && focus.month) { var bs = host.querySelectorAll("button"); for (var i = 0; i < bs.length; i++) if (bs[i].getAttribute("data-month") === focus.month) { bs[i].focus(); break; } }
      if (focus && focus.card != null) { var hs = host.querySelectorAll("h3"); if (hs[focus.card]) hs[focus.card].focus(); }
    }

    // 1. snapshot embedded in the page (same schema as the hosted feed)
    if (!host) { root.setAttribute("data-no12-load", "no-container-static-kept"); return; }
    var snap = doc.getElementById("no12-marine-snapshot"), parsed = null;
    try { parsed = validate(JSON.parse(snap.textContent)); } catch (x) { parsed = null; }
    if (!parsed) { root.setAttribute("data-no12-load", "snapshot-invalid-static-kept"); return; }
    state.data = parsed;
    try { render(null); root.setAttribute("data-no12-load", "snapshot"); } catch (x) { root.setAttribute("data-no12-load", "render-failed-static-kept"); return; }
    // 2. optional hosted feed
    var fetchFn = env.fetch, url = env.feedUrl;
    if (!fetchFn || !url || !/^https:\/\//i.test(url)) return;
    var done = false, timer = env.setTimeout(function () { if (!done) { done = true; root.setAttribute("data-no12-load", "timeout-snapshot-kept"); } }, TIMEOUT_MS);
    fetchFn(url, { credentials: "omit", cache: "no-cache" }).then(function (r) { if (!r.ok) throw new Error("http"); return r.json(); }).then(function (feed) {
      if (done) return; done = true; env.clearTimeout(timer);
      var prods = validate(feed); if (!prods) { root.setAttribute("data-no12-load", "feed-invalid-snapshot-kept"); return; }
      state.data = prods;                        // keep state.month and state.shown: render() falls back to "All upcoming" if that month is gone
      try { render(null); } catch (x) { state.data = parsed; root.setAttribute("data-no12-load", "render-failed-snapshot-kept"); try { render(null); } catch (y) {} return; }
      var ck = fmtChecked(feed.source_checked_at); if (meta && ck) meta.textContent = "Programme last checked: " + ck;
      root.setAttribute("data-no12-load", "feed");
    }).catch(function () { if (!done) { done = true; env.clearTimeout(timer); } if (root.getAttribute("data-no12-load") !== "timeout-snapshot-kept") root.setAttribute("data-no12-load", "feed-failed-snapshot-kept"); });
  }
  if (g.__NO12_TEST__) { g.__no12 = { init: init, validate: validate, upcoming: upcoming, select: select, monthsOf: monthsOf }; }
  else if (g.document) {
    var go = function () { init({ document: g.document, feedUrl: FEED_URL, fetch: g.fetch ? g.fetch.bind(g) : null, setTimeout: g.setTimeout.bind(g), clearTimeout: g.clearTimeout.bind(g) }); };
    if (g.document.readyState === "loading") g.document.addEventListener("DOMContentLoaded", go); else go();
  }
})(typeof window !== "undefined" ? window : this);
