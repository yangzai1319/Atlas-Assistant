"""Content-addressed media vault with resumable chunked uploads and HTTP 206 Range streaming."""

from __future__ import annotations

import hashlib
import mimetypes
import re
import shutil
from pathlib import Path
from typing import Any, Iterator

from app.config import Settings
from app.db.repository import Repository

RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


def classify_media_kind(filename: str, mime_type: str) -> str:
    mt = (mime_type or "").lower()
    ext = Path(filename).suffix.lower()
    if mt.startswith("image/") or ext in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg"}:
        return "image"
    if mt.startswith("video/") or ext in {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}:
        return "video"
    if mt.startswith("audio/") or ext in {".mp3", ".wav", ".m4a", ".ogg", ".opus", ".flac"}:
        return "audio"
    if ext in {".csv", ".tsv", ".json", ".jsonl", ".log", ".yaml", ".yml"} or mt in {
        "text/csv",
        "application/json",
    }:
        return "data"
    if (
        mt in {"application/pdf", "text/markdown", "text/plain"}
        or ext in {".pdf", ".md", ".txt", ".docx", ".pptx", ".xlsx", ".tex"}
    ):
        return "document"
    return "other"


def parse_range_header(range_header: str | None, file_size: int) -> tuple[int, int] | None:
    if not range_header or file_size <= 0:
        return None
    m = RANGE_RE.match(range_header.strip())
    if not m:
        return None
    start_s, end_s = m.groups()
    if start_s == "" and end_s == "":
        return None
    if start_s == "":
        suffix = int(end_s)
        start = max(0, file_size - suffix)
        end = file_size - 1
    else:
        start = int(start_s)
        end = int(end_s) if end_s else file_size - 1
    if start >= file_size or start > end:
        return None
    return start, min(end, file_size - 1)


def iter_file_range(path: Path, start: int, end: int, chunk_size: int = 256 * 1024) -> Iterator[bytes]:
    with path.open("rb") as fh:
        fh.seek(start)
        remaining = end - start + 1
        while remaining > 0:
            data = fh.read(min(chunk_size, remaining))
            if not data:
                break
            remaining -= len(data)
            yield data


class MediaVault:
    """Stores bidirectional media blobs with SHA-256 verification and chunked uploads."""

    def __init__(self, repo: Repository, settings: Settings) -> None:
        self.repo = repo
        self.settings = settings

    def _upload_dir(self, upload_id: str) -> Path:
        path = self.settings.media_dir / "uploads" / upload_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    async def init_chunked_upload(
        self,
        *,
        filename: str,
        mime_type: str | None,
        total_size: int,
        total_chunks: int,
        expected_sha256: str | None = None,
    ) -> dict[str, Any]:
        resolved_mime = mime_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
        session = await self.repo.create_upload_session(
            filename=filename,
            mime_type=resolved_mime,
            total_size=total_size,
            total_chunks=total_chunks,
            expected_sha256=expected_sha256,
        )
        self._upload_dir(session["upload_id"])
        return session

    async def write_chunk(self, upload_id: str, chunk_index: int, payload: bytes) -> dict[str, Any]:
        session = await self.repo.get_upload_session(upload_id)
        if not session or session["status"] != "open":
            raise KeyError(f"Open upload session not found: {upload_id}")
        if chunk_index < 0 or chunk_index >= session["total_chunks"]:
            raise ValueError(f"Chunk index out of range: {chunk_index}")
        if len(payload) > self.settings.media_chunk_max_bytes:
            raise ValueError("Chunk exceeds configured maximum size")
        part_path = self._upload_dir(upload_id) / f"{chunk_index:06d}.part"
        part_path.write_bytes(payload)
        return await self.repo.mark_upload_chunk(upload_id, chunk_index)

    async def complete_chunked_upload(self, upload_id: str) -> dict[str, Any]:
        session = await self.repo.get_upload_session(upload_id)
        if not session or session["status"] != "open":
            raise KeyError(f"Open upload session not found: {upload_id}")
        expected = list(range(session["total_chunks"]))
        if session["received_chunks"] != expected:
            missing = sorted(set(expected) - set(session["received_chunks"]))
            raise ValueError(f"Missing chunks before completion: {missing[:10]}")

        part_dir = self._upload_dir(upload_id)
        temp_assembled = part_dir / "assembled.bin"
        hasher = hashlib.sha256()
        total_written = 0
        with temp_assembled.open("wb") as out:
            for idx in expected:
                chunk_bytes = (part_dir / f"{idx:06d}.part").read_bytes()
                hasher.update(chunk_bytes)
                out.write(chunk_bytes)
                total_written += len(chunk_bytes)

        digest = hasher.hexdigest()
        if session["expected_sha256"] and session["expected_sha256"].lower() != digest.lower():
            raise ValueError(f"SHA-256 mismatch: expected {session['expected_sha256']}, got {digest}")

        ext = Path(session["filename"]).suffix.lower() or ".bin"
        blob_path = self.settings.media_dir / "blobs" / f"{digest}{ext}"
        blob_path.parent.mkdir(parents=True, exist_ok=True)
        if not blob_path.exists():
            shutil.move(str(temp_assembled), str(blob_path))
        shutil.rmtree(part_dir, ignore_errors=True)
        await self.repo.complete_upload_session(upload_id)

        return await self.repo.create_media_asset(
            sha256=digest,
            filename=session["filename"],
            mime_type=session["mime_type"],
            media_kind=classify_media_kind(session["filename"], session["mime_type"]),
            size_bytes=total_written,
            storage_path=str(blob_path),
        )

    async def store_bytes(self, *, filename: str, payload: bytes, mime_type: str | None = None) -> dict[str, Any]:
        resolved_mime = mime_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
        digest = hashlib.sha256(payload).hexdigest()
        ext = Path(filename).suffix.lower() or ".bin"
        blob_path = self.settings.media_dir / "blobs" / f"{digest}{ext}"
        blob_path.parent.mkdir(parents=True, exist_ok=True)
        if not blob_path.exists():
            blob_path.write_bytes(payload)
        return await self.repo.create_media_asset(
            sha256=digest,
            filename=filename,
            mime_type=resolved_mime,
            media_kind=classify_media_kind(filename, resolved_mime),
            size_bytes=len(payload),
            storage_path=str(blob_path),
        )
