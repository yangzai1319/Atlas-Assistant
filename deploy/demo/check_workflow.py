"""Run inside the gateway with a temporary DB. Real inference requires --live."""
import asyncio
import os
import secrets
import sys
import tempfile
import uuid
from pathlib import Path

import httpx

from app.demo import create_app, digest


async def main(live):
    access, bootstrap = (secrets.token_urlsafe(40) for _ in range(2))
    os.environ.update(ATLAS_ACCESS_HASH=digest(access), ATLAS_TEACHER_HASH=digest(bootstrap))
    assert os.environ.get('ATLAS_RUNNER_MODE', 'codex') == 'codex'
    with tempfile.TemporaryDirectory() as root:
        app = create_app(database=Path(root)/'acceptance.sqlite3')
        async with app.router.lifespan_context(app), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url='http://localhost/demo/') as client:
            async def post(route, auth=None, **body):
                r = await client.post(route, headers=auth, json=body)
                assert r.status_code == 200, (route, r.status_code)
                return r.json()

            async def state(auth):
                return (await client.get('state', headers=auth)).raise_for_status().json()

            # Start from a teacher activated on an older client. The new web
            # sessions must reuse this account without a device ID or an invite.
            original = await post('login', key=access, name='Teacher', invite=bootstrap)
            teacher = {'Authorization': 'Bearer ' + original['token']}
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
            invite = await post('invites',teacher,project_ids=['research'])
            joined = await post('login', name='Student', key=secrets.token_urlsafe(16), invite=invite['invite'])
            student = {'Authorization': 'Bearer ' + joined['token']}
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
            if live:
                task = await post('tasks',student,request_id=str(uuid.uuid4()),project_id='research',
                                  domain='weekly',report_id=rid,prompt='根据周报，用中文一句话写下完成次数和下周计划。')
                async with asyncio.timeout(330):
                    while True:
                        t = (await state(student))['tasks'][0]
                        assert t['id']==task['id']
                        if t['status'] not in ('running','queued'):
                            break
                        await asyncio.sleep(1)
                print('weekly', t['status'], 'progress', len(t['progress']), 'result chars', len(t['result']))
                assert t['status']=='done' and '周报助手已完成' in t['progress']
                assert ('八' in t['result'] or '8' in t['result']) and '复核' in t['result']
                print('PASS live report context, specialist completion and delivery')
            await post('reports/'+rid+'/review',teacher,decision='revise',feedback='补充条件')
            revised = await post('reports',student,request_id=str(uuid.uuid4()), project_id='research',
                                 title='修订', progress='已补充测量条件。', blockers='', plan='复核两项。', previous_id=rid)
            await post('reports/'+revised['id']+'/review',teacher,decision='accepted',feedback='已确认')
            assert [r['status'] for r in (await state(student))['reports']]==['accepted','superseded']
            print('PASS isolated gateway invite, submission, review, revision and acceptance')


if __name__ == '__main__':
    assert sys.argv[1:] in ([], ['--live'])
    asyncio.run(main('--live' in sys.argv))
