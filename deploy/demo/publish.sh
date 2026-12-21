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
cmp current/compose.yaml "$next/compose.yaml"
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
services=(gateway)
if ! cmp -s current/app/demo_runner.py "$next/app/demo_runner.py" || ! cmp -s current/config.toml "$next/config.toml"; then
    services=(runner gateway)
fi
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
  docker compose -f "releases/$previous/compose.yaml" up -d --no-build --no-deps "${services[@]}"
  ready "releases/$previous"
  exit 1
}
trap restore ERR
docker compose -f "$next/compose.yaml" up -d --no-build --no-deps "${services[@]}"
ready "$next"
docker compose -f "$next/compose.yaml" exec -T runner python -c 'import asyncio; from app.demo_runner import _model_available; assert asyncio.run(_model_available()); print("Model route present")'
docker compose -f "$next/compose.yaml" exec -T gateway python - < "${ATLAS_VERIFY_SCRIPT:-conf/check_workflow.py}"
ln -s "$next" "next-$target"
mv -T "next-$target" current
trap - ERR
readlink current
docker compose -f current/compose.yaml ps --format '{{.Service}} {{.State}} {{.Health}}'
