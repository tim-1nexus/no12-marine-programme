"""Review-gated deployment runner for the separate Electric Palace feed."""
import json, os, re, subprocess, time, urllib.request
from pathlib import Path
import ep_pipeline as P

STATE = Path("electric-palace/state")
REVIEWER = "tim-1nexus"
REPO = "tim-1nexus/no12-marine-programme"
TITLE_REVIEW = "Electric Palace programme - review required"
TITLE_FAIL = "Electric Palace programme - collection failed"


def api(method, path, data=None):
    repo = os.environ.get("GITHUB_REPOSITORY")
    if repo != REPO: raise RuntimeError("unexpected repository context")
    req = urllib.request.Request("https://api.github.com/repos/" + repo + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Authorization":"Bearer " + os.environ["GH_TOKEN"], "Accept":"application/vnd.github+json",
                 "User-Agent":"no12-electric-palace", "Content-Type":"application/json",
                 "X-GitHub-Api-Version":"2022-11-28"}, method=method)
    with urllib.request.urlopen(req, timeout=30) as r: return json.load(r) if r.status != 204 else None


def save_state(message):
    subprocess.run(["git","config","user.name","github-actions[bot]"],check=True)
    subprocess.run(["git","config","user.email","41898282+github-actions[bot]@users.noreply.github.com"],check=True)
    subprocess.run(["git","add","electric-palace/state"],check=True)
    if subprocess.run(["git","diff","--cached","--quiet"]).returncode:
        subprocess.run(["git","commit","-m",message],check=True)
        for attempt in range(4):
            subprocess.run(["git","pull","--rebase","origin","main"],check=True)
            if subprocess.run(["git","push","origin","HEAD:main"]).returncode == 0: return
            time.sleep(5*(attempt+1))
        raise RuntimeError("could not save the Electric Palace state")


def issue(title, body):
    existing = next((i for i in api("GET","/issues?state=open&per_page=100")
                     if i["title"] == title and "pull_request" not in i),None)
    payload = {"title":title,"body":body[:60000]}
    return api("PATCH","/issues/"+str(existing["number"]),payload) if existing else api("POST","/issues",{**payload,"assignees":[REVIEWER]})


def safe_id(value):
    if not re.fullmatch(r"\d{8}T\d{6}-[a-f0-9]{6}", value or ""):
        raise ValueError("use the exact proposal or version ID from the run report")
    return value


def summary(text):
    print(text)
    target=os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with open(target,"a",encoding="utf-8") as f: f.write(text+"\n")


def main():
    action=os.environ.get("OPERATION","collect")
    now=__import__("datetime").datetime.now(P.LON)
    store=P.Store(str(STATE))
    if action == "collect":
        overrides_file = STATE / "date-overrides.json"
        overrides = json.loads(overrides_file.read_text()) if overrides_file.exists() else {}
        result=P.cmd_propose(store,now,P.Source(),overrides)
        save_state("Collect Electric Palace programme "+now.date().isoformat())
        if result["status"] == "failed":
            issue(TITLE_FAIL,"Collection or validation failed. The last approved feed remains unchanged.\n\n"+json.dumps(result,indent=2))
            raise RuntimeError("collection failed; approved feed unchanged")
        if result["status"] == "pending_review":
            report=Path(result["report"]).read_text()
            body=("@"+REVIEWER+" Electric Palace changes need review. Check all events and links against the official pages. "
                  "To publish, manually run **Electric Palace programme**, select **approve**, and enter proposal ID `"+result["proposal_id"]+"`. "
                  "The publication job also requires the protected deployment review.\n\n"+report)
            item=issue(TITLE_REVIEW,body); summary("Review required: "+item["html_url"])
        else: summary("Collection verified: no changes; no review request or publication created.")
        return
    if action == "approve":
        result=store.approve(safe_id(os.environ.get("ITEM_ID","")),now)
    elif action == "rollback":
        result=store.rollback(safe_id(os.environ.get("ITEM_ID","")),now)
    elif action != "redeploy": raise ValueError("unknown operation")
    save_state("Prepare approved Electric Palace deployment: "+action)
    sys_path=str(Path(__file__).resolve().parent.parent / "events")
    import sys
    if sys_path not in sys.path: sys.path.insert(0,sys_path)
    import site_assemble
    info=site_assemble.assemble("site","state","events/state",str(STATE))
    summary("Approved feeds assembled: "+json.dumps(info,sort_keys=True))


if __name__ == "__main__": main()
