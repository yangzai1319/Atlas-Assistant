"""Render one dedicated Caddy site. Run on the host from the release directory."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import urllib.request


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def main(host):
    os.umask(0o077)
    require(re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", host), "Invalid host")
    release = Path(__file__).resolve().parent
    private = release.parents[1] / "conf"
    base = Path("/etc/caddy/Caddyfile")
    include = base.with_name("atlas-demo.caddy")
    original = base.read_bytes()
    backup = private / "Caddyfile.pre-atlas"
    prospective = base.with_name("Caddyfile.atlas-candidate")
    require(not any(p.exists() for p in [backup, include, prospective]),
            "Site or backup exists. Inspect before replacing.")
    live = json.load(urllib.request.urlopen("http://127.0.0.1:2019/config/", timeout=4))
    disk = subprocess.check_output(["caddy", "adapt", "--config", str(base)], stderr=subprocess.DEVNULL)
    require(live == json.loads(disk) and host not in disk.decode(), "Check live routes first")
    key = (private / "web.env").read_text().strip().split("=", 1)[1]
    admin = (private / "admin.hash").read_text().strip()
    require(re.fullmatch(r"[a-zA-Z0-9_-]{40,}", key) and
            re.fullmatch(r"\$2[aby]\$\d\d\$[a-zA-Z0-9./]{53}", admin), "Invalid credentials")
    site = (release / "site.caddy.in").read_text().replace("__HOST__", host)
    site = site.replace("__ADMIN_HASH__", admin).replace("__NATIVE_COOKIE__", "magpie_web_" + str(24658) + "=" + key)
    require(key in site and admin in site, "Invalid template")
    with (private / "caddy-check.log").open("w") as log:
        def run(*cmd):
            return subprocess.run(cmd, stdout=log, stderr=log, check=False).returncode == 0

        include.write_text(site)
        shutil.chown(include, user="root", group="caddy")
        include.chmod(0o640)
        prospective.write_bytes(original + b"\nimport /etc/caddy/atlas-demo.caddy\n")
        if not run("caddy", "validate", "--config", str(prospective), "--adapter", "caddyfile"):
            prospective.unlink()
            include.unlink()
            raise SystemExit("Validation failed, check private log")
        require(base.read_bytes() == original, "Concurrent change detected")
        backup.write_bytes(original)
        shutil.copymode(base, prospective)
        shutil.chown(prospective, base.stat().st_uid, base.stat().st_gid)
        prospective.replace(base)
        if not run("systemctl", "reload", "caddy"):
            base.write_bytes(original)
            require(run("systemctl", "reload", "caddy"), "Check Caddy reload and backup")
            raise SystemExit("Restored previous configuration")
        print("Site validated and reloaded")


if __name__ == "__main__":
    main(sys.argv[1])
