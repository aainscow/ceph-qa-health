#!/usr/bin/env python3
"""Fetch finished teuthology runs from the public qa-proxy archive into data/runs/.

usage: collect.py [--config config.yaml] [--data data] [--max-runs N] [--workers 16]
"""
import argparse, concurrent.futures, datetime, json, os, re, sys, time
import urllib.parse, urllib.request
import yaml

sys.path.insert(0, os.path.dirname(__file__))
import qa_trackers  # noqa: E402

ARCHIVE = 'https://qa-proxy.ceph.com/teuthology/'
UA = {'User-Agent': 'ceph-qa-health (+https://github.com/aainscow/ceph-qa-health)'}
FINAL_AFTER_DAYS = 4


def get(url, tries=4):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode('utf-8', 'replace')
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            err = e
        except Exception as e:
            err = e
        time.sleep(2 * (i + 1))
    raise RuntimeError(f'{url}: {err}')


def listing(url):
    html = get(url) or ''
    return [urllib.parse.unquote(h) for h in re.findall(r'href="([^"?]+)"', html)
            if not h.startswith('..') and not h.startswith('/')]


def job_summary(run, job):
    text = get(f'{ARCHIVE}{urllib.parse.quote(run)}/{job}/summary.yaml')
    if text is None:
        return {'id': job, 'status': 'unknown', 'desc': '', 'reason': ''}
    try:
        s = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        s = {}
    status = s.get('status') or ('pass' if s.get('success') else 'fail' if 'success' in s else 'unknown')
    return {'id': job, 'status': status, 'desc': (s.get('description') or '')[:400],
            'reason': (s.get('failure_reason') or '')[:600],
            'duration': round(s.get('duration') or 0)}


def run_total(run):
    """Jobs in the run, from teuthology's scrape.log: passed jobs' directories are pruned later."""
    text = get(f'{ARCHIVE}{urllib.parse.quote(run)}/scrape.log') or ''
    m = re.search(r'Found (\d+) jobs', text[:2000])
    return int(m[1]) if m else None


def fetch_run(run, min_jobs, workers):
    entries = listing(f'{ARCHIVE}{urllib.parse.quote(run)}/')
    jobs = sorted(e.rstrip('/') for e in entries if re.fullmatch(r'\d+/', e))
    finished = 'results.log' in entries or 'scrape.log' in entries
    total = run_total(run) if 'scrape.log' in entries else None
    total = max(total or 0, len(jobs))
    if total < min_jobs:
        return {'run': run, 'small': True, 'jobs_total': total, 'finished': finished}
    with concurrent.futures.ThreadPoolExecutor(workers) as ex:
        js = list(ex.map(lambda j: job_summary(run, j), jobs))
    return {'run': run, 'finished': finished, 'jobs_total': total, 'jobs_listed': len(jobs), 'jobs': js}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', default='config.yaml')
    ap.add_argument('--data', default='data')
    ap.add_argument('--max-runs', type=int, default=1000)
    ap.add_argument('--workers', type=int, default=8)
    a = ap.parse_args()
    cfg = yaml.safe_load(open(a.config))
    index = [e.rstrip('/') for e in listing(ARCHIVE) if e.endswith('/')]
    today = datetime.date.today()
    fetched = 0
    for pop in cfg['populations']:
        if pop.get('data'):
            continue
        rx = re.compile(pop['name_regex'])
        out = os.path.join(a.data, 'runs', pop['id'])
        os.makedirs(out, exist_ok=True)
        runs = sorted((n for n in index if rx.match(n) and rx.match(n)['date'] >= pop['since']),
                      key=lambda n: rx.match(n)['date'])
        for run in runs:
            path = os.path.join(out, run.replace(':', '_') + '.json')
            if os.path.exists(path) and json.load(open(path)).get('final'):
                continue
            if fetched >= a.max_runs:
                break
            age = (today - datetime.date.fromisoformat(rx.match(run)['date'])).days
            try:
                rec = fetch_run(run, pop['min_jobs'], a.workers)
            except RuntimeError as e:
                print(f'skip {run}: {e}', file=sys.stderr)
                continue
            if not rec['finished'] and age < FINAL_AFTER_DAYS:
                print(f'not finished yet: {run}')
                continue
            rec['final'] = rec['finished'] or age >= FINAL_AFTER_DAYS
            rec['population'] = pop['id']
            rec['date'] = rx.match(run)['date']
            rec['branch'] = rx.match(run)['branch']
            with open(path, 'w') as f:
                json.dump(rec, f, separators=(',', ':'))
            fetched += 1
            print(f"{'small' if rec.get('small') else 'run  '} {rec['jobs_total']:4d} {run}", flush=True)
    print(f'fetched {fetched} runs')
    qa_trackers.update(os.path.join(a.data, 'qa-trackers.json'), min(p['since'] for p in cfg['populations'] if p.get('since')))


if __name__ == '__main__':
    main()
