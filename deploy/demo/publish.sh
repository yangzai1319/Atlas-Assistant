#!/usr/bin/env bash
# Run at the dedicated deployment root with <previous> <target>. Supply a verified archive.
set -euo pipefail
previous=${1:?previous release}
target=${2:?target release}
[[ "$previous" =~ ^[a-zA-Z0-9_-]+$ && "$target" =~ ^[a-zA-Z0-9_-]+$ && "$previous" != "$target" ]]
test "$(readlink current)" = "releases/$previous"
test -s "releases/$target.tar.gz"
test -f db/demo.sqlite3
exec 8>conf/publish.lock
flock -n 8
test "$(readlink current)" = "releases/$previous"
umask 022
mkdir "releases/$target"
tar -xzf "releases/$target.tar.gz" --no-same-owner -C "releases/$target"
next="releases/$target"
test -s "$next/dist/index.html"
test -s "$next/app/demo_reports.py"
test -s "$next/app/demo_plans.py"
test -s "$next/app/demo_notes.py"
test -s "$next/app/demo_meetings.py"
# Keep lazy chunks available for clients signed in before this update.
cp -an "current/dist/assets/." "$next/dist/assets/"
docker compose -f "$next/compose.yaml" config -q
test -s "$next/launcher.py"
test -s "$next/app/demo_worker.py"
test -s "$next/app/demo_proxy.py"
# New services are permitted. Never update the provider or its mounts.
python3 - "$next" <<'PY'
import json, os, subprocess, sys
def provider(folder):
    config=subprocess.check_output(["docker","compose","-f",os.path.realpath(folder)+"/compose.yaml","config","--format","json"])
    return json.loads(config)["services"]["magpie"]
if provider("current") != provider(sys.argv[1]):
    raise SystemExit("Unexpected provider change")
PY
install -d -m 0700 -o 10001 -g 10001 launch students relay
umask 077
python3 - "$target" <<'PY'
import pathlib,sqlite3,sys,time
path=pathlib.Path('conf')/('before-'+sys.argv[1]+'-'+str(int(time.time()))+'.sqlite3')
with sqlite3.connect('file:db/demo.sqlite3?mode=ro',uri=True) as db:
    active=db.execute("SELECT COUNT(*) FROM tasks WHERE status IN ('queued','running')").fetchone()[0]
    print('in flight',active)
    if active:
        raise SystemExit('Busy, retain staged release')
    upgrading = not db.execute("SELECT 1 FROM sqlite_master WHERE name='student_passwords'").fetchone()
    if upgrading and (db.execute("SELECT 1 FROM members WHERE role!='teacher'").fetchone() or
                      db.execute("SELECT 1 FROM invites WHERE role='student'").fetchone()):
        raise SystemExit('Separate any previously distributed access keys before upgrading')
    with sqlite3.connect(path) as dest:
        db.backup(dest)
        if dest.execute('PRAGMA quick_check').fetchone()[0]!='ok':
            raise SystemExit('Invalid backup')
    print('Verified backup',path)
PY
services=(runner gateway model-relay)
launcher_unit=/etc/systemd/system/atlas-demo-workers.service
install_launcher() {
    cat > "$launcher_unit" <<EOF
[Unit]
Description=Atlas isolated student workers
After=docker.service
Requires=docker.service

[Service]
WorkingDirectory=$PWD
ExecStart=/usr/bin/python3 $PWD/$1/launcher.py
Restart=always
RestartSec=2
Slice=agent.slice
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes
ProtectHome=yes
ProtectSystem=strict
ReadWritePaths=$PWD/students $PWD/launch
Environment=ATLAS_MODEL=$ATLAS_MODEL

[Install]
WantedBy=multi-user.target
EOF
    systemctl daemon-reload
    systemctl enable atlas-demo-workers.service
    systemctl restart atlas-demo-workers.service
    systemctl is-active --quiet atlas-demo-workers.service
}
ATLAS_MODEL=$(docker compose -f "$next/compose.yaml" config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["services"]["runner"]["environment"]["ATLAS_MODEL"])')
[[ "$ATLAS_MODEL" =~ ^[a-zA-Z0-9/_:.-]+$ ]]
ready() {
  for _ in $(seq 1 35); do
    if curl -fsS --max-time 3 http://127.0.0.1:18761/health 2>/dev/null | grep -q '"mode":"codex"' &&
      docker compose -f "$1/compose.yaml" exec -T gateway python -c 'import httpx; assert httpx.post("http://runner:8090/run",json={},timeout=3,trust_env=False).status_code==401' 2>/dev/null; then
      return 0
    fi
    sleep 1
  done
  return 1
}
restore() {
  trap - ERR
  echo 'Restoring previous release, preserving database'
  if test -s "releases/$previous/launcher.py"; then
    install_launcher "releases/$previous"
  else
    systemctl disable --now atlas-demo-workers.service || true
    docker compose -f "$next/compose.yaml" stop model-relay || true
    services=(runner gateway)
  fi
  docker compose -f "releases/$previous/compose.yaml" up -d --no-build --no-deps "${services[@]}"
  ready "releases/$previous"
  exit 1
}
trap restore ERR
install_launcher "$next"
docker compose -f "$next/compose.yaml" up -d --no-build --no-deps "${services[@]}"
ready "$next"
docker compose -f "$next/compose.yaml" exec -T runner python -c 'import asyncio; from app.demo_runner import _model_available; assert asyncio.run(_model_available()); print("Model route present")'
docker compose -f "$next/compose.yaml" exec -T runner python - <<'PY'
import asyncio, secrets, os
from app.demo_runner import Task, StudentRuntime, Session
async def main():
    task=Task(task_id=secrets.token_hex(16), owner_id=secrets.token_hex(16), role="student",
              scope="preflight", domains=["knowledge"], prompt="preflight", direct=True)
    runtime=StudentRuntime(task)
    try:
        model=os.environ["ATLAS_MODEL"]
        cwd=await runtime.open(model)
        await Session(runtime.proc,task,print).start(cwd,model)
        print("Isolated CLI ready")
    finally:
        await runtime.close()
asyncio.run(asyncio.wait_for(main(), 24))
PY
docker compose -f "$next/compose.yaml" exec -T gateway python - < "${ATLAS_VERIFY_SCRIPT:-conf/check_workflow.py}"
ln -s "$next" "next-$target"
mv -T "next-$target" current
trap - ERR
readlink current
docker compose -f "$next/compose.yaml" ps --format '{{.Service}} {{.State}} {{.Health}}'
