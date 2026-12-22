"""Inside the networkless student container, relay only the model socket."""
import asyncio
import os
from pathlib import Path
import shutil

from app.demo_runner import _command, _catalog


async def pipe(src, dst):
    try:
        while data := await src.read(65536):
            dst.write(data)
            await dst.drain()
    finally:
        dst.close()


async def relay(reader, writer):
    try:
        remote, peer = await asyncio.open_unix_connection("/relay/model.sock")
        await asyncio.gather(pipe(reader, peer), pipe(remote, writer), return_exceptions=True)
    finally:
        writer.close()


async def main():
    root = Path.home()
    for name in ("workspace", "codex", "logs", "state"):
        (root / name).mkdir(exist_ok=True)
    shutil.copyfile("/config.toml", root / "codex/config.toml")
    os.chdir(root / "workspace")
    async with await asyncio.start_server(relay, "127.0.0.1", 3478):
        cli = await asyncio.create_subprocess_exec(
            *_command(), "-c", _catalog(str(root), os.environ["ATLAS_MODEL"]),
            "--log-dir", str(root / "logs"), stderr=asyncio.subprocess.DEVNULL)
        return await cli.wait()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
