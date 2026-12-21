"""Atomic handoff from an IMAP UID to one local review, including PDF references."""

from __future__ import annotations

import asyncio
import hashlib
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from app.channels.draft_fsm import DraftOrchestrator
from app.channels.imap import IncomingMail
from app.db.autonomy import dump, transaction
from app.db.repository import new_id, utc_now


def _stage_pdfs(directory: Path, message: IncomingMail):
    # Use the vault's content-addressed paths. Register assets in the review transaction,
    # since MediaVault.store_bytes commits each asset separately.
    assets = []
    for pdf in message.attachments:
        digest = hashlib.sha256(pdf.payload).hexdigest()
        path = directory / f"{digest}.pdf"
        if not path.exists():
            temp = NamedTemporaryFile(dir=directory, delete=False)
            try:
                with temp:
                    temp.write(pdf.payload)
                os.replace(temp.name, path)
            finally:
                Path(temp.name).unlink(missing_ok=True)
        assets.append((new_id("med"), digest, pdf.filename, len(pdf.payload), str(path)))
    return assets


async def create_review(drafts: DraftOrchestrator, message: IncomingMail, key: tuple, ext_id: str) -> str | None:
    cfg = drafts.settings
    if not message.received_at:
        raise ValueError("INTERNALDATE")
    address, subject = message.sender_address, message.subject
    contact = await drafts.repo.find_contact_by_address(address)
    if not contact and address not in {a.strip().lower() for a in cfg.imap_allowed_senders}:
        return None
    name = message.sender_name or (contact["display_name"] if contact else address)
    reply, cited = await drafts.prepare_reply(contact, name, subject[:512], message.body_text[:8000])
    assets = await asyncio.to_thread(_stage_pdfs, cfg.media_dir / "blobs", message)
    draft_id, lane_id, now = new_id("drf"), "draft:" + new_id("imap"), utc_now()
    reply_subject = f"Re: {subject}" if subject and not subject.lower().startswith("re:") else (subject or "回复")
    async with transaction(cfg) as db:
        inserted = await db.execute(
            """INSERT INTO external_messages(ext_msg_id,channel,external_thread_id,sender_address,sender_name,
               contact_id,subject,body_text,media_ids_json,received_at,triage_status)
               VALUES(?,'imap',?,?,?,?,?,?,?,?,'drafted') ON CONFLICT(ext_msg_id) DO NOTHING""",
            (ext_id, message.external_thread_id, address, name, contact["contact_id"] if contact else None,
             subject, message.body_text, dump([a[0] for a in assets]), message.received_at),
        )
        if not inserted.rowcount:
            return None
        await db.executemany(
            """INSERT INTO media_assets(asset_id,sha256,filename,size_bytes,storage_path,mime_type,media_kind,
               created_at,updated_at) VALUES(?,?,?,?,?,'application/pdf','document',?,?)""",
            [(*asset, now, now) for asset in assets],
        )
        await db.execute(
            """INSERT INTO lanes(lane_id,lane_type,title,metadata_json,created_at,updated_at)
               VALUES(?,'draft',?,?,?,?)""",
            (lane_id, f"草稿审核：{subject or address}", dump({"ext_msg_id": ext_id, "channel": "imap"}), now, now),
        )
        await db.execute(
            """INSERT INTO draft_tasks(draft_id,ext_msg_id,lane_id,channel,state,recipient_json,subject,
               body_text,cited_memory_ids_json,created_at,updated_at)
               VALUES(?,?,?,'imap','PENDING_REVIEW',?,?,?,?,?,?)""",
            (draft_id, ext_id, lane_id, dump([address]), reply_subject, reply, dump(cited), now, now),
        )
        await db.execute(
            """INSERT INTO draft_revisions(revision_id,draft_id,version,body_text,cited_memory_ids_json,created_at)
               VALUES(?,?,1,?,?,?)""", (new_id("rev"), draft_id, reply, dump(cited), now),
        )
        linked = await db.execute(
            """UPDATE imap_work SET draft_id=? WHERE mailbox=? AND validity=? AND uid=? AND draft_id IS NULL""",
            (draft_id, *key),
        )
        if linked.rowcount != 1:
            raise RuntimeError("IMAP work item changed")
    return draft_id
