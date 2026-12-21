"""Read-only research server & simulation telemetry probes."""

from __future__ import annotations

import json
import os
import platform
import shutil
from pathlib import Path
from typing import Any

from app.config import Settings
from app.db.repository import Repository


def collect_local_host_metrics(settings: Settings) -> dict[str, Any]:
    """Read-only telemetry safe to run on Linux 16c32g or Windows dev hosts."""
    disk = shutil.disk_usage(settings.data_dir)
    cpu_count = os.cpu_count() or 1
    load_avg: tuple[float, float, float] | None = None
    if hasattr(os, "getloadavg"):
        try:
            load_avg = os.getloadavg()
        except OSError:
            load_avg = None

    watched_status: list[dict[str, Any]] = []
    for raw_path in settings.ops_watch_paths:
        p = Path(raw_path)
        if not p.exists():
            watched_status.append({"path": raw_path, "exists": False})
            continue
        if p.suffix.lower() == ".json":
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                watched_status.append({"path": raw_path, "exists": True, "keys": list(data.keys())[:10]})
            except Exception as exc:  # noqa: BLE001
                watched_status.append({"path": raw_path, "exists": True, "error": str(exc)})
        else:
            watched_status.append({"path": raw_path, "exists": True, "size_bytes": p.stat().st_size})

    disk_used_pct = round((disk.used / max(1, disk.total)) * 100.0, 1)
    status = "healthy"
    if disk_used_pct >= 92.0:
        status = "critical"
    elif disk_used_pct >= 82.0:
        status = "warning"

    metrics = {
        "platform": platform.platform(),
        "cpu_count": cpu_count,
        "load_avg": list(load_avg) if load_avg else None,
        "disk_total_gb": round(disk.total / (1024**3), 1),
        "disk_free_gb": round(disk.free / (1024**3), 1),
        "disk_used_pct": disk_used_pct,
        "codex_binary": bool(shutil.which("codex")),
        "ffmpeg_binary": bool(shutil.which("ffmpeg")),
        "watched_files": watched_status,
    }
    summary = (
        f"主机 {platform.node() or 'local'}：{cpu_count} 核，磁盘已用 {disk_used_pct}%"
        f"（剩余 {metrics['disk_free_gb']} GB），Codex={'就绪' if metrics['codex_binary'] else '未检测到'}。"
    )
    return {"target_name": platform.node() or "atlas-host", "status": status, "summary": summary, "metrics": metrics}


async def run_readonly_probe(repo: Repository, settings: Settings) -> dict[str, Any]:
    sample = collect_local_host_metrics(settings)
    return await repo.record_ops_snapshot(
        target_name=sample["target_name"],
        status=sample["status"],
        summary=sample["summary"],
        metrics=sample["metrics"],
    )
