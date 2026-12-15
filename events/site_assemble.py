"""Assembles the ONE GitHub Pages artifact from both approved feeds.

Pages deployments replace the whole site, so every deployment (Marine or events) must carry both feeds.
  site/approved.json          <- Marine Theatre feed, byte-identical copy of state/published/approved.json (schema 2, untouched)
  site/events/approved.json   <- town events feed, byte-identical copy of events-state/published/approved.json (schema 1)
Fails closed: it refuses to build a site whose Marine feed is missing or differs from the Marine version recorded as current.
"""
import json, os, shutil
from pathlib import Path

INDEX = ('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="robots" content="noindex"><title>No.12 approved feeds</title>'
         '<p>Approved listings for <a href="https://stayatno12.co.uk/marine-theatre-lyme-regis">Marine Theatre</a> and '
         '<a href="https://stayatno12.co.uk/lyme-regis-events-2027">town events</a> at Stay at No.12.</p></html>')

def _current_bytes(state, name="approved.json"):
    cur = Path(state) / "current.json"
    if not cur.exists(): return None
    vid = json.loads(cur.read_text())["version"]
    f = Path(state) / "versions" / vid / name
    return f.read_bytes() if f.exists() else None

def marine_feed_bytes(marine_state="state"):
    pub = Path(marine_state) / "published" / "approved.json"
    if not pub.exists(): raise RuntimeError("Marine feed missing: refusing to deploy a site without it")
    b = pub.read_bytes(); cur = _current_bytes(marine_state)
    if cur is None or cur != b: raise RuntimeError("Marine published feed differs from its approved version: refusing to deploy")
    if json.loads(b).get("schema") != 2: raise RuntimeError("Marine feed schema is not 2: refusing to deploy")
    return b

def events_established(events_state="events/state"):
    """True once the town feed has ever been approved (any trace of an approved version). From then on it must never be dropped."""
    st = Path(events_state)
    return (st / "current.json").exists() or (st / "published" / "approved.json").exists() or any(st.glob("versions/*/approved.json"))

def events_feed_bytes(events_state="events/state"):
    """Returns the approved events feed bytes. Returns None ONLY during initial setup (nothing ever approved).
    Once the feed is established, anything that stops it being included safely raises, so the deployment stops before publication."""
    if not events_established(events_state): return None
    pub = Path(events_state) / "published" / "approved.json"
    if not pub.exists(): raise RuntimeError("Town events feed is established but its published file is missing: refusing to deploy")
    b = pub.read_bytes(); cur = _current_bytes(events_state)
    if cur is None or cur != b: raise RuntimeError("Town events published feed differs from its approved version: refusing to deploy")
    try: d = json.loads(b)
    except ValueError: raise RuntimeError("Town events feed is not valid JSON: refusing to deploy")
    if d.get("schema") != 1 or d.get("feed") != "no12-lyme-events": raise RuntimeError("Town events feed has an unexpected schema: refusing to deploy")
    return b

def add_events(site="site", events_state="events/state"):
    """For the MARINE deployment: add the approved events feed to a site the Marine runner has already staged. Never touches the Marine files or index.
    Raises (so the deployment stops before anything is published) if an established events feed cannot be included. Absent only during initial setup."""
    events = events_feed_bytes(events_state)
    if events is None: return False
    d = Path(site) / "events"; d.mkdir(parents=True, exist_ok=True); (d / "approved.json").write_bytes(events); return True

def electric_palace_established(state="electric-palace/state"):
    """Once any Electric Palace version exists, it must be included in all later Pages deployments."""
    st = Path(state)
    current = st / "current.json"
    if current.exists():
        try: version = json.loads(current.read_text()).get("version")
        except Exception: return True
        if version: return True
    return (st / "published" / "approved.json").exists() or any(st.glob("versions/*/approved.json"))

def electric_palace_feed_bytes(state="electric-palace/state"):
    if not electric_palace_established(state): return None
    pub = Path(state) / "published" / "approved.json"
    if not pub.exists(): raise RuntimeError("Electric Palace feed is established but its published file is missing: refusing to deploy")
    b = pub.read_bytes(); cur = _current_bytes(state)
    if cur is None or cur != b: raise RuntimeError("Electric Palace published feed differs from its approved version: refusing to deploy")
    try: d = json.loads(b)
    except ValueError: raise RuntimeError("Electric Palace feed is not valid JSON: refusing to deploy")
    if d.get("schema") != 1 or d.get("feed") != "no12-electric-palace": raise RuntimeError("Electric Palace feed has an unexpected schema: refusing to deploy")
    return b

def add_electric_palace(site="site", state="electric-palace/state"):
    """Add the approved Electric Palace feed without changing existing feeds or the index."""
    electric = electric_palace_feed_bytes(state)
    if electric is None: return False
    d = Path(site) / "electric-palace"; d.mkdir(parents=True, exist_ok=True); (d / "approved.json").write_bytes(electric); return True

def assemble(site="site", marine_state="state", events_state="events/state", electric_state="electric-palace/state"):
    marine = marine_feed_bytes(marine_state); events = events_feed_bytes(events_state); electric = electric_palace_feed_bytes(electric_state)
    s = Path(site)
    if s.exists(): shutil.rmtree(s)
    s.mkdir(parents=True); (s / "approved.json").write_bytes(marine)
    if events is not None: (s / "events").mkdir(); (s / "events" / "approved.json").write_bytes(events)
    if electric is not None: (s / "electric-palace").mkdir(); (s / "electric-palace" / "approved.json").write_bytes(electric)
    (s / ".nojekyll").write_text(""); (s / "index.html").write_text(INDEX)
    return {"marine_sha": __import__("hashlib").sha256(marine).hexdigest(), "events": events is not None, "electric_palace": electric is not None}

if __name__ == "__main__":
    print(json.dumps(assemble()))


