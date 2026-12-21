"""L0 Core Markdown Vault management with hard token cap."""

from __future__ import annotations

from pathlib import Path

from app.config import Settings

DEFAULT_CORE_DOCS: dict[str, str] = {
    "PROFILE": (
        "# Core Profile\n\n"
        "- Role: Researcher (semiconductor / simulation & systems).\n"
        "- Primary language: Simplified Chinese (technical terms & paper drafts in English when appropriate).\n"
        "- Timezone: Asia/Shanghai (UTC+8).\n"
    ),
    "PREFERENCES": (
        "# Communication & Execution Preferences\n\n"
        "- Keep research updates concise, evidence-backed, and explicit about verification boundaries.\n"
        "- External replies must match the recipient's relationship and tone; never fabricate metrics or commitments.\n"
        "- Always request approval before destructive server operations or external sending.\n"
    ),
    "ACTIVE_STATE": (
        "# Active Research & Ops State\n\n"
        "- Target server: 16c / 32GB Linux host (reserved for 24/7 assistant after active simulations finish).\n"
        "- External channels: Sandbox HITL enabled; email adapter deferred until configured.\n"
    ),
}


def estimate_tokens(text: str) -> int:
    """Fast CJK-aware token estimate (~1.5 chars/token for CJK, ~4 chars/token for ASCII)."""
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return max(1, int(cjk * 0.7 + other / 4.0))


def trim_to_token_budget(text: str, max_tokens: int) -> str:
    if estimate_tokens(text) <= max_tokens:
        return text
    # Conservative binary search on character length
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if estimate_tokens(text[:mid]) <= max_tokens - 12:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + "\n...(L0 budget capped)"


class VaultManager:
    """Manages human-editable L0 Core Markdown files on disk."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.core_dir: Path = settings.vault_dir / "core"

    def ensure_defaults(self) -> None:
        self.core_dir.mkdir(parents=True, exist_ok=True)
        for name, default_body in DEFAULT_CORE_DOCS.items():
            path = self.core_dir / f"{name}.md"
            if not path.exists():
                path.write_text(default_body, encoding="utf-8")

    def list_core_docs(self) -> dict[str, str]:
        self.ensure_defaults()
        docs: dict[str, str] = {}
        for name in DEFAULT_CORE_DOCS:
            path = self.core_dir / f"{name}.md"
            docs[name] = path.read_text(encoding="utf-8") if path.exists() else ""
        return docs

    def write_core_doc(self, doc_name: str, content: str) -> dict[str, str]:
        normalized = doc_name.upper().removesuffix(".MD")
        if normalized not in DEFAULT_CORE_DOCS:
            raise ValueError(f"Unsupported L0 core doc: {doc_name}. Allowed: {list(DEFAULT_CORE_DOCS)}")
        self.ensure_defaults()
        path = self.core_dir / f"{normalized}.md"
        path.write_text(content.strip() + "\n", encoding="utf-8")
        return {"doc": normalized, "content": path.read_text(encoding="utf-8")}

    def build_l0_prompt_block(self) -> str:
        docs = self.list_core_docs()
        combined = "\n\n".join(
            f"## [L0:{name}]\n{body.strip()}" for name, body in docs.items() if body.strip()
        )
        return trim_to_token_budget(combined, self.settings.l0_max_tokens)
