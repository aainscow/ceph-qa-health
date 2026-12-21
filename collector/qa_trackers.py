"""Official QA batches: the branches that issues in tracker.ceph.com's QA project name.

A QA issue's "QA Runs" field holds the batch's latest branch only: when a batch is rebuilt, the
field is overwritten and the earlier branch is left in the subject or description. So a branch
counts when an issue names it in "QA Runs", "Git Branch", its subject or its description, and
its release is the issue's "QA Release" (main, tentacle, umbrella, ...)."""
import datetime
import json
import os
import re
import time
import urllib.request

TRACKER = 'https://tracker.ceph.com'
QA_PROJECT = 49
HEADERS = {'User-Agent': 'ceph-qa-health (+https://github.com/aainscow/ceph-qa-health)'}
BRANCH = re.compile(r'wip-[A-Za-z0-9._-]*[A-Za-z0-9]')
# where a branch is named, most telling first
SOURCES = ('QA Runs', 'Git Branch', 'subject', 'description')


def _get(url, tries=4):
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=60) as r:
                return json.load(r)
        except Exception:
            if attempt == tries - 1:
                raise
            time.sleep(5 * (attempt + 1))


def _text(v):
    return ' '.join(v) if isinstance(v, list) else (v or '')


def qa_branches(since, margin_days=60):
    """{branch: {issue, status, subject, release, via}} for QA issues created since `since` less margin_days."""
    start = (datetime.date.fromisoformat(since) - datetime.timedelta(days=margin_days)).isoformat()
    query = f'project_id={QA_PROJECT}&status_id=*&created_on=%3E%3D{start}&sort=id&limit=100'
    found, offset = {}, 0
    while True:
        page = _get(f'{TRACKER}/issues.json?{query}&offset={offset}')
        for issue in page['issues']:
            fields = {c['name']: _text(c.get('value')) for c in issue.get('custom_fields') or []}
            fields['subject'] = issue.get('subject') or ''
            fields['description'] = issue.get('description') or ''
            release = fields.get('QA Release', '').strip().lower()
            for rank, source in enumerate(SOURCES):
                for branch in BRANCH.findall(fields.get(source, '')):
                    old = found.get(branch)
                    if old and SOURCES.index(old['via']) <= rank:
                        continue
                    found[branch] = {'issue': issue['id'], 'status': issue['status']['name'],
                                     'subject': issue['subject'][:120], 'release': release, 'via': source}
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


def load(path):
    return json.load(open(path)) if os.path.exists(path) else {}


def release_of(branch, qa):
    """The release a run's branch tests: its QA issue's, else the branch's -<release> suffix."""
    rel = (qa.get(branch) or {}).get('release')
    if rel:
        return rel
    m = re.search(r'(?:^|-)(main|tentacle|umbrella|squid|reef)$', branch)
    return m[1] if m else None
