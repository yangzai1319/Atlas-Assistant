"""Application settings for Atlas Assistant Linux server."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuration loaded from environment variables (ATLAS_*)."""

    model_config = SettingsConfigDict(
        env_prefix="ATLAS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: Literal["development", "production", "test"] = "development"
    host: str = "127.0.0.1"
    port: int = 8787

    # Storage paths (defaults keep runtime data inside ./data for local dev)
    data_dir: Path = Field(default_factory=lambda: Path("data"))
    vault_dir: Path = Field(default_factory=lambda: Path("data/vault"))
    media_dir: Path = Field(default_factory=lambda: Path("data/media"))
    artifacts_dir: Path = Field(default_factory=lambda: Path("data/artifacts"))

    # Auth
    jwt_secret: str = "dev-only-change-in-production"
    dev_token: str = "atlas-dev-token"
    allow_dev_token: bool = True

    # Codex harness (official codex app-server on Linux via Magpie relay)
    harness_mode: Literal["codex", "mock"] = "mock"
    codex_ws_url: str = "ws://127.0.0.1:4500"
    codex_ws_token: str | None = None
    codex_ws_token_file: Path | None = None
    codex_workdir: Path = Field(default_factory=lambda: Path("."))
    codex_sandbox_mode: str = "workspace-write"

    # Context budget & memory limits
    context_soft_limit: int = 48_000
    l0_max_tokens: int = 1_200
    recall_max_tokens: int = 2_500
    tool_output_max_chars: int = 2_500

    # Media pipeline (tuned for 16c / 32GB CPU Linux server)
    media_workers: int = 2
    media_chunk_max_bytes: int = 8 * 1024 * 1024
    whisper_model: str = "small"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"
    pdf_parser: Literal["auto", "pymupdf", "docling", "mineru"] = "auto"

    # HITL outbound safety
    send_undo_window_sec: int = 0

    # Heartbeat
    heartbeat_interval_sec: int = 300
    ops_watch_paths: list[str] = Field(default_factory=list)
    autonomy_sources: dict[str, str] = Field(default_factory=dict, max_length=32)

    # Read-only inbound mailbox. Disabled by default and never used for sending.
    imap_enabled: bool = False
    imap_host: str | None = None
    imap_port: int = Field(default=993, ge=1, le=65535)
    imap_username: str | None = None
    imap_password: str | None = Field(default=None, repr=False)
    imap_allowed_senders: list[str] = Field(default_factory=list)
    imap_max_message_bytes: int = Field(default=16 * 1024 * 1024, ge=1, le=64 * 1024 * 1024)
    imap_mailbox: str = "INBOX"
    imap_initial_lookback: int = Field(default=0, ge=0, le=100)
    imap_fetch_limit: int = Field(default=20, ge=1, le=100)
    imap_timeout_sec: int = Field(default=20, ge=3, le=120)
    imap_poll_interval_sec: int = Field(default=120, ge=30, le=3600)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "atlas.db"

    def resolve_codex_ws_token(self) -> str | None:
        if self.codex_ws_token:
            return self.codex_ws_token.strip()
        if self.codex_ws_token_file and self.codex_ws_token_file.exists():
            return self.codex_ws_token_file.read_text(encoding="utf-8").strip()
        return None

    def ensure_dirs(self) -> None:
        for path in (
            self.data_dir,
            self.vault_dir,
            self.vault_dir / "core",
            self.media_dir,
            self.media_dir / "blobs",
            self.media_dir / "previews",
            self.media_dir / "parsed",
            self.media_dir / "uploads",
            self.artifacts_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)
