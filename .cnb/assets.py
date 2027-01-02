"""Worker-side transfers. Only the current private CNB commit owns these assets."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlsplit

API = 'https://api.cnb.cool/' + os.environ['CNB_REPO_SLUG']
SHA = os.environ['CNB_COMMIT']
RUN = os.environ['Q20_RUN']
TOKEN = os.environ.pop('CNB_TOKEN')
if not re.fullmatch('[a-f0-9]{40}', SHA) or not re.fullmatch('[a-f0-9]{16}', RUN):
    raise SystemExit('Invalid commit or run identifier')


def request(url, *args, upload=False):
    config = 'url = ' + json.dumps(url) + '\n'
    if upload:
        if urlsplit(url).scheme != 'https':
            raise SystemExit('Expected HTTPS')
    else:
        if url != API and not url.startswith(API + '/-/'):
            raise SystemExit('Unexpected CNB endpoint')
        config += 'header = ' + json.dumps('Authorization: Bearer ' + TOKEN) + '\n'
    result = subprocess.run(['curl', '-fsS', '-K', '-', '--proto', '=https',
                             '--connect-timeout', '20', '--max-time', '900', *args],
                            input=config.encode(), stdout=subprocess.PIPE)
    if result.returncode:
        raise SystemExit('Commit attachment transfer failed')
    return result.stdout


accept = ('-H', 'Accept: application/vnd.cnb.api+json')
if sys.argv[1] not in ('check', 'get', 'put'):
    raise SystemExit('Expected check, get or put')
if json.loads(request(API, *accept))['visibility_level'] != 'Private':
    raise SystemExit('Stock inputs and build outputs require a private repository')
for path in map(Path, sys.argv[2:]):
    name = RUN + '-' + path.name
    if sys.argv[1] == 'get':
        request(f'{API}/-/commit-assets/download/{SHA}/{name}', '-L', '--retry', '2', '-o', path)
    elif sys.argv[1] == 'put':
        data = json.dumps({'asset_name': name, 'size': path.stat().st_size, 'ttl': 14})
        endpoint = f'{API}/-/git/commit-assets/{SHA}/asset-upload-url'
        asset = json.loads(request(endpoint, *accept, '-H', 'Content-Type: application/json', '--data', data))
        request(asset['upload_url'], '--upload-file', path, upload=True)
        request(asset['verify_url'], *accept, '-X', 'POST')
    print('Q20_ASSET', sys.argv[1], name)
