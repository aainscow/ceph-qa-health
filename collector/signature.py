"""Turn a teuthology failure_reason into a short signature that is the same for the same problem."""
import re
import urllib.parse

HOST = r'\b(?:ubuntu@)?(?:smithi|trial|gibba|mira|o|cephalasquad|vossi|soko)\d+(?:\.front\.sepia\.ceph\.com)?\b'
SUBS = [
    (re.compile(r'\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b'), '<uuid>'),
    (re.compile(r'\b\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:\.\d+)?(?:[+-]\d{4}|Z)?'), '<time>'),
    (re.compile(HOST), '<host>'),
    (re.compile(r'\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?(?:/\d+)?\b'), '<ip>'),
    (re.compile(r'\b[0-9a-f]{7,64}\b'), '<hex>'),
    (re.compile(r'0x[0-9a-f]+'), '<hex>'),
    (re.compile(r'/home/ubuntu/cephtest'), '~'),
    (re.compile(r'\b\d{3,}\b'), '<n>'),
    (re.compile(r'\s+'), ' '),
]
ENV = re.compile(r"^(?:sudo |/bin/(?:ba)?sh -c '?|\S+=\S+ |cd -- \S+ && |adjust-ulimits |ceph-coverage \S+ |timeout \S+ )+")
PG = [(re.compile(r'\b\d+\.[0-9a-f]+(?:s\d+)?\b'), '<pg>'), (re.compile(r'\[[\d, ]+\]'), '[..]'),
      (re.compile(r'\b(osd|mon|mds|mgr|client)\.[\w-]+'), r'\1.<id>')]


def command(cmd):
    cmd = cmd.strip().strip('\'"\\')
    cmd = re.sub(r'^sudo (?:\S+=\S+ )*(?:ba)?sh -c \\?[\'"]', '', cmd)
    parts = [x.strip() for x in cmd.split('&&')]
    while len(parts) > 1 and re.match(r'(mkdir|cd|ulimit|export|set)\b', parts[0]):
        parts.pop(0)
    cmd = ' && '.join(parts)
    cmd = re.sub(r'^(?:\S+="[^"]*" )+', '', cmd)
    return ENV.sub('', cmd).strip('\'"\\ ')


def norm(s):
    for rx, rep in SUBS:
        s = rx.sub(rep, s)
    return s.strip()


def signature(status, reason):
    r = (reason or '').strip()
    if not r:
        return f'{status}: no failure reason'
    m = re.match(r'Command failed \(workunit test (\S+)\) on \S+ with status (\d+)', r)
    if m:
        return f'workunit {m[1]} failed (status {m[2]})'
    m = re.match(r'Failed to fetch package version from https://shaman\.ceph\.com/api/search/\?(\S*)', r)
    if m:
        q = urllib.parse.parse_qs(m[1])
        return f"no ready shaman build ({q.get('distros', ['?'])[0]}, {q.get('flavor', ['?'])[0]})"
    m = re.match(r'Command crashed: (.*)', r, re.S)
    if m:
        return norm(f'command crashed: {command(m[1])}')[:140]
    m = re.match(r'Command failed(?: \((.*?)\))? on \S+ with status (\d+): (.*)', r, re.S)
    if m:
        cmd = command(m[3])
        cmd = re.sub(r'^(~/cephtest/)?\S*cephadm (--image \S+ )?(shell .*? -- )?', lambda x: 'cephadm ' + ('shell -- ' if x[3] else ''), cmd)
        what = f' ({m[1]})' if m[1] else ''
        return norm(f'command failed{what} (status {m[2]}): {cmd}')[:140]
    m = re.match(r'"(?:<time> )?\S+ \(\S+\) (?:<n>|\d+) : cluster \[(\w+)\] (.*)" in cluster log', norm(r))
    if m:
        msg = m[2]
        for rx, rep in PG:
            msg = rx.sub(rep, msg)
        return f'cluster log [{m[1]}]: {msg}'[:140]
    r = norm(r)
    r = re.sub(r'^Found coredumps on \S+', 'Found coredumps', r)
    r = re.sub(r'SELinux denials found on \S+:.*', 'SELinux denials found', r)
    return r[:140]
