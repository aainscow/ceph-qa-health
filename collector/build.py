#!/usr/bin/env python3
"""Aggregate data/runs/ into site/data.json for the charts.

usage: build.py [--config config.yaml] [--data data] [--site site] [--qa-triage LIBRARY_DIR]

With --qa-triage (or $QA_TRIAGE_LIBRARY), jobs that qa_triage settled are labelled with their
tracker, and every qa_triage problem with a fix on main is followed like a configured fix.
"""
import argparse, collections, datetime, glob, json, os, re, statistics, sys, urllib.request
import yaml
sys.path.insert(0, os.path.dirname(__file__))
from signature import signature
import qa_trackers

TOP_STACK = 8
TOP_HEAT = 30
FIX_WINDOW_DAYS = 42
RECUR_RUNS = 3
RECUR_DAYS = 28


def week(d):
    y, w, _ = datetime.date.fromisoformat(d).isocalendar()
    monday = datetime.date.fromisocalendar(y, w, 1)
    return monday.isoformat()


def load_runs(data, pop, qa=None):
    """The finished runs of a population, with only the jobs its include_jobs/exclude_jobs keep.

    A rerun (a later run of the same branch with under half the jobs of an earlier one, as when
    only the failed jobs are run again) is left out: it would count the same failures twice."""
    include = re.compile(pop['include_jobs']) if pop.get('include_jobs') else None
    exclude = re.compile(pop['exclude_jobs']) if pop.get('exclude_jobs') else None
    recs = [json.load(open(f)) for f in glob.glob(os.path.join(data, 'runs', pop.get('data', pop['id']), '*.json'))]
    recs.sort(key=lambda r: r['run'].split('-', 1)[1])
    biggest = {}
    runs = []
    for r in recs:
        if qa is not None:
            if r.get('branch') not in qa:
                continue
            r['qa'] = qa[r['branch']]
        if pop.get('release') and qa_trackers.release_of(r.get('branch', ''), qa or {}) != pop['release']:
            continue
        size = r.get('jobs_total') or 0
        rerun = size * 2 < biggest.get(r['branch'], 0)
        biggest[r['branch']] = max(biggest.get(r['branch'], 0), size)
        if rerun or r.get('small') or not r.get('jobs'):
            continue
        total = max(r.get('jobs_total') or 0, len(r['jobs']))
        if include:
            # passed jobs the archive pruned before the run was read are not listed, so are not counted here
            r['jobs'] = [j for j in r['jobs'] if include.search(j['desc'] or '')]
            total = len(r['jobs'])
        if exclude:
            kept = [j for j in r['jobs'] if not exclude.search(j['desc'] or '')]
            total -= len(r['jobs']) - len(kept)
            r['jobs'] = kept
        r['jobs_total'] = total
        if not total:
            continue
        for j in r['jobs']:
            if j['status'] == 'unknown':
                j['status'] = 'dead'
        runs.append(r)
    return runs


def load_qa_triage(lib):
    problems, labels = {}, {}
    if not lib:
        return problems, labels
    for f in glob.glob(os.path.join(lib, 'problems', '**', '*.yaml'), recursive=True):
        try:
            p = yaml.safe_load(open(f)) or {}
        except yaml.YAMLError:
            continue
        if p.get('id'):
            problems[str(p['id'])] = p
    for f in glob.glob(os.path.join(lib, 'labels', '*.yaml')):
        try:
            l = yaml.safe_load(open(f)) or {}
        except yaml.YAMLError:
            continue
        for job, v in (l.get('jobs') or {}).items():
            if isinstance(v, dict) and v.get('problem'):
                labels[(l.get('run'), str(job))] = str(v['problem'])
    return problems, labels


def pr_merged(prs, cache_path):
    cache = json.load(open(cache_path)) if os.path.exists(cache_path) else {}
    token = os.environ.get('GITHUB_TOKEN')
    for pr in prs:
        key = str(pr)
        if key in cache and cache[key].get('state') in ('merged', 'closed'):
            continue
        req = urllib.request.Request(f'https://api.github.com/repos/ceph/ceph/pulls/{pr}',
                                     headers={'Accept': 'application/vnd.github+json',
                                              **({'Authorization': f'Bearer {token}'} if token else {})})
        try:
            p = json.load(urllib.request.urlopen(req, timeout=30))
        except Exception as e:
            print(f'PR {pr}: {e}', file=sys.stderr)
            continue
        cache[key] = {'state': 'merged' if p.get('merged_at') else p.get('state'),
                      'merged': (p.get('merged_at') or '')[:10], 'base': p['base']['ref'],
                      'title': p.get('title', '')}
    json.dump(cache, open(cache_path, 'w'), indent=1, sort_keys=True)
    return cache


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', default='config.yaml')
    ap.add_argument('--data', default='data')
    ap.add_argument('--site', default='site')
    ap.add_argument('--qa-triage', default=os.environ.get('QA_TRIAGE_LIBRARY'))
    a = ap.parse_args()
    cfg = yaml.safe_load(open(a.config))
    problems, labels = load_qa_triage(a.qa_triage)
    matchers = []
    for pid, p in problems.items():
        m = p.get('match')
        if isinstance(m, dict) and m.get('reason'):
            try:
                matchers.append((pid, {k: re.compile(v) for k, v in m.items() if k in ('reason', 'description') and v}))
            except re.error:
                pass
    out = {'generated': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M UTC'),
           'qa_triage': bool(problems), 'populations': []}

    for pop in cfg['populations']:
        qa = None
        if pop.get('qa_tracker') == 'required':
            qa = qa_trackers.load(os.path.join(a.data, 'qa-trackers.json'))
        runs = load_runs(a.data, pop, qa)
        jobs = []
        for r in runs:
            for j in r['jobs']:
                if j['status'] in ('fail', 'dead'):
                    sig = signature(j['status'], j['reason'])
                    jobs.append({'run': r['run'], 'date': r['date'], 'job': j['id'], 'status': j['status'],
                                 'sig': sig, 'reason': j['reason'], 'desc': j['desc'],
                                 'problem': labels.get((r['run'], j['id']))})
        # then qa_triage's match patterns. They are coarse pre-filters ("workunit test"), so a pattern labels only
        # the signature making up at least half of the jobs it matches, and only jobs it matches.
        by_sig = {}
        for pid, rx in matchers:
            hit = [j for j in jobs if rx['reason'].search(j['reason'] or '')
                   and (not rx.get('description') or rx['description'].search(j['desc'] or ''))]
            if not hit:
                continue
            sig, n = collections.Counter(j['sig'] for j in hit).most_common(1)[0]
            if n / len(hit) >= 0.5:
                by_sig.setdefault(sig, set()).add(pid)
                for j in hit:
                    if j['sig'] == sig and not j['problem'] and len(by_sig[sig]) == 1:
                        j['problem'] = pid
        # carry qa_triage labels over to unlabelled jobs whose signature clearly maps to one problem
        votes = collections.defaultdict(collections.Counter)
        for j in jobs:
            if j['problem']:
                votes[j['sig']][j['problem']] += 1
        sig2prob = {s: c.most_common(1)[0][0] for s, c in votes.items()
                    if sum(c.values()) >= 3 and c.most_common(1)[0][1] / sum(c.values()) >= 0.8}
        for j in jobs:
            p = j['problem'] or sig2prob.get(j['sig'])
            if p and p in problems:
                j['key'] = f"{p}: {problems[p].get('title', '')}"[:140]
                j['tracker'] = p
            else:
                j['key'] = j['sig']
                j['tracker'] = p

        run_rows = []
        for r in runs:
            c = collections.Counter(j['status'] for j in r['jobs'])
            total = max(r.get('jobs_total') or 0, len(r['jobs']))
            passed = total - c['fail'] - c['dead'] - c['unknown']
            run_rows.append({'run': r['run'], 'date': r['date'], 'week': week(r['date']),
                             'user': r['run'].split('-', 1)[0], 'branch': r['branch'], 'total': total,
                             'pass': passed, 'fail': c['fail'], 'dead': c['dead'], 'unknown': c['unknown'],
                             'pass_pct': round(100 * passed / total, 1) if total else None,
                             'url': f"https://pulpito-ng.ceph.com/runs/{r['run']}",
                             'qa_issue': (r.get('qa') or {}).get('issue')})

        run_date = {r['run']: r['date'] for r in run_rows}
        runs_hit = collections.defaultdict(set)
        jobs_hit = collections.Counter()
        for j in jobs:
            runs_hit[j['key']].add(j['run'])
            jobs_hit[j['key']] += 1
        # a recurring problem has hit at least RECUR_RUNS runs (this one included) in the RECUR_DAYS up to the run
        dates = {r['run']: datetime.date.fromisoformat(r['date']) for r in run_rows}
        def recurring(key, run):
            d = dates[run]
            return sum(0 <= (d - dates[x]).days <= RECUR_DAYS for x in runs_hit[key]) >= RECUR_RUNS
        rec_jobs = [j for j in jobs if recurring(j['key'], j['run'])]
        rec = collections.Counter(j['run'] for j in rec_jobs)
        rec_runs = collections.defaultdict(set)
        for j in rec_jobs:
            rec_runs[j['key']].add(j['run'])
        rec_n = collections.Counter(j['key'] for j in rec_jobs)
        stack_keys = [k for k, _ in rec_n.most_common(TOP_STACK)]
        per_run = collections.Counter((j['run'], j['key'] if j['key'] in stack_keys else 'other') for j in rec_jobs)
        stack = [{'run': k[0], 'date': run_date[k[0]], 'key': k[1], 'jobs': n} for k, n in per_run.items()]
        for r in run_rows:
            r['recurring'] = rec[r['run']]
            r['recurring_pct'] = round(100 * rec[r['run']] / r['total'], 1) if r['total'] else None
        ranked = sorted(runs_hit, key=lambda k: (-len(runs_hit[k]), -jobs_hit[k]))

        weeks = collections.defaultdict(set)
        for r in run_rows:
            weeks[r['week']].add(r['run'])
        heat = []
        for k in ranked[:TOP_HEAT]:
            for w, rs in sorted(weeks.items()):
                hit = len(rs & runs_hit[k])
                heat.append({'key': k, 'week': w, 'runs': len(rs), 'hit': hit,
                             'pct': round(100 * hit / len(rs))})
        sig_rows = [{'key': k, 'runs': len(runs_hit[k]), 'jobs': jobs_hit[k],
                     'last': max(run_date[x] for x in runs_hit[k]),
                     'first': min(run_date[x] for x in runs_hit[k])} for k in ranked[:60]]

        # fixes: configured ones (regex) and qa_triage problems with a fix on main
        fixes = []
        for f in (cfg.get('fixes') or []) if pop.get('follow_fixes', True) else []:
            rx = re.compile(f['signature'])
            field = 'desc' if f.get('match') == 'description' else 'reason'
            hit = {j['run'] for j in jobs if rx.search(j[field] or '')}
            fixes.append({'label': f['label'], 'tracker': f.get('tracker'), 'pr': f['pr'], 'hit': hit,
                          'source': 'config'})
        for pid, p in problems.items():
            prs = [re.search(r'/pull/(\d+)', x.get('pr', '') or '') for x in p.get('fixes') or []
                   if x.get('branch') == 'main']
            prs = [int(m[1]) for m in prs if m]
            hit = {j['run'] for j in jobs if j['tracker'] == pid}
            if prs and hit and pop.get('follow_fixes', True):
                fixes.append({'label': p.get('title', ''), 'tracker': pid, 'pr': prs[-1], 'hit': hit,
                              'source': 'qa_triage'})
        prinfo = pr_merged(sorted({f['pr'] for f in fixes}), os.path.join(a.data, 'prs.json'))
        fix_rows = []
        for f in fixes:
            info = prinfo.get(str(f['pr']), {})
            merged = info.get('merged') or None
            row = {'label': f['label'], 'tracker': f['tracker'], 'pr': f['pr'], 'merged': merged,
                   'state': info.get('state'), 'source': f['source'],
                   'last_seen': max((run_date[x] for x in f['hit']), default=None)}
            if merged:
                start = (datetime.date.fromisoformat(merged) - datetime.timedelta(days=FIX_WINDOW_DAYS)).isoformat()
                before = [r for r in run_rows if start <= r['date'] <= merged]
                after = [r for r in run_rows if r['date'] > merged]
            else:
                before = [r for r in run_rows if r['date'] >= (datetime.date.today() - datetime.timedelta(days=FIX_WINDOW_DAYS)).isoformat()]
                after = []
            row.update({'before_runs': len(before), 'before_hit': sum(r['run'] in f['hit'] for r in before),
                        'after_runs': len(after), 'after_hit': sum(r['run'] in f['hit'] for r in after)})
            fix_rows.append(row)
        first_run = run_rows[0]['date'] if run_rows else ''
        recent = (datetime.date.today() - datetime.timedelta(days=FIX_WINDOW_DAYS)).isoformat()
        fix_rows = [r for r in fix_rows if r['source'] == 'config' or
                    (r['merged'] and r['merged'] >= first_run) or
                    (not r['merged'] and (r['last_seen'] or '') >= recent)]
        fix_rows.sort(key=lambda r: (r['merged'] is None, r['merged'] or '', r['label']))

        out['populations'].append({'id': pop['id'], 'title': pop['title'], 'note': pop.get('note', ''), 'runs': run_rows,
                                   'qa_only': qa is not None,
                                   'stack': stack, 'stack_keys': stack_keys + ['other'],
                                   'heat': heat, 'heat_keys': ranked[:TOP_HEAT], 'signatures': sig_rows,
                                   'fixes': fix_rows, 'labelled_jobs': sum(1 for j in jobs if j['problem']),
                                   'failed_jobs': len(jobs)})
    os.makedirs(a.site, exist_ok=True)
    with open(os.path.join(a.site, 'data.json'), 'w') as f:
        json.dump(out, f, separators=(',', ':'))
    for p in out['populations']:
        print(f"{p['id']}: {len(p['runs'])} runs, {p['failed_jobs']} failed jobs "
              f"({p['labelled_jobs']} labelled by qa_triage), {len(p['fixes'])} fixes followed")


if __name__ == '__main__':
    main()
