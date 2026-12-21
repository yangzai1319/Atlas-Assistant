"""Optional offline smoke for codex-cli 0.179.0. From server/ run

    python tests/cli_smoke.py [path-to-codex [model-label]]

Only synthetic data and an ephemeral IPv4 loopback Responses server are used.
No login, external model, API key, or existing Codex home is needed.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import demo_runner as runner

# Exercise a bundled Code Mode slug. This is only a label sent to our stub.
MODEL = sys.argv[2] if len(sys.argv) == 3 else "gpt-6.3-astra"
TOKEN = "local-smoke-token"
SCOPE = "internal-scope-marker"
PROMPT = "授权测试资料。仅主助手可见的标记 parent-only。"
SUBTASK = "[paper] 请核对模拟样本数量。"
FINDING = "模拟样本共 7 份。"
FINAL = "论文检查完成。\n" + FINDING
CHILD_TOOLS = {"message_user.request_user_input"}
MAIN_TOOLS = CHILD_TOOLS | {
    "list_agent_models", "atlas_deliver", "multi_agent_v1.close_agent",
    "multi_agent_v1.resume_agent", "multi_agent_v1.send_input",
    "multi_agent_v1.spawn_agent", "multi_agent_v1.wait_agent",
}


def call(name, **arguments):
    item = dict(type="function_call", id="fc_" + name, call_id="call_" + name,
                status="completed", name=name, arguments=json.dumps(arguments))
    if name != "atlas_deliver":
        item["namespace"] = "multi_agent_v1"
    return item


def answer(name, text):
    return dict(type="message", id="msg_" + name, role="assistant",
                content=[dict(type="output_text", text=text)])


class Responses:
    """Drive tool calls using actual CLI outputs, regardless of child request order."""

    def __init__(self, home):
        self.home = home
        self.parent = None
        self.child = None
        self.target = None
        self.steps = []
        self.error = None

    def reply(self, request):
        assert request["stream"] and not request.get("store") and request["model"] == MODEL
        encoded = json.dumps(request, ensure_ascii=False).replace("\\\\", "/")
        for marker in (TOKEN, SCOPE, self.home.as_posix(), "<skills_instructions>"):
            assert marker not in encoded, "unexpected private context"
        tools = {}
        for tool in request["tools"]:
            if tool["type"] == "namespace":
                for member in tool["tools"]:
                    tools[tool["name"] + "." + member["name"]] = member
            else:
                assert tool["type"] == "function"
                tools[tool["name"]] = tool
        messages = request["input"]
        assert not any(item["type"] == "additional_tools" for item in messages)
        text = "\n".join(part["text"] for msg in messages if msg["type"] == "message"
                         for part in msg["content"] if part["type"] == "input_text")
        assert "Atlas 科研助手" in text and "论文助手" in text and "你是子助手" in text
        meta = request["client_metadata"]
        if "x-codex-parent-thread-id" in meta:
            assert (request.get("reasoning") or {}).get("effort") == "medium", "missing child reasoning.effort"
            assert set(tools) == CHILD_TOOLS, sorted(tools)
            assert meta["x-codex-parent-thread-id"] == self.parent
            self.child = meta["thread_id"]
            assert self.child != self.parent and SUBTASK in text and "parent-only" not in text
            self.steps.append("child")
            return answer("finding", FINDING)

        assert (request.get("reasoning") or {}).get("effort") == "medium", "missing main reasoning.effort"
        assert set(tools) == MAIN_TOOLS, sorted(tools)
        assert "message" in tools["multi_agent_v1.spawn_agent"]["parameters"]["properties"]
        assert tools["multi_agent_v1.wait_agent"]["parameters"]["required"] == ["targets"]
        assert tools["atlas_deliver"]["parameters"] == runner.DELIVER["inputSchema"]
        assert PROMPT in text
        if not self.parent:
            self.parent = meta["thread_id"]
        assert self.parent == meta["thread_id"]
        outputs = {i["call_id"]: i["output"] for i in messages if i["type"] == "function_call_output"}
        if "call_atlas_deliver" in outputs:
            assert outputs["call_atlas_deliver"] == "已接收，请结束。"
            self.steps.append("ack")
            return answer("draft", "这段普通助手消息应被丢弃。")
        if "call_wait_agent" in outputs:
            waited = json.loads(outputs["call_wait_agent"])
            assert self.child == self.target and not waited["timed_out"]
            assert waited["status"][self.child]["completed"] == FINDING
            self.steps.append("deliver")
            return call("atlas_deliver", text=FINAL)
        if "call_spawn_agent" in outputs:
            self.target = json.loads(outputs["call_spawn_agent"])["agent_id"]
            assert self.target and self.target != self.parent
            self.steps.append("wait")
            return call("wait_agent", targets=[self.target])
        self.steps.append("spawn")
        return call("spawn_agent", message=SUBTASK, fork_context=False)

    async def handle(self, reader, writer):
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode("ascii").splitlines()
            assert head[0] == "POST /v1/responses HTTP/1.1"
            headers = dict(line.lower().split(": ", 1) for line in head[1:] if ": " in line)
            assert "authorization" not in headers and len(self.steps) < 5
            item = self.reply(json.loads(await reader.readexactly(int(headers["content-length"]))))
            response = dict(id=f"resp_{len(self.steps)}", object="response", status="completed", output=[item],
                            usage=dict(input_tokens=120, output_tokens=10, total_tokens=130))
            events = [
                dict(type="response.created", response=dict(response, status="in_progress", output=[])),
                dict(type="response.output_item.done", item=item, output_index=0),
                dict(type="response.completed", response=response),
            ]
            body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n"
                         + f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
        except Exception as error:
            self.error = self.error or error
            writer.write(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
        finally:
            await writer.drain()
            writer.close()


async def exercise(home):
    stub = Responses(home)
    async with await asyncio.start_server(stub.handle, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        (home / "config.toml").write_text(f"""
model_provider = "magpie"
check_for_update_on_startup = false
[analytics]
enabled = false
[feedback]
enabled = false
[model_providers.magpie]
name = "Local stub"
base_url = "http://127.0.0.1:{port}/v1"
wire_api = "responses"
requires_openai_auth = false
request_max_retries = 0
stream_max_retries = 0
""", encoding="utf-8")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=runner.app),
                                     base_url="http://127.0.0.1", trust_env=False) as client:
            response = await client.post("/run", headers={"Authorization": "Bearer " + TOKEN}, json={
                "task_id": "1a" * 16, "role": "student", "domains": ["paper"], "prompt": PROMPT, "scope": SCOPE,
            })
        if stub.error:
            raise stub.error
        response.raise_for_status()
        events = [json.loads(line) for line in response.iter_lines()]
        assert events == [
            dict(type="progress", agent="main", text="正在启动 Codex 主助手"),
            dict(type="progress", agent="paper", text="已委派论文助手"),
            dict(type="progress", agent="paper", text="论文助手已完成"),
            dict(type="result", agent="main", text=FINAL),
        ], (stub.steps, events)
        assert sorted(stub.steps) == ["ack", "child", "deliver", "spawn", "wait"]
        print("PASS", " -> ".join(stub.steps), "| 5 loopback POSTs, 4 NDJSON events")
        print("main reasoning.effort=medium", sorted(MAIN_TOOLS))
        print("child reasoning.effort=medium", sorted(CHILD_TOOLS))


def main():
    if not __debug__:
        raise SystemExit("Assertions required. Run without -O.")
    binary = sys.argv[1] if len(sys.argv) > 1 else shutil.which("codex")
    if not binary or (os.name == "nt" and not binary.lower().endswith(".exe")):
        raise SystemExit("Pass the native codex executable as the first argument.")
    exe = str(Path(binary).resolve())
    with TemporaryDirectory(prefix="atlas-smoke-") as folder:
        root = Path(folder)
        home, codex = root / "home", root / "codex"
        home.mkdir()
        codex.mkdir()
        env = dict(PATH=os.environ["PATH"], HOME=str(home), CODEX_HOME=str(codex),
                   ATLAS_MODEL=MODEL, ATLAS_RUNNER_TOKEN=TOKEN, ATLAS_RUNNER_TIMEOUT_SECONDS="30")
        if os.name == "nt":
            env.update(SYSTEMROOT=os.environ["SYSTEMROOT"], USERPROFILE=str(home), APPDATA=str(home),
                       LOCALAPPDATA=str(home), TEMP=folder, TMP=folder)
        # All CLI processes get explicit clean environments. Block non-loopback HTTP proxies.
        proxy = dict(HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1",
                     NO_PROXY="127.0.0.1,localhost")
        version = subprocess.run([exe, "--version"], env=env | proxy, cwd=root, text=True, timeout=10,
                                 check=True, capture_output=True).stdout.strip()
        assert version == "codex-cli 0.179.0", version
        print(version, "| stub model label", MODEL)
        launch = asyncio.create_subprocess_exec
        workdirs = []

        async def isolated(command, *args, **kwargs):
            assert command == "codex" and args[:3] == ("app-server", "--listen", "stdio://")
            child_env = kwargs["env"]
            private = Path(child_env["CODEX_HOME"])
            assert private.parent == Path(child_env["HOME"]) and "MAGPIE_API_KEY" not in child_env
            assert (private / "config.toml").read_bytes() == (codex / "config.toml").read_bytes()
            assert "ATLAS_RUNNER_TOKEN" not in child_env
            workdirs.append(Path(child_env["HOME"]))
            child_env.update(proxy)
            return await launch(exe, *args, **kwargs)

        with patch.object(os, "environ", env), patch.object(asyncio, "create_subprocess_exec", isolated):
            asyncio.run(exercise(codex))
        assert len(workdirs) == 1 and not workdirs[0].exists()


if __name__ == "__main__":
    main()
