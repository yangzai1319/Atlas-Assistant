"""Read-only release check. No login, inference, credentials or site config needed."""
from __future__ import annotations

import argparse
import re
from pathlib import Path
from urllib.parse import urlsplit

import httpx


def verify(origin: str, dist: Path) -> None:
    parsed = urlsplit(origin)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None
            or parsed.path not in ('', '/') or parsed.query or parsed.fragment):
        raise SystemExit('Supply only the HTTPS origin, without credentials, path or query.')
    assets = dist / 'assets'
    files = [dist / 'index.html']
    for pattern in ('index-*.js', 'index-*.css', 'DemoApp-*.js', 'DemoWorkspace-*.js',
                    'DemoWorkspace-*.css'):
        matches = list(assets.glob(pattern))
        if len(matches) != 1:
            raise SystemExit(f'Expected one {pattern} in a clean standalone build.')
        files.extend(matches)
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
                matches_release = bool(entries and entries == re.findall(refs, response.content)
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
