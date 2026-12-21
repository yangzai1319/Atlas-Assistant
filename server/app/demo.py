"""Atlas demo entry point. No personal Atlas routes, mailbox or global memory."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from app.demo_dispatch import PERSONAL, choose_domains, needs_review, run_queue


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class Input(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class Login(Input):
    name: str = Field(min_length=1, max_length=48)
    key: str = Field(max_length=256, repr=False)
    invite: str | None = Field(default=None, max_length=256, repr=False)
    device: str | None = Field(default=None, max_length=256, repr=False)


class Projects(Input):
    project_ids: list[str] = Field(max_length=50)


class Project(Input):
    name: str = Field(min_length=1, max_length=80)


class Message(Input):
    request_id: UUID
    project_id: str | None = None
    domain: str = "auto"
    prompt: str = Field(min_length=1, max_length=10000)


class Text(Input):
    text: str = Field(min_length=1, max_length=4000)


def create_app(*, database: Path | None = None, transport=None) -> FastAPI:
    # A single gateway process owns the queue. Transactions never span an await.
    def rows(query, args=()):
        return [dict(r) for r in db.execute(query, args)]

    def one(query, args=()):
        return db.execute(query, args).fetchone()

    @asynccontextmanager
    async def lifespan(app):
        nonlocal db, clock, key_hash, mode, bootstrap_hash
        key_hash = os.environ['ATLAS_ACCESS_HASH']
        bootstrap_hash = os.environ['ATLAS_TEACHER_HASH']
        mode = os.environ.get('ATLAS_RUNNER_MODE', 'codex')
        token = os.environ['ATLAS_RUNNER_TOKEN']
        if (not all(re.fullmatch('[0-9a-f]{64}', h) and h != digest('') for h in (key_hash, bootstrap_hash))
                or key_hash == bootstrap_hash or len(token) < 32 or mode not in ('codex', 'mock')):
            raise RuntimeError('请检查 Demo 身份配置和运行模式')
        clock = asyncio.Event()
        path = database or Path(os.environ.get('ATLAS_DATA_DIR', '/data')) / 'demo.sqlite3'
        path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(path)
        db.row_factory = sqlite3.Row
        db.executescript(Path(__file__).with_name('demo.sql').read_text(encoding='utf-8'))
        with db:
            if not one("SELECT id FROM members WHERE role='teacher'"):
                db.execute("DELETE FROM invites WHERE role='teacher'")
                db.execute("INSERT INTO invites VALUES (?, 'teacher','[]',NULL)", (bootstrap_hash,))
            db.execute("UPDATE tasks SET status='failed',result='执行期间服务重启，请重新提交。' WHERE status='running'")
        async with httpx.AsyncClient(base_url=os.environ.get('ATLAS_RUNNER_URL', 'http://runner:8090'),
                                     transport=transport, trust_env=False, timeout=360,
                                     headers={'Authorization': 'Bearer ' + token}) as client:
            worker = asyncio.create_task(run_queue(db, client, clock))
            try:
                yield
            finally:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)
                db.close()

    db = clock = key_hash = bootstrap_hash = mode = None
    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(CORSMiddleware, allow_origins=['tauri://localhost', 'https://tauri.localhost',
        'http://tauri.localhost','http://localhost:1420','http://127.0.0.1:1420'],
        allow_methods=['GET','POST','DELETE'], allow_headers=['Authorization','Content-Type'])

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request, exc):
        # FastAPI's default validation response echoes the invalid value (possibly a secret).
        return JSONResponse(status_code=422, content={'detail':'请检查输入内容和长度。'})

    @app.get('/health')
    async def health():
        return {'status':'ok','mode':mode}

    def project_ids(uid):
        return [r[0] for r in db.execute('SELECT project_id FROM membership WHERE member_id=?', (uid,))]

    def member_info(m):
        return dict(id=m['id'], name=m['name'], role=m['role'], project_ids=project_ids(m['id']))

    async def actor(authorization: str = Header(default='')):
        value = authorization.removeprefix('Bearer ')
        m = one("""SELECT m.*,s.hash AS session_hash,s.expires FROM sessions s
                   JOIN members m ON m.id=s.member_id WHERE s.hash=? AND s.expires>?""",
                (digest(value),time.time())) if value != authorization else None
        if not m:
            raise HTTPException(401, '请重新登录。')
        if m['role'] == 'revoked':
            raise HTTPException(403, '设备授权已撤销。')
        return m

    async def teacher(user=Depends(actor)):
        if user['role'] != 'teacher':
            raise HTTPException(403, '需要教师确认。')
        return user

    @app.post('/demo/login')
    async def login(data: Login):
        denied = HTTPException(401,'请检查访问密钥、设备和邀请是否有效。')
        if not hmac.compare_digest(key_hash, digest(data.key)):
            raise denied
        now = int(time.time())
        token = secrets.token_urlsafe(40)
        with db:
            if data.invite and not data.device:
                invite_hash = digest(data.invite)
                inv = one('SELECT * FROM invites WHERE hash=? AND (expires IS NULL OR expires>?)',
                          (invite_hash, time.time()))
                if not inv:
                    raise denied
                uid, device = uuid4().hex, secrets.token_urlsafe(40)
                db.execute('INSERT INTO members VALUES (?,?,?,?,?)',
                           (uid, data.name, inv['role'], digest(device), now))
                db.executemany('INSERT INTO membership VALUES (?,?)', [(uid,p) for p in json.loads(inv['projects'])])
                db.execute('DELETE FROM invites WHERE hash=?', (invite_hash,))
            elif data.device and not data.invite:
                device = data.device
                member = one("SELECT id FROM members WHERE device_hash=? AND role!='revoked'",
                             (digest(device),))
                if not member:
                    raise denied
                uid = member['id']
            else:
                raise denied
            db.execute('DELETE FROM sessions WHERE expires<=?', (now,))
            db.execute('INSERT INTO sessions VALUES (?,?,?)', (digest(token),uid,now + 12 * 3600))
        return {'token':token, 'device':device}

    @app.post('/demo/logout')
    async def logout(user=Depends(actor)):
        with db:
            db.execute('DELETE FROM sessions WHERE hash=?', (user['session_hash'],))
        return {'ok':True}

    def validate_ids(data):
        ids = set(data.project_ids)
        if ids - {r[0] for r in db.execute('SELECT id FROM projects')}:
            raise HTTPException(404,'课题不存在。')
        return sorted(ids)

    @app.post('/demo/invites')
    async def create_invite(data: Projects, user=Depends(teacher)):
        ids = validate_ids(data)
        if not ids:
            raise HTTPException(422,'请先选择课题。')
        invite = secrets.token_urlsafe(32)
        with db:
            db.execute('DELETE FROM invites WHERE expires<=?', (time.time(),))
            db.execute("INSERT INTO invites VALUES (?,'student',?,?)",(digest(invite),json.dumps(ids),int(time.time())+86400))
        return {'invite':invite}

    @app.post('/demo/projects')
    async def project(data: Project, user=Depends(teacher)):
        pid = uuid4().hex
        with db:
            if not db.execute('INSERT OR IGNORE INTO projects VALUES (?,?)',(pid,data.name)).rowcount:
                raise HTTPException(409,'课题名已存在。')
        return {'id':pid}

    @app.post('/demo/members/{uid}')
    async def assign(uid: str, data: Projects, user=Depends(teacher)):
        ids = validate_ids(data)
        with db:
            if not db.execute("UPDATE members SET role=? WHERE id=? AND role='student'",
                              ('student' if ids else 'revoked',uid)).rowcount:
                raise HTTPException(404,'没有可修改的成员。')
            db.execute('DELETE FROM membership WHERE member_id=?',(uid,))
            db.executemany('INSERT INTO membership VALUES (?,?)', [(uid,p) for p in ids])
            db.execute("""UPDATE tasks SET status='failed',result='成员权限已变更。'
                WHERE owner_id=? AND status IN ('queued','running') AND
                (?=0 OR (project_id IS NOT NULL AND project_id NOT IN
                    (SELECT project_id FROM membership WHERE member_id=?)))""", (uid,len(ids),uid))
        return {'ok':True}

    @app.get('/demo/state')
    async def state(user=Depends(actor)):
        uid = user['id']
        admin = user['role']=='teacher'
        allowed = 'SELECT project_id FROM membership WHERE member_id=:uid'
        args = {'uid':uid}
        condition = '(owner_id=:uid OR project_id IS NOT NULL)' if admin else f'owner_id=:uid AND (project_id IS NULL OR project_id IN ({allowed}))'
        tasks = rows(f'''SELECT t.*,m.name AS owner_name FROM tasks t JOIN members m ON m.id=t.owner_id
                         WHERE {condition} ORDER BY t.rowid DESC LIMIT 150''',args)
        for task in tasks:
            task['progress'] = json.loads(task['progress'])
        scope = '1' if admin else f'project_id IN ({allowed})'
        return dict(me=member_info(user),mode=mode,
            projects=rows('SELECT * FROM projects'+('' if admin else f' WHERE id IN ({allowed})'),args),
            members=[member_info(m) for m in db.execute("SELECT * FROM members WHERE role!='teacher'")] if admin else [],
            tasks=tasks, shares=rows(f'SELECT id,project_id,text FROM shares WHERE {scope} ORDER BY rowid DESC',args),
            rules=rows('SELECT * FROM rules ORDER BY rowid DESC') if admin else [])

    @app.get('/demo/events')
    async def events(user=Depends(actor)):
        async def stream():
            last, idle = -1, 0
            while time.time() < user['expires']:
                if not one("""SELECT 1 FROM sessions s JOIN members m ON m.id=s.member_id
                              WHERE s.hash=? AND m.role!='revoked'""",(user['session_hash'],)):
                    yield 'event: revoked\ndata: 0\n\n'
                    break
                if last != db.total_changes:
                    last = db.total_changes
                    yield f'data: {last}\n\n'
                elif idle % 25 == 0:
                    yield ': keepalive\n\n'
                idle += 1
                await asyncio.sleep(.5)
        return StreamingResponse(stream(),media_type='text/event-stream',headers={'Cache-Control':'no-store','X-Accel-Buffering':'no'})

    @app.post('/demo/tasks')
    async def submit(data: Message, user=Depends(actor)):
        pid, uid = data.project_id, user['id']
        if pid is None:
            if data.domain not in PERSONAL:
                raise HTTPException(422,'个人任务请选择论文、文献与方案、知识管理或行政办公。')
        elif not one('SELECT 1 FROM projects WHERE id=?',(pid,)) or (
                user['role'] != 'teacher' and pid not in project_ids(uid)):
            raise HTTPException(403,'没有该课题的访问权限。')
        request_id = str(data.request_id)
        prev = one('SELECT * FROM tasks WHERE owner_id=? AND request_id=?',(uid,request_id))
        if prev:
            if (prev['project_id'],prev['domain'],prev['prompt']) != (pid,data.domain,data.prompt):
                raise HTTPException(409,'该请求编号已用于其他消息。')
            return {'id':prev['id']}
        domains = choose_domains(data.domain,data.prompt)
        if not domains:
            raise HTTPException(422,'请选择可用的领域。')
        if one("SELECT count(*) FROM tasks WHERE owner_id=? AND status IN ('queued','running')",(uid,))[0]>=4:
            raise HTTPException(429,'请等待当前任务完成后再提交。')
        tid = uuid4().hex
        lane = ':'.join([uid,pid or 'personal',*domains])
        review = user['role']=='student' and needs_review(data.prompt)
        if review and not pid:
            raise HTTPException(422,'此事项需要教师确认，请选择所属课题再提交。')
        with db:
            db.execute('''INSERT INTO tasks(id,request_id,owner_id,project_id,lane_id,domain,prompt,status,result,created_at)
                         VALUES(?,?,?,?,?,?,?,?,?,?)''', (tid,request_id,uid,pid,lane,data.domain,data.prompt,
                         'review' if review else 'queued','已提交教师确认。' if review else '',
                         datetime.now(timezone.utc).isoformat()))
        clock.set()
        return {'id':tid}

    def project_task(tid):
        task = one('SELECT * FROM tasks WHERE id=? AND project_id IS NOT NULL',(tid,))
        if not task:
            raise HTTPException(404,'未找到课题任务。')
        return task

    @app.post('/demo/tasks/{tid}/reply')
    async def reply(tid: str, data: Text, user=Depends(teacher)):
        t = project_task(tid)
        if t['status'] in ('queued','running'):
            raise HTTPException(409,'请等待任务完成。')
        with db:
            db.execute("UPDATE tasks SET reply=?,status='answered' WHERE id=?",(data.text,tid))
        return {'ok':True}

    @app.post('/demo/tasks/{tid}/share')
    async def share(tid: str, data: Text, user=Depends(teacher)):
        t = project_task(tid)
        sid = uuid4().hex
        with db:
            db.execute('INSERT INTO shares VALUES (?,?,?,?)',(sid,t['project_id'],tid,data.text))
        return {'id':sid}

    @app.delete('/demo/shares/{sid}')
    async def unshare(sid: str, user=Depends(teacher)):
        with db:
            if not db.execute('DELETE FROM shares WHERE id=?',(sid,)).rowcount:
                raise HTTPException(404,'共享内容已撤回。')
        return {'ok':True}

    @app.post('/demo/tasks/{tid}/rule')
    async def propose(tid: str, data: Text, user=Depends(teacher)):
        t = project_task(tid)
        rid = uuid4().hex
        with db:
            version = one('SELECT COALESCE(MAX(version),0)+1 FROM rules WHERE project_id=?',(t['project_id'],))[0]
            db.execute("INSERT INTO rules VALUES (?,?,?,?,'pending',?)",(rid,t['project_id'],tid,data.text,version))
        return {'id':rid}

    @app.post('/demo/rules/{rid}/activate')
    async def activate(rid: str, user=Depends(teacher)):
        rule = one('SELECT * FROM rules WHERE id=?',(rid,))
        if not rule:
            raise HTTPException(404,'该规则版本不存在。')
        with db:
            db.execute("UPDATE rules SET status='retired' WHERE project_id=? AND status='active'",(rule['project_id'],))
            db.execute("UPDATE rules SET status='active' WHERE id=?",(rid,))
            db.execute('INSERT INTO activations VALUES (?,?,?)',(rid,user['id'],time.time()))
        return {'ok':True}

    # Only the dedicated, pre-built demo client may be served by this process.
    if static_dir := os.getenv('ATLAS_STATIC_DIR'):
        app.mount('/', StaticFiles(directory=static_dir, html=True), name='client')
    return app


app = create_app()
