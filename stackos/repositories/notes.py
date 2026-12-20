"""Managed project notes. Markdown files are authoritative, including after recovery."""

import hashlib
import os
import re
import unicodedata
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import replace
from pathlib import Path
from threading import Lock
from uuid import uuid4

from sqlmodel import Session

from stackos.artifacts.redaction import redact_secret_text
from stackos.backups.filesystem import (
    canonical,
    directory_inventory,
    identity,
    managed_writer_lock,
    open_relative,
    private_directory,
    source_lock,
)
from stackos.backups.models import BackupError
from stackos.config import Settings
from stackos.repositories.base import ConflictError, NotFoundError, ValidationError
from stackos.repositories.notes_markdown import Destinations, Metadata, Note, folded, parse
from stackos.repositories.projects import ProjectRepository

MAX_BODY_BYTES = 65536
MAX_PATH_BYTES = 240
MAX_QUERY_LENGTH = 513  # One maximum-length tag plus its search prefix.
MAX_NOTES = 1000
MAX_COLLECTION_BYTES = 8 * 1024 * 1024
_HEADER = re.compile(r'\A---\nstackos_id: "([1-9][0-9]*):([a-f0-9]{32})"\n')
_INVALID = re.compile(r'[\x00-\x1f\x7f\\:#|?*"<>\[\]]')


def _path(value: str) -> str:
    path = unicodedata.normalize("NFC", value)
    if not path.endswith(".md"):
        path += ".md"
    parts = path.split("/")
    if (
        len(path.encode()) > MAX_PATH_BYTES
        or len(parts) > 10
        or _INVALID.search(path)
        or any(not part or part.startswith(".") or part.strip() != part for part in parts)
        or not parts[-1][:-3].strip()
        or redact_secret_text(path) != path
    ):
        raise ValidationError("Use a short relative note path without hidden or special names.")
    return path


def _serialize(project_id: int, note_id: str, body: str, frontmatter: bool) -> bytes:
    # Keep a single valid YAML block while preserving the exact user text on read.
    header = f'---\nstackos_id: "{project_id}:{note_id}"\n'
    return (header + (body[3:] if frontmatter else "---\n" + body)).encode()


_projections: OrderedDict[tuple[int, bytes, bool], Metadata] = OrderedDict()
_projections_lock = Lock()


def _metadata(project_id: int, body: str, *, wrapped: bool = False) -> Metadata:
    """Cache only validated Markdown projections. Always re-read files and resolve links."""
    encoded = body.encode()
    key = (project_id, hashlib.sha256(encoded).digest(), wrapped)
    with _projections_lock:
        if key in _projections:
            _projections.move_to_end(key)
            return _projections[key]
    if len(encoded) > MAX_BODY_BYTES or "\x00" in body or redact_secret_text(body) != body:
        raise ValidationError("Remove sensitive or invalid content and keep notes within 64 KiB.")
    metadata = parse(body, wrapped=wrapped)
    with _projections_lock:
        _projections[key] = metadata
        if len(_projections) > MAX_NOTES:
            _projections.popitem(last=False)
    return metadata


def _decode(project_id: int, raw: bytes, relative: str) -> Note:
    text = raw.decode()
    match = _HEADER.match(text)
    if not match or match[1] != str(project_id):
        raise ConflictError("Invalid project note identity. Check managed storage.")
    note_id = match[2]
    rest = text[match.end() :]
    wrapped = rest.startswith("---\n")
    body = rest[4:] if wrapped else "---" + rest
    trashed = relative.startswith(".trash/")
    path = relative.removeprefix(f".trash/{note_id}/") if trashed else relative
    if _path(path) != path:
        raise ValidationError("Invalid managed note content.")
    metadata = _metadata(project_id, body, wrapped=wrapped and body.startswith("---"))
    if raw != _serialize(project_id, note_id, body, metadata.frontmatter):
        raise ValidationError("Malformed note header.")
    digest = hashlib.sha256(relative.encode() + b"\0" + raw).hexdigest()
    return Note(note_id, path, digest, body, trashed, metadata, len(raw))


def _snapshot(root: Path, project_id: int) -> list[Note]:
    notes: list[Note] = []
    seen = set()
    paths = set()
    total = 0
    for name, expected in directory_inventory(root).items():
        if name.endswith("/") or name == ".writer.lock":
            continue
        if re.fullmatch(r"\.[0-9a-f]{32}\.tmp", Path(name).name):
            continue  # A crash before the atomic replacement leaves the old note authoritative.
        if not name.endswith(".md") or len(notes) >= MAX_NOTES:
            raise ConflictError("Unexpected file or too many notes in managed storage.")
        total += expected[2]
        if total > MAX_COLLECTION_BYTES or expected[2] > MAX_BODY_BYTES + 128:
            raise ConflictError("Managed notes exceed the collection size limit.")
        with os.fdopen(open_relative(root, name), "rb") as f:
            info = os.fstat(f.fileno())
            if info.st_nlink != 1 or identity(info) != expected:
                raise ConflictError("Unsafe or changed managed note.")
            raw = f.read(MAX_BODY_BYTES + 129)
            if identity(os.fstat(f.fileno())) != expected:
                raise ConflictError("A managed note changed during reading.")
        try:
            note = _decode(project_id, raw, unicodedata.normalize("NFC", name))
        except ValidationError:
            raise ConflictError("A managed note needs repair. Check its format.") from None
        if note.note_id in seen or folded(name) in paths:
            raise ConflictError("Duplicate note identity or path. Check managed storage.")
        notes.append(note)
        seen.add(note.note_id)
        paths.add(folded(name))
    return notes


def _find(notes: list[Note], note_id: str) -> Note:
    for note in notes:
        if note.note_id == note_id:
            return note
    raise NotFoundError("Note not found.")


def _relative(note: Note) -> str:
    return f".trash/{note.note_id}/{note.path}" if note.trashed else note.path


@contextmanager
def _directory(root: Path, relative: str, *, create: bool = False) -> Iterator[int]:
    """Pin each component for writes as well as reads. Never follow a linked folder."""
    with ExitStack() as opened:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(root, flags)
        opened.callback(os.close, fd)
        for part in Path(relative).parts[:-1]:
            if create:
                with suppress(FileExistsError):
                    os.mkdir(part, 0o700, dir_fd=fd)
                    os.fsync(fd)
            fd = os.open(part, flags, dir_fd=fd)
            opened.callback(os.close, fd)
        yield fd


def _publish(
    root: Path, relative: str, *, raw: bytes | None = None, previous: str | None = None
) -> None:
    with _directory(root, relative, create=True) as dest:
        filename = Path(relative).name
        if previous != relative:
            try:
                os.stat(filename, dir_fd=dest, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise ConflictError("A file already uses that path.")
        if raw is not None:
            temp = f".{uuid4().hex}.tmp"
            fd = os.open(
                temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dest
            )
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp, filename, src_dir_fd=dest, dst_dir_fd=dest)
            finally:
                with suppress(FileNotFoundError):
                    os.unlink(temp, dir_fd=dest)
        elif previous:
            with _directory(root, previous) as src:
                os.rename(Path(previous).name, filename, src_dir_fd=src, dst_dir_fd=dest)
                os.fsync(src)
            # Folders have no independent state. Retire empty paths after move or restore.
            for directory in Path(previous).parents:
                if not directory.parts:
                    break
                try:
                    with _directory(root, str(directory)) as parent:
                        os.rmdir(directory.name, dir_fd=parent)
                except OSError:
                    break
        os.fsync(dest)


def _check_move(notes: list[Note], source: Note, destination: str) -> None:
    """No multi-file rewrite. Allow a rename only if existing edges survive."""
    moved = replace(source, path=destination)
    before = Destinations(notes)
    after = Destinations([moved if n == source else n for n in notes])
    for note in notes:
        if note.trashed:
            continue
        for ref in note.metadata.references:
            _, old = before.resolve(note, ref)
            _, new = after.resolve(moved if note == source else note, ref)
            if old and (not new or old.note_id != new.note_id):
                raise ConflictError(
                    "Move would break links. Update the references first.",
                    data={"path": note.path, "target": ref.target},
                )


class NoteRepository:
    def __init__(self, session: Session, settings: Settings, project_id: int):
        self.projects = ProjectRepository(session)
        self.settings = settings
        self.project_id = project_id

    @contextmanager
    def _collection(self, *, write: bool = False) -> Iterator[tuple[Path, list[Note]]]:
        self.projects.require_available(self.project_id, reserve=write)
        try:
            parent = canonical(self.settings.data_dir / "projects" / str(self.project_id))
            root = canonical(parent / "notes")
            if not write and not root.exists():
                yield root, []
                return
            if write:
                private_directory(parent)
            with ExitStack() as locks:
                for directory in (parent, root):
                    lock = directory / ".writer.lock"
                    if write:
                        private_directory(directory)
                        locks.enter_context(managed_writer_lock(lock, create=True))
                    else:
                        locks.enter_context(source_lock(lock))
                self.projects.require_available(self.project_id)
                yield root, _snapshot(root, self.project_id)
        except (BackupError, OSError, ValueError, RecursionError):
            raise ConflictError(
                "Project notes are busy or unavailable. Check storage and retry."
            ) from None

    def search(
        self, query: str = "", trash: bool = False, limit: int = 50, offset: int = 0
    ) -> dict:
        if len(query) > MAX_QUERY_LENGTH or not 1 <= limit <= 100 or offset < 0:
            raise ValidationError("Invalid note search bounds.")
        term = folded(query.strip())
        with self._collection() as (_, notes):
            matches: list[tuple[int, Note]] = []
            for note in notes:
                if note.trashed != trash:
                    continue
                rank = 2
                if term.startswith("#"):
                    if term[1:] not in map(folded, note.metadata.tags):
                        continue
                elif term:
                    path = folded(note.path)
                    if term == path:
                        rank = 0
                    elif term == folded(note.title) or term in map(folded, note.metadata.aliases):
                        rank = 1
                    elif term not in path and term not in folded(note.body):
                        continue
                matches.append((rank, note))
            matches.sort(key=lambda hit: (hit[0], folded(hit[1].path), hit[1].note_id))
            items = [
                {**note.summary(), "snippet": note.metadata.snippet(term if rank == 2 else "")}
                for rank, note in matches[offset : offset + limit]
            ]
            return {"items": items, "total": len(matches)}

    def get(self, note_id: str) -> dict:
        with self._collection() as (_, notes):
            note = _find(notes, note_id)
            return {**note.summary(), "body": note.body, "headings": list(note.metadata.headings)}

    def links(self, note_id: str, limit: int = 25, offset: int = 0) -> dict:
        if not 1 <= limit <= 50 or offset < 0:
            raise ValidationError("Invalid note link bounds.")
        with self._collection() as (_, notes):
            selected = _find(notes, note_id)
            index = Destinations(notes)
            deleted = Destinations(notes, trashed=True)
            edges: dict[str, list[dict]] = {"outgoing": [], "backlinks": []}
            counts = {"outgoing_total": 0, "backlinks_total": 0}
            for source in notes:
                if selected.trashed or source.trashed:
                    continue
                for ref in source.metadata.references:
                    status, dest = index.resolve(source, ref)
                    if source is selected:
                        kind, other = "outgoing", dest
                    elif dest is selected:
                        kind, other = "backlinks", source
                    else:
                        continue
                    key = kind + "_total"
                    if offset <= counts[key] < offset + limit:
                        create_path = None
                        if (
                            dest is None
                            and status == "missing"
                            and (target := ref.destination(source.path))
                            and deleted.resolve(source, ref) == ("missing", None)
                        ):
                            with suppress(ValidationError):
                                create_path = _path(target)
                        edges[kind].append(
                            {
                                "target": ref.target,
                                "wiki": ref.wiki,
                                "fragment": ref.fragment,
                                "status": status,
                                "context": ref.context,
                                "note_id": other.note_id if other else None,
                                "path": other.path if other else None,
                                "create_path": create_path,
                            }
                        )
                    counts[key] += 1
            return {"source_etag": selected.etag, **edges, **counts}

    def create(self, path: str, body: str = "") -> dict:
        return self._save("create", path=_path(path), body=body)

    def update(self, note_id: str, expected_etag: str, body: str) -> dict:
        return self._save("update", note_id, expected_etag, body=body)

    def move(self, note_id: str, expected_etag: str, path: str) -> dict:
        return self._save("move", note_id, expected_etag, path=_path(path))

    def trash(self, note_id: str, expected_etag: str) -> dict:
        return self._save("trash", note_id, expected_etag)

    def restore(self, note_id: str, expected_etag: str) -> dict:
        return self._save("restore", note_id, expected_etag)

    def _save(
        self,
        action: str,
        note_id: str = "",
        expected_etag: str = "",
        *,
        path: str = "",
        body: str = "",
    ) -> dict:
        with self._collection(write=True) as (root, notes):
            original = None
            if action == "create":
                if len(notes) >= MAX_NOTES:
                    raise ConflictError("Project note limit reached.")
                note_id = uuid4().hex
            else:
                original = _find(notes, note_id)
                if original.etag != expected_etag:
                    raise ConflictError(
                        "The note changed. Keep your draft and reload to compare.",
                        data={"code": "stale_revision", "etag": original.etag},
                    )
                if original.trashed != (action == "restore"):
                    raise ConflictError("The note is in the wrong state for this action.")
                if action == "move":
                    _check_move(notes, original, path)
                path = path or original.path
                if action != "update":
                    body = original.body
            relative = f".trash/{note_id}/{path}" if action == "trash" else path
            if any(n is not original and folded(_relative(n)) == folded(relative) for n in notes):
                raise ConflictError("A note already uses that path.")
            metadata = (
                original.metadata
                if original is not None and action != "update"
                else _metadata(self.project_id, body)
            )
            raw = _serialize(self.project_id, note_id, body, metadata.frontmatter)
            if (
                len(raw) + sum(n.stored_size for n in notes if n is not original)
                > MAX_COLLECTION_BYTES
            ):
                raise ConflictError("Project notes exceed the collection size limit.")
            saved = _decode(self.project_id, raw, relative)
            _publish(
                root,
                relative,
                raw=raw if action in ("create", "update") else None,
                previous=_relative(original) if original else None,
            )
            return saved.summary()
