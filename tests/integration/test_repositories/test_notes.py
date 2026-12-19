"""Project notes exercise the real project guard, private files, backup and recovery."""

import fcntl
import os
from pathlib import Path

import pytest
from sqlmodel import Session, SQLModel

from stackos.backups import (
    BackupPolicy,
    create_backup,
    generate_recovery_key,
    restore_backup,
    save_policy,
)
from stackos.db.connection import make_engine
from stackos.db.models import Project
from stackos.project_cleanup import ProjectCleanupService
from stackos.repositories import notes as note_store
from stackos.repositories.base import ConflictError, NotFoundError, ValidationError
from stackos.repositories.notes import NoteRepository
from stackos.repositories.projects import ProjectRepository
from tests.integration.test_project_cleanup import confirmation
from tests.integration.test_project_cleanup import fixture as fixture


@pytest.fixture
def notes(session, settings, project_id):
    settings.ensure_dirs()
    return NoteRepository(session, settings, project_id)


def test_stale_writer_and_atomic_failure_preserve_saved_revision(
    notes, settings, project_id, monkeypatch
):
    root = settings.data_dir / "projects" / str(project_id) / "notes"
    assert notes.search() == {"items": [], "total": 0}
    assert not root.exists()
    saved = notes.create("Drafts/Who", "before")
    key = saved["note_id"]
    updated = notes.update(key, saved["etag"], "after")
    assert updated["etag"] != saved["etag"]
    with pytest.raises(ConflictError):
        notes.update(key, saved["etag"], "late")
    with pytest.raises(ConflictError):
        notes.trash(key, saved["etag"])

    def fail(*args, **kwargs):
        raise OSError("test failure")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(ConflictError):
        notes.update(key, updated["etag"], "lost")
    assert notes.get(key)["body"] == "after"
    assert (root / "Drafts/Who.md").read_text().endswith("after")
    assert [p.name for p in (root / "Drafts").iterdir()] == ["Who.md"]


def test_projection_cache_reuses_only_unchanged_content(notes, settings, project_id, monkeypatch):
    note = notes.create("Cache", "## First\n#example")
    note["tags"].clear()
    calls = []
    original = note_store.parse

    def tracked(body):
        calls.append(body)
        return original(body)

    monkeypatch.setattr(note_store, "parse", tracked)
    assert notes.get(note["note_id"])["tags"] == ["example"]
    assert calls == []
    path = settings.data_dir / "projects" / str(project_id) / "notes/Cache.md"
    path.write_text(path.read_text().replace("First", "Third"))
    assert notes.get(note["note_id"])["headings"] == ["Third"]
    assert calls == ["## Third\n#example"]
    with pytest.raises(ConflictError):
        notes.update(note["note_id"], note["etag"], "late")


def test_move_trash_collision_and_recovery(notes):
    first = notes.create("One", "hello")
    key = first["note_id"]
    moved = notes.move(key, first["etag"], "Folder/Two.md")
    assert moved["etag"] != first["etag"]
    assert moved["title"] == "Two"
    trash = notes.trash(key, moved["etag"])
    assert notes.search()["total"] == 0
    assert notes.search(trash=True)["items"][0]["note_id"] == key
    assert notes.get(key)["trashed"]
    second = notes.create("Folder/Two.md", "other")
    with pytest.raises(ConflictError):
        notes.restore(key, trash["etag"])
    notes.move(second["note_id"], second["etag"], "Other.md")
    restored = notes.restore(key, trash["etag"])
    assert restored["path"] == moved["path"]
    assert notes.get(key)["body"] == "hello"


def test_link_projection_and_resolution_change(notes):
    brief = notes.create(
        "Demo/Brief",
        """# Brief
[[Field#Result|label]] [Checklist](Checklist.md) [[Alias]] #demo

`[[Example]]`

~~~
[[Ignored]] #ignored
~~~
""",
    )
    key = brief["note_id"]
    assert [ref["create_path"] for ref in notes.links(key)["outgoing"]] == [
        "Field.md",
        "Demo/Checklist.md",
        "Alias.md",
    ]
    assert notes.search("#demo")["total"] == 1
    assert notes.search("#ignored")["total"] == 0
    field = notes.create(
        "Lab/Field",
        "---\naliases: [Alias]\ntags: [testing]\nstage: draft\n---\n## Result\nAirplane",
    )
    check = notes.create("Demo/Checklist", "done")
    assert notes.search("stage: draft")["total"] == 1
    assert notes.search("AIRPLANE")["total"] == 1
    assert notes.search("#testing")["total"] == 1
    assert notes.get(field["note_id"])["headings"] == ["Result"]
    assert [ref["note_id"] for ref in notes.links(key)["outgoing"]] == [
        field["note_id"],
        check["note_id"],
        field["note_id"],
    ]
    assert notes.links(field["note_id"], limit=1)["backlinks_total"] == 2
    assert notes.links(field["note_id"], limit=1, offset=1)["backlinks"][0]["note_id"] == key
    with pytest.raises(ConflictError, match="break links"):
        notes.move(key, brief["etag"], "Elsewhere/Brief")
    with pytest.raises(ConflictError, match="break links"):
        notes.move(field["note_id"], field["etag"], "Lab/New")
    notes.create("Second/Field", "Other result")
    assert notes.links(key)["outgoing"][0]["status"] == "ambiguous"
    notes.update(key, brief["etag"], "[[Lab/Field#Missing]]")
    assert notes.links(key)["outgoing"][0]["status"] == "missing"
    assert notes.links(key)["outgoing"][0]["note_id"] == field["note_id"]


def test_wiki_and_markdown_destination_paths(notes):
    root = notes.create("Intro", "root")
    local = notes.create("Demo/Intro", "local")
    source = notes.create("Demo/Brief", "[[Intro.md]] [label](Intro.md)")
    links = notes.links(source["note_id"])["outgoing"]
    assert [(item["wiki"], item["note_id"]) for item in links] == [
        (True, root["note_id"]),
        (False, local["note_id"]),
    ]


def test_missing_paths_do_not_escape_or_create_non_notes(notes):
    item = notes.create(
        "Nested/Brief", "[link](../../target.md) [pdf](File.pdf) [[../outside]] [ok](../Target.md)"
    )
    assert [ref["create_path"] for ref in notes.links(item["note_id"])["outgoing"]] == [
        None,
        None,
        None,
        "Target.md",
    ]


def test_full_collection_recovery_and_staging(notes, settings, project_id, monkeypatch):
    item = notes.create("Café", "original")
    with pytest.raises(ConflictError):
        notes.create("CAFE\u0301", "case collision")
    root = settings.data_dir / "projects" / str(project_id) / "notes"
    (root / ("." + ("a" * 32) + ".tmp")).write_text("interrupted")
    assert notes.get(item["note_id"])["body"] == "original"
    monkeypatch.setattr(note_store, "MAX_COLLECTION_BYTES", (root / "Café.md").stat().st_size)
    with pytest.raises(ConflictError):
        notes.create("Extra", "more")
    trash = notes.trash(item["note_id"], item["etag"])
    assert notes.restore(item["note_id"], trash["etag"])["path"] == "Café.md"


@pytest.mark.asyncio
async def test_project_cleanup_isolated(fixture):
    session, settings, project, other = fixture
    deleted = NoteRepository(session, settings, project.id)
    kept = NoteRepository(session, settings, other.id)
    deleted.create("Name", "deleted")
    saved = kept.create("Name", "kept")
    session.commit()
    assert (
        await ProjectCleanupService(session, settings).delete(
            project.id, confirmation=confirmation(project)
        )
    ).status == "deleted"
    assert not (settings.data_dir / "projects" / str(project.id)).exists()
    assert kept.get(saved["note_id"])["body"] == "kept"
    with pytest.raises(NotFoundError):
        deleted.create("Name", "recreated")


@pytest.mark.parametrize(
    "path",
    [
        "",
        "..",
        "/tmp/test",
        "../a",
        "x/../a",
        "x//a",
        "x\\a",
        ".trash/b",
        ".writer.lock",
        "bad\x00char",
        "a\nb",
        "x#bad",
        "bad|name",
    ],
)
def test_reject_unsafe_path(notes, path):
    with pytest.raises(ValidationError):
        notes.create(path, "x")


def test_scope_and_cleanup_fence(notes, session, settings, project_id):
    other = (
        ProjectRepository(session).create(slug="other", name="Other", domain="other.test").data.id
    )
    foreign = NoteRepository(session, settings, other)
    item = notes.create("launch", "local information")
    foreign.create("launch", "separate")
    assert foreign.search("local")["total"] == 0
    with pytest.raises(NotFoundError):
        foreign.get(item["note_id"])
    with pytest.raises(NotFoundError):
        foreign.update(item["note_id"], item["etag"], "new")
    assert notes.get(item["note_id"])["body"] == "local information"
    target = session.get(Project, project_id)
    target.cleanup_json = {"operation_id": "pending"}
    session.commit()
    with pytest.raises(ConflictError):
        notes.create("next", "forbidden")
    with pytest.raises(ConflictError):
        notes.search()


def test_locked_writer_and_unsafe_storage(notes, settings, project_id, tmp_path):
    saved = notes.create("Info", "source")
    root = settings.data_dir / "projects" / str(project_id) / "notes"
    for path in (root.parent / ".writer.lock", root / ".writer.lock"):
        with path.open("rb") as f:
            fcntl.flock(f, fcntl.LOCK_SH)
            with pytest.raises(ConflictError):
                notes.update(saved["note_id"], saved["etag"], "changed")
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "nested").symlink_to(outside)
    with pytest.raises(ConflictError):
        notes.create("nested/External", "")
    assert not list(outside.iterdir())
    (root / "nested").unlink()
    os.link(root / "Info.md", outside / "linked.md")
    with pytest.raises(ConflictError):
        notes.get(saved["note_id"])
    (outside / "linked.md").unlink()
    (root / "Duplicate.md").write_bytes((root / "Info.md").read_bytes())
    with pytest.raises(ConflictError):
        notes.search()
    (root / "Duplicate.md").write_text("bad")
    with pytest.raises(ConflictError):
        notes.search()


@pytest.mark.parametrize(
    "body",
    [
        "token=do-not-persist",
        "---\npassword: value\n---\n",
        "---\nstackos_id: overwrite\n---\n",
        "---\ntags: &t [ *t ]\n---\n",
        "---\ntags: [broken\n---\n",
        "😀" * 17000,
    ],
)
def test_reject_unsafe_body(notes, body):
    with pytest.raises(ValidationError):
        notes.create("bad", body)
    assert notes.search()["total"] == 0


def test_project_notes_encrypted_roundtrip(settings, tmp_path):
    settings.ensure_dirs()
    settings.seed_path.write_bytes(os.urandom(32))
    settings.token_path.write_text("synthetic")
    engine = make_engine(settings.db_path)
    SQLModel.metadata.create_all(engine)
    body = "---\nowner: editor\naliases: [First]\n---\n# Draft\nPortable text"
    with Session(engine) as session:
        pid = (
            ProjectRepository(session)
            .create(slug="notebook", name="Notebook", domain="example.test")
            .data.id
        )
        repo = NoteRepository(session, settings, pid)
        note = repo.create("Notes/One", body)
        other = repo.create("Other", "[[First]]")
        session.commit()
    engine.dispose()
    private, public = tmp_path / "keys/private.pem", tmp_path / "keys/public.pem"
    generate_recovery_key(settings, private, public)
    save_policy(settings, BackupPolicy(recipient_public_key=public.read_text()))
    archive = Path(create_backup(settings)["path"])
    assert b"Portable text" not in archive.read_bytes()
    target = tmp_path / "restore"
    assert restore_backup(settings, archive, private, target)["verified"]
    restored = settings.model_copy(
        update={"data_dir": target / "data", "state_dir": target / "state"}
    )
    engine = make_engine(restored.db_path)
    with Session(engine) as session:
        repo = NoteRepository(session, restored, pid)
        assert repo.get(note["note_id"])["body"] == body
        assert repo.search("portable")["items"][0]["etag"] == note["etag"]
        assert repo.links(note["note_id"])["backlinks"][0]["note_id"] == other["note_id"]
        repo.update(note["note_id"], note["etag"], "after")
        assert repo.search("portable")["total"] == 0
    engine.dispose()
