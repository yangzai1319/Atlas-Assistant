"""Host-side socket launcher. Accept two hashes, never a command or a path."""
import os
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

BASE = Path.cwd()
RELEASE = Path(__file__).resolve().parent
SOCKET = BASE / "launch"
MODEL = os.getenv("ATLAS_MODEL", "group/atlas")
slots = threading.BoundedSemaphore(8)


def serve(conn):
    with conn:
        if not slots.acquire(False):
            return
        try:
            conn.settimeout(5)
            line = conn.makefile("rb", buffering=0).readline(67)
            if not re.fullmatch(rb"[0-9a-f]{32} [0-9a-f]{32}\n", line):
                return
            owner, scope = line.decode().split()
            conn.settimeout(None)
            root = BASE / "students" / owner / scope
            data = root / "home"
            data.mkdir(exist_ok=True, mode=0o700)
            os.chown(data, 10001, 10001)
            name = "atlas-worker-" + owner
            cmd = ["docker", "run", "--pull=never", "--rm", "-i", "--init", "--name", name,
                   "--user=10001:10001", "--network=none", "--read-only", "--cap-drop=ALL",
                   "--security-opt=no-new-privileges:true", "--cgroup-parent=agent.slice",
                   "--cpuset-cpus=11-16", "--cpus=1", "--pids-limit=160", "--memory=896m",
                   "--memory-swap=896m", "--log-driver=none",
                   "--tmpfs=/tmp:rw,nosuid,nodev,size=64m,mode=1777",
                   "-v", f"{data}:/home/student:Z",
                   "-v", f"{BASE}/relay:/relay:ro,z",
                   "-v", f"{BASE}/runtime/codex:/usr/local/bin/codex:ro,z",
                   "-v", f"{BASE}/runtime/site-packages:/packages:ro,z",
                   "-v", f"{RELEASE}/app:/service/app:ro,z",
                   "-v", f"{RELEASE}/config.toml:/config.toml:ro,z",
                   "-e", "HOME=/home/student", "-e", "CODEX_HOME=/home/student/codex",
                   "-e", "CODEX_SQLITE_HOME=/home/student/state", "-e", "PYTHONPATH=/packages:/service",
                   "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "ATLAS_MODEL=" + MODEL,
                   "python:3.12-slim", "python", "-m", "app.demo_worker"]
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=conn)
            def monitor():
                proc.wait()
                try:
                    conn.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            threading.Thread(target=monitor, daemon=True).start()
            try:
                conn.settimeout(320)
                while buf := conn.recv(65536):
                    proc.stdin.write(buf)
                    proc.stdin.flush()
            finally:
                proc.stdin.close()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    subprocess.run(["docker", "kill", name], stdout=subprocess.DEVNULL, timeout=10)
                    proc.wait(timeout=5)
        except (OSError, subprocess.SubprocessError) as exc:
            print(type(exc).__name__, file=sys.stderr)
        finally:
            slots.release()


if __name__ == "__main__":
    # The trusted coordinator listens inside its own SELinux domain.
    while True:
        for path in SOCKET.glob("*.sock"):
            if not re.fullmatch(r"[0-9a-f]{32}\.sock", path.name) or not path.is_socket():
                continue
            stream = socket.socket(socket.AF_UNIX)
            try:
                stream.connect(str(path))
            except OSError:
                stream.close()
                continue
            path.unlink(missing_ok=True)
            threading.Thread(target=serve, args=(stream,), daemon=True).start()
        time.sleep(0.08)
