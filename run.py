"""GitHub orchestration. Only approved versions are staged for Pages."""
import datetime as dt
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import urllib.request
import pipeline as P

STATE = Path('state')
REVIEWER = 'tim-1nexus'

def api(method, path, data=None):
    repo = os.environ['GITHUB_REPOSITORY']
    if repo != 'tim-1nexus/no12-marine-programme':
        raise RuntimeError('Unexpected repository')
    req = urllib.request.Request('https://api.github.com/repos/' + repo + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={'Authorization': 'Bearer ' + os.environ['GH_TOKEN'],
                 'Accept': 'application/vnd.github+json', 'User-Agent': 'no12-programme',
                 'Content-Type': 'application/json', 'X-GitHub-Api-Version': '2022-11-28'}, method=method)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r) if r.status != 204 else None

def save_state(message):
    subprocess.run(['git','config','user.name','github-actions[bot]'], check=True)
    subprocess.run(['git','config','user.email','41898282+github-actions[bot]@users.noreply.github.com'], check=True)
    subprocess.run(['git','add','state'], check=True)
    if subprocess.run(['git','diff','--cached','--quiet']).returncode:
        subprocess.run(['git','commit','-m',message], check=True)
        subprocess.run(['git','push','origin','HEAD:main'], check=True)

def issue(title, body):
    existing = next((i for i in api('GET','/issues?state=open&per_page=100') if i['title']==title and 'pull_request' not in i),None)
    payload = {'title':title,'body':body[:60000]}
    if existing:
        return api('PATCH','/issues/'+str(existing['number']),payload)
    return api('POST','/issues',{**payload,'assignees':[REVIEWER]})

def summary(text):
    print(text)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as f: f.write(text+'\n')

def safe_id(value):
    if not re.fullmatch(r'\d{8}T\d{6}-[a-f0-9]{6}', value or ''):
        raise ValueError('Use the exact proposal/version ID from the report')
    return value

def stage(store):
    vid=store.current_id()
    if not vid: raise RuntimeError('No approved version')
    version=Path(store.p('versions',vid))
    feed=(version/'approved.json').read_bytes()
    # Rollback and deployment use the immutable approved file, never a proposal.
    if (Path(store.p('published','approved.json')).read_bytes()!=feed):
        raise RuntimeError('Published feed differs from approved version')
    site=Path('site'); site.mkdir(exist_ok=True)
    (site/'approved.json').write_bytes(feed)
    (site/'.nojekyll').write_text('')
    (site/'index.html').write_text('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="robots" content="noindex"><title>No.12 approved programme feed</title><p>Approved Marine Theatre listings for <a href="https://stayatno12.co.uk/marine-theatre-lyme-regis">Stay at No.12</a>.</p></html>')
    sys.path.insert(0,str(Path(__file__).resolve().parent/'events')); import site_assemble
    site_assemble.add_events(site)   # raises, so nothing is published, if an established town events feed cannot be included
    site_assemble.add_electric_palace(site)  # same fail-closed guard for the separate venue feed
    summary('Approved version for deployment: `'+vid+'`')

def main():
    action=os.environ.get('OPERATION','collect')
    now=dt.datetime.now(P.LON); store=P.Store(str(STATE))
    if action=='collect':
        if not store.current_id(): raise RuntimeError('Run bootstrap first')
        result=P.cmd_propose(store,now,P.Source())
        save_state('Collect Marine Theatre programme '+now.date().isoformat())
        if result['status']=='failed':
            issue('Marine programme — collection failed', 'The last approved feed is unchanged. Inspect the Actions run:\n'+run_url()+'\n\n'+json.dumps(result,indent=2))
            raise RuntimeError('Collection failed; approved feed unchanged')
        if result['status']=='pending_review':
            report=Path(result['report']).read_text()
            body=('@tim-1nexus Changes need your review. Read the report below. To publish, open **Actions → Marine programme → Run workflow**, select **approve**, and enter proposal ID `'+result['proposal_id']+'`. The publishing job then requires your environment approval.\n\n'+report)
            item=issue('Marine programme — review required',body)
            summary('Review required: '+item['html_url'])
        else: summary('Collection verified: no changes. Nothing published and no review notification created.')
        return
    if action=='bootstrap':
        if store.current_id(): raise RuntimeError('Already initialised; use redeploy')
        seed=json.loads(Path('seed-feed.json').read_text())
        records=json.loads(Path('seed-records.json').read_text())
        # The seed is exactly the programme already reviewed and installed on GHL.
        origin=dt.datetime.fromisoformat(seed['generated_at'])
        actual=P.public_feed(records,seed['source_checked_at'],origin)['productions']
        if actual!=seed['productions']: raise RuntimeError('Seed records do not match the approved GHL snapshot')
        html=P.render_html(records,seed['source_checked_at'],origin)
        vid,_=store.write_version('approved-live-snapshot',records,html,now,{'source_checked_at':seed['source_checked_at'],'shown_ids':[r['id'] for r in records]},P.render_block(html,P.load_loader()))
        store.set_current(vid,now,'Bootstrap from already-approved live GHL programme')
        P.atomic_write(store.p('last_success.json'),P.jdump({'at':seed['source_checked_at'],'result':'bootstrap'}))
    elif action=='approve':
        result=P.cmd_approve(store,now,safe_id(os.environ.get('ITEM_ID','')))
        if result['status']!='approved_local_version': raise RuntimeError(json.dumps(result))
    elif action=='rollback':
        result=P.cmd_rollback(store,now,safe_id(os.environ.get('ITEM_ID','')))
        if result['status']!='exact_rollback': raise RuntimeError(json.dumps(result))
    elif action!='redeploy': raise ValueError('Unknown operation')
    save_state('Prepare approved programme deployment: '+action)
    stage(store)

def run_url():
    return 'https://github.com/'+os.environ['GITHUB_REPOSITORY']+'/actions/runs/'+os.environ['GITHUB_RUN_ID']

if __name__=='__main__': main()
