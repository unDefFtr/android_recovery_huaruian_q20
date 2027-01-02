import collections
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

lock, root = map(Path, sys.argv[1:3])
if (root/'.repo/manifests/default.xml').read_bytes() != lock.read_bytes():
    raise SystemExit('Manifest changed')
manifest = ET.parse(lock)
projects = manifest.findall('project')
default = manifest.find('default').get('remote')
if len(projects) != int(sys.argv[3]):
    raise SystemExit('Manifest project count changed')
checked = collections.Counter()
for project in projects:
    path = root / project.get('path', project.attrib['name'])
    if not (path/'.git').exists():
        raise SystemExit(f'Missing checkout {path}')
    head = subprocess.check_output(['git', '-C', path, 'rev-parse', 'HEAD'], text=True).strip()
    if head != project.attrib['revision']:
        raise SystemExit(f'Unexpected revision at {path}: {head}')
    for link in project:
        src = path/link.attrib['src']
        dest = root/link.attrib['dest']
        if link.tag == 'linkfile' and not dest.samefile(src):
            raise SystemExit(f'Invalid link {dest}')
        if link.tag == 'copyfile' and dest.read_bytes() != src.read_bytes():
            raise SystemExit(f'Invalid copy {dest}')
    checked[project.get('remote', default)] += 1
print('Q20_LOCKED', sum(checked.values()), dict(checked))
