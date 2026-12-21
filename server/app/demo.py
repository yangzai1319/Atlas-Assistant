"""Atlas demo entry point. No personal Atlas routes, mailbox or global memory."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

import httpx
from fastapi import Cookie, Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from app.demo_dispatch import PERSONAL, choose_domains, needs_review, run_queue
from app.demo_plans import init_plans, register_plans, visible_plans
from app.demo_notes import init_notes, register_notes, visible_notes
from app.demo_meetings import init_meetings, register_meetings, meeting_sources
from app.demo_reports import init_reports, register_reports, visible_reports


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class Input(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class Login(Input):
    name: str = Field(default="", max_length=48)
    key: str = Field(min_length=1, max_length=256, repr=False)
    invite: str | None = Field(default=None, max_length=256, repr=False)
    device: str | None = Field(default=None, max_length=256, repr=False)


class Projects(Input):
    project_ids: list[str] = Field(max_length=50)


class Preferences(Input):
    style: Literal['adaptive','brief','explain','actions']
    review: StrictBool
    version: int = Field(ge=0, le=2147483647, strict=True)


class Project(Input):
    name: str = Field(min_length=1, max_length=80)


class Message(Input):
    request_id: UUID
    project_id: str | None = None
    parent_id: str | None = Field(default=None, pattern='^[0-9a-f]{32}$')
    report_id: str | None = Field(default=None, pattern='^[0-9a-f]{32}$')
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
        init_reports(db)
        init_plans(db)
        init_notes(db)
        init_meetings(db)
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
        allow_methods=['GET','POST','DELETE'], allow_headers=['Authorization','Content-Type','X-Atlas-Member'])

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

    async def actor(request: Request, authorization: str | None = Header(default=None),
                    atlas_demo_session: str | None = Cookie(default=None)):
        if authorization is not None:
            value = authorization[7:] if authorization.startswith('Bearer ') else ''
        else:
            value = atlas_demo_session if request.headers.get('x-atlas-web') == '1' else None
        m = one("""SELECT m.*,s.hash AS session_hash,s.expires FROM sessions s
                   JOIN members m ON m.id=s.member_id WHERE s.hash=? AND s.expires>?""",
                (digest(value),time.time())) if value else None
        if not m:
            raise HTTPException(401, '请重新登录。')
        if request.headers.get('x-atlas-member', m['id']) != m['id']:
            raise HTTPException(401, '当前浏览器已切换身份，请刷新页面。')
        if m['role'] == 'revoked':
            raise HTTPException(403, '设备授权已撤销。')
        return m

    async def teacher(user=Depends(actor)):
        if user['role'] != 'teacher':
            raise HTTPException(403, '需要教师确认。')
        return user

    @app.get('/demo/session')
    async def session(user=Depends(actor)):
        return {'id': user['id'], 'role': user['role'], 'expires': user['expires']}

    password_workers = asyncio.Semaphore(2)

    async def password_hash(password, salt):
        async with password_workers:
            return await asyncio.to_thread(hashlib.scrypt, password.encode(), salt=salt,
                                           n=2**15, r=8, p=3, dklen=32, maxmem=64 * 1024**2)

    @app.post('/demo/login')
    async def login(data: Login, request: Request, response: Response):
        web = request.headers.get('x-atlas-web') == '1'
        master = hmac.compare_digest(key_hash, digest(data.key))
        denied = HTTPException(401, '请检查登录密钥、个人密码或邀请是否有效。')
        if data.device and data.invite:
            raise denied
        device = data.device
        salt = verifier = None
        if data.invite:
            invite_hash = digest(data.invite)
            inv = one("SELECT * FROM invites WHERE hash=? AND (expires IS NULL OR expires>?)",
                      (invite_hash, time.time()))
            if not inv or not data.name or inv['role'] not in ('teacher','student'):
                raise denied
            if inv['role'] == 'student':
                if master or len(data.key) < 8:
                    raise HTTPException(422, '请为学生身份设置独立的个人密码，至少 8 位。')
                salt = secrets.token_bytes(16)
                verifier = await password_hash(data.key, salt)
            elif not master:
                raise denied
            uid, device = uuid4().hex, secrets.token_urlsafe(40)
        elif device:
            member = one("""SELECT m.id,m.role,p.salt,p.verifier FROM members m
                            LEFT JOIN student_passwords p ON m.id=p.member_id
                            WHERE m.device_hash=? AND m.role IN ('teacher','student')""",
                         (digest(device),))
            if not member:
                raise denied
            uid = member['id']
            if member['role'] == 'student':
                if master or not member['salt']:
                    raise denied
                check = await password_hash(data.key, member['salt'])
                if not hmac.compare_digest(check, member['verifier']):
                    raise denied
            elif not master:
                raise denied
        elif master:
            # Older installations may have distributed the original shared key.
            if one("""SELECT 1 FROM members m LEFT JOIN student_passwords p ON p.member_id=m.id
                      WHERE m.role!='teacher' AND p.member_id IS NULL LIMIT 1"""):
                raise HTTPException(409, '此空间存在旧版学生身份，请先分离师生密钥。')
            member = one("SELECT id FROM members WHERE role='teacher'")
            uid = member['id'] if member else uuid4().hex
        else:
            raise denied

        now = int(time.time())
        token = secrets.token_urlsafe(40)
        with db:
            if data.invite:
                # Recheck after the password work. Another request may have consumed the invite.
                if not db.execute("DELETE FROM invites WHERE hash=? AND (expires IS NULL OR expires>?)",
                                  (invite_hash, now)).rowcount:
                    raise denied
                db.execute('INSERT INTO members VALUES (?,?,?,?,?)',
                           (uid, data.name, inv['role'], digest(device), now))
                if verifier is not None:
                    db.execute('INSERT INTO student_passwords VALUES (?,?,?)', (uid,salt,verifier))
                db.executemany('INSERT INTO membership VALUES (?,?)', [(uid,p) for p in json.loads(inv['projects'])])
            elif not device and not member:
                db.execute('INSERT INTO members VALUES (?,?,?,?,?)',
                           (uid, data.name or '教师', 'teacher', digest(secrets.token_urlsafe(40)), now))
                db.execute("DELETE FROM invites WHERE role='teacher'")
            current = one("SELECT id,role,name FROM members WHERE id=? AND role IN ('teacher','student')", (uid,))
            if not current:
                raise denied
            db.execute('DELETE FROM sessions WHERE expires<=?', (now,))
            if web and request.cookies.get('atlas_demo_session'):
                db.execute('DELETE FROM sessions WHERE hash=?', (digest(request.cookies['atlas_demo_session']),))
            db.execute('INSERT INTO sessions VALUES (?,?,?)', (digest(token),uid,now + 12 * 3600))
        response.headers['Cache-Control'] = 'no-store'
        result = dict(current)
        if device:
            result['device'] = device
        if web:
            response.set_cookie('atlas_demo_session', token, max_age=12 * 3600, httponly=True,
                                secure=mode != 'mock' or request.url.scheme == 'https',
                                samesite='strict', path='/demo')
        else:
            result['token'] = token
        return result

    @app.post('/demo/logout')
    async def logout(request: Request, response: Response, user=Depends(actor)):
        with db:
            db.execute('DELETE FROM sessions WHERE hash=?', (user['session_hash'],))
        if 'authorization' not in request.headers:
            response.delete_cookie('atlas_demo_session', path='/demo', httponly=True,
                                   secure=mode != 'mock' or request.url.scheme == 'https', samesite='strict')
        return {'ok':True}

    @app.post('/demo/logout-others')
    async def logout_others(user=Depends(actor)):
        with db:
            count = db.execute("DELETE FROM sessions WHERE member_id=? AND hash!=? AND expires>?",
                               (user['id'], user['session_hash'], time.time())).rowcount
        return {'count': count}

    def validate_ids(data):
        ids = set(data.project_ids)
        if ids - {r[0] for r in db.execute('SELECT id FROM projects')}:
            raise HTTPException(404,'课题不存在。')
        return sorted(ids)

    def preferences(uid):
        row = one('SELECT style,review,version FROM assistant_preferences WHERE member_id=?',(uid,))
        if not row:
            return dict(style='adaptive', review=False, version=0)
        return dict(row, review=bool(row['review']))

    @app.post('/demo/preferences')
    async def edit_preferences(data: Preferences, user=Depends(actor)):
        uid = user['id']
        with db:
            if data.version != preferences(uid)['version']:
                raise HTTPException(409, '其他设备已更新偏好，请重新打开设置。')
            db.execute('''INSERT INTO assistant_preferences(member_id,style,review,version) VALUES (?,?,?,1)
                          ON CONFLICT(member_id) DO UPDATE SET style=excluded.style,review=excluded.review,
                          version=assistant_preferences.version+1''', (uid,data.style,data.review))
        return preferences(uid)

    @app.post('/demo/invites')
    async def create_invite(data: Projects, user=Depends(teacher)):
        ids = validate_ids(data)
        if not ids:
            raise HTTPException(422,'请先选择课题。')
        invite = secrets.token_urlsafe(32)
        with db:
            db.execute('DELETE FROM invites WHERE expires<=?', (time.time(),))
            db.execute("INSERT INTO invites VALUES (?,'student',?,?)",(digest(invite),json.dumps(ids),int(time.time())+86400))
            handle = db.execute('INSERT INTO invite_handles(invite_hash) VALUES (?)', (digest(invite),)).lastrowid
        return {'invite':invite, 'id':handle}

    @app.delete('/demo/invites/{handle}')
    async def revoke_invite(handle: int, user=Depends(teacher)):
        with db:
            if not db.execute("""DELETE FROM invites WHERE role='student' AND hash=(
                    SELECT invite_hash FROM invite_handles WHERE id=?)""", (handle,)).rowcount:
                raise HTTPException(404, '该邀请已失效。')
        return {'ok':True}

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
        tasks = rows(f'''SELECT t.*,m.name AS owner_name,l.parent_id,l.report_id,l.source_ids,
                                l.rule_version,l.unavailable FROM tasks t JOIN members m ON m.id=t.owner_id
                         LEFT JOIN task_links l ON l.task_id=t.id
                         WHERE {condition} ORDER BY t.rowid DESC LIMIT 150''',args)
        scope = '1' if admin else f'project_id IN ({allowed})'
        shares = rows(f'SELECT id,project_id,text FROM shares WHERE {scope} ORDER BY rowid DESC',args)
        citations = {s['id']: s for s in shares}
        for task in tasks:
            task['progress'] = json.loads(task['progress'])
            source_ids = json.loads(task.pop('source_ids') or '[]')
            task['unavailable'] = bool(task['unavailable']) or any(s not in citations for s in source_ids)
            task['sources'] = []
            task['meeting_reports'] = (meeting_sources(db, task['id'])
                                       if admin and task['lane_id'].endswith(':meeting:' + task['id']) else [])
            if task['unavailable']:
                task.update(result='引用的共享资料已撤回。请按现有资料重新提问。', reply='')
            else:
                task['sources'] = [{'id':s, 'text':citations[s]['text'][:120]} for s in source_ids]
        invitations = []
        if admin:
            invitations = [dict(id=h,project_ids=json.loads(p),expires=e) for h,p,e in db.execute('''
                SELECT h.id,i.projects,i.expires FROM invites i JOIN invite_handles h ON h.invite_hash=i.hash
                WHERE i.role='student' AND i.expires>? ORDER BY h.id DESC''',(time.time(),))]
        return dict(me=member_info(user),mode=mode,preferences=preferences(uid),
            session_count=one('SELECT count(*) FROM sessions WHERE member_id=? AND expires>?',
                              (uid,time.time()))[0],
            projects=rows('SELECT * FROM projects'+('' if admin else f' WHERE id IN ({allowed})'),args),
            members=[member_info(m) for m in db.execute("SELECT * FROM members WHERE role!='teacher'")] if admin else [],
            tasks=tasks, shares=shares, invitations=invitations,
            rules=rows('SELECT * FROM rules ORDER BY rowid DESC') if admin else [],
            reports=visible_reports(db, user), plans=visible_plans(db, user),
            archived_plans=visible_plans(db, user, archived=True), notes=visible_notes(db, user))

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
        prev = one('''SELECT t.*,l.parent_id,l.report_id FROM tasks t LEFT JOIN task_links l ON t.id=l.task_id
                      WHERE owner_id=? AND request_id=?''',(uid,request_id))
        if prev:
            if one('SELECT 1 FROM meetings WHERE task_id=?', (prev['id'],)):
                raise HTTPException(409,'该请求编号已用于组会。')
            if (prev['project_id'],prev['domain'],prev['prompt'],prev['parent_id'],prev['report_id']) != (
                    pid,data.domain,data.prompt,data.parent_id,data.report_id):
                raise HTTPException(409,'该请求编号已用于其他消息。')
            return {'id':prev['id']}
        if data.report_id:
            if data.domain != 'weekly' or not pid:
                raise HTTPException(422,'周报预审需要选择原课题和周报助手。')
            if not one('''SELECT id FROM reports WHERE id=? AND project_id=?
                          AND (owner_id=? OR ?='teacher')''',(data.report_id,pid,uid,user['role'])):
                raise HTTPException(404,'未找到可预审的周报。')
            if one('''SELECT 1 FROM task_links l JOIN tasks t ON t.id=l.task_id
                      WHERE l.report_id=? AND t.owner_id=? AND t.status IN ('queued','running')''',
                   (data.report_id,uid)):
                raise HTTPException(409,'此版周报正在预审，请稍候。')
        domains = choose_domains(data.domain,data.prompt)
        if not domains:
            raise HTTPException(422,'请选择可用的领域。')
        if one("SELECT count(*) FROM tasks WHERE owner_id=? AND status IN ('queued','running')",(uid,))[0]>=4:
            raise HTTPException(429,'请等待当前任务完成后再提交。')
        tid = uuid4().hex
        lane = ':'.join([uid,pid or 'personal',*domains])
        if data.report_id:
            lane += ':report:' + data.report_id
        if data.parent_id:
            parent = one('''SELECT t.* FROM tasks t LEFT JOIN task_links l ON t.id=l.task_id
                WHERE t.id=? AND t.owner_id=? AND t.project_id IS ? AND t.domain=? AND l.report_id IS ?
                AND t.status IN ('done','answered') AND COALESCE(l.unavailable,0)=0''',
                (data.parent_id,uid,pid,data.domain,data.report_id))
            if not parent:
                raise HTTPException(404,'原任务不可用，请重新提问。')
            lane = parent['lane_id']
        review = user['role']=='student' and needs_review(data.prompt)
        if review and not pid:
            raise HTTPException(422,'此事项需要教师确认，请选择所属课题再提交。')
        with db:
            db.execute('''INSERT INTO tasks(id,request_id,owner_id,project_id,lane_id,domain,prompt,status,result,created_at)
                         VALUES(?,?,?,?,?,?,?,?,?,?)''', (tid,request_id,uid,pid,lane,data.domain,data.prompt,
                         'review' if review else 'queued','已提交教师确认。' if review else '',
                         datetime.now(timezone.utc).isoformat()))
            db.execute('INSERT INTO task_links(task_id,parent_id,report_id) VALUES (?,?,?)',
                       (tid,data.parent_id,data.report_id))
        clock.set()
        return {'id':tid}

    @app.post('/demo/tasks/{tid}/cancel')
    async def cancel(tid: str, user=Depends(actor)):
        with db:
            if not db.execute("""UPDATE tasks SET status='cancelled',result='已停止任务。'
                              WHERE id=? AND owner_id=? AND status IN ('queued','running','review')""",
                              (tid,user['id'])).rowcount:
                raise HTTPException(409, '该任务已结束或不属于你。')
        clock.set()
        return {'ok':True}

    def project_task(tid):
        task = one('''SELECT t.* FROM tasks t LEFT JOIN task_links l ON t.id=l.task_id
                      WHERE t.id=? AND t.project_id IS NOT NULL AND t.status!='cancelled'
                      AND COALESCE(l.unavailable,0)=0''',(tid,))
        if not task:
            raise HTTPException(404,'未找到课题任务。')
        return task

    @app.post('/demo/tasks/{tid}/reply')
    async def reply(tid: str, data: Text, user=Depends(teacher)):
        t = project_task(tid)
        if t['status'] in ('queued','running'):
            raise HTTPException(409,'请等待任务完成。')
        with db:
            db.execute("""UPDATE tasks SET reply=?,status='answered',
                result=CASE WHEN status='review' THEN '' ELSE result END WHERE id=?""",(data.text,tid))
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
            db.execute('''WITH RECURSIVE affected(id) AS (
                    SELECT task_id FROM task_links,json_each(source_ids) WHERE value=?
                    UNION SELECT task_id FROM task_links JOIN affected ON parent_id=affected.id)
                UPDATE task_links SET unavailable=1 WHERE task_id IN (SELECT id FROM affected)''',(sid,))
            db.execute("""UPDATE tasks SET status='cancelled',result='引用的共享资料已撤回。'
                WHERE status IN ('queued','running','review') AND id IN (
                    SELECT task_id FROM task_links WHERE unavailable=1)""")
        clock.set()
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

    register_reports(app, actor, teacher, lambda: db)
    register_plans(app, actor, lambda: db)
    register_notes(app, actor, lambda: db)
    register_meetings(app, teacher, lambda: db, lambda: clock.set())

    # Only the dedicated, pre-built demo client may be served by this process.
    if static_dir := os.getenv('ATLAS_STATIC_DIR'):
        # Windows MIME mappings for module workers vary by browser installation.
        mimetypes.add_type("text/javascript", ".mjs")
        app.mount('/', StaticFiles(directory=static_dir, html=True), name='client')
    return app


app = create_app()
