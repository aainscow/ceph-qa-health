#!/usr/bin/env python3
"""Fill in job descriptions from pulpito: older collector runs cut them at 400 characters, and
jobs that never wrote a summary.yaml (dead jobs) had none.

usage: repair_desc.py [--data data]
"""
import argparse, glob, html, json, re, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

P = 'https://pulpito.ceph.com/'
UA = {'User-Agent': 'ceph-qa-health (+https://github.com/aainscow/ceph-qa-health)'}
ROW = re.compile(r'<tr class="[^"]*job job_\w+" data-toggle="collapse" data-target="#(\d+)">(.*?)</tr>', re.S)


def descriptions(run):
    for i in range(6):
        try:
            req = urllib.request.Request(P + urllib.parse.quote(run) + '/', headers=UA)
            with urllib.request.urlopen(req, timeout=180) as r:
                page = r.read().decode('utf-8', 'replace')
            break
        except Exception:
            if i == 5:
                raise
            time.sleep(20 * (i + 1))
    out = {}
    for jid, cell in ROW.findall(page):
        m = re.search(r'data-title="Description">(.*?)</td>', cell, re.S)
        if m:
            out[jid] = html.unescape(re.sub(r'<[^>]+>', '', m.group(1))).strip()
    return out


def repair(path):
    rec = json.load(open(path))
    cut = [j for j in rec.get('jobs', []) if len(j.get('desc') or '') in (0, 400)]
    if not cut:
        return path, 0, 0
    try:
        full = descriptions(rec['run'])
    except Exception as e:
        print(f'skipped {path}: {e}', flush=True)
        return path, len(cut), 0
    fixed = 0
    for j in cut:
        d = full.get(str(j['id']))
        if d and d.startswith(j['desc']) and d != j['desc']:
            j['desc'] = d
            fixed += 1
    json.dump(rec, open(path, 'w'), separators=(',', ':'))
    return path, len(cut), fixed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--data', default='data')
    a = ap.parse_args()
    with ThreadPoolExecutor(2) as ex:
        for path, cut, fixed in ex.map(repair, sorted(glob.glob(f'{a.data}/runs/*/*.json'))):
            if cut:
                print(f'{fixed}/{cut} {path}', flush=True)


if __name__ == '__main__':
    main()
