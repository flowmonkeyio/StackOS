"""Upgrade, lost revision stamps, and encrypted recovery of a populated Inbox."""

import os
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from sqlmodel import Session

from stackos.backups import (
    BackupPolicy,
    create_backup,
    generate_recovery_key,
    restore_backup,
    save_policy,
)
from stackos.config import Settings
from stackos.db.connection import make_engine
from stackos.db.migrate import alembic_config, current_alembic_version, upgrade_to_head
from stackos.repositories.inbox import InboxRepository
from stackos.repositories.projects import ProjectRepository


def test_project_inbox_upgrade_lost_stamp_and_backup(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data", state_dir=tmp_path / "state")
    settings.ensure_dirs()
    settings.seed_path.write_bytes(os.urandom(32))
    settings.token_path.write_text("synthetic-inbox-test-only")
    config = alembic_config(settings)
    command.upgrade(config, "0053_revision_delivery_index")
    engine = make_engine(settings.db_path)
    with Session(engine) as session:
        projects = ProjectRepository(session)
        source = projects.create(slug="sender", name="Sender", domain="test").data
        target = projects.create(slug="recipient", name="Recipient", domain="test").data
    engine.dispose()
    with sqlite3.connect(settings.db_path) as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='inbox_messages'").fetchall()
    upgrade_to_head(settings)
    assert current_alembic_version(settings) == "0054_project_inbox"
    request = dict(
        to_project_id=target.id,
        kind="feedback",
        subject="A recovered message",
        body="Synthetic inbox recovery fixture",
        idempotency_key="recovered-key",
    )
    engine = make_engine(settings.db_path)
    with Session(engine) as session:
        receipt = InboxRepository(session, source.id).send(**request)
        recipient = InboxRepository(session, target.id)
        recipient.archive(receipt.message_id)
        detail = recipient.get(receipt.message_id)
    engine.dispose()
    with pytest.raises(RuntimeError, match="populated"):
        command.downgrade(config, "0053_revision_delivery_index")
    with sqlite3.connect(settings.db_path) as db:
        db.execute("DELETE FROM alembic_version")
    assert upgrade_to_head(settings).stamped_existing_schema
    assert current_alembic_version(settings) == "0054_project_inbox"
    with sqlite3.connect(settings.db_path) as db:
        assert db.execute("SELECT count(*) FROM inbox_messages").fetchone() == (1,)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        keys = db.execute("PRAGMA foreign_key_list(inbox_messages)").fetchall()
        assert [(row[2], row[3], row[6]) for row in keys] == [("projects", "project_id", "CASCADE")]

    archives = tmp_path / "archives"
    archives.mkdir()
    private, public = tmp_path / "private.pem", tmp_path / "public.pem"
    generate_recovery_key(settings, private, public)
    save_policy(
        settings, BackupPolicy(recipient_public_key=public.read_text(), destination=archives)
    )
    archive = archives / "inbox.sbak"
    create_backup(settings, output=archive)
    assert request["body"].encode() not in archive.read_bytes()
    recovery = tmp_path / "recovery"
    restore_backup(settings, archive, private, recovery)
    engine = make_engine(recovery / "data/stackos.db")
    with Session(engine) as session:
        assert InboxRepository(session, source.id).send(**request) == receipt
        recipient = InboxRepository(session, target.id)
        assert recipient.get(receipt.message_id) == detail
        page = recipient.list(folder="archived")
        assert page.unread_count == 0
        assert [row.message_id for row in page.items] == [receipt.message_id]
    engine.dispose()
