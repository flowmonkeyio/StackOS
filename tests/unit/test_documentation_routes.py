"""Verify the repository's Markdown routes, scoped instructions and opt-in metadata."""

import re
import subprocess
import unicodedata
from pathlib import Path
from urllib.parse import unquote, urlsplit

import yaml
from markdown_it import MarkdownIt

ROOT = Path(__file__).resolve().parents[2]


def tracked_paths():
    listing = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT, text=True)
    return {ROOT / name for name in listing.split("\0") if name}


def is_guide(page):
    name = page.relative_to(ROOT)
    # Publications and dated evidence retain their original links and frontmatter.
    return name.parts[0] not in {"reports", "audits", "website", "design-qa.md", "PLAN.md"}


def page_routes(parser, page):
    text = re.sub(r"\A---\n.*?\n---\n", "", page.read_text(encoding="utf-8"), flags=re.S)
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
            # Match ordinary GitHub Markdown heading links, including repeated headings.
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
            if part.type not in {"link_open", "image"}:
                continue
            target = part.attrGet("href") or part.attrGet("src")
            if not target:
                continue
            url = urlsplit(target)
            if url.scheme or url.netloc or url.path.startswith("/"):
                continue
            path = (page.parent / unquote(url.path)).resolve() if url.path else page
            if path.is_dir() and (path / "README.md").is_file():
                path /= "README.md"
            links.append((path, unquote(url.fragment), target))
    return anchors, links


def test_current_repository_guides_have_working_routes():
    tracked = tracked_paths()
    guides = {p for p in tracked if p.suffix == ".md" and is_guide(p)}
    parser = MarkdownIt("commonmark").enable("table")
    routes = {p: page_routes(parser, p) for p in guides}
    pending = [ROOT / "README.md"]
    visited = set()
    broken = []
    while pending:
        page = pending.pop()
        if page in visited:
            continue
        visited.add(page)
        for destination, fragment, target in routes[page][1]:
            if destination not in tracked and not destination.is_dir():
                broken.append((page.relative_to(ROOT), target))
            elif destination in routes:
                if fragment and fragment not in routes[destination][0]:
                    broken.append((page.relative_to(ROOT), target))
                pending.append(destination)
    assert not broken, broken
    assert guides == visited, sorted(str(p.relative_to(ROOT)) for p in guides - visited)


def test_scoped_instruction_chains_fit_the_repository_budget():
    guides = {p for p in tracked_paths() if p.name == "AGENTS.md" and is_guide(p)}
    for page in guides:
        chain = [d / "AGENTS.md" for d in page.parents if d / "AGENTS.md" in guides]
        assert len(b"\n\n".join(p.read_bytes() for p in chain)) <= 32 * 1024, page


def test_repository_guide_metadata_points_to_current_owners():
    tracked = tracked_paths()
    scopes = tracked | {parent for p in tracked for parent in p.parents}
    records = {}
    for path in sorted(p for p in tracked if p.is_relative_to(ROOT / "docs") and p.suffix == ".md"):
        text = path.read_text(encoding="utf-8")
        if not text.startswith("---\n"):
            continue
        header, end, _ = text[4:].partition("\n---\n")
        assert end, path
        meta = yaml.safe_load(header)
        for key in ("id", "type", "domain"):
            assert isinstance(meta.get(key), str) and meta[key].strip(), (path, key)
        assert meta["id"] not in records, (path, meta["id"])
        records[meta["id"]] = meta
        assert meta["status"] in {"active", "historical", "proposed", "superseded"}, path
        for key in ("applies_to", "tags"):
            values = meta[key]
            assert isinstance(values, list) and values, (path, key)
            assert all(isinstance(v, str) and v.strip() for v in values), (path, key)
            assert len(set(values)) == len(values), (path, key)
        for item in meta["applies_to"]:
            owner = ROOT / item
            assert owner in scopes and owner.is_relative_to(ROOT) and owner != ROOT, (path, item)

    for key, record in records.items():
        successor = record.get("superseded_by")
        assert (record["status"] == "superseded") == bool(successor), key
        prior = record.get("supersedes", [])
        assert isinstance(prior, list) and len(prior) == len(set(prior)), key
        for old in prior:
            assert records[old]["superseded_by"] == key, (old, key)
        seen = {key}
        while successor:
            assert successor not in seen and successor in records, (key, successor)
            assert key in records[successor]["supersedes"], (key, successor)
            seen.add(successor)
            key = successor
            successor = records[key].get("superseded_by")
