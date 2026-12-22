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
    "owner_id": "student-1",
    "role": "student",
    "domains": ["paper", "weekly"],
    "scope": "opaque/private-scope",
    "prompt": "private user material",
}
AUTH = {"Authorization": "Bearer test-runner"}

# Exercise the real pipes, request/reply IDs and notification ordering.
FAKE = r'''
import json, os, sys, time
case, trace = sys.argv[1:3]
assert 'ATLAS_RUNNER_TOKEN' not in os.environ and 'OTHER_SECRET' not in os.environ
assert 'MAGPIE_API_KEY' not in os.environ and 'OPENAI_API_KEY' not in os.environ
catalog = next(arg for arg in sys.argv if arg.startswith('model_catalog_json='))
with open(json.loads(catalog.split('=', 1)[1]), encoding='utf-8') as stream:
    (model,) = json.load(stream)['models']
assert model['slug'] == 'offline-model' and model['shell_type'] == 'shell_command'

def read(method):
    msg = json.loads(input())
    assert msg['method'] == method and 'private-scope' not in str(msg)
    return msg.get('id'), msg.get('params', {})

def open_thread():
    msg = json.loads(input())
    method, p = msg['method'], msg['params']
    thread = os.urandom(16).hex() if method == 'thread/start' else p['threadId']
    with open(trace, 'a', encoding='utf-8') as log:
        print(json.dumps([method, thread]), file=log)
    assert 'private-scope' not in str(msg) and 'environments' not in p
    assert p['sandbox'] == 'danger-full-access' and p['approvalPolicy'] == 'never'
    instructions = p['developerInstructions']
    assert '[paper]' in instructions and '[admin]' not in instructions
    if case == 'direct':
        assert '独立处理以下单领域任务' in instructions and '[weekly]' not in instructions
    else:
        assert 'multi_agent_v1.wait_agent' in instructions and '[weekly]' in instructions
    assert os.path.samefile(p['cwd'], os.getcwd())
    assert p['modelProvider'] == 'magpie' and p['model'] == 'offline-model'
    if method == 'thread/start':
        assert p['ephemeral'] is False
        assert 'Atlas' in p['baseInstructions'] and p['dynamicTools'][0]['name'] == 'atlas_deliver'
    else:
        assert method == 'thread/resume'
    return msg['id'], thread

def send(**message):
    print(json.dumps(message), flush=True)

def item(kind, child='sub', status='completed', domain='paper'):
    event = dict(id=kind+child, type='collabAgentToolCall', tool=kind, status=status,
                 senderThreadId=thread, receiverThreadIds=[child], prompt='['+domain+'] private draft',
                 agentsStates={child: dict(status='completed', message='private result')})
    if kind == 'wait' and case == 'mismatch':
        event['receiverThreadIds'] = ['other']
    if kind == 'wait' and case == 'running':
        event['agentsStates'][child]['status'] = 'running'
    if kind == 'wait' and case == 'empty_child':
        event['agentsStates'][child]['message'] = None
    send(method='item/completed', params=dict(threadId=thread, turnId='t', item=event))

print('private stderr', file=sys.stderr)
i, p = read('initialize')
assert p['capabilities']['experimentalApi']
send(id=i, result={})
read('initialized')
i, thread = open_thread()
if case == 'rpc_error':
    send(id=i, error={'message':'private error'})
    # Record any attempt to replace a failed resume with a new thread.
    open_thread()
    sys.exit()
if case == 'wrong_thread':
    thread = 'wrong'
send(id=i, result=dict(thread={'id':thread, 'ephemeral': case == 'ephemeral'},
                       model='offline-model', modelProvider='magpie', approvalPolicy='never',
                       sandbox=dict(type='readOnly' if case == 'wrong_sandbox' else 'dangerFullAccess')))
if case in ('wrong_thread', 'ephemeral', 'wrong_sandbox'):
    case = 'ok'
i, p = read('turn/start')
assert p['threadId'] == thread and 'private user material' in p['input'][0]['text']
assert p['effort'] == 'medium'
mode = p['collaborationMode']
assert mode['mode'] == 'default' and mode['settings']['model'] == 'offline-model'
policy = mode['settings']['developer_instructions']
assert '本轮采用以下流程' in policy
assert ('独立处理以下单领域任务' in policy) == (case=='direct')
send(id=i, result={'turn':{'id':'t'}})
if case == 'stray_response':
    send(id=99, result={})
send(method='item/agentMessage/delta', params=dict(threadId=thread, turnId='t', delta='private text'))
send(method='item/completed', params=dict(threadId=thread, turnId='t',
    item=dict(type='agentMessage', text='private fake spawnAgent atlas_deliver')))
if case == 'hang':
    with open('student-note.txt', 'w', encoding='utf-8') as note:
        note.write('kept')
if case not in ('no_spawn', 'direct'):
    item('spawnAgent', status='failed' if case == 'failed_spawn' else 'completed',
         domain='admin' if case == 'wrong_domain' else 'paper')
if case == 'hang':
    time.sleep(60)
if case in ('ok', 'partial', 'failed_turn'):
    item('spawnAgent','second',domain='weekly')
if case not in ('no_wait', 'direct'):
    item('wait', 'other' if case == 'wrong_wait' else 'sub')
if case in ('ok', 'failed_turn'):
    item('wait', 'second')
send(method='turn/completed', params=dict(threadId='sub', turn=dict(id='t',status='completed')))
if case != 'no_delivery':
    send(id='server-1', method='item/tool/call', params=dict(
        threadId='sub' if case == 'foreign' else thread, turnId='old' if case=='stale' else 't',
        callId='delivery', tool='other' if case=='unknown' else 'atlas_deliver',
        arguments={'text':'  ' if case=='empty' else 'final\nanswer'}))
    response = json.loads(input())
    assert response['id'] == 'server-1'
    assert response['result']['success'] == (case in ('ok', 'direct', 'failed_turn'))
send(method='turn/completed', params=dict(threadId=thread,
     turn=dict(id='t',status='failed' if case=='failed_turn' else 'completed')))
'''


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setenv("ATLAS_RUNNER_TOKEN", "test-runner")
    monkeypatch.delenv("ATLAS_MODEL_CHECK_URL", raising=False)
    monkeypatch.delenv("ATLAS_RUNNER_MODE", raising=False)
    monkeypatch.delenv("ATLAS_ISOLATED", raising=False)
    monkeypatch.setenv("ATLAS_STUDENT_ROOT", str(tmp_path / "students"))
    monkeypatch.setenv("ATLAS_MODEL", "offline-model")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "config.toml").touch()
    monkeypatch.delenv("MAGPIE_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OTHER_SECRET", "private")
    monkeypatch.setenv("ATLAS_RUNNER_TIMEOUT_SECONDS", "8")

    def select(case):
        command = [sys.executable, "-I", "-c", FAKE, case, str(tmp_path / "rpc.jsonl")]
        monkeypatch.setattr(runner, "_command", lambda: command.copy())

    select("ok")
    return select


@pytest.fixture
def post():
    def run(body=BODY):
        response = client.post("/run", json=body, headers=AUTH)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/x-ndjson")
        assert "private" not in response.text
        events = [json.loads(line) for line in response.iter_lines()]
        assert all(e.keys() == {"type", "agent", "text"} for e in events)
        assert all(e["type"] == "progress" for e in events[:-1])
        assert events[-1]["type"] in {"result", "error"}
        return events

    with TestClient(runner.app) as client:
        yield run


def test_auth_and_validation(monkeypatch):
    with TestClient(runner.app) as client:
        for auth in ("", "Bearer wrong", "Basic test-runner"):
            assert client.post("/run", headers={"Authorization": auth}).status_code == 401
        missing_owner = BODY.copy()
        del missing_owner["owner_id"]
        assert client.post("/run", json=missing_owner, headers=AUTH).status_code == 422
        for invalid in (dict(owner_id=""), dict(task_id="A" * 32), dict(task_id="a" * 31), dict(domains=["foo"]),
                        dict(domains=[]), dict(role="admin"), dict(scope={}), dict(prompt=" ")):
            response = client.post("/run", json=BODY | invalid, headers=AUTH)
            assert response.status_code == 422 and "private" not in response.text
        monkeypatch.delenv("ATLAS_RUNNER_TOKEN")
        assert client.post("/run", json=BODY, headers=AUTH).status_code == 503
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404


def test_mock_only_when_explicit(monkeypatch, post):
    monkeypatch.delenv("ATLAS_MODEL")
    assert post()[-1]["type"] == "error"
    monkeypatch.setenv("ATLAS_RUNNER_MODE", "unknown")
    assert post()[-1]["type"] == "error"
    monkeypatch.setenv("ATLAS_RUNNER_MODE", "mock")
    events = post(BODY | dict(role="teacher", domains=list(runner.ROLES)))
    assert [e["agent"] for e in events[:-1]] == list(runner.ROLES)
    assert events[-1]["type"] == "result" and "模拟" in events[-1]["text"]


def test_real_protocol_with_fake_process(post):
    events = post()
    assert [e["agent"] for e in events[:-1]] == ["main", "paper", "weekly", "paper", "weekly"]
    assert events[-1] == dict(type="result", agent="main", text="final\nanswer")


async def test_model_check_with_isolated_gateway(monkeypatch):
    import httpx

    async def models(client, url, **kwargs):
        assert url == "http://magpie:3425/v1/models"
        assert kwargs["headers"]["Authorization"] == "Bearer " + "gateway-check-only"
        return httpx.Response(200, request=httpx.Request("GET", url),
                              json={"data":[{"id":"other"}]})

    monkeypatch.setenv("MAGPIE_API_KEY", "gateway-check-only")
    monkeypatch.setenv("ATLAS_MODEL_CHECK_URL", "http://magpie:3425/v1/models")
    monkeypatch.setattr(httpx.AsyncClient, "get", models)
    events = [json.loads(line) async for line in runner._stream(runner.Task(**BODY))]
    assert events == [dict(type="error", agent="main", text="model_unavailable")]


@pytest.mark.parametrize("case", [
    "no_spawn", "failed_spawn", "wrong_domain", "no_wait", "wrong_wait", "partial",
    "mismatch", "running", "no_delivery", "empty", "foreign", "stale", "unknown", "failed_turn",
    "rpc_error", "stray_response", "empty_child", "wrong_sandbox", "ephemeral", "missing_domain",
])
def test_reject_unverified_output(offline, case, post):
    offline(case)
    events = post()
    assert events[-1]["type"] == "error"
    assert "final" not in str(events)


@pytest.fixture
def processes(monkeypatch, tmp_path):
    processes = []
    create = asyncio.create_subprocess_exec

    async def observe(*args, **kwargs):
        root = tmp_path / "students"
        cwd = Path(kwargs["cwd"]).resolve()
        home = Path(kwargs["env"]["CODEX_HOME"]).resolve()
        assert cwd.is_relative_to(root) and home.is_relative_to(root)
        proc = await create(*args, **kwargs)
        processes.append((proc, cwd, home))
        return proc

    monkeypatch.setattr(asyncio, "create_subprocess_exec", observe)
    return processes


def thread_calls(tmp_path):
    return [json.loads(line) for line in (tmp_path / "rpc.jsonl").read_text(encoding="utf-8").splitlines()]


def test_fresh_process_resumes_same_thread_each_turn(post, processes, tmp_path, offline):
    direct = BODY | dict(direct=True, domains=["paper"])
    for turn, task in enumerate([BODY, direct, BODY]):
        offline("direct" if task.get("direct") else "ok")
        events = post(task | dict(task_id=f"{turn:032x}"))
        assert events[-1]["type"] == "result"
        assert len(processes) == turn + 1
        proc, cwd, home = processes[-1]
        assert proc.returncode is not None
        assert (cwd, home) == processes[0][1:]
    calls = thread_calls(tmp_path)
    thread = calls[0][1]
    assert calls == [["thread/start", thread], ["thread/resume", thread], ["thread/resume", thread]]


@pytest.mark.parametrize("case", ["rpc_error", "wrong_thread"])
def test_resume_error_keeps_original_thread(post, offline, tmp_path, case):
    assert post()[-1]["type"] == "result"
    offline(case)
    assert post(BODY | dict(task_id="b2" * 16))[-1]["type"] == "error"
    offline("ok")
    assert post(BODY | dict(task_id="c3" * 16))[-1]["type"] == "result"
    calls = thread_calls(tmp_path)
    thread = calls[0][1]
    assert calls == [["thread/start", thread], ["thread/resume", thread], ["thread/resume", thread]]


def test_owner_and_scope_isolate_threads_and_directories(post, processes, tmp_path):
    other = BODY | dict(owner_id="student-2")
    another_scope = BODY | dict(scope="other/private-scope")
    for turn, body in enumerate([BODY, other, another_scope, BODY, other, another_scope]):
        assert post(body | dict(task_id=f"{turn:032x}"))[-1]["type"] == "result"
    calls = thread_calls(tmp_path)
    assert [method for method, _ in calls] == ["thread/start"] * 3 + ["thread/resume"] * 3
    threads = [thread for _, thread in calls]
    assert len(set(threads[:3])) == 3 and threads[:3] == threads[3:]
    dirs = [(cwd, home) for _, cwd, home in processes]
    assert len(dirs) == 6 and dirs[:3] == dirs[3:]
    assert len({cwd for cwd, _ in dirs}) == len({home for _, home in dirs}) == 3


@pytest.mark.parametrize("cancel", [True, False])
async def test_cancel_or_timeout_reaps_child_and_keeps_workspace(processes, monkeypatch, cancel, offline):
    offline("hang")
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
    (proc, cwd, home), = processes
    assert proc.returncode is not None and cwd.is_dir() and home.is_dir()
    assert (cwd / "student-note.txt").read_text(encoding="utf-8") == "kept"


async def test_http_disconnect_reaps_child(processes, offline):
    offline("hang")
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
    (proc, cwd, home), = processes
    assert proc.returncode is not None and cwd.is_dir() and home.is_dir()
    assert (cwd / "student-note.txt").read_text(encoding="utf-8") == "kept"


async def test_live_turn_steering_preserves_owner_and_requires_cli_ack(monkeypatch):
    task = runner.Task(**(BODY | {"domains": ["paper"], "direct": True}))
    session = runner.Session(None, task, lambda *_: None)
    session.thread = "root-thread"
    responses = asyncio.Queue()

    async def start(_, method, **kwargs):
        assert method == "turn/start" and kwargs["threadId"] == "root-thread"
        return {"turn": {"id": "active"}}

    async def send(**message):
        assert message["method"] == "turn/steer"
        assert message["params"] == {"threadId": "root-thread", "expectedTurnId": "active",
                                     "input": [{"type": "text", "text": "补充要求"}]}
        await responses.put({"id": message["id"], "result": {"turnId": "active"}})

    monkeypatch.setattr(session, "send", send)
    monkeypatch.setattr(session, "rpc", start)
    monkeypatch.setattr(session, "receive", responses.get)
    running = asyncio.create_task(session.run_turn("问题"))
    await asyncio.sleep(0)
    try:
        import httpx
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=runner.app),
                                     base_url="http://offline") as client:
            data = {"owner_id": task.owner_id, "task_id": task.task_id, "prompt": "补充要求"}
            assert (await client.post("/steer", json=data)).status_code == 401
            assert (await client.post("/steer", headers=AUTH,
                                      json=data | {"owner_id": "another"})).status_code == 409
            assert (await client.post("/steer", headers=AUTH, json=data)).json() == {"ok": True}
        await responses.put({"method": "item/completed", "params": {
            "threadId": "root-thread", "turnId": "active",
            "item": {"type": "agentMessage", "phase": "final_answer", "text": "**可见正文**"}}})
        await responses.put({"method": "turn/completed", "params": {
            "threadId": "root-thread", "turn": {"id": "active", "status": "completed"}}})
        assert await running == "**可见正文**"
    finally:
        runner.SESSIONS.pop(task.task_id, None)
        running.cancel()
