"""Forward the Atlas session to the gateway, leaving other site and admin routes intact."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.request


def check(value, message):
    if not value:
        raise SystemExit(message)


def main():
    reverse = sys.argv[1:] == ["--undo"]
    check(not sys.argv[1:] or reverse, "Pass --undo to restore cookie filtering")
    base = Path("/etc/caddy/Caddyfile")
    include = base.with_name("atlas-demo.caddy")
    old = b"            header_up -Cookie\n"
    new = b'            header_up Cookie "atlas_demo_session={http.request.cookie.atlas_demo_session}"\n'
    if reverse:
        old, new = new, old
    original = include.read_bytes()
    if original.count(new) == 1 and old not in original:
        print("Atlas cookie directive already installed")
        return
    check(original.count(old) == 1 and new not in original, "Unexpected Atlas route")
    check(b"reverse_proxy 127.0.0.1:18761 {\n" + old in original, "Unexpected proxy")
    main_config = base.read_bytes()
    check(main_config.count(str(include).encode()) == 1, "Check site import")
    os.umask(0o077)
    private = Path("conf")
    check(private.is_dir() and (private / "login.env").is_file(), "Run at the Atlas deployment root")
    with (private / "cookie-check.log").open("ab") as log:
        def active():
            with urllib.request.urlopen("http://127.0.0.1:2019/config/", timeout=4) as response:
                return json.load(response)

        def config():
            return json.loads(subprocess.check_output(["caddy", "adapt", "--config", str(base)], stderr=log))

        def run(*cmd):
            return subprocess.run(cmd, stdout=log, stderr=log, check=False).returncode == 0

        def install(data):
            with tempfile.NamedTemporaryFile(dir=base.parent, delete=False) as file:
                file.write(data)
            staged = Path(file.name)
            shutil.chown(staged, user="root", group="caddy")
            staged.chmod(0o640)
            staged.replace(include)

        before = config()
        check(active() == before, "Active and disk configuration differ")
        with tempfile.NamedTemporaryFile(dir=private, prefix="pre-cookie-", delete=False) as snapshot:
            snapshot.write(original)
        changed = original.replace(old, new)
        check(base.read_bytes() == main_config and include.read_bytes() == original, "Site changed during update")
        install(changed)
        try:
            check(run("caddy", "validate", "--config", str(base)), "Validation failed")
            after = config()
            check(base.read_bytes() == main_config and active() == before, "Concurrent change")
            check(run("systemctl", "reload", "caddy") and active() == after, "Could not reload Atlas route")
        except BaseException:
            check(include.read_bytes() == changed and base.read_bytes() == main_config, "Inspect concurrent edits")
            install(original)
            check(run("systemctl", "reload", "caddy") and active() == before, "Check Caddy recovery")
            raise
    print("Atlas route verified, backup", Path(snapshot.name).name)


if __name__ == "__main__":
    main()
