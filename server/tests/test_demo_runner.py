"""Offline protocol tests. Never start the real CLI or use provider credentials."""

import asyncio
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import demo_runner as runner


BODY = {
    "task_id": "a1" * 16,
    "role": "student",
    "domains": ["paper", "weekly"],
    "scope": "opaque/private-scope",
    "prompt": "private user material",
}
AUTH = {"Authorization": "Bearer test-runner"}

# Exercise the real pipes, request/reply IDs and notification ordering.
FAKE = r'''
import json, os, sys, time
case = sys.argv[1]
assert 'ATLAS_RUNNER_TOKEN' not in os.environ and 'OTHER_SECRET' not in os.environ
assert os.environ.get('MAGPIE_API_KEY') == 'fake-provider'
catalog = next(arg for arg in sys.argv if arg.startswith('model_catalog_json='))
with open(json.loads(catalog.split('=', 1)[1]), encoding='utf-8') as stream:
    (model,) = json.load(stream)['models']
assert model['slug'] == 'offline-model' and model['shell_type'] == 'disabled'

def read(method):
    msg = json.loads(input())
    assert msg['method'] == method and 'private-scope' not in str(msg)
    return msg.get('id'), msg.get('params', {})

def send(**message):
    print(json.dumps(message), flush=True)

def item(kind, child='sub', status='completed', domain='paper'):
    event = dict(id=kind+child, type='collabAgentToolCall', tool=kind, status=status,
                 senderThreadId='main', receiverThreadIds=[child], prompt='['+domain+'] private draft',
                 agentsStates={child: dict(status='completed', message='private result')})
    if kind == 'wait' and case == 'mismatch':
        event['receiverThreadIds'] = ['other']
    if kind == 'wait' and case == 'running':
        event['agentsStates'][child]['status'] = 'running'
    if kind == 'wait' and case == 'empty_child':
        event['agentsStates'][child]['message'] = None
    send(method='item/completed', params=dict(threadId='main', turnId='t', item=event))

print('private stderr', file=sys.stderr)
i, p = read('initialize')
assert p['capabilities']['experimentalApi']
send(id=i, result={})
read('initialized')
i, p = read('thread/start')
assert os.path.samefile(p['cwd'], os.getcwd()) and p['ephemeral'] and p['environments'] == []
assert p['sandbox'] == 'read-only' and p['approvalPolicy'] == 'never'
assert p['modelProvider'] == 'magpie' and p['model'] == 'offline-model'
assert 'Atlas' in p['baseInstructions'] and 'multi_agent_v1.wait_agent' in p['developerInstructions']
assert '[paper]' in p['developerInstructions'] and '[admin]' not in p['developerInstructions']
assert p['dynamicTools'][0]['name'] == 'atlas_deliver'
if case == 'rpc_error':
    send(id=i, error={'message':'private error'})
    sys.exit()
send(id=i, result=dict(thread={'id':'main'}, model=p['model'], modelProvider='magpie',
                       approvalPolicy='never', sandbox=dict(type='readOnly', networkAccess=case=='network')))
i, p = read('turn/start')
assert p['threadId'] == 'main' and 'private user material' in p['input'][0]['text']
assert p['effort'] == 'medium'
send(id=i, result={'turn':{'id':'t'}})
if case == 'stray_response':
    send(id=99, result={})
send(method='item/agentMessage/delta', params=dict(threadId='main', turnId='t', delta='private text'))
send(method='item/completed', params=dict(threadId='main', turnId='t',
    item=dict(type='agentMessage', text='private fake spawnAgent atlas_deliver')))
if case != 'no_spawn':
    item('spawnAgent', status='failed' if case == 'failed_spawn' else 'completed',
         domain='admin' if case == 'wrong_domain' else 'paper')
if case == 'hang':
    time.sleep(60)
if case in ('ok', 'partial', 'failed_turn'):
    item('spawnAgent','second',domain='weekly')
if case != 'no_wait':
    item('wait', 'other' if case == 'wrong_wait' else 'sub')
if case in ('ok', 'failed_turn'):
    item('wait', 'second')
send(method='turn/completed', params=dict(threadId='sub', turn=dict(id='t',status='completed')))
if case != 'no_delivery':
    send(id='server-1', method='item/tool/call', params=dict(
        threadId='sub' if case == 'foreign' else 'main', turnId='old' if case=='stale' else 't',
        callId='delivery', tool='other' if case=='unknown' else 'atlas_deliver',
        arguments={'text':'  ' if case=='empty' else 'final\nanswer'}))
    response = json.loads(input())
    assert response['id'] == 'server-1'
    assert response['result']['success'] == (case in ('ok', 'failed_turn'))
send(method='turn/completed', params=dict(threadId='main',
     turn=dict(id='t',status='failed' if case=='failed_turn' else 'completed')))
'''


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setenv("ATLAS_RUNNER_TOKEN", "test-runner")
    monkeypatch.delenv("ATLAS_MODEL_CHECK_URL", raising=False)
    monkeypatch.delenv("ATLAS_RUNNER_MODE", raising=False)
    monkeypatch.setenv("ATLAS_MODEL", "offline-model")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "config.toml").touch()
    monkeypatch.setenv("MAGPIE_API_KEY", "fake-provider")
    monkeypatch.setenv("OTHER_SECRET", "private")
    monkeypatch.setenv("ATLAS_RUNNER_TIMEOUT_SECONDS", "8")

    def select(case):
        monkeypatch.setattr(runner, "_command", lambda: [sys.executable, "-I", "-c", FAKE, case])

    select("ok")
    return select


def post(body=BODY):
    with TestClient(runner.app) as client:
        response = client.post("/run", json=body, headers=AUTH)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    assert "private" not in response.text
    events = [json.loads(line) for line in response.iter_lines()]
    assert all(e.keys() == {"type", "agent", "text"} for e in events)
    assert all(e["type"] == "progress" for e in events[:-1])
    return events


def test_auth_and_validation(monkeypatch):
    with TestClient(runner.app) as client:
        for auth in ("", "Bearer wrong", "Basic test-runner"):
            assert client.post("/run", headers={"Authorization": auth}).status_code == 401
        for invalid in (dict(task_id="A" * 32), dict(task_id="a" * 31), dict(domains=["foo"]),
                        dict(domains=[]), dict(role="admin"), dict(scope={}), dict(prompt=" ")):
            response = client.post("/run", json=BODY | invalid, headers=AUTH)
            assert response.status_code == 422 and "private" not in response.text
        monkeypatch.delenv("ATLAS_RUNNER_TOKEN")
        assert client.post("/run", json=BODY, headers=AUTH).status_code == 503
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404


def test_mock_only_when_explicit(monkeypatch):
    monkeypatch.delenv("ATLAS_MODEL")
    assert post()[-1]["type"] == "error"
    monkeypatch.setenv("ATLAS_RUNNER_MODE", "unknown")
    assert post()[-1]["type"] == "error"
    monkeypatch.setenv("ATLAS_RUNNER_MODE", "mock")
    events = post(BODY | dict(role="teacher", domains=list(runner.ROLES)))
    assert [e["agent"] for e in events[:-1]] == list(runner.ROLES)
    assert events[-1]["type"] == "result" and "模拟" in events[-1]["text"]


def test_real_protocol_with_fake_process():
    events = post()
    assert [e["agent"] for e in events[:-1]] == ["main", "paper", "weekly", "paper", "weekly"]
    assert events[-1] == dict(type="result", agent="main", text="final\nanswer")


async def test_model_check_with_isolated_gateway(monkeypatch):
    import httpx

    async def models(client, url, **kwargs):
        assert url == "http://magpie:3425/v1/models"
        assert kwargs["headers"]["Authorization"] == "Bearer " + "fake-provider"
        return httpx.Response(200, request=httpx.Request("GET", url),
                              json={"data":[{"id":"other"}]})

    monkeypatch.setenv("ATLAS_MODEL_CHECK_URL","http://magpie:3425/v1/models")
    monkeypatch.setattr(httpx.AsyncClient, "get", models)
    events = [json.loads(line) async for line in runner._stream(runner.Task(**BODY))]
    assert events == [dict(type="error", agent="main", text="model_unavailable")]


@pytest.mark.parametrize("case", [
    "no_spawn", "failed_spawn", "wrong_domain", "no_wait", "wrong_wait", "partial",
    "mismatch", "running", "no_delivery", "empty", "foreign", "stale", "unknown", "failed_turn",
    "rpc_error", "stray_response", "empty_child", "network", "missing_domain",
])
def test_reject_unverified_output(offline, case):
    offline(case)
    events = post()
    assert events[-1]["type"] == "error"
    assert "final" not in str(events)


@pytest.fixture
def processes(offline, monkeypatch):
    offline("hang")
    processes = []
    create = asyncio.create_subprocess_exec

    async def observe(*args, **kwargs):
        proc = await create(*args, **kwargs)
        processes.append((proc, Path(kwargs["cwd"])))
        return proc

    monkeypatch.setattr(asyncio, "create_subprocess_exec", observe)
    return processes


@pytest.mark.parametrize("cancel", [True, False])
async def test_process_and_directory_cleanup(processes, monkeypatch, cancel):
    if not cancel:
        monkeypatch.setenv("ATLAS_RUNNER_TIMEOUT_SECONDS", "1")
    stream = runner._stream(runner.Task(**BODY))
    assert json.loads(await anext(stream))["type"] == "progress"
    if cancel:
        assert json.loads(await anext(stream))["agent"] == "paper"
    else:
        events = [json.loads(line) async for line in stream]
        assert events[-1]["type"] == "error" and "超时" in events[-1]["text"]
    await stream.aclose()
    (proc, cwd), = processes
    assert proc.returncode is not None and not cwd.parent.exists()


async def test_http_disconnect_reaps_child(processes):
    delegated = asyncio.Event()
    body_sent = False

    async def receive():
        nonlocal body_sent
        if not body_sent:
            body_sent = True
            return {"type": "http.request", "body": json.dumps(BODY).encode()}
        await delegated.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if message.get("body") and json.loads(message["body"])["agent"] == "paper":
            delegated.set()

    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
        "method": "POST", "path": "/run", "query_string": b"",
        "headers": [(b"authorization", AUTH["Authorization"].encode())],
    }
    async with asyncio.timeout(5):
        await runner.app(scope, receive, send)
    assert delegated.is_set()
    (proc, cwd), = processes
    assert proc.returncode is not None and not cwd.parent.exists()
