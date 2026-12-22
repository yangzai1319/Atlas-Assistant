"""Package the standalone demo. Run after a successful VITE_ATLAS_DEMO=1 build."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import tarfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
APP = ROOT / 'server' / 'app'
WEB = ROOT / 'client' / 'dist'
MODULES = ('__init__.py', 'demo.py', 'demo.sql', 'demo_dispatch.py', 'demo_plans.py', 'demo_reports.py',
           'demo_meetings.py', 'demo_notes.py', 'demo_runner.py', 'demo_accounts.py', 'demo_memory.py',
           'demo_knowledge.py', 'demo_projects.py', 'demo_literature.py', 'demo_proxy.py', 'demo_worker.py')


def package(destination: Path):
    assets = WEB / 'assets'
    if not (WEB / 'index.html').is_file() or not any(assets.glob('DemoApp-*.js')) or any(assets.glob('ChatView-*.js')):
        raise SystemExit('Build the isolated Demo client first. Check VITE_ATLAS_DEMO.')
    files = [(HERE / f, f) for f in ('compose.yaml', 'config.toml', 'launcher.py', 'install-site.py', 'site.caddy.in')]
    files += [(APP / f, 'app/' + f) for f in MODULES]
    files += [(WEB / 'index.html', 'dist/index.html')]
    files += [(p, 'dist/assets/' + p.name) for p in sorted(assets.iterdir()) if p.is_file()]
    with tarfile.open(destination, 'x:gz') as output:
        for src, target in files:
            if not src.is_file() or src.is_symlink():
                raise SystemExit('Unexpected entry '+str(src))
            entry = output.gettarinfo(str(src), arcname=target)
            entry.uid = entry.gid = 0
            entry.uname = entry.gname = ''
            entry.mode = 0o644
            with src.open('rb') as f:
                output.addfile(entry, f)
    with destination.open('rb') as data:
        print(hashlib.file_digest(data, 'sha256').hexdigest(), destination.name, len(files), 'files')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    package(parser.parse_args().output)
