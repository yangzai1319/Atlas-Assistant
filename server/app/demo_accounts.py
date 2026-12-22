"""Student accounts share the original member, password, device and session records."""
from __future__ import annotations

import asyncio
from collections import OrderedDict
import hashlib
import hmac
import json
import secrets
import time
import unicodedata
from uuid import uuid4

from fastapi import Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class Input(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class Login(Input):
    name: str = Field(default="", max_length=48)
    key: str = Field(min_length=1, max_length=256, repr=False)
    invite: str | None = Field(default=None, max_length=256, repr=False)
    device: str | None = Field(default=None, max_length=256, repr=False)
    username: str | None = Field(default=None, min_length=1, max_length=48)


class Username(Input):
    username: str = Field(min_length=1, max_length=48)


class PasswordReset(Username):
    code: str = Field(min_length=1, max_length=64, repr=False)
    key: str = Field(min_length=1, max_length=256, repr=False)


def init_accounts(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS student_accounts(
            member_id TEXT PRIMARY KEY REFERENCES members(id),
            username TEXT NOT NULL, username_key TEXT NOT NULL UNIQUE
        );
        CREATE TABLE IF NOT EXISTS student_resets(
            member_id TEXT PRIMARY KEY REFERENCES members(id),
            code_hash TEXT NOT NULL UNIQUE, expires INTEGER NOT NULL
        );
    """)


def account_name(db, member_id) -> str | None:
    row = db.execute("SELECT username FROM student_accounts WHERE member_id=?", (member_id,)).fetchone()
    return row[0] if row else None


def _username_key(value):
    normalized = unicodedata.normalize("NFKC", value).strip()
    if not normalized or not normalized.isprintable() or len(normalized) > 48:
        raise HTTPException(422, "请使用 1 到 48 个可见字符作为用户名。")
    return normalized.casefold()


def _claim_username(db, uid, username):
    key = _username_key(username)
    existing = account_name(db, uid)
    if existing is not None:
        if _username_key(existing) != key:
            raise HTTPException(409, "已设置用户名，请刷新后查看。")
        return existing
    if not db.execute("""INSERT INTO student_accounts(member_id,username,username_key)
                         VALUES (?,?,?) ON CONFLICT(username_key) DO NOTHING""",
                      (uid, username, key)).rowcount:
        raise HTTPException(409, "该用户名已被使用，请换一个用户名后重试。")
    return username


def register_accounts(app, actor, teacher, db_factory, config):
    password_workers = asyncio.Semaphore(2)

    async def password_hash(password, salt):
        async with password_workers:
            return await asyncio.to_thread(hashlib.scrypt, password.encode(), salt=salt,
                                           n=2**15, r=8, p=3, dklen=32, maxmem=64 * 1024**2)

    # Single gateway process. Bound memory and count in-flight attempts before scrypt.
    attempts = OrderedDict()

    def reserve(request, target):
        host = request.client.host if request.client else ""
        now = time.monotonic()
        tickets = []
        for key, limit in (((host,), 60), ((host, digest(target)), 10)):
            bucket = attempts.get(key)
            if bucket is None or bucket[0] <= now:
                bucket = [now + 60, 0]
                attempts[key] = bucket
                if len(attempts) > 4096:
                    attempts.popitem(last=False)
            attempts.move_to_end(key)
            if bucket[1] >= limit:
                raise HTTPException(429, "尝试次数过多，请稍后再试。",
                                    headers={"Retry-After": str(int(bucket[0] - now) + 1)})
            tickets.append(bucket)
        for bucket in tickets:
            bucket[1] += 1
        return tickets

    async def new_password(key, master):
        if master or len(key) < 8:
            raise HTTPException(422, "请为学生身份设置独立的个人密码，至少 8 位。")
        salt = secrets.token_bytes(16)
        return salt, await password_hash(key, salt)

    @app.post('/demo/login')
    async def login(data: Login, request: Request, response: Response):
        db = db_factory()
        key_hash, mode = config()

        def one(query, args=()):
            return db.execute(query, args).fetchone()

        web = request.headers.get('x-atlas-web') == '1'
        master = hmac.compare_digest(key_hash, digest(data.key))
        denied = HTTPException(401, '请检查登录凭据或邀请是否有效。')
        if data.device and (data.invite or data.username):
            raise denied
        username_key = _username_key(data.username) if data.username else None
        device = data.device
        tickets = reserve(request, data.invite or device or username_key or "")
        verifier = None
        checked_salt = None
        if data.invite:
            invite_hash = digest(data.invite)
            inv = one("SELECT * FROM invites WHERE hash=? AND (expires IS NULL OR expires>?)",
                      (invite_hash, time.time()))
            if not inv or not data.name or inv['role'] not in ('teacher','student'):
                raise denied
            if inv['role'] == 'student':
                salt, verifier = await new_password(data.key, master)
            elif not master or username_key:
                raise denied
            uid, device = uuid4().hex, secrets.token_urlsafe(40)
        elif device or username_key:
            if device:
                member = one("""SELECT m.id,m.role,p.salt,p.verifier FROM members m
                                LEFT JOIN student_passwords p ON m.id=p.member_id
                                WHERE m.device_hash=? AND m.role IN ('teacher','student')""",
                             (digest(device),))
            else:
                member = one("""SELECT m.id,m.role,p.salt,p.verifier FROM student_accounts a
                                JOIN members m ON m.id=a.member_id
                                JOIN student_passwords p ON p.member_id=m.id
                                WHERE a.username_key=? AND m.role='student'""", (username_key,))
            if member and member['role'] == 'teacher':
                if not master:
                    raise denied
            else:
                # Unknown usernames do the same password work as existing students.
                checked_salt = member['salt'] if member else None
                check = await password_hash(data.key, checked_salt or bytes(16))
                if not member or not checked_salt or master or not hmac.compare_digest(check, member['verifier']):
                    raise denied
            uid = member['id']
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
                # A username conflict rolls back the entire invitation transaction.
                if not db.execute("DELETE FROM invites WHERE hash=? AND (expires IS NULL OR expires>?)",
                                  (invite_hash, now)).rowcount:
                    raise denied
                db.execute('INSERT INTO members VALUES (?,?,?,?,?)',
                           (uid, data.name, inv['role'], digest(device), now))
                if verifier is not None:
                    db.execute('INSERT INTO student_passwords VALUES (?,?,?)', (uid,salt,verifier))
                    _claim_username(db, uid, data.username or data.name)
                db.executemany('INSERT INTO membership VALUES (?,?)', [(uid,p) for p in json.loads(inv['projects'])])
                if inv['role'] == 'student':
                    from app.demo_dispatch import provision_student
                    provision_student(uid)
            elif checked_salt is not None:
                # A reset that completed during scrypt must also invalidate this login.
                if not one("""SELECT 1 FROM student_passwords p JOIN members m ON m.id=p.member_id
                              WHERE m.id=? AND m.role='student' AND p.salt=? AND p.verifier=?""",
                           (uid, checked_salt, check)):
                    raise denied
            elif not member:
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
        for ticket in tickets:
            ticket[1] -= 1
        response.headers['Cache-Control'] = 'no-store'
        result = dict(current)
        if current['role'] == 'student':
            result['username'] = account_name(db, uid)
        if device:
            result['device'] = device
        if web:
            response.set_cookie('atlas_demo_session', token, max_age=12 * 3600, httponly=True,
                                secure=mode != 'mock' or request.url.scheme == 'https',
                                samesite='strict', path='/demo')
        else:
            result['token'] = token
        return result

    @app.post('/demo/account/username')
    async def set_username(data: Username, user=Depends(actor)):
        if user['role'] != 'student':
            raise HTTPException(403, '仅学生可设置用户名。')
        db = db_factory()
        with db:
            return {'username': _claim_username(db, user['id'], data.username)}

    @app.post('/demo/members/{uid}/reset-code')
    async def issue_reset(uid: str, response: Response, user=Depends(teacher)):
        db = db_factory()
        code = secrets.token_hex(10).upper()
        expires = int(time.time()) + 15 * 60
        with db:
            if not db.execute("""INSERT INTO student_resets(member_id,code_hash,expires)
                                 SELECT id,?,? FROM members WHERE id=? AND role='student'
                                 ON CONFLICT(member_id) DO UPDATE SET
                                 code_hash=excluded.code_hash, expires=excluded.expires""",
                              (digest(code), expires, uid)).rowcount:
                raise HTTPException(404, '没有可重置密码的学生。')
        response.headers['Cache-Control'] = 'no-store'
        return {'code': '-'.join(code[i:i+4] for i in range(0, len(code), 4)), 'expires': expires}

    @app.post('/demo/account/reset')
    async def reset_password(data: PasswordReset, request: Request, response: Response):
        db = db_factory()
        key_hash, _ = config()
        username_key = _username_key(data.username)
        tickets = reserve(request, 'reset:' + username_key)
        code_hash = digest(data.code.replace('-', '').upper())
        denied = HTTPException(401, '请核对用户名和重置码，或向教师申请新的重置码。')
        row = db.execute("""SELECT r.member_id FROM student_resets r
                            JOIN members m ON m.id=r.member_id
                            LEFT JOIN student_accounts a ON a.member_id=m.id
                            WHERE r.code_hash=? AND r.expires>? AND m.role='student'
                            AND (a.username_key IS NULL OR a.username_key=?)""",
                         (code_hash, time.time(), username_key)).fetchone()
        if not row:
            raise denied
        uid = row[0]
        salt, verifier = await new_password(data.key, hmac.compare_digest(key_hash, digest(data.key)))
        with db:
            if not db.execute("""DELETE FROM student_resets WHERE member_id=? AND code_hash=? AND expires>?
                                 AND member_id IN (SELECT id FROM members WHERE role='student')""",
                              (uid, code_hash, time.time())).rowcount:
                raise denied
            username = _claim_username(db, uid, data.username)
            db.execute("""INSERT INTO student_passwords(member_id,salt,verifier) VALUES (?,?,?)
                          ON CONFLICT(member_id) DO UPDATE SET salt=excluded.salt,verifier=excluded.verifier""",
                       (uid, salt, verifier))
            db.execute('DELETE FROM sessions WHERE member_id=?', (uid,))
        for ticket in tickets:
            ticket[1] -= 1
        response.headers['Cache-Control'] = 'no-store'
        return {'username': username}
