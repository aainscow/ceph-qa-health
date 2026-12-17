"""Official QA batches: the branches named in the "QA Runs" field of issues in tracker.ceph.com's
QA project. This is qa_triage's rule (find_qa_tracker in qa_triage/sources.py): a run is an
official QA run when a QA issue, whatever its status, lists the run's branch there."""
import datetime
import json
import time
import urllib.parse
import urllib.request

TRACKER = 'https://tracker.ceph.com'
QA_PROJECT = 49
HEADERS = {'User-Agent': 'ceph-qa-health (+https://github.com/aainscow/ceph-qa-health)'}


def _get(url, tries=4):
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=60) as r:
                return json.load(r)
        except Exception:
            if attempt == tries - 1:
                raise
            time.sleep(5 * (attempt + 1))


def qa_branches(since, margin_days=60):
    """{branch: {issue, status, subject}} for QA issues created since `since` less margin_days."""
    start = (datetime.date.fromisoformat(since) - datetime.timedelta(days=margin_days)).isoformat()
    query = f'project_id={QA_PROJECT}&status_id=*&created_on=%3E%3D{start}&sort=id&limit=100'
    found, offset = {}, 0
    while True:
        page = _get(f'{TRACKER}/issues.json?{query}&offset={offset}')
        for issue in page['issues']:
            fields = {c['name']: c.get('value') or '' for c in issue.get('custom_fields') or []}
            runs = fields.get('QA Runs', '')
            runs = ' '.join(runs) if isinstance(runs, list) else runs
            for branch in runs.split():
                found.setdefault(branch, {'issue': issue['id'], 'status': issue['status']['name'],
                                          'subject': issue['subject'][:120]})
        offset += len(page['issues'])
        if not page['issues'] or offset >= page.get('total_count', 0):
            return found


def update(path, since):
    """Refresh the saved map; keep what was saved if the tracker cannot be read."""
    try:
        found = qa_branches(since)
    except Exception as e:
        print(f'QA trackers not refreshed: {e}')
        return
    with open(path, 'w') as f:
        json.dump(found, f, indent=0, sort_keys=True)
    print(f'{len(found)} QA batch branches on the tracker')
