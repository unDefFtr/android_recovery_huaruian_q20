"""Configure only this job's disposable Git HOME. Do not edit either lock."""
import os
from pathlib import Path
import subprocess as sp
import sys
from xml.etree import ElementTree as ET

if not os.environ.get('GIT_CONFIG_GLOBAL'):
    raise SystemExit('Set GIT_CONFIG_GLOBAL to an isolated job config first')
manifest = ET.parse(sys.argv[1])
original = manifest.find('remote[@name="aosp"]').get('fetch').rstrip('/') + '/'
if original != 'https://android.googlesource.com/':
    raise SystemExit('Unexpected AOSP remote')
default = manifest.find('default').get('remote')
projects = [p for p in manifest.findall('project') if p.get('remote', default) == 'aosp']
keep = set(Path(sys.argv[2]).read_text().split())
routes = {}
for project in projects:
    name = project.get('name')
    source = original + name
    if project.get('revision') in keep:
        # An explicit identity rule beats shorter prefixes such as device/google/cuttlefish.
        target = source
        print('Q20_GOOGLE', name, project.get('revision'))
    else:
        suffix = {'platform/tools/tradefederation': '/tradefederation', 'platform/build': '/build'}.get(name, '')
        target = 'https://cnb.cool/aosp/source/' + name + suffix
    sp.run(['git', 'config', '--file', os.environ['GIT_CONFIG_GLOBAL'], '--add',
            'url.' + target + '.insteadOf', source], check=True)
    routes[source] = target
# Git chooses the longest matching prefix. Confirm parent projects and their
# descendants resolve separately, including projects intentionally left at Google.
for source, expected in routes.items():
    actual = sp.check_output(['git', 'ls-remote', '--get-url', source], text=True).strip()
    if actual != expected:
        raise SystemExit(f'{source} resolved to {actual}, expected {expected}')
print('Q20_ROUTES', len(routes), 'CNB', sum(s != t for s, t in routes.items()))
