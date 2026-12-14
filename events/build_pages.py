"""Regenerate the paste-ready blocks from the page templates and an approved feed.
   python events/build_pages.py --feed events/state/published/approved.json --feed-url https://.../events/approved.json --out events/out
The templates are the live blocks exactly as installed; run it again whenever you want a fresher static fallback snapshot."""
import argparse, datetime as dt, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import events_pipeline as P, events_blocks as B

def main():
    ap = argparse.ArgumentParser(); here = os.path.dirname(os.path.abspath(__file__))
    ap.add_argument("--feed", default=os.path.join(here, "state", "published", "approved.json")); ap.add_argument("--feed-url", default=""); ap.add_argument("--out", default=os.path.join(here, "out")); ap.add_argument("--templates", default=os.path.join(here, "templates"))
    a = ap.parse_args(); feed = json.load(open(a.feed)); now = dt.datetime.now(P.LON); os.makedirs(a.out, exist_ok=True)
    B.LOADER_FILE = os.path.join(here, "events_loader.js"); manifest = {"feed_version": feed.get("version"), "source_checked_at": feed.get("source_checked_at"), "built_at": now.isoformat(), "pages": {}}
    for name in B.PAGES:
        tpl = open(os.path.join(a.templates, name + ".html"), encoding="utf-8").read(); html, rep = B.build_block(name, tpl, feed, now, a.feed_url)
        open(os.path.join(a.out, name + ".txt"), "w", encoding="utf-8").write(html); manifest["pages"][name] = {"path": rep["path"], "matched_cards": len(rep["matched"]), "unmatched_static": rep["unmatched_static"], "feed_events_not_on_page": rep["not_on_page"], "field_differences": rep["field_diffs"], "statements_to_review": rep["statements"], "bytes": len(html.encode())}
    json.dump(manifest, open(os.path.join(a.out, "manifest.json"), "w"), indent=1, ensure_ascii=False); print(json.dumps({k: v for k, v in manifest.items() if k != "pages"}))
if __name__ == "__main__": main()


