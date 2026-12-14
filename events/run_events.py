"""GitHub orchestration for the town events feed. Mirrors the Marine runner; only approved versions are ever staged for Pages."""
import datetime as dt, json, os, re, subprocess, sys, time, urllib.request
from pathlib import Path
import events_pipeline as P
import site_assemble

STATE = Path("events/state"); REVIEWER = "tim-1nexus"; REPO = "tim-1nexus/no12-marine-programme"
TITLE_REVIEW = "Town events - review required"; TITLE_FAIL = "Town events - collection failed"

def api(method, path, data=None):
    repo = os.environ["GITHUB_REPOSITORY"]
    if repo != REPO: raise RuntimeError("Unexpected repository")
    req = urllib.request.Request("https://api.github.com/repos/" + repo + path, data=json.dumps(data).encode() if data is not None else None,
        headers={"Authorization": "Bearer " + os.environ["GH_TOKEN"], "Accept": "application/vnd.github+json", "User-Agent": "no12-events", "Content-Type": "application/json", "X-GitHub-Api-Version": "2022-11-28"}, method=method)
    with urllib.request.urlopen(req, timeout=30) as r: return json.load(r) if r.status != 204 else None

def sh(*a, check=True): return subprocess.run(list(a), check=check)
def save_state(message):
    """Commit events/state only. Marine and events share main, so rebase and retry instead of failing on a concurrent push."""
    sh("git", "config", "user.name", "github-actions[bot]"); sh("git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    sh("git", "add", "events/state")
    if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode:
        sh("git", "commit", "-m", message)
        for attempt in range(4):
            sh("git", "pull", "--rebase", "origin", "main")
            if subprocess.run(["git", "push", "origin", "HEAD:main"]).returncode == 0: return
            time.sleep(5 * (attempt + 1))
        raise RuntimeError("could not push events/state after 4 attempts")

def issue(title, body):
    existing = next((i for i in api("GET", "/issues?state=open&per_page=100") if i["title"] == title and "pull_request" not in i), None)
    payload = {"title": title, "body": body[:60000]}
    return api("PATCH", "/issues/" + str(existing["number"]), payload) if existing else api("POST", "/issues", {**payload, "assignees": [REVIEWER]})

def summary(text):
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f: f.write(text + "\n")

def safe_id(v):
    if not re.fullmatch(r"\d{8}T\d{6}-[a-f0-9]{6}", v or ""): raise ValueError("Use the exact proposal/version ID from the report")
    return v
def run_url(): return "https://github.com/" + os.environ["GITHUB_REPOSITORY"] + "/actions/runs/" + os.environ["GITHUB_RUN_ID"]

def main():
    action = os.environ.get("OPERATION", "collect"); now = dt.datetime.now(P.LON); store = P.Store(str(STATE))
    cur = json.loads(Path("events/curated-events.json").read_text()) if Path("events/curated-events.json").exists() else {"events": []}
    if action == "collect":
        result = P.cmd_propose(store, now, P.Source(), cur)
        save_state("Collect town events " + now.date().isoformat())
        if result["status"] == "failed":
            issue(TITLE_FAIL, "The last approved events feed is unchanged. Inspect the Actions run:\n" + run_url() + "\n\n" + json.dumps(result, indent=2))
            raise RuntimeError("Collection failed; approved feed unchanged")
        stale = P.cmd_check_stale(store, now)
        if result["status"] == "pending_review":
            report = Path(result["report"]).read_text()
            body = ("@" + REVIEWER + " Town event changes need your review. To publish, open **Actions -> Town events -> Run workflow**, select **approve**, and enter proposal ID `" + result["proposal_id"]
                    + "`. The publishing job then requires your environment approval.\n\n" + report)
            item = issue(TITLE_REVIEW, body); summary("Review required: " + item["html_url"])
        else: summary("Collection verified: no changes. Nothing published and no review notification created.")
        return
    if action == "approve":
        r = P.cmd_approve(store, now, safe_id(os.environ.get("ITEM_ID", "")))
        if r["status"] != "approved_local_version": raise RuntimeError(json.dumps(r))
    elif action == "rollback":
        r = P.cmd_rollback(store, now, safe_id(os.environ.get("ITEM_ID", "")))
        if r["status"] != "exact_rollback": raise RuntimeError(json.dumps(r))
    elif action != "redeploy": raise ValueError("Unknown operation")
    save_state("Prepare approved events deployment: " + action)
    info = site_assemble.assemble("site", "state", "events/state"); summary("Site assembled: " + json.dumps(info))

if __name__ == "__main__": main()


