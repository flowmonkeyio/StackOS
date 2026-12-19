"""Repository navigation, scoped instructions and opt-in guide metadata."""

import os
import re
import subprocess
import unicodedata
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest
import yaml
from markdown_it import MarkdownIt

ROOT = Path(__file__).resolve().parents[2]
HOST_DOC = re.compile(r"(?<![\w/])docs/[\w./-]+\.md(?:#[\w-]+)?")
INSTRUCTIONS = ("AGENTS.override.md", "AGENTS.md")


@pytest.fixture(scope="module")
def tracked():
    listing = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT, text=True)
    return {Path(name) for name in listing.split("\0") if name}


def is_guide(path):
    # Dated evidence and site publications have separate readers. Website manuals are guides.
    return (
        path.suffix.lower() == ".md"
        and path.parts[0] not in {"reports", "audits"}
        and path.parts[:2] not in {("website", "content"), ("website", "public")}
    )


def page_routes(parser, text):
    text = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)
    tokens = parser.parse(text)
    links = []
    anchors = set()
    for index, token in enumerate(tokens):
        if token.type == "heading_open":
            title = "".join(
                part.content
                for part in tokens[index + 1].children
                if part.type in {"text", "code_inline"}
            )
            # GitHub disambiguates repeated headings with numeric suffixes.
            base = "".join(
                c for c in title.lower() if c in "-_ " or unicodedata.category(c)[0] in "LMN"
            ).replace(" ", "-")
            key = base
            number = 0
            while key in anchors:
                number += 1
                key = f"{base}-{number}"
            anchors.add(key)
        for part in token.children or ():
            if part.type in {"link_open", "image"}:
                links.append(part.attrGet("href") or part.attrGet("src") or "")
    return anchors, links


def check_routes(root, files):
    parser = MarkdownIt("commonmark").enable("table")
    guides = {path for path in files if is_guide(path)}
    routes = {p: page_routes(parser, (root / p).read_text(encoding="utf-8")) for p in guides}
    directories = {parent for path in files for parent in path.parents}
    graph = {page: set() for page in guides}
    broken = []
    for page in sorted(files):
        links = routes[page][1] if page in guides else []
        if page.parts[0] == ".codex" and page.suffix in {".toml", ".md"}:
            # Host prompts also contain plain repository-relative documentation references.
            links += [
                os.path.relpath(t, page.parent)
                for t in HOST_DOC.findall((root / page).read_text(encoding="utf-8"))
            ]
        for target in links:
            url = urlsplit(target)
            if url.scheme or url.netloc:
                continue
            path, fragment = unquote(url.path), unquote(url.fragment)
            # Lexical Git paths keep exact spelling on case-insensitive filesystems.
            dest = Path(os.path.normpath(page.parent / path)) if path else page
            if dest in directories and dest / "README.md" in files:
                dest /= "README.md"
            if not target or (dest not in files and dest not in directories):
                broken.append((page, target))
                continue
            if fragment and dest in files and dest.suffix.lower() == ".md":
                # Check direct citations to frozen evidence, without following its links.
                if dest not in routes:
                    routes[dest] = page_routes(parser, (root / dest).read_text(encoding="utf-8"))
                if fragment not in routes[dest][0]:
                    broken.append((page, target))
            if page in guides and dest in guides:
                graph[page].add(dest)
    assert not broken, f"broken references: {broken}"
    pending = [Path("README.md")]
    visited = set()
    while pending:
        page = pending.pop()
        if page not in visited:
            visited.add(page)
            pending.extend(graph[page] - visited)
    assert guides == visited, f"unreachable: {sorted(guides - visited)}"
    return graph


def check_instructions(root, graph):
    selected = {}
    for folder in {p.parent for p in graph if p.name in INSTRUCTIONS}:
        for name in INSTRUCTIONS:
            path = folder / name
            if path in graph and (root / path).read_bytes().strip():
                selected[folder] = path
                break
    for page in selected.values():
        chain = [selected[d] for d in reversed(page.parents) if d in selected]
        if len(chain) > 1:
            assert chain[-2] in graph[page], f"missing parent instructions: {chain[-2:]}"
        size = len(b"\n\n".join((root / p).read_bytes() for p in chain))
        assert size <= 32 * 1024, f"instruction budget: {chain} ({size} bytes)"


def test_current_repository_guides_have_working_routes(tracked):
    graph = check_routes(ROOT, tracked)
    check_instructions(ROOT, graph)


class GuideLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        fields = super().construct_mapping(node, deep)
        if len(fields) != len(node.value):
            raise ValueError("duplicate metadata key")
        return fields


def check_metadata(root, files):
    scopes = files | {parent for path in files for parent in path.parents}
    records = {}
    for path in sorted(p for p in files if p.parts[0] == "docs" and is_guide(p)):
        text = (root / path).read_text(encoding="utf-8")
        if not text.startswith("---\n"):
            continue
        header, end, _ = text[4:].partition("\n---\n")
        assert end, f"unterminated metadata: {path}"
        try:
            meta = yaml.load(header, Loader=GuideLoader)
        except (ValueError, yaml.YAMLError) as exc:
            pytest.fail(f"invalid metadata in {path}: {exc}")
        assert isinstance(meta, dict), path
        for key in ("id", "domain"):
            assert isinstance(meta.get(key), str) and meta[key].strip(), (path, key)
        assert meta["id"] not in records, f"duplicate id: {path} {meta['id']}"
        records[meta["id"]] = meta
        assert meta.get("type") in (
            "guide",
            "design",
            "decision",
            "requirement",
            "evidence",
            "contract",
        ), (path, "type")
        assert meta.get("status") in ("active", "historical", "proposed", "superseded"), (
            path,
            "status",
        )
        for key in ("applies_to", "tags", "supersedes"):
            if key != "applies_to" and key not in meta:
                continue
            values = meta.get(key)
            assert isinstance(values, list) and values, (path, key)
            assert all(isinstance(v, str) and v.strip() for v in values), (path, key)
            assert len(set(values)) == len(values), (path, key)
        for item in meta["applies_to"]:
            owner = Path(item)
            assert owner.parts and owner in scopes and item in {str(owner), f"{owner}/"}, (
                path,
                "applies_to",
                item,
            )
            assert not item.endswith("/") or owner not in files, (path, "applies_to", item)

    for key, record in records.items():
        successor = record.get("superseded_by")
        if "superseded_by" in record:
            assert isinstance(successor, str) and successor.strip(), key
        assert (record["status"] == "superseded") == bool(successor), key
        for old in record.get("supersedes", []):
            assert old in records and records[old].get("superseded_by") == key, (old, key)
        seen = {key}
        while successor:
            assert successor not in seen and successor in records, (key, successor)
            assert key in records[successor].get("supersedes", []), (key, successor)
            seen.add(successor)
            key = successor
            successor = records[key].get("superseded_by")


def test_repository_guide_metadata_points_to_current_owners(tracked):
    check_metadata(ROOT, tracked)


def write_tree(root, pages):
    for name, text in pages.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return {Path(name) for name in pages}


def test_table_directory_and_heading_routes_ignore_code_samples(tmp_path):
    files = write_tree(
        tmp_path,
        {
            "README.md": "| Guide |\n|---|\n| [Go](docs/#foo-1) |\n\n~~~\n[demo](absent.md)\n~~~",
            "docs/README.md": "# Foo\n## Foo\n[example](../src/file.py)",
            "src/file.py": "",
        },
    )
    check_routes(tmp_path, files)


@pytest.mark.parametrize(
    "link",
    [
        "[wrong case](../src/File.py)",
        "![image](missing.png)",
        "[bad](#absent)",
        "[dir](../Src/)",
        "[outside](../../README.md)",
        "[bad](../src/untracked.py)",
    ],
)
def test_website_guide_detects_broken_targets(tmp_path, link):
    files = write_tree(
        tmp_path, {"README.md": "[web](website/)", "website/README.md": link, "src/file.py": ""}
    )
    (tmp_path / "src/untracked.py").touch()
    with pytest.raises(AssertionError, match="broken references"):
        check_routes(tmp_path, files)


def test_evidence_cannot_make_guides_reachable(tmp_path):
    files = write_tree(
        tmp_path,
        {
            "README.md": "[audit](reports/a.md)",
            "reports/a.md": "[guide](../docs/b.md)",
            "docs/b.md": "[loop](b.md)",
        },
    )
    with pytest.raises(AssertionError, match="unreachable"):
        check_routes(tmp_path, files)


def test_host_instruction_literal_must_resolve(tmp_path):
    files = write_tree(
        tmp_path,
        {
            "README.md": "[guide](docs/a.md)",
            "docs/a.md": "## Good",
            ".codex/agents/role.toml": 'description = "Use docs/a.md#gone"',
        },
    )
    with pytest.raises(AssertionError, match="broken references"):
        check_routes(tmp_path, files)


def test_cited_evidence_heading_is_checked_without_traversing_old_links(tmp_path):
    files = write_tree(
        tmp_path,
        {
            "README.md": "[audit](reports/a.md#proof)",
            "reports/a.md": "## Proof\n[historical](deleted.md)",
        },
    )
    check_routes(tmp_path, files)
    (tmp_path / "README.md").write_text("[audit](reports/a.md#absent)")
    with pytest.raises(AssertionError, match="broken references"):
        check_routes(tmp_path, files)


def test_instruction_override_and_parent_budget(tmp_path):
    files = write_tree(
        tmp_path,
        {
            "README.md": "[root](AGENTS.md) [sub](src/AGENTS.md) [alt](src/AGENTS.override.md)",
            "AGENTS.md": "x" * 32700,
            "src/AGENTS.md": "x" * 32768,
            "src/AGENTS.override.md": "[parent](../AGENTS.md)",
        },
    )
    graph = check_routes(tmp_path, files)
    check_instructions(tmp_path, graph)
    override = tmp_path / "src/AGENTS.override.md"
    override.write_text(override.read_text() + "é" * 22)
    check_instructions(tmp_path, graph)
    override.write_text(override.read_text() + "x")
    with pytest.raises(AssertionError, match="instruction budget"):
        check_instructions(tmp_path, graph)
    override.write_text("No parent link")
    with pytest.raises(AssertionError, match="missing parent"):
        check_instructions(tmp_path, check_routes(tmp_path, files))


HEADER = """---
id: first
type: guide
domain: shell
status: active
applies_to: [src/]
---
"""


@pytest.mark.parametrize(
    ("before", "after", "reason"),
    [
        ("type: guide", "type: mystery", "type"),
        ("status: active", "status: stale", "status"),
        ("status: active", "status: active\nstatus: active", "duplicate metadata key"),
        ("[src/]", "[Src/]", "applies_to"),
        ("[src/]", "[../src/]", "applies_to"),
        ("[src/]", "[missing/]", "applies_to"),
        ("[src/]", "[broken", "invalid metadata"),
        ("active", "superseded", "first"),
    ],
)
def test_invalid_guide_metadata(tmp_path, before, after, reason):
    files = write_tree(tmp_path, {"docs/a.md": HEADER.replace(before, after), "src/file.py": ""})
    with pytest.raises((AssertionError, pytest.fail.Exception), match=reason):
        check_metadata(tmp_path, files)


def test_document_identity_and_mutual_supersession(tmp_path):
    first = HEADER.replace("active", "superseded\nsuperseded_by: second")
    second = HEADER.replace("first", "second")
    files = write_tree(tmp_path, {"docs/a.md": first, "docs/b.md": first, "src/file.py": ""})
    with pytest.raises(AssertionError, match="duplicate id"):
        check_metadata(tmp_path, files)
    target = tmp_path / "docs/b.md"
    target.write_text(second)
    with pytest.raises(AssertionError, match="first"):
        check_metadata(tmp_path, files)
    target.write_text(second.replace("active", "active\nsupersedes: [first]"))
    check_metadata(tmp_path, files)
    target.write_text(
        second.replace("active", "superseded\nsupersedes: [first]\nsuperseded_by: first")
    )
    (tmp_path / "docs/a.md").write_text(first.replace("type:", "supersedes: [second]\ntype:"))
    with pytest.raises(AssertionError, match="first"):
        check_metadata(tmp_path, files)
