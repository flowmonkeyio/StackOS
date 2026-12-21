"""Bounded Markdown projection for project note navigation. No file or URL loading."""

from __future__ import annotations

import posixpath
import re
import unicodedata
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from stackos.artifacts.redaction import redact_secret_text
from stackos.repositories.base import ValidationError

if TYPE_CHECKING:
    from markdown_it import MarkdownIt
    from markdown_it.rules_inline import StateInline
    from markdown_it.token import Token

_FRONTMATTER = re.compile(r"\A---\r?\n(.*?)^---([ \t]*)(?:\r?\n|\Z)", re.S | re.M)
_EXACT_FRONTMATTER = re.compile(r"\A---\r?\n(.*?)^---(?:\r?\n|\Z)", re.S | re.M)
_WIKI = re.compile(r"\[\[([^\[\]\r\n]{1,512})\]\]")
_TAG = re.compile(r"(?<![\w#])#([\w/-]+)")
_SCHEME = re.compile(r"^[A-Za-z][\w+.-]*:|^//")
_EXCERPT = 180


def _wiki(state: StateInline, silent: bool) -> bool:
    match = _WIKI.match(state.src, state.pos, state.posMax)
    if not match:
        return False
    if not silent:
        token = state.push("wikilink", "", 0)
        target, _, label = match[1].partition("|")
        token.content = target.strip()
        token.meta["label"] = label.strip() or token.content
    state.pos = match.end()
    return True


@lru_cache(maxsize=1)
def _get_parser() -> MarkdownIt:
    from markdown_it import MarkdownIt

    parser = MarkdownIt("commonmark")
    parser.inline.ruler.before("link", "wikilink", _wiki)
    return parser


def folded(text: str) -> str:
    return unicodedata.normalize("NFC", text.casefold())


def _excerpt(text: str, position: int = 0) -> str:
    start = max(0, min(position - _EXCERPT // 3, len(text) - _EXCERPT))
    return " ".join(text[start : start + _EXCERPT].split())


def _visible(part: Token) -> str:
    if part.type == "wikilink":
        return part.meta["label"]
    if part.type in {"softbreak", "hardbreak"}:
        return " "
    if part.type in {"text", "code_inline", "image"}:
        return part.content
    return ""


def _properties(source: str) -> dict:
    import yaml

    if len(source.encode()) > 8192:
        raise ValidationError("Note properties exceed 8 KiB.")
    try:
        for event in yaml.parse(source, Loader=yaml.SafeLoader):
            if isinstance(event, yaml.AliasEvent) or getattr(event, "anchor", None):
                raise ValidationError("YAML anchors and aliases are unsupported in properties.")
        properties = yaml.safe_load(source)
    except (yaml.YAMLError, ValueError, RecursionError, OverflowError):
        raise ValidationError("Check the YAML in note properties.") from None
    if properties is None:
        return {}
    if not isinstance(properties, dict) or "stackos_id" in properties:
        raise ValidationError("Use named properties. stackos_id is reserved.")
    return properties


def _names(value: Any) -> list[str]:
    if value is None:
        return []
    values = value if isinstance(value, list) else [value]
    if not all(isinstance(name, str) and name.strip() for name in values):
        raise ValidationError("Tags and aliases must be text or a list of names.")
    return list(dict.fromkeys(name.strip() for name in values))


@dataclass(frozen=True)
class Reference:
    target: str
    fragment: str
    context: str
    wiki: bool

    def destination(self, source_path: str) -> str | None:
        """Resolve only note-shaped names within the local namespace."""
        target = self.target
        if not target or target.startswith("/") or target.endswith("/"):
            return None
        if not self.wiki:
            target = posixpath.normpath(posixpath.join(posixpath.dirname(source_path), target))
        if target in {".", ".."} or target.startswith("../"):
            return None
        if posixpath.splitext(target)[1] not in {"", ".md"}:
            return None
        return target if target.endswith(".md") else target + ".md"


@dataclass(frozen=True)
class Metadata:
    tags: list[str]
    aliases: list[str]
    headings: list[str]
    references: list[Reference]
    frontmatter: bool
    text: str
    preview: str

    def snippet(self, term: str) -> str:
        if term and not term.startswith("#"):
            normalized = folded(self.text)
            position = normalized.find(term)
            if position >= 0:
                # A folded offset is not a source offset after e.g. ß -> ss.
                if len(normalized) != len(self.text):
                    position = bisect_left(
                        range(len(self.text) + 1),
                        position,
                        key=lambda end: len(folded(self.text[:end])),
                    )
                return _excerpt(self.text, position)
        return self.preview


def parse(body: str, *, wrapped: bool = False) -> Metadata:
    front = _FRONTMATTER.match(body)
    if wrapped and front and front[2]:
        # Older files kept a separate identity block when the closing rule had
        # spaces. Keep that layout (including its etag) until the next edit.
        try:
            return replace(_project(body, front), frontmatter=False)
        except ValidationError:
            # An old plain-text note can start with a rule and invalid YAML.
            # New writes always validate properties, even for identical text.
            return _project(body, None)
    if (
        front
        and front[2]
        and all(
            not line.strip() or line.lstrip().startswith(("#", "%"))
            for line in front[1].splitlines()
        )
    ):
        # A spaced rule after a YAML preamble can open the document inside
        # an existing properties block. Preserve its original bare closer.
        front = _EXACT_FRONTMATTER.match(body) or front
    return _project(body, front)


def _project(body: str, front: re.Match[str] | None) -> Metadata:
    properties = _properties(front[1]) if front else {}
    aliases = _names(properties.get("aliases"))
    tags = dict.fromkeys(name.removeprefix("#") for name in _names(properties.get("tags")))
    headings: list[str] = []
    references: list[Reference] = []
    text: list[str] = []
    prose: list[str] = []
    blocks = _get_parser().parse(body[front.end() :] if front else body)
    for index, block in enumerate(blocks):
        if block.type in {"code_block", "fence"}:
            text.append(block.content)
        if block.type != "inline" or not block.children:
            continue
        parts = [_visible(part) for part in block.children]
        line = "".join(parts)
        text.append(line)
        if index and blocks[index - 1].type == "heading_open":
            headings.append("".join(part.content for part in block.children).strip())
        elif line.strip():
            prose.append(line)
        offset = 0
        for part, visible in zip(block.children, parts, strict=True):
            position = offset
            offset += len(visible)
            if part.type == "text":
                for tag in _TAG.findall(part.content):
                    if not tag.isdecimal():
                        tags[tag] = None
            elif part.type in {"wikilink", "link_open"}:
                wiki = part.type == "wikilink"
                href = part.content if wiki else str(part.attrGet("href") or "")
                if _SCHEME.match(href):
                    continue
                target, _, fragment = href.partition("#")
                if not wiki:
                    target, fragment = unquote(target), unquote(fragment)
                if len(target) > 240 or len(fragment) > 240:
                    raise ValidationError("Internal link destination or heading is too long.")
                references.append(Reference(target, fragment, _excerpt(line, position), wiki))

    if len(references) > 256 or len(headings) > 128 or sum(map(len, headings)) > 4096:
        raise ValidationError("Too many links or headings for one note.")
    for names in (list(tags), aliases):
        try:
            size = sum(len(name.encode()) for name in names)
        except UnicodeEncodeError:
            raise ValidationError("Use valid UTF-8 text in tags and aliases.") from None
        if len(names) > 32 or size > 512:
            raise ValidationError("Limit tags and aliases to 32 names and 512 bytes each.")
        if any(redact_secret_text(name) != name for name in names):
            raise ValidationError("Remove sensitive values from tags and aliases.")
    plain = unicodedata.normalize("NFC", " ".join(text))
    preview = " ".join(prose) or plain or " ".join("#" + tag for tag in tags)
    return Metadata(
        list(tags), aliases, headings, references, front is not None, plain, _excerpt(preview)
    )


@dataclass(frozen=True)
class Note:
    note_id: str
    path: str
    etag: str
    body: str
    trashed: bool
    metadata: Metadata
    stored_size: int

    @property
    def title(self) -> str:
        return posixpath.basename(self.path)[:-3]

    def summary(self) -> dict:
        return {
            "note_id": self.note_id,
            "path": self.path,
            "title": self.title,
            "etag": self.etag,
            "tags": list(self.metadata.tags),
            "aliases": list(self.metadata.aliases),
            "trashed": self.trashed,
        }


class Destinations:
    """Build one lookup for a collection. Short names only resolve if unique."""

    def __init__(self, notes: list[Note], *, trashed: bool = False):
        self.paths: dict[str, Note] = {}
        self.names: dict[str, dict[str, Note]] = defaultdict(dict)
        for note in notes:
            if note.trashed != trashed:
                continue
            self.paths[folded(note.path)] = note
            for name in (note.title, *note.metadata.aliases):
                self.names[folded(name)][note.note_id] = note

    def resolve(self, source: Note, ref: Reference) -> tuple[str, Note | None]:
        path = folded(ref.target)
        note: Note | None
        if not path:
            note = source
        elif ref.wiki and "/" not in path and not path.endswith(".md"):
            candidates = self.names.get(path, {})
            if len(candidates) > 1:
                return "ambiguous", None
            note = next(iter(candidates.values()), None)
        else:
            note = self.paths.get(folded(ref.destination(source.path) or ""))
        if not note or (
            ref.fragment and folded(ref.fragment) not in map(folded, note.metadata.headings)
        ):
            return "missing", note
        return "resolved", note
