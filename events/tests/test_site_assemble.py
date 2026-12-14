import difflib, json, os, shutil, sys, tempfile, types, unittest, hashlib
from pathlib import Path
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
import site_assemble as S

MARINE_FEED = json.dumps({"schema": 2, "version": "m1", "productions": [{"id": "g", "title": "Marine show"}]}, indent=1).encode()
EVENTS_FEED = json.dumps({"schema": 1, "feed": "no12-lyme-events", "version": "e1", "events": []}, indent=1).encode()
ORIGINAL_RUN = open(os.path.join(HERE, "fixtures", "marine_run_original.py"), encoding="utf-8").read()
PATCH_LINE = "    sys.path.insert(0,'events'); import site_assemble\n    site_assemble.add_events(site)   # raises, so nothing is published, if an established town events feed cannot be included\n"
ANCHOR = "    summary('Approved version for deployment: `'+vid+'`')\n"

def patched_run():
    assert ORIGINAL_RUN.count(ANCHOR) == 1
    return ORIGINAL_RUN.replace(ANCHOR, PATCH_LINE + ANCHOR, 1)

def mk_state(root, feed, vid="v1"):
    root = Path(root); (root / "versions" / vid).mkdir(parents=True); (root / "published").mkdir(parents=True)
    (root / "versions" / vid / "approved.json").write_bytes(feed); (root / "published" / "approved.json").write_bytes(feed); (root / "current.json").write_text(json.dumps({"version": vid}))

class T(unittest.TestCase):
    def setUp(self): self.d = tempfile.mkdtemp(); self.cwd = os.getcwd(); os.chdir(self.d)
    def tearDown(self): os.chdir(self.cwd); shutil.rmtree(self.d, ignore_errors=True)
    def test_01_both_feeds_are_published_together_byte_identical(self):
        mk_state("state", MARINE_FEED); mk_state("events/state", EVENTS_FEED); info = S.assemble("site")
        self.assertEqual(Path("site/approved.json").read_bytes(), MARINE_FEED); self.assertEqual(Path("site/events/approved.json").read_bytes(), EVENTS_FEED); self.assertTrue(info["events"]); self.assertTrue(Path("site/.nojekyll").exists())
        self.assertEqual(json.loads(Path("site/approved.json").read_bytes())["schema"], 2)                          # the Marine schema is untouched
    def test_02_before_the_first_events_approval_the_site_is_marine_only(self):
        mk_state("state", MARINE_FEED); info = S.assemble("site"); self.assertFalse(info["events"]); self.assertFalse(Path("site/events").exists()); self.assertEqual(Path("site/approved.json").read_bytes(), MARINE_FEED)
    def test_03_an_events_deployment_fails_closed_without_a_consistent_marine_feed(self):
        mk_state("events/state", EVENTS_FEED)
        with self.assertRaises(RuntimeError): S.assemble("site")                                                    # no Marine feed at all
        mk_state("state", MARINE_FEED); Path("state/published/approved.json").write_bytes(b'{"schema": 2, "tampered": true}')
        with self.assertRaises(RuntimeError): S.assemble("site")                                                    # published differs from approved version
        Path("state/published/approved.json").write_bytes(MARINE_FEED); Path("state/versions/v1/approved.json").write_bytes(json.dumps({"schema": 1}).encode()); Path("state/published/approved.json").write_bytes(json.dumps({"schema": 1}).encode())
        with self.assertRaises(RuntimeError): S.assemble("site")                                                    # wrong Marine schema
    def test_04_a_bad_events_feed_blocks_an_events_deployment_but_never_overwrites_marine(self):
        mk_state("state", MARINE_FEED); mk_state("events/state", EVENTS_FEED); Path("events/state/published/approved.json").write_bytes(b"{}")
        with self.assertRaises(RuntimeError): S.assemble("site")
        mk_state("events2", json.dumps({"schema": 2, "feed": "no12-lyme-events"}).encode())
        with self.assertRaises(RuntimeError): S.assemble("site", events_state="events2")
        self.assertFalse(Path("site/approved.json").exists() and Path("site/approved.json").read_bytes() != MARINE_FEED)
    def test_05_the_events_feed_is_never_written_to_the_marine_address(self):
        mk_state("state", MARINE_FEED); mk_state("events/state", EVENTS_FEED); S.assemble("site"); self.assertNotEqual(Path("site/approved.json").read_bytes(), EVENTS_FEED)
    def test_06_marine_patch_is_a_pure_insertion(self):
        new = patched_run(); diff = [l for l in difflib.unified_diff(ORIGINAL_RUN.splitlines(), new.splitlines(), lineterm="", n=0) if not l.startswith(("---", "+++", "@@"))]
        self.assertTrue(all(l.startswith("+") for l in diff), diff); self.assertEqual(len(diff), 2); self.assertNotIn("except", new.split("site_assemble.add_events")[1].split("\n")[0]); compile(new, "run.py", "exec")
    def run_stage(self, events_ok=True):
        pipeline = types.ModuleType("pipeline"); sys.modules["pipeline"] = pipeline
        ns = {"__name__": "marine_run"}; exec(compile(patched_run(), "run.py", "exec"), ns)
        class St:
            def current_id(s): return "v1"
            def p(s, *a): return os.path.join("state", *a)
        ns["stage"](St()); return ns
    def test_07_patched_marine_deployment_carries_both_feeds_and_leaves_marine_bytes_alone(self):
        mk_state("state", MARINE_FEED); mk_state("events/state", EVENTS_FEED); 
        self.run_stage(); self.assertEqual(Path("site/approved.json").read_bytes(), MARINE_FEED); self.assertEqual(Path("site/events/approved.json").read_bytes(), EVENTS_FEED); self.assertIn("Marine Theatre", Path("site/index.html").read_text())
    def test_08_marine_deployment_during_initial_setup_may_omit_the_events_feed(self):
        mk_state("state", MARINE_FEED); self.run_stage(); self.assertEqual(Path("site/approved.json").read_bytes(), MARINE_FEED); self.assertFalse(Path("site/events").exists())      # events never approved yet
    def test_08b_marine_deployment_stops_when_an_established_events_feed_cannot_be_included(self):
        def broken(setup):
            for d in ("state", "events", "site"): shutil.rmtree(d, ignore_errors=True)
            mk_state("state", MARINE_FEED); mk_state("events/state", EVENTS_FEED); setup()
            with self.assertRaises(RuntimeError): self.run_stage()
        broken(lambda: Path("events/state/published/approved.json").write_bytes(b"corrupt"))                      # published differs from its approved version
        broken(lambda: Path("events/state/published/approved.json").unlink())                                       # published file missing
        broken(lambda: Path("events/state/current.json").unlink())                                                  # versions exist but no current pointer
        def both_corrupt(): Path("events/state/published/approved.json").write_bytes(b"corrupt"); Path("events/state/versions/v1/approved.json").write_bytes(b"corrupt")
        broken(both_corrupt)                                                                                         # consistent but not valid JSON
        def wrong_schema():
            bad = json.dumps({"schema": 9, "feed": "no12-lyme-events"}).encode(); Path("events/state/published/approved.json").write_bytes(bad); Path("events/state/versions/v1/approved.json").write_bytes(bad)
        broken(wrong_schema)
        def only_versions(): shutil.rmtree("events/state/published"); Path("events/state/current.json").unlink()
        broken(only_versions)                                                                                        # any approved version means established
        self.assertFalse(Path("site/events").exists())                                                              # nothing from the failed attempts was added
    def test_08c_the_established_check_and_the_initial_setup_check(self):
        self.assertFalse(S.events_established("nothing-here")); mk_state("events/state", EVENTS_FEED); self.assertTrue(S.events_established("events/state"))
        mk_state("state", MARINE_FEED); self.assertTrue(S.assemble("site")["events"])
    def test_09_unpatched_marine_behaviour_is_unchanged_when_events_do_not_exist(self):
        mk_state("state", MARINE_FEED); self.run_stage(); self.assertEqual(sorted(p.name for p in Path("site").iterdir()), [".nojekyll", "approved.json", "index.html"])
if __name__ == "__main__": unittest.main(verbosity=2)


