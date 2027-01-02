"""Tracker work through StackOS actions, and the record of what an owner has answered."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from itertools import product
from operator import itemgetter
from pathlib import Path
from typing import Any

from pydantic import Field

from stackos.actions.repository.execution import MAX_TRANSIENT_OUTPUT_BYTES
from stackos.cli_transport import DaemonAPIError, _read_daemon_token, daemon_request
from stackos.config import Settings
from stackos.headless.lease import Json, LockedJson, Row, SliceLease, SliceLeaseError

OperationCall = Callable[[str, Json], Any]

COMMENT_PREFIX = "### StackOS "
_PAGE_SIZE, _MAX_PAGES = 25, 40
_TRANSIENT = {"mode": "transient", "max_inline_bytes": MAX_TRANSIENT_OUTPUT_BYTES}
_LISTS = ("search", "queue", "states", "labels", "comments")
_NEEDS: Json = dict.fromkeys(("viewer", "issue"), ("record", "fields"))
_NEEDS |= dict.fromkeys(_LISTS, ("records", "fields", "has_next", "next_cursor"))
_NEEDS |= dict.fromkeys(("move", "escalate", "comment"), ("input", "confirmed"))


class TrackerError(RuntimeError):
    """The tracker is not set up for this project or refused a request."""


class TrackerOutcomeUnknown(TrackerError):
    """A write may have happened. Read the issue before trying anything again."""


@dataclass(frozen=True)
class Issue:
    ref: str
    key: str
    title: str
    body: str
    state: str
    team_ref: str
    labels: tuple[str, ...]


@dataclass(frozen=True)
class Comment:
    ref: str
    body: str
    author_ref: str
    created_at: str


def daemon_call(settings: Settings) -> OperationCall:
    def call(name: str, arguments: Json) -> Any:
        path, body = f"/api/v1/operations/{name}/call", {"arguments": arguments}
        send = partial(daemon_request, settings=settings, token=_read_daemon_token(settings))
        return send("POST", path, body=body, quiet_errors=True)

    return call


def _dig(value: Any, path: str) -> Any:
    """Follow a dotted path, collecting across lists."""
    for number, part in enumerate(parts := path.split(".")):
        if isinstance(value, list):
            return [_dig(item, ".".join(parts[number:])) for item in value]
        value = value.get(part) if isinstance(value, dict) else None
    return value


def _when(value: str) -> datetime | None:
    with suppress(ValueError):
        parsed = datetime.fromisoformat(value.strip())
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


class Tracker:
    def __init__(self, project_id: int, contracts: list[Any], call: OperationCall, scope: str = ""):
        self._project_id, self._call, self._write_scope = project_id, call, scope
        self._contracts = {item.key: item for item in contracts}
        self._accounts: dict[str, str | None] = {}
        for key in sorted(_NEEDS.keys() | self._contracts.keys()):
            item = self._contracts.get(key)
            mapping = (item.config_json or {}).get("tracker_map") if item else None
            needed = set(_NEEDS.get(key, ("confirmed",)))
            mapped = isinstance(mapping, dict) and mapping.keys() >= needed
            if not (item and item.action and item.provider and mapped):
                raise TrackerError(f"Action {key} lacks an action_ref, provider or tracker_map")

    @property
    def providers(self) -> tuple[str, ...]:
        return tuple(sorted({item.provider or "" for item in self._contracts.values()}))

    def _connect(self) -> None:
        accounts = {}
        for provider in self.providers:
            wanted = {"project_id": self._project_id, "provider_key": provider}
            query = {**wanted, "intent": "execute"}
            answer = self._operation("toolProfile.resolve", query)
            if answer.get("ready") is False and answer.get("missing") == ["credential"]:
                # An explicitly expired Account cannot reach action.run's ordinary
                # renewal. Let the daemon probe only an unambiguous project attachment.
                inventory = self._operation(
                    "connection.list", {**wanted, "summary_only": True, "response_mode": "raw"}
                )
                attached = inventory.get("accounts") or []
                account = attached[0] if len(attached) == 1 else {}
                ref = account.get("credential_ref")
                expiry = _when(account.get("expires_at") or "")
                if (
                    account.get("status") == "expired"
                    and account.get("auth_method_key") == "oauth2_authorization_code"
                    and account.get("provider_key") == provider
                    and self._project_id in account.get("project_ids", [])
                    and ref
                    and expiry is not None
                    and expiry <= datetime.now(UTC)
                ):
                    probe = self._operation(
                        "account.test", {"project_id": self._project_id, "credential_ref": ref}
                    )
                    if probe.get("ok") is True:
                        answer = self._operation("toolProfile.resolve", query)
                        if _dig(answer, "credential.credential_ref") != ref:
                            raise TrackerError("Tracker Account changed during renewal")
            if answer.get("ready") is not True:
                reasons = ", ".join(str(item) for item in answer.get("missing") or [])
                raise TrackerError(f"{provider} is not ready for this project: {reasons}")
            accounts[provider] = (answer.get("credential") or {}).get("credential_ref")
        self._accounts = accounts

    def _operation(self, name: str, arguments: Json) -> Json:
        answer = self._call(name, arguments)
        data = answer.get("data", answer) if isinstance(answer, dict) else None
        if not isinstance(data, dict):
            raise TrackerError(f"{name} returned an unexpected result")
        return data

    def _run(self, key: str, inputs: Json, mode: str = "read") -> tuple[Any, Json]:
        contract = self._contracts[key]
        mapping = (contract.config_json or {})["tracker_map"]
        names = mapping.get("input") or {}
        if unknown := inputs.keys() - names.keys():
            raise TrackerError(f"Workflow action {key} does not map: {', '.join(sorted(unknown))}")
        if not self._accounts:
            self._connect()
        write, small = mode == "write", mode == "read"
        fields = {names[name]: value for name, value in inputs.items()}
        arguments: Json = {"project_id": self._project_id, "action_ref": contract.action}
        arguments.update(input_json=fields, response_mode="raw")
        arguments["output_policy_json"] = _TRANSIENT if small else {"mode": "inline"}
        if account := self._accounts[contract.provider or ""]:
            arguments["credential_ref"] = account
        if write:
            stable = repr((self._write_scope, contract.action, sorted(inputs.items())))
            token = f"headless:{hashlib.sha256(stable.encode()).hexdigest()[:40]}"
            intent = f"Unattended delivery: {key} on one issue"
            arguments.update(confirm_direct=True, intent_summary=intent, idempotency_key=token)
        try:
            answer = self._operation("action.run", arguments)
        except DaemonAPIError as exc:
            data, said = _dig(exc.payload, "data"), _dig(exc.payload, "detail") or exc.payload
            facts: Json = data if isinstance(data, dict) else {}
            detail = f"{contract.action} failed: {facts.get('error') or said}"[:300]
            refused = 400 <= (exc.status_code or 0) < 500 and not facts
            if write and not refused and facts.get("provider_executed") is not False:
                raise TrackerOutcomeUnknown(detail) from None
            size, limit = facts.get("output_bytes"), facts.get("max_inline_bytes")
            if not small or not (size and limit and size > limit):
                raise TrackerError(detail) from None
            return self._run(key, inputs, "stored")
        output = answer.get("output_json")
        done = write and answer.get("status") == "success" and _dig(output, mapping["confirmed"])
        if write and done is not True:
            raise TrackerOutcomeUnknown(f"{contract.action} did not confirm the change")
        return output, mapping

    @staticmethod
    def _fields(record: Any, mapping: Json) -> Json:
        return {name: _dig(record, path) for name, path in (mapping.get("fields") or {}).items()}

    def _record(self, key: str, inputs: Json) -> Json:
        output, mapping = self._run(key, inputs)
        fields = self._fields(_dig(output, mapping["record"]), mapping)
        if not fields.get("ref"):
            raise TrackerError(f"Workflow action {key} returned no record")
        return fields

    def _records(self, key: str, inputs: Json) -> Iterator[Json]:
        """Read every page. Stop rather than act on a list that is not complete."""
        cursor: str | None = None
        seen: set[str] = set()
        for _ in range(_MAX_PAGES):
            page = {"page_size": _PAGE_SIZE, **({"page_cursor": cursor} if cursor else {})}
            output, mapping = self._run(key, {**inputs, **page})
            records = _dig(output, mapping["records"])
            if not isinstance(records, list):
                raise TrackerError(f"Workflow action {key} returned no list")
            yield from (self._fields(record, mapping) for record in records)
            if not _dig(output, mapping["has_next"]):
                return
            cursor = _dig(output, mapping["next_cursor"])
            if not isinstance(cursor, str) or not cursor or cursor in seen:
                raise TrackerError(f"Workflow action {key} returned an unusable page cursor")
            seen.add(cursor)
        raise TrackerError(f"Workflow action {key} has more than {_PAGE_SIZE * _MAX_PAGES} items")

    @staticmethod
    def _issue(fields: Json) -> Issue:
        text = {name: str(fields.get(name) or "") for name in Issue.__annotations__}
        labels = tuple(str(item) for item in fields.get("labels") or [])
        issue = Issue(**{**text, "labels": labels})  # type: ignore[arg-type]
        if not issue.ref or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*-[1-9][0-9]*", issue.key):
            raise TrackerError("The tracker returned an issue without a usable key")
        return issue

    def viewer(self) -> str:
        ref = self._record("viewer", {}).get("ref")
        if not isinstance(ref, str) or not ref.strip():
            raise TrackerError("Workflow action viewer returned no principal reference")
        return ref.strip()

    def verify_viewer(self, inputs: Json) -> str:
        viewer = self.viewer()
        for key, name in inputs.items():
            if key.endswith(("_state", "_label")):
                self._named("states" if key.endswith("_state") else "labels", name)
        return viewer

    def verify(self, inputs: Json) -> str:
        return f"signed in as {self.verify_viewer(inputs)}"

    def conversation(self, comments: list[Comment], owners: set[str]) -> str:
        """Join the owners' comments and StackOS's own, oldest first, for the next builder."""
        ours, mark = self.viewer(), COMMENT_PREFIX.strip()
        own = {c.ref for c in comments if c.author_ref == ours and c.body.strip().startswith(mark)}
        kept = [c for c in comments if c.ref in own or c.author_ref in owners]
        return "\n\n".join(c.body for c in sorted(kept, key=lambda c: c.created_at))

    def issue(self, ref: str) -> Issue:
        return self._issue(self._record("issue", {"issue": ref}))

    def find(self, key: str) -> Issue:
        for fields in self._records("search", {"term": key}):
            if str(fields.get("key")).casefold() == key.casefold():
                return self.issue(str(fields.get("ref")))
        raise TrackerError(f"The tracker has no issue {key}")

    def queue(self, state: str, label: str) -> list[Issue]:
        found: dict[str, Issue] = {}
        for place, row in product(self._named("states", state), self._named("labels", label)):
            if len({row.get("team_ref"), place.get("team_ref")} - {None}) < 2:
                for fields in self._records("queue", {"state": place["ref"], "label": row["ref"]}):
                    issue = self._issue(fields)
                    if issue.state == state and label in issue.labels:
                        found[issue.ref] = issue
        return list(found.values())

    def _named(self, key: str, name: str, team_ref: str | None = None) -> list[Json]:
        rows = [row for row in self._records(key, {}) if row.get("name") == name and row.get("ref")]
        rows = [row for row in rows if len({row.get("team_ref"), team_ref} - {None, ""}) < 2]
        if not rows:
            raise TrackerError(f"The tracker has no {key[:-1]} named {name!r}")
        return rows

    def comments(self, issue: Issue) -> list[Comment]:
        rows = self._records("comments", {"issue": issue.ref})
        return [Comment(*(str(row.get(n) or "") for n in Comment.__annotations__)) for row in rows]

    def move(self, issue: Issue, state: str, *expected: str) -> bool:
        """Change the state only from an expected one. A person may have moved the issue."""
        if (now := self.issue(issue.ref).state) != state and now in expected:
            target = self._named("states", state, issue.team_ref)[0]["ref"]
            inputs = {"issue": issue.ref, "state": target}
            self._write("move", inputs, lambda: self.issue(issue.ref).state == state)
        return now in expected

    def set_label(self, issue: Issue, label: str, present: bool) -> None:
        def matches() -> bool:
            return (label in self.issue(issue.ref).labels) == present

        action = "escalate" if present else "deescalate"
        if action in self._contracts and not matches():
            target = self._named("labels", label, issue.team_ref)[0]["ref"]
            self._write(action, {"issue": issue.ref, "label": target}, matches)

    def post(self, issue: Issue, title: str, body: str) -> Comment:
        """Post one marked comment and return it as the tracker recorded it."""
        # Trackers may reformat text, so a run-specific mark identifies the comment.
        mark = hashlib.sha256(f"{self._write_scope}\0{title}\0{body}".encode()).hexdigest()[:12]

        def posted() -> list[Comment]:
            return [item for item in self.comments(issue) if f"stackos-{mark}" in item.body]

        text = f"{COMMENT_PREFIX}{title}\n\n{body}\n\nReference: stackos-{mark}"
        self._write("comment", {"issue": issue.ref, "body": text}, lambda: bool(posted()))
        if not (found := posted()):
            raise TrackerOutcomeUnknown("The posted comment is not visible on the issue")
        return found[-1]

    def _write(self, key: str, inputs: Json, landed: Callable[[], bool]) -> None:
        try:
            self._run(key, inputs, "write")
        except TrackerOutcomeUnknown:
            # Never repeat an uncertain write; look at what the tracker now shows.
            if not landed():
                raise


class _Row(Row):
    key: str = ""
    parked: bool = False
    resumable: bool = True
    reason: str = ""
    asked_at: str = ""
    running: str | None = None
    published: Json | None = None
    workflow: Json | None = None
    answered_through: str = ""
    consumed_comment_ids: list[str] = Field(default_factory=list)


class ReplyCursor:
    """One project's open issues by tracker ref, and the owner replies already acted on."""

    def __init__(self, state_dir: Path, project_id: int):
        name = f"owner_replies.{project_id}.json"
        self._store = LockedJson(state_dir / "headless" / name, _Row)

    def rows(self) -> dict[str, Json]:
        with self._store.edit() as rows:
            return rows

    @contextmanager
    def row(self, lease: SliceLease, issue: Issue) -> Iterator[Json]:
        """Change one issue's record while its run still owns the repository."""
        lease.check()
        with self._store.edit() as rows:
            row = rows.setdefault(issue.ref, _Row().model_dump())
            row["key"] = issue.key
            yield row

    def park(self, lease: SliceLease, issue: Issue, card: Comment | None, **facts: Any) -> None:
        """Wait for an owner. Without a visible card nobody knows there is a question."""
        asked = card.created_at if card and _when(card.created_at) else ""
        with self.row(lease, issue) as row:
            row.update(parked=True, running=None, asked_at=asked, **facts)

    @staticmethod
    def unread(row: Json, comments: list[Comment], owners: set[str]) -> list[Comment]:
        """Select owner replies to the current card that no run has acted on."""
        # One account may post the card and the answer, so StackOS's prefix tells them apart.
        asked, through = _when(row["asked_at"]), _when(row["answered_through"])
        fresh = []
        for comment in comments:
            posted, text = _when(comment.created_at), comment.body.strip()
            late = asked and posted and posted > asked and not (through and posted < through)
            new = comment.author_ref in owners and comment.ref not in row["consumed_comment_ids"]
            if late and new and text and not text.startswith(COMMENT_PREFIX.strip()):
                fresh.append((posted, comment))
        return [comment for _, comment in sorted(fresh, key=itemgetter(0))]

    def claim(self, lease: SliceLease, issue: Issue) -> None:
        """Mark the issue as started by this lease, without using up any reply."""
        with self.row(lease, issue) as row:
            row.update(running=lease.lease_id, published=None)

    def release(self, lease: SliceLease, issue: Issue, earlier: str | None = None) -> None:
        """Give back what this lease claimed. An earlier run that stopped still needs a look."""
        with self.row(lease, issue) as row:
            if row["running"] == lease.lease_id:
                row["running"] = earlier

    def complete(self, lease: SliceLease, issue: Issue, replies: list[Comment]) -> None:
        """Use these replies up, once the workflow has accepted them."""
        with self.row(lease, issue) as row:
            if row["running"] != lease.lease_id:
                raise SliceLeaseError(f"{issue.key} was not claimed by this run")
            # Unread replies are in time order and newer than this mark, so it never moves back.
            through = replies[-1].created_at if replies else row["answered_through"]
            used = sorted({*row["consumed_comment_ids"], *(reply.ref for reply in replies)})
            row.update(answered_through=through, consumed_comment_ids=used)
            row.update(parked=False, reason="", resumable=True)


def decision_card(code: str, plan_id: int | None, resumable: bool) -> str:
    """Only fixed public wording and the local plan number may leave the machine."""
    reason = {
        "agent_blocked": "An agent needs an owner decision.",
        "candidate_validation": "The candidate could not be verified.",
        "output_validation": "A step result failed validation.",
        "native_failure": "An agent session did not finish.",
        "repair_limit": "The task reached its repair limit.",
        "workflow_changed": "The workflow requires reconciliation.",
        "base_changed": "The base branch moved. Review the retained worktree before proceeding.",
        "review_hold": "Delivery is on hold for review.",
        "protected_changed": "Protected worktree or control files changed.",
        "draft_unconfirmed": "Branch pushed. Check the forge before retrying draft creation.",
        "manual": "A local operator has taken control of the task.",
        "workflow_closed": "The workflow is closed.",
    }.get(code, "A local delivery check needs attention.")
    where = (
        f"Inspect workflow-{plan_id} and the local run records."
        if plan_id
        else "Inspect the local run records."
    )
    action = "Reply here to continue." if resumable else "Manual reconciliation is required."
    return f"{reason} {where} {action}"
