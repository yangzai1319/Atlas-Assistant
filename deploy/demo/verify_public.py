"""Read-only release check. No login, inference, credentials or site config needed."""
from __future__ import annotations

import argparse
import re
from pathlib import Path
from urllib.parse import urlsplit

import httpx


def release_files(dist: Path) -> list[Path]:
    assets = dist / 'assets'
    entry = dist / 'index.html'
    if not entry.is_file() or any(assets.glob('ChatView-*.js')):
        raise SystemExit('Expected a clean standalone Demo build (VITE_ATLAS_DEMO=1).')
    for pattern in ('index-*.js', 'index-*.css', 'DemoApp-*.js', 'DemoWorkspace-*.js'):
        if len(list(assets.glob(pattern))) != 1:
            raise SystemExit(f'Expected one {pattern} in a clean standalone build.')
    # Vite can merge the workspace styles into the login chunk or split them out.
    styles = [list(assets.glob(pattern)) for pattern in ('DemoApp-*.css', 'DemoWorkspace-*.css')]
    if not any(styles) or any(len(group) > 1 for group in styles):
        raise SystemExit('Expected standalone Demo styles without stale chunks.')
    chunks = sorted(p for p in assets.iterdir() if p.suffix in ('.js', '.mjs', '.css'))
    if any(not path.is_file() or not path.stat().st_size for path in chunks):
        raise SystemExit('Missing or empty release asset.')
    # A merged stylesheet is fine, a missing lazy dependency is not.
    names = {p.name.encode() for p in chunks}
    refs = rb'(?:assets/|\./)([\w.-]+-[\w-]+\.(?:css|m?js))\b'
    for path in chunks:
        if path.suffix == '.js' and set(re.findall(refs, path.read_bytes())) - names:
            raise SystemExit(f'Missing local dependency of {path.name}.')
    return [entry, *chunks]


def verify(origin: str, dist: Path) -> None:
    parsed = urlsplit(origin)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None
            or parsed.path not in ('', '/') or parsed.query or parsed.fragment):
        raise SystemExit('Supply only the HTTPS origin, without credentials, path or query.')
    files = release_files(dist)
    with httpx.Client(base_url=origin.rstrip('/'), trust_env=False, follow_redirects=False,
                      timeout=12, headers={'Origin': origin.rstrip('/')}) as client:
        for route, status in [('/health', 200), ('/demo/state', 401), ('/demo/session', 401),
                              ('/magpie/', 401)]:
            response = client.get(route, headers={'X-Atlas-Web': '1'})
            if response.status_code != status:
                raise SystemExit(f'{route}: expected {status}, got {response.status_code}')
            if route == '/health' and response.json() != {'status': 'ok', 'mode': 'codex'}:
                raise SystemExit('Unexpected runner mode or gateway health.')
            print('PASS', route, status)
        for path in files:
            route = '/' if path.name == 'index.html' else '/' + path.relative_to(dist).as_posix()
            response = client.get(route)
            expected = path.read_bytes()
            matches_release = response.content == expected
            if route == '/':
                # The edge proxy can append a per-request browser check to the HTML.
                # Match the entry points and verify the actual assets byte for byte.
                refs = rb'(?:src|href)="(/assets/[^"]+)"'
                entries = re.findall(refs, expected)
                routes = {('/' + item.relative_to(dist).as_posix()).encode() for item in files[1:]}
                matches_release = bool(entries and set(entries) <= routes
                                       and entries == re.findall(refs, response.content)
                                       and b'<div id="root"></div>' in response.content)
            if response.status_code != 200 or not matches_release:
                raise SystemExit(f'Release mismatch at {route} (HTTP {response.status_code}).')
            if route == '/' and 'no-store' not in response.headers.get('cache-control', ''):
                raise SystemExit('Missing cache protection on the entry page.')
            print('PASS', route, len(response.content), 'bytes')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('origin')
    parser.add_argument('--dist', type=Path, default=Path(__file__).resolve().parents[2] / 'client' / 'dist')
    args = parser.parse_args()
    verify(args.origin, args.dist)
