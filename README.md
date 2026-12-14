# Stay at No.12 — Marine Theatre programme

Public theatre data and collection code only. No guest, booking or analytics data.

## Daily operation
GitHub Actions collects the official Marine Theatre programme daily at 18:00 UTC (18:00 GMT; 19:00 during British Summer Time). GitHub scheduling is best-effort and can be delayed. Collection covers 400 days ahead. A successful run commits its collection timestamp, keeping a persistent audit trail and repository activity. No visitor page-load scraping occurs.

Changes create/update a review issue assigned to tim-1nexus. Unchanged collections create no review issue and do not publish. The approved feed stays intact on collection failure. Failed jobs remain visible in Actions; enable GitHub Actions email notifications and watch Issues. Notification email delivery must be confirmed by the account owner.

## Approve changes
Read the review issue. Open Actions → Marine programme → Run workflow. Choose `approve`, paste the proposal ID, run, then approve the pending `github-pages` deployment. The environment must require tim-1nexus as reviewer. Proposals expire after 72 hours and reject if their base version has changed. All publishing operations are manually requested and reviewer-gated.

## Setup
1. Settings → Pages → Source: GitHub Actions.
2. Settings → Environments → github-pages → Required reviewers: tim-1nexus. Allow self-review because this is a single-owner project. Limit deployment to main. Do not bypass review.
3. Run workflow `bootstrap` once, approving the pending deployment. This hosts the identical snapshot already approved on the live GHL page.
4. Run `collect` and check its result.
5. Verify https://tim-1nexus.github.io/no12-marine-programme/approved.json and cross-origin access from the live website.
6. Set the existing loader FEED_URL to that address. Do not add another loader.

## Rollback
Run workflow `rollback` with an existing version ID from state/versions and approve deployment. It restores the exact approved JSON. The client still hides expired performances. `redeploy` retries hosting the current approved version without collecting or approving anything new. If Pages deployment fails after the version is committed, the hosted feed stays at the previous successful deployment until redeploy succeeds.

## Limitations
The embedded GHL snapshot is the fallback and is not rewritten by this job. It expires events in JavaScript but does not gain new events if the hosted feed is unreachable. GitHub does not guarantee an exact start time. There is no independent out-of-band missed-run monitor; Actions failure notifications cannot detect a run that never started. Public scheduled workflows may be disabled after 60 days of no repository activity; successful daily audit commits provide activity, but prolonged failure still needs owner attention.

## Tests
Python 3.11+; `pip install lxml`; `python -m unittest -q`. The collector itself uses only Python's standard library. No personal access token is required: workflows use GitHub's temporary repository-scoped GITHUB_TOKEN. Only approved.json is exposed by Pages; review records and code are public in this repository.
