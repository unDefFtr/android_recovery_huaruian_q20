#!/usr/bin/env python3
"""Start a private Q20 build from the current published revision."""
import argparse
import hashlib
import json
from pathlib import Path
import secrets
import shutil
import subprocess as sp
import time
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
REPO = 'unDefFtr/android-recovery-huaruian-q20'
GITHUB = 'https://github.com/unDefFtr/android_recovery_huaruian_q20.git'
BRANCH = 'fox_16.0'
OUTPUTS = ('metrics.txt', 'OrangeFox-q20-fbe.tar')
CPUS, MINUTES = 32, 100


def cnb(group, command, *args):
    scope = ['--slug', REPO.split('/')[0]] if group == 'charge' else ['--repo', REPO]
    call = ['cnb', group, command, *scope, *args, '-v']
    result = sp.run(call, stdout=sp.PIPE, timeout=1200 if command == 'get-commit-assets' else 90)
    if result.returncode:
        raise SystemExit(f'CNB {command} failed')
    reply = json.loads(result.stdout)
    if not 200 <= reply['status'] < 300:
        raise SystemExit(f"CNB {command}: HTTP {reply['status']}")
    return reply.get('data')


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def revision():
    if cnb('repositories', 'get-by-id')['visibility_level'] != 'Private':
        raise SystemExit('Refusing to use a public repository')
    head = sp.check_output(['git', '-C', ROOT, 'rev-parse', 'HEAD'], text=True).strip()
    github = sp.check_output(['git', 'ls-remote', '--exit-code', GITHUB, 'refs/heads/'+BRANCH], text=True)
    if head != github.split()[0] or head != cnb('git', 'get-commit', '--ref', BRANCH)['sha']:
        raise SystemExit('Publish to GitHub and sync the CNB mirror first')
    if sp.check_output(['git', '-C', ROOT, 'status', '--porcelain', '--', '.cnb', '.cnb.yml']):
        raise SystemExit('Commit or set aside local CI changes first')
    return head


def budget(extra, required):
    quota = cnb('charge', 'get-quota')['ci_in_sec']
    used = cnb('charge', 'get-volume')['ci_in_sec']
    left = min(quota['total'], quota['free'] + 3600*extra) - used
    if left < required + 3600:
        raise SystemExit(f'Insufficient authorized monthly quota for {required/3600:.2f} core hours plus reserve')


def upload(sha, name, path):
    params = ('--sha1', sha, '--ttl', '1')
    asset = cnb('git', 'post-commit-asset-upload-url', *params,
                '--asset-name', name, '--size', str(path.stat().st_size))
    url = asset['upload_url']
    if not url.startswith('https://asset.cnb.cool/'):
        raise SystemExit('Unexpected upload host')
    sp.run(['curl', '-fsS', '-K', '-', '--upload-file', path, '--connect-timeout', '20',
            '--max-time', '600', '-o', '/dev/null'], input='url = '+json.dumps(url)+'\n',
           text=True, check=True)
    token, filename = urlsplit(asset['verify_url']).path.split('/')[-2:]
    cnb('git', 'post-commit-asset-upload-confirmation', *params,
        '--upload-token', token, '--asset-path', filename)


def assets(sha):
    return {item['name']: item for item in cnb('git', 'get-commit-assets-by-sha', '--sha1', sha)}


def download(sha, name, path, expected):
    data = cnb('git', 'get-commit-assets', '--commit-id', sha, '--filename', name)
    if data.startswith('/tmp/cnb-api/') and Path(data).is_file():
        shutil.move(data, path)
    elif path.name in ('metrics.txt', 'SHA256SUMS'):
        path.write_bytes(data.encode())
    else:
        raise SystemExit('Unexpected attachment response for '+name)
    if digest(path) != expected:
        raise SystemExit('Downloaded asset hash mismatch: '+name)
    print('Verified', path)


def job(sha, run, dest, event, minutes, label):
    result = cnb('build', 'start-build', '--branch', BRANCH, '--sha', sha, '--event', event,
                 '--env', 'Q20_RUN='+run, '--title', 'Q20 '+label, '--sync', 'false')
    print(result['buildLogUrl'], flush=True)
    sn = result['sn']
    (dest/(label+'.json')).write_text(json.dumps(dict(sha=sha, run=run, sn=sn, url=result['buildLogUrl']))+'\n')
    deadline = time.monotonic() + (minutes + 15)*60
    while time.monotonic() < deadline:
        status = cnb('build', 'get-build-status', '--sn', sn)
        if status['status'] in ('success', 'error', 'fail', 'failed', 'canceled', 'cancelled', 'timeout', 'skipped'):
            break
        time.sleep(25)
    else:
        cnb('build', 'stop-build', '--sn', sn)
        raise SystemExit('CNB build exceeded wait limit')
    if status['status'] != 'success':
        raise SystemExit('Build failed. Check the private CNB log.')
    stage = cnb('build', 'get-build-stage', '--sn', sn, '--pipelineId', sn+'-001', '--stageId', 'stage-0')
    return stage['content']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('inputs', type=Path, help='directory with stock images named as in stock.sha256')
    parser.add_argument('output', type=Path, help='new directory for verified artifacts')
    parser.add_argument('--check', action='store_true', help='check inputs and remotes without uploading or building')
    parser.add_argument('--extra-core-hours', type=int, default=0, help='monthly ceiling above free quota')
    args = parser.parse_args()
    checks = {name: value for value, name in (line.split() for line in
              (ROOT/'.cnb/stock.sha256').read_text().splitlines())}
    for name, value in checks.items():
        if digest(args.inputs/name) != value:
            raise SystemExit('Wrong stock image: '+name)
    sha = revision()
    print('Verified inputs and private CNB mirror:', REPO, sha)
    if args.check:
        return
    budget(args.extra_core_hours, CPUS*MINUTES*60)
    dest = args.output
    dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    run = secrets.token_hex(8)
    names = {run+'-'+name: name for name in checks}
    try:
        for remote, name in names.items():
            upload(sha, remote, args.inputs/name)
        stored = assets(sha)
        for remote, name in names.items():
            if stored[remote]['hash_value'] != checks[name]:
                raise SystemExit('Input hash mismatch: '+name)
        log = job(sha, run, dest, 'api_trigger', MINUTES, 'fbe')
        if not any(line.startswith('Q20_SUCCESS ') for line in log):
            raise SystemExit('Missing build completion marker')
    finally:
        for name, item in assets(sha).items():
            if name in names:
                cnb('git', 'delete-commit-asset', '--sha1', sha, '--asset-id', str(item['id']))
        stored = assets(sha)
        if names.keys() & stored.keys():
            raise SystemExit('Temporary attachments still present for run '+run)
    for name in OUTPUTS:
        remote = run+'-'+name
        download(sha, remote, dest/name, stored[remote]['hash_value'])


if __name__ == '__main__':
    main()
