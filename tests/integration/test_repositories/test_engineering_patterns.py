"""Exercise the trusted engineering bundle, never a local operator's catalog text."""

import re
import sqlite3
import subprocess
import sys
from contextlib import closing

import pytest
import yaml

from stackos.db.model_workflows import WorkflowTemplateExtension
from stackos.install import bundled_patterns_source
from stackos.repositories.notes import NoteRepository
from stackos.repositories.patterns import PatternBundle, PatternRepository
from tests.integration.test_repositories.test_pattern_bundles import bundle, entry, stored

CONTEXT = "bounded-logging-and-explicit-context"
OWNER = "canonical-capability-and-persistence-owners"
CONTRACTS = "shared-contracts-and-local-types"
GUIDES = "linked-agent-ownership-guides"
DOCUMENTATION = "documentation-at-the-source"
CONTROLS = "semantic-tokens-and-neutral-components"
LOADING = "truthful-loading-with-content-continuity"
FIXTURES = "typed-builders-and-composable-test-fixtures"
PROOF = "layered-proof-and-independent-oracles"
LAYOUT = "module-boundaries-and-file-budgets"
DATA = "bounded-data-access-and-batching"
EFFECTS = "durable-effects-and-projection-recovery"
MIGRATIONS = "configuration-and-compatible-migrations"
PROVIDERS = "provider-adapters-and-published-dependencies"
DELIVERY = "self-improving-automated-delivery"
SHARED = "shared-behavioral-contract-tests"
BROWSER = "browser-actions-and-observable-outcomes"
RUNNER = "test-layout-and-runner-lifecycle"
TIME = "deterministic-time-and-async-tests"
DOUBLES = "test-doubles-and-captured-effects"
LOAD = "performance-and-load-testing"
ORIGINAL = (CONTEXT, OWNER, CONTRACTS, GUIDES, CONTROLS, LOADING, FIXTURES, PROOF, DELIVERY)
ADDED = (
    LAYOUT,
    DATA,
    EFFECTS,
    MIGRATIONS,
    PROVIDERS,
    SHARED,
    BROWSER,
    RUNNER,
    TIME,
    DOUBLES,
    LOAD,
    DOCUMENTATION,
)


@pytest.fixture(scope="module")
def articles():
    shipped = PatternBundle.model_validate_json(bundled_patterns_source().read_text())
    return {item.key: item.body for item in shipped.entries}


def example(body, language):
    (code,) = re.findall(rf"^```{language}\n(.*?)^```$", body, re.M | re.S)
    return code


def test_engineering_pattern_routes_and_examples(articles):
    linked = set()
    for key, body in articles.items():
        assert example(body, "mermaid").strip()
        assert re.search(
            r"^```(?:text|python|typescript|javascript|html|sql|markdown)\n", body, re.M
        ), key
        for heading in ("Use when", "Verify", "Adapt", "Related"):
            assert f"## {heading}\n" in body, key
        related = body.split("## Related\n")[1]
        targets = re.findall(r"^- `([^`]+)`", related, re.M)
        assert targets and key not in targets and len(set(targets)) == len(targets)
        assert set(targets) <= articles.keys()
        linked.update(targets)
    # Delivery analysis is a separate entry point, outside the engineering reading path.
    assert set(ORIGINAL + ADDED) - {DELIVERY} <= linked
    testing = {FIXTURES, SHARED, BROWSER, RUNNER, TIME, DOUBLES, LOAD}
    assert testing <= set(
        re.findall(r"^- `([^`]+)`", articles[PROOF].split("## Related\n")[1], re.M)
    )


def test_documentation_pattern_discovery_and_guide_upgrade(session):
    repo = PatternRepository(session)
    prior = entry(GUIDES, bundled_id=f"stackos.engineering.{GUIDES}")
    version = "2026-12-11-engineering-foundation-3"
    repo.refresh_bundle(bundle(prior, version=version))
    original = repo.get(key=GUIDES)
    repo.refresh_bundle(bundled_patterns_source().read_text())

    guide = repo.get(key=GUIDES)
    assert guide.id == original.id and guide.revision == original.revision + 1
    assert stored(session, GUIDES)["bundled_version"] != version
    assert f"- `{DOCUMENTATION}`" in guide.body.split("## Related\n")[1]
    results = repo.list(query="project notes", tags=["documentation"], limit=5)
    (match,) = [row for row in results.items if row.key == DOCUMENTATION]
    article = repo.get(pattern_id=match.id)
    assert article.source == "stackos" and article.revision == 1
    assert f"- `{GUIDES}`" in article.body.split("## Related\n")[1]
    metadata = yaml.safe_load(example(article.body, "text").split("---\n")[1])
    assert metadata["id"] == "IMP-7" and metadata["status"] == "active"
    assert metadata["applies_to"] == ["imports/"]
    assert metadata["type"] and metadata["domain"] and metadata["tags"]


def test_documentation_pattern_note_example(articles, session, settings, project_id):
    """A repository citation must not create a link to a same-named note."""
    settings.ensure_dirs()
    notes = NoteRepository(session, settings, project_id)
    notes.create("imports/README.md", "Unrelated project note")
    source = notes.create("Research/Trial.md", "## Findings\nTwo readers hesitated.")
    body = example(articles[DOCUMENTATION], "markdown")
    saved = notes.create("Decisions/Import.md", body)
    assert notes.get(saved["note_id"])["body"] == body
    assert notes.search("#imports")["items"][0]["note_id"] == saved["note_id"]
    (link,) = notes.links(saved["note_id"])["outgoing"]
    assert link["status"] == "resolved" and link["note_id"] == source["note_id"]
    assert link["fragment"] == "Findings"
    (backlink,) = notes.links(source["note_id"])["backlinks"]
    assert backlink["note_id"] == saved["note_id"]


def test_engineering_pattern_upgrade_from_prior_identities(session, project_id):
    """Start from the historical IDs without shipping obsolete articles again."""
    extension = WorkflowTemplateExtension(
        project_id=project_id,
        workflow_key="seo.keyword-research",
        input_defaults_json={"topic": "retain"},
    )
    session.add(extension)
    session.commit()
    session.refresh(extension)
    settings = extension.model_dump()
    repo = PatternRepository(session)
    prior = [entry(key, bundled_id=f"stackos.engineering.{key}") for key in ORIGINAL]
    repo.refresh_bundle(bundle(*prior))
    old = {key: repo.get(key=key) for key in ORIGINAL}
    repo.upsert(
        key=OWNER,
        title="Local policy",
        body="Local writer rules",
        summary="",
        tags=["private"],
        expected_etag=old[OWNER].etag,
    )
    repo.delete(old[GUIDES].id, expected_etag=old[GUIDES].etag)
    custom = repo.upsert(key=DATA, title="Local database", body="Keep", summary="", tags=[])
    before = stored(session, OWNER)
    raw = bundled_patterns_source().read_text()
    result = repo.refresh_bundle(raw)
    assert result["customized"] == result["deleted"] == result["collisions"] == 1
    assert stored(session, OWNER) == before
    assert repo.get(key=OWNER).source == "customized"
    assert repo.get(key=DATA) == custom
    for key in set(ORIGINAL) - {OWNER, GUIDES}:
        current = repo.get(key=key)
        assert current.id == old[key].id and current.revision == old[key].revision + 1
        assert current.source == "stackos" and current.body != old[key].body
    for key in set(ADDED) - {DATA}:
        assert repo.get(key=key).revision == 1
    snapshot = repo.list(limit=100)
    assert GUIDES not in {row.key for row in snapshot.items}
    again = repo.refresh_bundle(raw)
    assert again["inserted"] == again["updated"] == 0
    assert repo.list(limit=100) == snapshot
    session.refresh(extension)
    assert extension.model_dump() == settings


@pytest.mark.parametrize("key", [CONTEXT, OWNER, FIXTURES, DATA, SHARED, TIME, DOUBLES, LOAD])
def test_engineering_pattern_python_examples(articles, key, tmp_path):
    subprocess.run(
        [sys.executable, "-I", "-c", example(articles[key], "python")],
        cwd=tmp_path,
        check=True,
        timeout=15,
    )


def test_engineering_pattern_scoped_feed_and_conditional_edit(articles):
    index, feed = example(articles[DATA], "sql").split(";", 1)
    edit = example(articles[OWNER], "sql")
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("""CREATE TABLE alerts(org_id, owner_id, active, created_at_ms,
                      id, query, version, PRIMARY KEY(org_id, id))""")
        db.execute(index)
        db.executemany(
            "INSERT INTO alerts VALUES (?, ?, 1, 10, ?, 'train', 0)",
            [("A", "me", 1), ("A", "me", 2), ("A", "peer", 3), ("B", "me", 1)],
        )
        page = db.execute(feed, ("A", "me", 10, 2, 51)).fetchall()
        assert page == [(1, "train", 10, 0)]
        assert not db.execute(edit, (0, "A", "peer", 1, 0)).fetchall()
        assert db.execute(edit, (0, "A", "me", 1, 0)).fetchall() == [(1, 1)]
        assert not db.execute(edit, (1, "A", "me", 1, 0)).fetchall()
        assert db.execute(feed, ("B", "me", 10, 2, 51)).fetchall() == page


def test_engineering_pattern_claim_fences(articles):
    ack = example(articles[EFFECTS], "sql")
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("""CREATE TABLE outbox(org_id, effect_id, state, receipt, token, expires,
                      source_version, checksum, PRIMARY KEY(org_id, effect_id))""")
        db.execute("INSERT INTO outbox VALUES ('A', 3, 'claimed', NULL, 'new', 10, 4, 'abc')")
        current = ["receipt", "A", 3, "new", 4, "abc", 9]
        for pos, stale in enumerate(["B", 2, "old", 3, "xyz", 10], start=1):
            args = current.copy()
            args[pos] = stale
            assert db.execute(ack, args).fetchall() == []
        assert db.execute(ack, current).fetchall() == [(3,)]
        assert db.execute(ack, current).fetchall() == []
        assert db.execute("SELECT state, receipt FROM outbox").fetchall() == [
            ("delivered", "receipt")
        ]
