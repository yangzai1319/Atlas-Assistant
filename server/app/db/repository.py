"""Async SQLite WAL repository for Atlas Assistant."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiosqlite


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class Repository:
    """Central SQLite WAL persistence layer shared across gateway & workers."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._conn: aiosqlite.Connection | None = None

    async def open(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.db_path)
        self._conn.row_factory = aiosqlite.Row
        schema_sql = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
        await self._conn.executescript(schema_sql)
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Repository is not open")
        return self._conn

    # ── Durable WS Events ────────────────────────────────────────────────

    async def append_event(
        self, event_type: str, payload: dict[str, Any], lane_id: str | None = None
    ) -> dict[str, Any]:
        event = await self.insert_event(self.conn, event_type, payload, lane_id)
        await self.conn.commit()
        return event

    @staticmethod
    async def insert_event(
        db: aiosqlite.Connection, event_type: str, payload: dict[str, Any], lane_id: str | None = None
    ) -> dict[str, Any]:
        """Stage an event in the caller's transaction."""
        now = utc_now()
        cur = await db.execute(
            "INSERT INTO ws_events(event_type, lane_id, payload_json, created_at) VALUES (?, ?, ?, ?)",
            (event_type, lane_id, json.dumps(payload, ensure_ascii=False), now),
        )
        return {
            "seq": cur.lastrowid,
            "event_type": event_type,
            "lane_id": lane_id,
            "payload": payload,
            "created_at": now,
        }

    async def list_events_after(self, after_seq: int, limit: int = 200) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            "SELECT seq, event_type, lane_id, payload_json, created_at FROM ws_events WHERE seq > ? ORDER BY seq ASC LIMIT ?",
            (after_seq, limit),
        )
        rows = await cur.fetchall()
        return [
            {
                "seq": r["seq"],
                "event_type": r["event_type"],
                "lane_id": r["lane_id"],
                "payload": json.loads(r["payload_json"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    # ── Lanes & Messages ─────────────────────────────────────────────────

    async def create_lane(
        self,
        lane_type: str,
        title: str,
        lane_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        lid = lane_id or f"{lane_type}:{uuid.uuid4().hex[:10]}"
        now = utc_now()
        await self.conn.execute(
            """
            INSERT INTO lanes(lane_id, lane_type, title, metadata_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (lid, lane_type, title, json.dumps(metadata or {}, ensure_ascii=False), now, now),
        )
        await self.conn.commit()
        return await self.get_lane(lid)  # type: ignore[return-value]

    async def get_lane(self, lane_id: str) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT * FROM lanes WHERE lane_id = ?", (lane_id,))
        row = await cur.fetchone()
        return self._lane_from_row(row) if row else None

    async def list_lanes(self, lane_type: str | None = None, include_archived: bool = False) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if lane_type:
            clauses.append("lane_type = ?")
            params.append(lane_type)
        if not include_archived:
            clauses.append("status = 'active'")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        cur = await self.conn.execute(
            f"SELECT * FROM lanes {where} ORDER BY updated_at DESC",
            tuple(params),
        )
        return [self._lane_from_row(r) for r in await cur.fetchall()]

    async def update_lane_runtime(
        self,
        lane_id: str,
        *,
        codex_thread_id: str | None = None,
        est_context_tokens: int | None = None,
        compaction_count: int | None = None,
        checkpoint_summary: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any] | None:
        fields: list[str] = ["updated_at = ?"]
        params: list[Any] = [utc_now()]
        if codex_thread_id is not None:
            fields.append("codex_thread_id = ?")
            params.append(codex_thread_id)
        if est_context_tokens is not None:
            fields.append("est_context_tokens = ?")
            params.append(est_context_tokens)
        if compaction_count is not None:
            fields.append("compaction_count = ?")
            params.append(compaction_count)
        if checkpoint_summary is not None:
            fields.append("checkpoint_summary = ?")
            params.append(checkpoint_summary)
        if status is not None:
            fields.append("status = ?")
            params.append(status)
        params.append(lane_id)
        await self.conn.execute(
            f"UPDATE lanes SET {', '.join(fields)} WHERE lane_id = ?",
            tuple(params),
        )
        await self.conn.commit()
        return await self.get_lane(lane_id)

    async def add_message(
        self,
        lane_id: str,
        role: str,
        content_md: str,
        *,
        media_ids: list[str] | None = None,
        structured: dict[str, Any] | None = None,
        token_estimate: int = 0,
    ) -> dict[str, Any]:
        msg_id = new_id("msg")
        now = utc_now()
        cur = await self.conn.execute(
            """
            INSERT INTO messages(message_id, lane_id, role, content_md, structured_json, media_ids_json, token_estimate, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                msg_id,
                lane_id,
                role,
                content_md,
                json.dumps(structured or {}, ensure_ascii=False),
                json.dumps(media_ids or [], ensure_ascii=False),
                token_estimate,
                now,
            ),
        )
        await self.conn.execute("UPDATE lanes SET updated_at = ? WHERE lane_id = ?", (now, lane_id))
        await self.conn.commit()
        return {
            "seq": cur.lastrowid,
            "message_id": msg_id,
            "lane_id": lane_id,
            "role": role,
            "content_md": content_md,
            "structured": structured or {},
            "media_ids": media_ids or [],
            "token_estimate": token_estimate,
            "created_at": now,
        }

    async def list_messages(self, lane_id: str, limit: int = 100) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT * FROM (
                SELECT * FROM messages WHERE lane_id = ? ORDER BY seq DESC LIMIT ?
            ) ORDER BY seq ASC
            """,
            (lane_id, limit),
        )
        return [self._message_from_row(r) for r in await cur.fetchall()]

    # ── Media & Uploads ──────────────────────────────────────────────────

    async def create_upload_session(
        self,
        filename: str,
        mime_type: str,
        total_size: int,
        total_chunks: int,
        expected_sha256: str | None = None,
    ) -> dict[str, Any]:
        upload_id = new_id("upl")
        now = utc_now()
        await self.conn.execute(
            """
            INSERT INTO upload_sessions(upload_id, filename, mime_type, total_size, total_chunks, expected_sha256, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (upload_id, filename, mime_type, total_size, total_chunks, expected_sha256, now, now),
        )
        await self.conn.commit()
        return await self.get_upload_session(upload_id)  # type: ignore[return-value]

    async def get_upload_session(self, upload_id: str) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT * FROM upload_sessions WHERE upload_id = ?", (upload_id,))
        row = await cur.fetchone()
        if not row:
            return None
        return {
            "upload_id": row["upload_id"],
            "filename": row["filename"],
            "mime_type": row["mime_type"],
            "total_size": row["total_size"],
            "total_chunks": row["total_chunks"],
            "received_chunks": json.loads(row["received_chunks_json"]),
            "expected_sha256": row["expected_sha256"],
            "status": row["status"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    async def mark_upload_chunk(self, upload_id: str, chunk_index: int) -> dict[str, Any]:
        session = await self.get_upload_session(upload_id)
        if not session:
            raise KeyError(f"Upload session not found: {upload_id}")
        received = sorted(set(session["received_chunks"] + [chunk_index]))
        await self.conn.execute(
            "UPDATE upload_sessions SET received_chunks_json = ?, updated_at = ? WHERE upload_id = ?",
            (json.dumps(received), utc_now(), upload_id),
        )
        await self.conn.commit()
        return await self.get_upload_session(upload_id)  # type: ignore[return-value]

    async def complete_upload_session(self, upload_id: str) -> None:
        await self.conn.execute(
            "UPDATE upload_sessions SET status = 'completed', updated_at = ? WHERE upload_id = ?",
            (utc_now(), upload_id),
        )
        await self.conn.commit()

    async def create_media_asset(
        self,
        *,
        sha256: str,
        filename: str,
        mime_type: str,
        media_kind: str,
        size_bytes: int,
        storage_path: str,
        preview_path: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        asset_id = new_id("med")
        now = utc_now()
        await self.conn.execute(
            """
            INSERT INTO media_assets(
                asset_id, sha256, filename, mime_type, media_kind, size_bytes,
                storage_path, preview_path, metadata_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                asset_id,
                sha256,
                filename,
                mime_type,
                media_kind,
                size_bytes,
                storage_path,
                preview_path,
                json.dumps(metadata or {}, ensure_ascii=False),
                now,
                now,
            ),
        )
        await self.conn.commit()
        return await self.get_media_asset(asset_id)  # type: ignore[return-value]

    async def get_media_asset(self, asset_id: str) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT * FROM media_assets WHERE asset_id = ?", (asset_id,))
        row = await cur.fetchone()
        return self._media_from_row(row) if row else None

    async def list_media_assets(self, media_kind: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if media_kind:
            cur = await self.conn.execute(
                "SELECT * FROM media_assets WHERE media_kind = ? ORDER BY created_at DESC LIMIT ?",
                (media_kind, limit),
            )
        else:
            cur = await self.conn.execute(
                "SELECT * FROM media_assets ORDER BY created_at DESC LIMIT ?",
                (limit,),
            )
        return [self._media_from_row(r) for r in await cur.fetchall()]

    async def update_media_parse(
        self,
        asset_id: str,
        *,
        parse_status: str,
        l1_summary: str | None = None,
        l2_markdown_path: str | None = None,
        preview_path: str | None = None,
        metadata_patch: dict[str, Any] | None = None,
        parse_error: str | None = None,
    ) -> dict[str, Any] | None:
        current = await self.get_media_asset(asset_id)
        if not current:
            return None
        meta = dict(current["metadata"])
        if metadata_patch:
            meta.update(metadata_patch)
        await self.conn.execute(
            """
            UPDATE media_assets
            SET parse_status = ?,
                l1_summary = COALESCE(?, l1_summary),
                l2_markdown_path = COALESCE(?, l2_markdown_path),
                preview_path = COALESCE(?, preview_path),
                metadata_json = ?,
                parse_error = ?,
                updated_at = ?
            WHERE asset_id = ?
            """,
            (
                parse_status,
                l1_summary,
                l2_markdown_path,
                preview_path,
                json.dumps(meta, ensure_ascii=False),
                parse_error,
                utc_now(),
                asset_id,
            ),
        )
        await self.conn.commit()
        return await self.get_media_asset(asset_id)

    # ── Contacts & Tiered Memory ─────────────────────────────────────────

    async def upsert_contact(
        self,
        display_name: str,
        *,
        contact_id: str | None = None,
        relationship: str = "collaborator",
        addresses: list[str] | None = None,
        language_pref: str = "zh-CN",
        style_rules_md: str = "",
        notes_md: str = "",
    ) -> dict[str, Any]:
        cid = contact_id or new_id("cnt")
        now = utc_now()
        await self.conn.execute(
            """
            INSERT INTO contacts(contact_id, display_name, relationship, addresses_json, language_pref, style_rules_md, notes_md, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(contact_id) DO UPDATE SET
                display_name = excluded.display_name,
                relationship = excluded.relationship,
                addresses_json = excluded.addresses_json,
                language_pref = excluded.language_pref,
                style_rules_md = excluded.style_rules_md,
                notes_md = excluded.notes_md,
                updated_at = excluded.updated_at
            """,
            (
                cid,
                display_name,
                relationship,
                json.dumps(addresses or [], ensure_ascii=False),
                language_pref,
                style_rules_md,
                notes_md,
                now,
            ),
        )
        await self.conn.commit()
        return await self.get_contact(cid)  # type: ignore[return-value]

    async def get_contact(self, contact_id: str) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT * FROM contacts WHERE contact_id = ?", (contact_id,))
        row = await cur.fetchone()
        return self._contact_from_row(row) if row else None

    async def find_contact_by_address(self, address: str) -> dict[str, Any] | None:
        target = address.strip().lower()
        matches = [c for c in await self.list_contacts()
                   if target and any(a.strip().lower() == target for a in c["addresses"])]
        return matches[0] if len(matches) == 1 else None

    async def list_contacts(self) -> list[dict[str, Any]]:
        cur = await self.conn.execute("SELECT * FROM contacts ORDER BY updated_at DESC")
        return [self._contact_from_row(r) for r in await cur.fetchall()]

    async def add_memory_fact(
        self,
        *,
        title: str,
        content: str,
        scope: str = "global",
        tier: str = "L1",
        tags: list[str] | None = None,
        source_ref: str | None = None,
        embedding: list[float] | None = None,
        confidence: float = 0.9,
        supersede_fact_id: str | None = None,
    ) -> dict[str, Any]:
        fact_id = new_id("mem")
        now = utc_now()
        tags_list = tags or []
        await self.conn.execute(
            """
            INSERT INTO memory_facts(
                fact_id, tier, scope, title, content, tags_json, source_ref,
                embedding_json, valid_from, confidence, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                fact_id,
                tier,
                scope,
                title,
                content,
                json.dumps(tags_list, ensure_ascii=False),
                source_ref,
                json.dumps(embedding) if embedding is not None else None,
                now,
                confidence,
                now,
                now,
            ),
        )
        await self.conn.execute(
            "INSERT INTO memory_fts(fact_id, title, content, scope, tags) VALUES (?, ?, ?, ?, ?)",
            (fact_id, title, content, scope, " ".join(tags_list)),
        )
        if supersede_fact_id:
            await self.conn.execute(
                "UPDATE memory_facts SET valid_until = ?, superseded_by = ?, updated_at = ? WHERE fact_id = ?",
                (now, fact_id, now, supersede_fact_id),
            )
        await self.conn.commit()
        return await self.get_memory_fact(fact_id)  # type: ignore[return-value]

    async def get_memory_fact(self, fact_id: str) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT * FROM memory_facts WHERE fact_id = ?", (fact_id,))
        row = await cur.fetchone()
        return self._fact_from_row(row) if row else None

    async def list_memory_facts(
        self,
        *,
        scope: str | None = None,
        active_only: bool = True,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if scope:
            clauses.append("scope = ?")
            params.append(scope)
        if active_only:
            clauses.append("valid_until IS NULL")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        cur = await self.conn.execute(
            f"SELECT * FROM memory_facts {where} ORDER BY updated_at DESC LIMIT ?",
            tuple(params),
        )
        return [self._fact_from_row(r) for r in await cur.fetchall()]

    async def delete_memory_fact(self, fact_id: str) -> bool:
        cur = await self.conn.execute("DELETE FROM memory_facts WHERE fact_id = ?", (fact_id,))
        await self.conn.execute("DELETE FROM memory_fts WHERE fact_id = ?", (fact_id,))
        await self.conn.commit()
        return cur.rowcount > 0

    async def fts_search_memory(self, query: str, limit: int = 30) -> list[tuple[str, float]]:
        tokens = [t.replace('"', "").strip() for t in query.split() if t.strip()]
        if not tokens:
            return []
        fts_query = " OR ".join(f'"{tok}"' for tok in tokens[:10])
        try:
            cur = await self.conn.execute(
                "SELECT fact_id, bm25(memory_fts) AS rank FROM memory_fts WHERE memory_fts MATCH ? ORDER BY rank LIMIT ?",
                (fts_query, limit),
            )
            return [(r["fact_id"], float(r["rank"])) for r in await cur.fetchall()]
        except aiosqlite.OperationalError:
            return []

    # ── External Messages & HITL Draft FSM ───────────────────────────────

    async def create_external_message(
        self,
        *,
        channel: str,
        external_thread_id: str,
        sender_address: str,
        sender_name: str,
        subject: str,
        body_text: str,
        contact_id: str | None = None,
        media_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        ext_id = new_id("ext")
        now = utc_now()
        await self.conn.execute(
            """
            INSERT INTO external_messages(
                ext_msg_id, channel, external_thread_id, sender_address,
                sender_name, contact_id, subject, body_text, media_ids_json, received_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ext_id,
                channel,
                external_thread_id,
                sender_address,
                sender_name,
                contact_id,
                subject,
                body_text,
                json.dumps(media_ids or [], ensure_ascii=False),
                now,
            ),
        )
        await self.conn.commit()
        return await self.get_external_message(ext_id)  # type: ignore[return-value]

    async def get_external_message(self, ext_msg_id: str) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT * FROM external_messages WHERE ext_msg_id = ?", (ext_msg_id,))
        row = await cur.fetchone()
        return self._ext_msg_from_row(row) if row else None

    async def create_draft_task(
        self,
        *,
        ext_msg_id: str,
        lane_id: str,
        channel: str,
        recipients: list[str],
        subject: str,
        body_text: str,
        cited_memory_ids: list[str] | None = None,
        attachments: list[str] | None = None,
        state: str = "PENDING_REVIEW",
    ) -> dict[str, Any]:
        draft_id = new_id("drf")
        now = utc_now()
        await self.conn.execute(
            """
            INSERT INTO draft_tasks(
                draft_id, ext_msg_id, lane_id, channel, state, current_version,
                recipient_json, subject, body_text, attachments_json,
                cited_memory_ids_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                draft_id,
                ext_msg_id,
                lane_id,
                channel,
                state,
                json.dumps(recipients, ensure_ascii=False),
                subject,
                body_text,
                json.dumps(attachments or [], ensure_ascii=False),
                json.dumps(cited_memory_ids or [], ensure_ascii=False),
                now,
                now,
            ),
        )
        await self.conn.execute(
            """
            INSERT INTO draft_revisions(revision_id, draft_id, version, user_feedback, body_text, diff_unified, cited_memory_ids_json, created_at)
            VALUES (?, ?, 1, NULL, ?, '', ?, ?)
            """,
            (new_id("rev"), draft_id, body_text, json.dumps(cited_memory_ids or [], ensure_ascii=False), now),
        )
        await self.conn.execute(
            "UPDATE external_messages SET triage_status = 'drafted' WHERE ext_msg_id = ?",
            (ext_msg_id,),
        )
        await self.conn.commit()
        return await self.get_draft_task(draft_id)  # type: ignore[return-value]

    async def get_draft_task(self, draft_id: str) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT * FROM draft_tasks WHERE draft_id = ?", (draft_id,))
        row = await cur.fetchone()
        if not row:
            return None
        draft = self._draft_from_row(row)
        draft["external_message"] = await self.get_external_message(draft["ext_msg_id"])
        rev_cur = await self.conn.execute(
            "SELECT * FROM draft_revisions WHERE draft_id = ? ORDER BY version ASC",
            (draft_id,),
        )
        draft["revisions"] = [
            {
                "revision_id": r["revision_id"],
                "version": r["version"],
                "user_feedback": r["user_feedback"],
                "body_text": r["body_text"],
                "diff_unified": r["diff_unified"],
                "cited_memory_ids": json.loads(r["cited_memory_ids_json"]),
                "created_at": r["created_at"],
            }
            for r in await rev_cur.fetchall()
        ]
        return draft

    async def draft_summaries(self, state: str | None = None) -> list[dict[str, Any]]:
        rows = await self.conn.execute_fetchall("""
            SELECT d.draft_id, d.state, d.updated_at, e.contact_id, e.sender_name,
                   e.subject, e.received_at
            FROM draft_tasks d JOIN external_messages e USING(ext_msg_id)
            WHERE (? IS NULL OR d.state = ?) ORDER BY d.updated_at DESC, d.draft_id
        """, (state, state))
        return [dict(row) for row in rows]

    async def list_draft_tasks(self, state: str | None = None) -> list[dict[str, Any]]:
        if state:
            cur = await self.conn.execute(
                "SELECT draft_id FROM draft_tasks WHERE state = ? ORDER BY updated_at DESC",
                (state,),
            )
        else:
            cur = await self.conn.execute("SELECT draft_id FROM draft_tasks ORDER BY updated_at DESC")
        ids = [r["draft_id"] for r in await cur.fetchall()]
        results: list[dict[str, Any]] = []
        for did in ids:
            item = await self.get_draft_task(did)
            if item:
                results.append(item)
        return results

    async def record_draft_revision(
        self,
        draft_id: str,
        *,
        new_body: str,
        user_feedback: str,
        diff_unified: str,
        cited_memory_ids: list[str] | None = None,
        proposed_pref_update: str = "",
        subject: str | None = None,
    ) -> dict[str, Any]:
        current = await self.get_draft_task(draft_id)
        if not current:
            raise KeyError(f"Draft not found: {draft_id}")
        next_ver = current["current_version"] + 1
        now = utc_now()
        cited = cited_memory_ids if cited_memory_ids is not None else current["cited_memory_ids"]
        await self.conn.execute(
            """
            UPDATE draft_tasks
            SET state = 'PENDING_REVIEW',
                current_version = ?,
                subject = COALESCE(?, subject),
                body_text = ?,
                cited_memory_ids_json = ?,
                proposed_pref_update = ?,
                updated_at = ?
            WHERE draft_id = ?
            """,
            (next_ver, subject, new_body, json.dumps(cited, ensure_ascii=False), proposed_pref_update, now, draft_id),
        )
        await self.conn.execute(
            """
            INSERT INTO draft_revisions(revision_id, draft_id, version, user_feedback, body_text, diff_unified, cited_memory_ids_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (new_id("rev"), draft_id, next_ver, user_feedback, new_body, diff_unified, json.dumps(cited, ensure_ascii=False), now),
        )
        await self.conn.commit()
        return await self.get_draft_task(draft_id)  # type: ignore[return-value]

    async def update_draft_state(
        self,
        draft_id: str,
        *,
        state: str,
        idempotency_key: str | None = None,
        approval_actor: str | None = None,
        approved_at: str | None = None,
        sent_at: str | None = None,
        send_receipt: dict[str, Any] | None = None,
        last_error: str | None = None,
    ) -> dict[str, Any] | None:
        await self.conn.execute(
            """
            UPDATE draft_tasks
            SET state = ?,
                idempotency_key = COALESCE(?, idempotency_key),
                approval_actor = COALESCE(?, approval_actor),
                approved_at = COALESCE(?, approved_at),
                sent_at = COALESCE(?, sent_at),
                send_receipt_json = COALESCE(?, send_receipt_json),
                last_error = ?,
                updated_at = ?
            WHERE draft_id = ?
            """,
            (
                state,
                idempotency_key,
                approval_actor,
                approved_at,
                sent_at,
                json.dumps(send_receipt, ensure_ascii=False) if send_receipt is not None else None,
                last_error,
                utc_now(),
                draft_id,
            ),
        )
        await self.conn.commit()
        return await self.get_draft_task(draft_id)

    async def find_draft_by_idempotency_key(self, key: str) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT draft_id FROM draft_tasks WHERE idempotency_key = ?", (key,))
        row = await cur.fetchone()
        return await self.get_draft_task(row["draft_id"]) if row else None

    # ── Ops Approvals, Snapshots & Audit Log ─────────────────────────────

    async def create_ops_approval(
        self,
        *,
        lane_id: str,
        kind: str,
        summary: str,
        command_or_payload: str,
        risk_tier: int = 2,
        turn_id: str | None = None,
    ) -> dict[str, Any]:
        aid = new_id("apr")
        now = utc_now()
        await self.conn.execute(
            """
            INSERT INTO ops_approvals(approval_id, lane_id, turn_id, kind, summary, command_or_payload, risk_tier, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (aid, lane_id, turn_id, kind, summary, command_or_payload, risk_tier, now),
        )
        await self.conn.commit()
        return await self.get_ops_approval(aid)  # type: ignore[return-value]

    async def get_ops_approval(self, approval_id: str) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT * FROM ops_approvals WHERE approval_id = ?", (approval_id,))
        row = await cur.fetchone()
        return dict(row) if row else None

    async def list_ops_approvals(self, status: str | None = None) -> list[dict[str, Any]]:
        if status:
            cur = await self.conn.execute(
                "SELECT * FROM ops_approvals WHERE status = ? ORDER BY created_at DESC",
                (status,),
            )
        else:
            cur = await self.conn.execute("SELECT * FROM ops_approvals ORDER BY created_at DESC")
        return [dict(r) for r in await cur.fetchall()]

    async def resolve_ops_approval(self, approval_id: str, status: str, note: str | None = None) -> dict[str, Any] | None:
        await self.conn.execute(
            "UPDATE ops_approvals SET status = ?, decision_note = ?, resolved_at = ? WHERE approval_id = ?",
            (status, note, utc_now(), approval_id),
        )
        await self.conn.commit()
        return await self.get_ops_approval(approval_id)

    async def record_ops_snapshot(
        self,
        *,
        target_name: str,
        status: str,
        summary: str,
        metrics: dict[str, Any],
    ) -> dict[str, Any]:
        sid = new_id("ops")
        now = utc_now()
        await self.conn.execute(
            "INSERT INTO ops_snapshots(snapshot_id, target_name, status, summary, metrics_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (sid, target_name, status, summary, json.dumps(metrics, ensure_ascii=False), now),
        )
        await self.conn.commit()
        return {
            "snapshot_id": sid,
            "target_name": target_name,
            "status": status,
            "summary": summary,
            "metrics": metrics,
            "created_at": now,
        }

    async def list_ops_snapshots(self, limit: int = 30) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            "SELECT * FROM ops_snapshots ORDER BY created_at DESC LIMIT ?",
            (limit,),
        )
        return [
            {
                "snapshot_id": r["snapshot_id"],
                "target_name": r["target_name"],
                "status": r["status"],
                "summary": r["summary"],
                "metrics": json.loads(r["metrics_json"]),
                "created_at": r["created_at"],
            }
            for r in await cur.fetchall()
        ]

    async def log_audit(self, action: str, actor: str, target_id: str | None = None, detail: dict[str, Any] | None = None) -> None:
        await self.conn.execute(
            "INSERT INTO audit_log(action, actor, target_id, detail_json, created_at) VALUES (?, ?, ?, ?, ?)",
            (action, actor, target_id, json.dumps(detail or {}, ensure_ascii=False), utc_now()),
        )
        await self.conn.commit()

    # ── Row Mappers ──────────────────────────────────────────────────────

    @staticmethod
    def _lane_from_row(r: aiosqlite.Row) -> dict[str, Any]:
        return {
            "lane_id": r["lane_id"],
            "lane_type": r["lane_type"],
            "title": r["title"],
            "codex_thread_id": r["codex_thread_id"],
            "est_context_tokens": r["est_context_tokens"],
            "compaction_count": r["compaction_count"],
            "checkpoint_summary": r["checkpoint_summary"],
            "status": r["status"],
            "metadata": json.loads(r["metadata_json"]),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    @staticmethod
    def _message_from_row(r: aiosqlite.Row) -> dict[str, Any]:
        return {
            "seq": r["seq"],
            "message_id": r["message_id"],
            "lane_id": r["lane_id"],
            "role": r["role"],
            "content_md": r["content_md"],
            "structured": json.loads(r["structured_json"]),
            "media_ids": json.loads(r["media_ids_json"]),
            "token_estimate": r["token_estimate"],
            "created_at": r["created_at"],
        }

    @staticmethod
    def _media_from_row(r: aiosqlite.Row) -> dict[str, Any]:
        return {
            "asset_id": r["asset_id"],
            "sha256": r["sha256"],
            "filename": r["filename"],
            "mime_type": r["mime_type"],
            "media_kind": r["media_kind"],
            "size_bytes": r["size_bytes"],
            "storage_path": r["storage_path"],
            "preview_path": r["preview_path"],
            "parse_status": r["parse_status"],
            "parse_error": r["parse_error"],
            "l1_summary": r["l1_summary"],
            "l2_markdown_path": r["l2_markdown_path"],
            "metadata": json.loads(r["metadata_json"]),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    @staticmethod
    def _contact_from_row(r: aiosqlite.Row) -> dict[str, Any]:
        return {
            "contact_id": r["contact_id"],
            "display_name": r["display_name"],
            "relationship": r["relationship"],
            "addresses": json.loads(r["addresses_json"]),
            "language_pref": r["language_pref"],
            "style_rules_md": r["style_rules_md"],
            "notes_md": r["notes_md"],
            "updated_at": r["updated_at"],
        }

    @staticmethod
    def _fact_from_row(r: aiosqlite.Row) -> dict[str, Any]:
        return {
            "fact_id": r["fact_id"],
            "tier": r["tier"],
            "scope": r["scope"],
            "title": r["title"],
            "content": r["content"],
            "tags": json.loads(r["tags_json"]),
            "source_ref": r["source_ref"],
            "embedding": json.loads(r["embedding_json"]) if r["embedding_json"] else None,
            "valid_from": r["valid_from"],
            "valid_until": r["valid_until"],
            "superseded_by": r["superseded_by"],
            "confidence": r["confidence"],
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    @staticmethod
    def _ext_msg_from_row(r: aiosqlite.Row) -> dict[str, Any]:
        return {
            "ext_msg_id": r["ext_msg_id"],
            "channel": r["channel"],
            "external_thread_id": r["external_thread_id"],
            "sender_address": r["sender_address"],
            "sender_name": r["sender_name"],
            "contact_id": r["contact_id"],
            "subject": r["subject"],
            "body_text": r["body_text"],
            "media_ids": json.loads(r["media_ids_json"]),
            "received_at": r["received_at"],
            "triage_status": r["triage_status"],
        }

    @staticmethod
    def _draft_from_row(r: aiosqlite.Row) -> dict[str, Any]:
        return {
            "draft_id": r["draft_id"],
            "ext_msg_id": r["ext_msg_id"],
            "lane_id": r["lane_id"],
            "channel": r["channel"],
            "state": r["state"],
            "current_version": r["current_version"],
            "recipients": json.loads(r["recipient_json"]),
            "subject": r["subject"],
            "body_text": r["body_text"],
            "attachments": json.loads(r["attachments_json"]),
            "cited_memory_ids": json.loads(r["cited_memory_ids_json"]),
            "proposed_pref_update": r["proposed_pref_update"],
            "idempotency_key": r["idempotency_key"],
            "approval_actor": r["approval_actor"],
            "approved_at": r["approved_at"],
            "sent_at": r["sent_at"],
            "send_receipt": json.loads(r["send_receipt_json"]),
            "last_error": r["last_error"],
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }
