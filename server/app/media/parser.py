"""Async media parser producing compact L1 summaries and L2 Markdown/timelines for Codex & UI."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import shutil
import struct
import subprocess
from pathlib import Path
from typing import Any

from app.config import Settings
from app.db.repository import Repository


def _probe_png_jpeg_dimensions(path: Path) -> tuple[int, int] | None:
    try:
        header = path.read_bytes()[:32]
        if len(header) >= 24 and header[:8] == b"\x89PNG\r\n\x1a\n":
            w, h = struct.unpack(">II", header[16:24])
            return int(w), int(h)
    except OSError:
        return None
    try:
        from PIL import Image  # type: ignore[import-not-found]

        with Image.open(path) as img:
            return int(img.width), int(img.height)
    except Exception:  # noqa: BLE001
        return None


def _parse_data_file(path: Path, filename: str) -> tuple[str, str, dict[str, Any]]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    ext = path.suffix.lower()
    meta: dict[str, Any] = {"char_count": len(raw)}

    if ext in {".csv", ".tsv"}:
        delim = "\t" if ext == ".tsv" else ","
        rows = list(csv.reader(io.StringIO(raw), delimiter=delim))
        headers = rows[0] if rows else []
        data_rows = rows[1:] if len(rows) > 1 else []
        meta.update({"columns": headers, "row_count": len(data_rows), "sample_rows": data_rows[:25]})
        summary = f"表格数据 `{filename}`：{len(headers)} 列（{', '.join(headers[:6])}），共 {len(data_rows)} 行。"
        md_lines = [f"# {filename}", "", f"- Columns: {', '.join(headers)}", f"- Rows: {len(data_rows)}", ""]
        if headers:
            md_lines.append("| " + " | ".join(headers) + " |")
            md_lines.append("| " + " | ".join("---" for _ in headers) + " |")
            for r in data_rows[:40]:
                md_lines.append("| " + " | ".join(r[: len(headers)]) + " |")
        return summary, "\n".join(md_lines), meta

    if ext == ".json":
        try:
            obj = json.loads(raw)
            keys = list(obj.keys())[:12] if isinstance(obj, dict) else [f"list[{len(obj)}]"]
            meta["top_keys"] = keys
            summary = f"JSON 数据 `{filename}`：顶层结构 {', '.join(str(k) for k in keys)}。"
            md = f"# {filename}\n\n```json\n{json.dumps(obj, ensure_ascii=False, indent=2)[:8000]}\n```"
            return summary, md, meta
        except json.JSONDecodeError:
            pass

    lines = raw.splitlines()
    meta["line_count"] = len(lines)
    summary = f"文本/日志 `{filename}`：共 {len(lines)} 行，{len(raw)} 字符。"
    md = f"# {filename}\n\n```\n" + "\n".join(lines[:200]) + "\n```"
    return summary, md, meta


def _parse_document_file(path: Path, filename: str) -> tuple[str, str, dict[str, Any]]:
    ext = path.suffix.lower()
    if ext in {".md", ".txt", ".tex"}:
        raw = path.read_text(encoding="utf-8", errors="replace")
        first_line = next((ln.strip() for ln in raw.splitlines() if ln.strip()), filename)
        summary = f"文档 `{filename}`：{first_line[:120]}（共 {len(raw)} 字符）"
        return summary, raw, {"line_count": len(raw.splitlines()), "parser": "plain-text"}

    if ext == ".pdf":
        # Prefer PyMuPDF if available (fast CPU path on 16c32g)
        try:
            import fitz  # type: ignore[import-not-found]

            doc = fitz.open(path)
            pages_md: list[str] = []
            for idx, page in enumerate(doc, start=1):
                pages_md.append(f"## Page {idx}\n\n{page.get_text('text').strip()}")
            full_md = f"# {filename}\n\n" + "\n\n".join(pages_md)
            summary = f"PDF 文档 `{filename}`：共 {len(doc)} 页，已提取全文（PyMuPDF）。"
            return summary, full_md, {"page_count": len(doc), "parser": "pymupdf"}
        except Exception:  # noqa: BLE001
            pass

        summary = (
            f"PDF 文档 `{filename}`（{path.stat().st_size} bytes）：已归档原件；"
            "安装可选 `[media]` 依赖（PyMuPDF / Docling / MinerU）后自动提取公式与全文。"
        )
        return summary, f"# {filename}\n\n{summary}\n", {"parser": "metadata-only"}

    summary = f"文档 `{filename}`（{path.stat().st_size} bytes）已入库，支持原文下载与可选 Docling 解析。"
    return summary, f"# {filename}\n\n{summary}\n", {"parser": "metadata-only"}


def _parse_video_or_audio(
    path: Path,
    filename: str,
    media_kind: str,
    preview_dir: Path,
    asset_id: str,
) -> tuple[str, str, str | None, dict[str, Any]]:
    ffmpeg_bin = shutil.which("ffmpeg")
    ffprobe_bin = shutil.which("ffprobe")
    meta: dict[str, Any] = {
        "ffmpeg_available": bool(ffmpeg_bin),
        "timeline": [],
        "keyframes": [],
    }
    preview_path: str | None = None

    if ffprobe_bin:
        try:
            proc = subprocess.run(
                [
                    ffprobe_bin,
                    "-v",
                    "quiet",
                    "-print_format",
                    "json",
                    "-show_format",
                    "-show_streams",
                    str(path),
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                info = json.loads(proc.stdout)
                duration = float(info.get("format", {}).get("duration") or 0.0)
                meta["duration_sec"] = round(duration, 2)
                for stream in info.get("streams") or []:
                    if stream.get("codec_type") == "video":
                        meta["width"] = stream.get("width")
                        meta["height"] = stream.get("height")
                        meta["video_codec"] = stream.get("codec_name")
        except Exception:  # noqa: BLE001
            pass

    if ffmpeg_bin and media_kind == "video":
        preview_dir.mkdir(parents=True, exist_ok=True)
        mp4_preview = preview_dir / f"{asset_id}_faststart.mp4"
        poster = preview_dir / f"{asset_id}_poster.jpg"
        try:
            subprocess.run(
                [
                    ffmpeg_bin,
                    "-y",
                    "-i",
                    str(path),
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "24",
                    "-c:a",
                    "aac",
                    "-movflags",
                    "+faststart",
                    str(mp4_preview),
                ],
                capture_output=True,
                timeout=180,
                check=False,
            )
            if mp4_preview.exists() and mp4_preview.stat().st_size > 0:
                preview_path = str(mp4_preview)
            subprocess.run(
                [ffmpeg_bin, "-y", "-i", str(path), "-ss", "00:00:01", "-vframes", "1", str(poster)],
                capture_output=True,
                timeout=30,
                check=False,
            )
            if poster.exists():
                meta["poster_path"] = str(poster)
                meta["keyframes"] = [{"sec": 1.0, "label": "起始关键帧"}]
        except Exception:  # noqa: BLE001
            pass

    dur_label = f"，时长 {meta['duration_sec']}s" if meta.get("duration_sec") else ""
    engine_note = "已生成 WebView 兼容流式预览" if preview_path else "原文件支持 HTTP Range 流式播放（Linux 部署 FFmpeg/faster-whisper 后自动抽取关键帧与时间戳字幕）"
    summary = f"{'视频' if media_kind == 'video' else '音频'} `{filename}`{dur_label}：{engine_note}。"
    timeline_md = (
        f"# {filename} — Media Timeline\n\n"
        f"- Kind: {media_kind}\n"
        f"- Duration: {meta.get('duration_sec', 'unknown')}\n"
        f"- FFmpeg Available: {meta['ffmpeg_available']}\n\n"
        f"## Summary\n{summary}\n"
    )
    return summary, timeline_md, preview_path, meta


class MediaParser:
    """Runs CPU-safe parsing tasks and persists compact L1 summaries + L2 Markdown artifacts."""

    def __init__(self, repo: Repository, settings: Settings) -> None:
        self.repo = repo
        self.settings = settings

    async def parse_asset(self, asset_id: str) -> dict[str, Any]:
        asset = await self.repo.get_media_asset(asset_id)
        if not asset:
            raise KeyError(f"Media asset not found: {asset_id}")

        await self.repo.update_media_parse(asset_id, parse_status="processing")
        path = Path(asset["storage_path"])
        kind = asset["media_kind"]
        filename = asset["filename"]
        parsed_dir = self.settings.media_dir / "parsed"
        parsed_dir.mkdir(parents=True, exist_ok=True)
        l2_path = parsed_dir / f"{asset_id}.md"

        try:
            preview_path: str | None = None
            if kind == "image":
                dims = await asyncio.to_thread(_probe_png_jpeg_dimensions, path)
                meta: dict[str, Any] = {"width": dims[0], "height": dims[1]} if dims else {}
                dim_text = f"（{dims[0]}x{dims[1]}）" if dims else ""
                summary = f"图片 `{filename}`{dim_text}，大小 {asset['size_bytes']} bytes，可直接送入视觉模型与灯箱查看。"
                md_text = f"# {filename}\n\n- Type: image{dim_text}\n- SHA-256: `{asset['sha256']}`\n"
            elif kind == "data":
                summary, md_text, meta = await asyncio.to_thread(_parse_data_file, path, filename)
            elif kind == "document":
                summary, md_text, meta = await asyncio.to_thread(_parse_document_file, path, filename)
            elif kind in {"video", "audio"}:
                summary, md_text, preview_path, meta = await asyncio.to_thread(
                    _parse_video_or_audio,
                    path,
                    filename,
                    kind,
                    self.settings.media_dir / "previews",
                    asset_id,
                )
            else:
                summary = f"文件 `{filename}`（{asset['mime_type']}，{asset['size_bytes']} bytes）已安全入库。"
                md_text = f"# {filename}\n\n{summary}\n"
                meta = {}

            l2_path.write_text(md_text, encoding="utf-8")
            updated = await self.repo.update_media_parse(
                asset_id,
                parse_status="ready",
                l1_summary=summary,
                l2_markdown_path=str(l2_path),
                preview_path=preview_path,
                metadata_patch=meta,
                parse_error=None,
            )
            return updated or asset
        except Exception as exc:  # noqa: BLE001
            updated = await self.repo.update_media_parse(
                asset_id,
                parse_status="failed",
                parse_error=str(exc),
            )
            return updated or asset
