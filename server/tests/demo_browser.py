import os, pathlib,sys,tempfile,hashlib,asyncio,httpx,json,secrets,uvicorn
import socket,subprocess,threading,time
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from app.demo import create_app
async def mock(request):
    payload=json.loads(request.content)
    if request.url.path == "/steer":
        return httpx.Response(200,json={"ok": True})
    if '保持运行' in payload['prompt']:
        await asyncio.sleep(18)
    if '断线验收' in payload['prompt']:
        # Keep the task running beyond the immediate state refresh.
        await asyncio.sleep(1.2)
    names=dict(weekly='周报',knowledge='知识',project='项目',literature='文献',paper='论文',presentation='汇报',admin='事务')
    lines=[]
    for domain in payload['domains']:
        label=names[domain]+'助手'
        for text in ['已委派'+label,label+'已完成']:
            lines.append(dict(type='progress',agent=domain,text=text))
    lines.append(dict(type='result',agent='main',text='**离线预览**\n\n1. 核对本周实验记录与样本数量。\n2. 区分观察结果与仍需验证的假设。\n3. 补充下一步的对照条件。\n\n|核查项|样本|\n|---|---|\n|对照组|$n=3$|\n\n```python\nprint(3)\n```'))
    lines[-1]['text'] += '\n\n' + r'行内 \(x^2\) 和公式 \[y=2x\] 以及示例 `$HOME$`'
    return httpx.Response(200,text=''.join(json.dumps(line)+'\n' for line in lines))
with tempfile.TemporaryDirectory() as temp:
    if sys.argv[1:] not in ([], ["--knowledge"]):
        raise SystemExit("usage: demo_browser.py [--knowledge]")
    for key in ("ATLAS_PROVISION", "ATLAS_LITERATURE_URL"):
        os.environ.pop(key, None)
    os.environ.update(ATLAS_STATIC_DIR=str(root.parent/'client'/'dist'),ATLAS_ACCESS_HASH=hashlib.sha256(b'offline-access').hexdigest(),ATLAS_TEACHER_HASH=hashlib.sha256(b'offline-invite').hexdigest(),ATLAS_RUNNER_MODE='mock',ATLAS_RUNNER_TOKEN=secrets.token_urlsafe(34))
    app=create_app(database=pathlib.Path(temp)/'demo.sqlite3',transport=httpx.MockTransport(mock))
    server=uvicorn.Server(uvicorn.Config(app,log_level='warning',timeout_graceful_shutdown=2))
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        worker=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True)
        worker.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            subprocess.run(['node',str(root/'tests'/'demo_browser.cjs'),str(sock.getsockname()[1]),
                            *sys.argv[1:]],check=True,timeout=130)
        finally:
            server.should_exit=True
            worker.join(timeout=5)
