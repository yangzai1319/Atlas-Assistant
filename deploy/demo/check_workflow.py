"""Gateway acceptance, including two synthetic students. Only --live uses the runner."""
import asyncio
import json
import os
import re
import secrets
import sys
import tempfile
import uuid
from pathlib import Path

import httpx

from app.demo_accounts import digest


def bearer(login):
    return {'Authorization': 'Bearer ' + login['token']}


async def verify_approval(post, state, teacher, student, peer):
    await post('tasks', student, expected=403, request_id=str(uuid.uuid4()), project_id='research',
               domain='admin', prompt='整理合成日程。')
    submitted = await post('tasks', student, request_id=str(uuid.uuid4()), project_id='research',
                           domain='auto', prompt='请批准调整课题方向。')
    tid = submitted['id']

    async def visible(auth):
        return [t for t in (await state(auth))['tasks'] if t['id'] == tid]

    draft, = await visible(student)
    assert draft['status'] == 'draft', ('expected draft', draft['status'])
    assert not await visible(teacher) and not await visible(peer)
    confirm = f'tasks/{tid}/confirm'
    await post(confirm, teacher, expected=403, remarks='补充说明')
    await post(confirm, peer, expected=409, remarks='补充说明')
    await post(confirm, student, remarks='补充说明')
    await post(confirm, student, expected=409, remarks='重复确认')
    for auth in (student, teacher):
        review, = await visible(auth)
        assert review['status'] == 'review' and review['remarks'] == '补充说明'
    assert not await visible(peer)
    print('PASS student admin denial, private draft and explicit confirmation with remarks')
    return tid


async def verify_students(post, state, teacher, students, offline_release, review_id):
    # Use the same personal domain for both students. Only the parent can supply
    # the random code on turn two. Never log the prompts or returned answers.
    tags = ['QA' + secrets.token_hex(6).upper() for _ in students]
    previous = [None, None]
    lanes = []
    for turn in (1, 2):
        async def ask(index):
            prompt = (f'合成编号 {tags[index]}，请只回复这个编号。' if turn == 1 else
                      '上一轮的合成编号是什么？请在原编号末尾加上 -NEXT，只回复新编号。')
            body = dict(request_id=str(uuid.uuid4()), domain='knowledge',
                        parent_id=previous[index], prompt=prompt)
            submitted = await post('tasks', bearer(students[index]), **body)
            return submitted['id']

        ids = await asyncio.gather(ask(0), ask(1))
        assert ids[0] != ids[1]
        # The same domain can steer an active turn. A different domain must wait.
        await post('tasks', bearer(students[0]), expected=409, request_id=str(uuid.uuid4()),
                   domain='paper', prompt='整理合成摘要。')
        overlap = False
        async with asyncio.timeout(330 if offline_release is None else 10):
            while True:
                snapshots = await asyncio.gather(*(state(bearer(s)) for s in students))
                current = []
                for i, snapshot in enumerate(snapshots):
                    assert all(t['owner_id'] == students[i]['id'] for t in snapshot['tasks'])
                    tasks = [t for t in snapshot['tasks'] if t['id'] != review_id]
                    assert len(tasks) == turn
                    assert tags[1-i] not in json.dumps(snapshot), 'Other student code in state'
                    task = next(t for t in tasks if t['id'] == ids[i])
                    assert task['parent_id'] == previous[i] and task['domains'] == ['knowledge']
                    assert task['status'] in ('queued', 'running', 'done'), (turn, i, task['status'])
                    current.append(task)
                if all(t['status'] == 'running' and '正在启动 Codex 主助手' in t['progress']
                       for t in current):
                    overlap = True
                    if offline_release is not None:
                        offline_release.set()
                if all(t['status'] == 'done' for t in current):
                    break
                await asyncio.sleep(.02 if offline_release is not None else .25)
        assert overlap, f'No overlapping student execution in turn {turn}'
        for i, task in enumerate(current):
            assert tags[i] + ('-NEXT' if turn == 2 else '') in task['result'], (turn, i, 'wrong answer')
            if not task['direct']:
                assert '知识助手已完成' in task['progress']
        pair = [t['lane_id'] for t in current]
        assert pair[0] != pair[1] and (not lanes or pair == lanes)
        assert [t['id'] for t in (await state(teacher))['tasks']] == [review_id], 'Unexpected teacher tasks'
        if turn == 1:
            await post('tasks', bearer(students[1]), expected=404, request_id=str(uuid.uuid4()),
                       domain='knowledge', parent_id=ids[0], prompt='继续上一轮。')
        previous, lanes = ids, pair
        if turn == 1 and offline_release is not None:
            offline_release.clear()
        print('PASS concurrent students, isolated answers and task lanes, turn', turn)


def offline_runner(release):
    class Stream(httpx.AsyncByteStream):
        def __init__(self, events):
            self.events = events

        async def __aiter__(self):
            for kind, agent, text in self.events:
                yield (json.dumps(dict(type=kind, agent=agent, text=text)) + '\n').encode()
                # Both streams must reach the gateway before either can finish.
                if agent == 'main' and kind == 'progress':
                    await release.wait()

    async def respond(request):
        assert request.method == 'POST' and request.url.path == '/run'
        payload = json.loads(request.content)
        assert payload['role'] == 'student'
        prompt = payload['prompt']
        if payload['domains'] == ['weekly']:
            assert '完成八次记录。' in prompt and '复核两项。' in prompt
            domain, agent, result = 'weekly', '周报助手', '完成八次记录，下周复核两项。'
        else:
            assert payload['domains'] == ['knowledge']
            assert payload['scope'].startswith(payload['owner_id'] + ':personal:knowledge:')
            domain, agent = 'knowledge', '知识助手'
            (result,) = set(re.findall(r'QA[0-9A-F]{12}', prompt))
            if '-NEXT' in prompt:
                assert '答复 ' + result in prompt
                result += '-NEXT'
        events = [('progress', 'main', '正在启动 Codex 主助手')]
        if not payload['direct']:
            events.extend([('progress', domain, '已委派' + agent), ('progress', domain, agent + '已完成')])
        events.append(('result', 'main', result))
        return httpx.Response(200, stream=Stream(events))
    return httpx.MockTransport(respond)


async def main(live):
    if not __debug__:
        raise SystemExit('Acceptance requires assertions. Remove -O or PYTHONOPTIMIZE.')
    if os.environ.get('ATLAS_RUNNER_MODE', 'codex') != 'codex':
        raise SystemExit('Expected the gateway in codex mode.')
    if live:
        if os.environ.get('ATLAS_RUNNER_URL', 'http://runner:8090').rstrip('/') != 'http://runner:8090':
            raise SystemExit('Live acceptance requires the internal gateway runner.')
        if not os.environ.get('ATLAS_RUNNER_TOKEN'):
            raise SystemExit('Run --live inside the configured gateway.')
        release = transport = None
    else:
        os.environ.update(ATLAS_RUNNER_TOKEN=secrets.token_urlsafe(40), ATLAS_PROVISION='0',
                          ATLAS_RUNNER_URL='http://offline.invalid')
        release = asyncio.Event()
        transport = offline_runner(release)
    print('LIVE gateway runner' if live else 'OFFLINE simulated runner')
    access, bootstrap = (secrets.token_urlsafe(40) for _ in range(2))
    os.environ.update(ATLAS_ACCESS_HASH=digest(access), ATLAS_TEACHER_HASH=digest(bootstrap))
    from app.demo import create_app

    with tempfile.TemporaryDirectory() as root:
        app = create_app(database=Path(root)/'acceptance.sqlite3', transport=transport)
        async with app.router.lifespan_context(app), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url='http://localhost/demo/') as client:
            async def post(route, auth=None, expected=200, **body):
                r = await client.post(route, headers=auth, json=body)
                assert r.status_code == expected, (route, expected, r.status_code)
                return r.json()

            async def state(auth):
                return (await client.get('state', headers=auth)).raise_for_status().json()

            # Start from a teacher activated on an older client. The new web
            # sessions must reuse this account without a device ID or an invite.
            original = await post('login', key=access, name='Teacher', invite=bootstrap)
            teacher = bearer(original)
            prior = (await state(teacher))['me']
            assert prior['role'] == 'teacher' and prior['name'] == 'Teacher'
            pref = await post('preferences',teacher,style='brief',review=True,version=0)
            assert pref['version'] == 1 and (await state(teacher))['preferences'] == pref

            def browser():
                return httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url='https://localhost/demo/',
                                         headers={'X-Atlas-Web': '1'})

            async with browser() as laptop, browser() as phone:
                for device in (laptop, phone):
                    response = await device.post('login', json={'key': access})
                    assert response.status_code == 200
                    assert response.json() == {field: prior[field] for field in ('id', 'name', 'role')}
                    assert all(flag in response.headers['set-cookie'].lower() for flag in
                               ('secure', 'httponly', 'samesite=strict', 'path=/demo', 'max-age=43200'))
                    restored = (await device.get('session')).raise_for_status().json()
                    snapshot = (await device.get('state')).raise_for_status().json()
                    assert restored['id'] == prior['id'] and snapshot['me'] == prior
                    assert snapshot['preferences'] == pref
                assert (await state(teacher))['session_count'] == 3
                assert (await phone.post('logout', json={})).is_success
                assert (await phone.get('session')).status_code == 401
                assert (await laptop.get('session')).is_success
                assert (await post('logout-others', teacher))['count'] == 1
                assert (await laptop.get('session')).status_code == 401
            assert (await state(teacher))['me'] == prior
            print('PASS activated teacher, key-only web login, synced preferences, independent logout and revocation')
            students = []
            for suffix in ('a', 'b'):
                invite = await post('invites', teacher, project_ids=['research'])
                username, password = 'test-' + suffix, secrets.token_urlsafe(24)
                joined = await post('login', name='Student ' + suffix, username=username,
                                    key=password, invite=invite['invite'])
                assert joined['role'] == 'student' and joined['username'] == username
                async with browser() as device:
                    response = await device.post('login', json={'username': username.upper(), 'key': password})
                    assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
                    assert response.json() == {k: joined[k] for k in ('id', 'name', 'role', 'username')}
                    assert (await device.get('session')).raise_for_status().json()['id'] == joined['id']
                    if not students:
                        code = (await post('members/' + joined['id'] + '/reset-code', teacher))['code']
                        replacement = secrets.token_urlsafe(24)
                        reset = dict(username=username, key=replacement, code=code)
                        assert (await post('account/reset', **reset))['username'] == username
                        assert (await device.get('session')).status_code == 401
                        assert (await client.get('state', headers=bearer(joined))).status_code == 401
                        await post('account/reset', expected=401, **reset)
                        await post('login', expected=401, username=username, key=password)
                        restored = await post('login', username=username, key=replacement)
                        assert restored['id'] == joined['id']
                        joined = restored
                students.append(joined)
            assert students[0]['id'] != students[1]['id']
            print('PASS student username login, single-use reset and session invalidation')
            student = bearer(students[0])
            review_id = await verify_approval(post, state, teacher, student, bearer(students[1]))
            await verify_students(post, state, teacher, students, release, review_id)
            created = await post('plans', student, request_id=str(uuid.uuid4()), project_id='research',
                                 title='核对样本', due='')
            assert (await state(student))['plans'][0]['id'] == created['id']
            assert not (await state(teacher))['plans']
            await post('plans/'+created['id']+'/done', student, done=True)
            assert (await state(student))['plans'][0]['done']
            note = await post('notes', student, request_id=str(uuid.uuid4()), project_id=None,
                              title='整理记录', body='下次核对样本数量。')
            assert (await state(student))['notes'][0]['id'] == note['id']
            assert not (await state(teacher))['notes']
            assert (await state(student))['preferences']['version']==0
            print('PASS private planning and completion')
            report = await post('reports',student,request_id=str(uuid.uuid4()), project_id='research',
                                title='合成记录', progress='完成八次记录。', blockers='', plan='复核两项。')
            rid = report['id']
            assert (await state(teacher))['reports'][0]['id']==rid
            task = await post('tasks', student, request_id=str(uuid.uuid4()), project_id='research',
                              domain='weekly', report_id=rid,
                              prompt='根据周报，用中文分别概括完成次数和下周计划，保留原文动词。')
            async with asyncio.timeout(330 if live else 10):
                while True:
                    t, = [row for row in (await state(student))['tasks'] if row['id'] == task['id']]
                    assert t['report_id'] == rid
                    if t['status'] not in ('running', 'queued'):
                        break
                    await asyncio.sleep(1 if live else .02)
            print('weekly', t['status'], 'progress', len(t['progress']), 'result chars', len(t['result']))
            assert t['status'] == 'done' and '周报助手已完成' in t['progress']
            assert ('八' in t['result'] or '8' in t['result']) and '复核' in t['result']
            print('PASS report context, specialist completion and delivery')
            await post('reports/'+rid+'/review',teacher,decision='revise',feedback='补充条件')
            revised = await post('reports',student,request_id=str(uuid.uuid4()), project_id='research',
                                 title='修订', progress='已补充测量条件。', blockers='', plan='复核两项。', previous_id=rid)
            await post('reports/'+revised['id']+'/review',teacher,decision='accepted',feedback='已确认')
            assert [r['status'] for r in (await state(student))['reports']]==['accepted','superseded']
            print('PASS isolated gateway invite, submission, review, revision and acceptance')


if __name__ == '__main__':
    if sys.argv[1:] not in ([], ['--live']):
        raise SystemExit('Usage: check_workflow.py [--live]')
    asyncio.run(main(sys.argv[1:] == ['--live']))
