import contextlib
import datetime as dt
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import pipeline as P
import run as R
from test_pipeline import Fake, post, page, NOW, fixture

class DeploymentTests(unittest.TestCase):
    def test_400_day_window_and_december_2027(self):
        inside=NOW.date()+dt.timedelta(days=400)
        outside=NOW.date()+dt.timedelta(days=401)
        dates=[dt.date(2027,12,20),inside,outside]
        posts=[post(i,d.isoformat()+'T19:00:00',title='Future '+str(i)) for i,d in enumerate(dates)]
        pages={p['link']:page('Future '+str(i),dates[i].strftime('%A %d %B %Y')) for i,p in enumerate(posts)}
        records,_=P.collect(NOW,Fake(posts,pages))
        self.assertEqual(P.WINDOW_DAYS,400)
        self.assertEqual({r['start_date'] for r in records},{dates[0].isoformat(),inside.isoformat()})

    def test_id_rejects_shell_and_path_inputs(self):
        for value in ['../secret','$(date)','a;echo','20261214T070000-abcdef/..','']:
            with self.assertRaises(ValueError): R.safe_id(value)
        self.assertEqual(R.safe_id('20261214T070000-abcdef'),'20261214T070000-abcdef')

    def test_failed_collection_preserves_approved_feed(self):
        with tempfile.TemporaryDirectory() as temp:
            store=P.Store(temp); posts,pages=fixture()
            out=P.cmd_propose(store,NOW,Fake(posts,pages))
            P.cmd_approve(store,NOW,out['proposal_id'])
            before=Path(store.p('published','approved.json')).read_bytes()
            class Failed:
                def get(self,url): raise OSError('controlled network failure')
            result=P.cmd_propose(store,NOW,Failed())
            self.assertEqual(result['status'],'failed')
            self.assertEqual(Path(store.p('published','approved.json')).read_bytes(),before)

    def test_approval_and_rollback_exact_json(self):
        with tempfile.TemporaryDirectory() as temp:
            store=P.Store(temp); posts,pages=fixture()
            out=P.cmd_propose(store,NOW,Fake(posts,pages))
            first=P.cmd_approve(store,NOW,out['proposal_id'])['version']
            before=Path(store.p('published','approved.json')).read_bytes()
            posts[0]['title']['rendered']='Changed show'
            pages[posts[0]['link']]=page('Changed show','Friday 18 December 2026')
            out=P.cmd_propose(store,NOW,Fake(posts,pages))
            self.assertEqual(out['status'],'pending_review')
            self.assertEqual(Path(store.p('published','approved.json')).read_bytes(),before)
            P.cmd_approve(store,NOW,out['proposal_id'])
            self.assertNotEqual(Path(store.p('published','approved.json')).read_bytes(),before)
            self.assertEqual(P.cmd_rollback(store,NOW,first)['status'],'exact_rollback')
            self.assertEqual(Path(store.p('published','approved.json')).read_bytes(),before)

    def test_unchanged_run_does_not_create_review(self):
        with tempfile.TemporaryDirectory() as temp:
            old=os.getcwd();os.chdir(temp)
            try:
                with patch.object(P.Store,'current_id',return_value='existing'),patch.object(P,'cmd_propose',return_value={'status':'no_changes'}),patch.object(R,'save_state') as save,patch.object(R,'issue') as issue,patch.dict(os.environ,{'OPERATION':'collect'}),contextlib.redirect_stdout(io.StringIO()):
                    R.main();save.assert_called_once();issue.assert_not_called()
            finally:os.chdir(old)

    def test_publish_stages_only_approved_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            old=os.getcwd();os.chdir(temp)
            try:
                store=P.Store('state');posts,pages=fixture()
                out=P.cmd_propose(store,NOW,Fake(posts,pages));P.cmd_approve(store,NOW,out['proposal_id'])
                with contextlib.redirect_stdout(io.StringIO()):R.stage(store)
                self.assertEqual(Path('site/approved.json').read_bytes(),Path('state/published/approved.json').read_bytes())
                self.assertFalse(Path('site/proposals').exists())
                Path('state/published/approved.json').write_text('corrupt')
                with self.assertRaises(RuntimeError):R.stage(store)
            finally:os.chdir(old)
