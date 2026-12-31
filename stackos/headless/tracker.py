"""Headless view of one project's issue tracker, served by StackOS `action.run`.

The provider, action refs and workflow policy come from the project's effective
`engineering.bounded-slice` template. The account comes from the project's attached
credential. This module only adapts Linear action results for the delivery runner.
It holds no provider credential and sends no provider request itself.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from http.client import HTTPException
from itertools import product
from typing import Any

import typer
from jsonschema import ValidationError as JsonSchemaValidationError
from jsonschema import validate
from sqlmodel import Session

from stackos.actions.repository.execution import MAX_TRANSIENT_OUTPUT_BYTES
from stackos.cli_transport import DaemonAPIError, _read_daemon_token, daemon_request
from stackos.config import Settings
from stackos.db.connection import make_engine
from stackos.repositories.base import RepositoryError
from stackos.workflows.template_loader import WorkflowTemplateLoader

TRACKER_WORKFLOW_KEY = "engineering.bounded-slice"
ADAPTED_PROVIDER = "linear"
_CONTRACT_KEYS = (
    "search",
    "issue",
    "queue",
    "viewer",
    "states",
    "labels",
    "comments",
    "move",
    "escalate",
    "comment",
)
# Linear charges for the page size requested, not for the rows returned.
_PAGE_SIZE = 25
_MAX_PAGES = 40
# Native issue reads return at most this many labels and do not say if more exist.
_NATIVE_LABEL_LIMIT = 50
# Every comment that headless posts starts with this, so none can pass as an owner reply.
_HEADLESS_COMMENT_PREFIX = "### StackOS "

OperationCall = Callable[[str, dict[str, Any]], Any]


class TrackerError(RuntimeError):
    """Sanitized tracker failure with a stable leading code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


@dataclass(frozen=True)
class TrackerPolicy:
    project_id: int
    provider: str
    actions: dict[str, str]
    working_state: str
    review_state: str
    owner_label: str
    queue_label: str | None
    queue_state: str | None
    owner_principal_refs: tuple[str, ...]


def daemon_operation_call(settings: Settings) -> OperationCall:
    """Return a caller for operations on the running local daemon."""

    def call(name: str, arguments: dict[str, Any]) -> Any:
        try:
            token = _read_daemon_token(settings)
        except typer.Exit:
            raise TrackerError(
                "DAEMON_UNAVAILABLE", "No local StackOS daemon token. Run `stackos init`."
            ) from None
        return daemon_request(
            "POST",
            f"/api/v1/operations/{name}/call",
            body={"arguments": arguments},
            settings=settings,
            token=token,
            quiet_errors=True,
        )

    return call


def load_tracker_policy(project_id: int | None, *, settings: Settings) -> TrackerPolicy:
    """Read tracker routing and policy from the project's effective workflow template."""
    if project_id is None or not settings.db_path.is_file():
        raise TrackerError(
            "PROJECT_NOT_LINKED",
            "The repository is not bound to a StackOS project, so it has no tracker. "
            "Connect its folder to a project first.",
        )
    engine = make_engine(settings.db_path)
    try:
        with Session(engine) as session:
            loaded = WorkflowTemplateLoader(session, sync_plugins=False).describe_template(
                key=TRACKER_WORKFLOW_KEY, project_id=project_id
            )
    except RepositoryError as exc:
        raise TrackerError(
            "TRACKER_POLICY_INVALID", f"Project {project_id} {TRACKER_WORKFLOW_KEY}: {exc}"
        ) from None
    finally:
        engine.dispose()

    contracts = {item.key: item for item in loaded.spec.action_contracts}
    providers = {str(contracts[key].provider) for key in _CONTRACT_KEYS if key in contracts} or {
        "none"
    }
    if providers != {ADAPTED_PROVIDER}:
        raise TrackerError(
            "UNSUPPORTED_TRACKER_PROVIDER",
            f"Project {project_id} routes {TRACKER_WORKFLOW_KEY} to "
            f"{', '.join(sorted(providers))}. Headless delivery supports only "
            f"{ADAPTED_PROVIDER} issues. Use tracker.startDelivery for StackOS tasks.",
        )
    missing = [key for key in _CONTRACT_KEYS if key not in contracts or not contracts[key].action]
    if missing:
        raise TrackerError(
            "TRACKER_POLICY_INVALID",
            f"Project {project_id} {TRACKER_WORKFLOW_KEY} lacks action contracts: "
            f"{', '.join(missing)}",
        )

    extension = loaded.project_extension
    configured = extension.input_defaults_json if extension and extension.enabled else {}
    specs = {item.key: item for item in loaded.spec.inputs}

    def value(key: str) -> Any:
        spec = specs.get(key)
        if spec is None:
            raise TrackerError(
                "TRACKER_POLICY_INVALID",
                f"Project {project_id} {TRACKER_WORKFLOW_KEY} lacks input {key!r}",
            )
        # Workflow extensions store input defaults without checking their type.
        result = configured.get(key, spec.default_json)
        try:
            validate(result, {"type": spec.type, **spec.schema_data})
        except JsonSchemaValidationError as exc:
            raise TrackerError(
                "TRACKER_POLICY_INVALID", f"Project {project_id} input {key!r}: {exc.message}"
            ) from None
        if isinstance(result, str) and not result.strip():
            raise TrackerError(
                "TRACKER_POLICY_INVALID", f"Project {project_id} input {key!r} is blank"
            )
        return result

    return TrackerPolicy(
        project_id=project_id,
        provider=ADAPTED_PROVIDER,
        actions={key: str(contracts[key].action) for key in _CONTRACT_KEYS},
        working_state=value("working_state"),
        review_state=value("review_state"),
        owner_label=value("owner_label"),
        queue_label=value("queue_label"),
        queue_state=value("queue_state"),
        owner_principal_refs=tuple(value("owner_principal_refs")),
    )


def connect_tracker(
    project_id: int | None,
    *,
    settings: Settings,
    call: OperationCall | None = None,
    **overrides: str | None,
) -> ProjectTracker:
    """Bind a project's policy to its one connected account. Overrides skip `None`."""
    policy = load_tracker_policy(project_id, settings=settings)
    explicit: dict[str, Any] = {k: v for k, v in overrides.items() if v is not None}
    for key in ("queue_label", "queue_state"):
        if key in explicit:
            explicit[key] = explicit[key].strip() or None
    if not explicit.get("owner_label", policy.owner_label).strip():
        raise TrackerError("TRACKER_POLICY_INVALID", "The owner label cannot be blank")
    policy = replace(policy, **explicit)

    run = call or daemon_operation_call(settings)
    profile = _read_operation(
        run,
        "toolProfile.resolve",
        {"project_id": policy.project_id, "provider_key": policy.provider},
    )
    credential = profile.get("credential")
    if profile.get("ready") is True and isinstance(credential, dict):
        return ProjectTracker(policy, str(credential["credential_ref"]), run)
    detail = "; ".join(str(item) for item in profile.get("warnings") or []) or "not ready"
    # toolProfile.resolve reports ambiguity only in its warning text.
    ambiguous = "multiple" in detail
    raise TrackerError(
        "TRACKER_ACCOUNT_AMBIGUOUS" if ambiguous else "TRACKER_ACCOUNT_NOT_CONNECTED",
        f"Project {policy.project_id}: {detail}. "
        + (
            "Leave exactly one account attached to this project."
            if ambiguous
            else f"{profile.get('next_action') or 'Connect an account to this project'}."
        ),
    )


def _operation_data(result: Any) -> dict[str, Any]:
    data = result.get("data", result) if isinstance(result, dict) else None
    if not isinstance(data, dict):
        raise ValueError("unexpected operation response")
    return data


def _describe_failure(exc: Exception) -> str:
    if not isinstance(exc, DaemonAPIError):
        return f"{type(exc).__name__} while calling the local StackOS daemon"
    if not isinstance(exc.payload, dict):
        return str(exc.payload)[:300]
    data = exc.payload.get("data") or {}
    provider = data.get("provider_error") if isinstance(data, dict) else None
    reason = provider.get("reason_code") if isinstance(provider, dict) else None
    return f"{str(exc.payload.get('detail'))[:300]}{f' ({reason})' if reason else ''}"


def _read_operation(call: OperationCall, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    try:
        return _operation_data(call(name, arguments))
    except (DaemonAPIError, OSError, HTTPException, ValueError) as exc:
        unreachable = not isinstance(exc, DaemonAPIError) or exc.status_code is None
        raise TrackerError(
            "DAEMON_UNAVAILABLE" if unreachable else "TRACKER_READ_FAILED", _describe_failure(exc)
        ) from None


def _exceeds_transient_limit(exc: DaemonAPIError) -> bool:
    data = exc.payload.get("data") if isinstance(exc.payload, dict) else None
    size = data.get("output_bytes") if isinstance(data, dict) else None
    limit = data.get("max_inline_bytes") if isinstance(data, dict) else None
    return isinstance(size, int) and isinstance(limit, int) and size > limit


def _write_was_rejected(exc: Exception) -> bool:
    """Return True only when the daemon shows that the provider did not apply the write."""
    if not isinstance(exc, DaemonAPIError) or not isinstance(exc.payload, dict):
        return False
    data = exc.payload.get("data")
    data = data if isinstance(data, dict) else {}
    provider = data.get("provider_error")
    receipt = {**data, **(provider if isinstance(provider, dict) else {})}
    if isinstance(receipt.get("outcome_unknown"), bool):
        return receipt["outcome_unknown"] is False
    if isinstance(receipt.get("provider_executed"), bool):
        return receipt["provider_executed"] is False
    # These statuses mean that StackOS refused the request before dispatch.
    return exc.status_code in {400, 401, 403, 404, 422}


def _nodes(value: Any) -> list[dict[str, Any]]:
    nodes = value.get("nodes") if isinstance(value, dict) else None
    return [node for node in nodes if isinstance(node, dict)] if isinstance(nodes, list) else []


def _named(items: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    needle = name.strip().casefold()
    return [item for item in items if str(item.get("name") or "").strip().casefold() == needle]


def _nested_ref(item: dict[str, Any], key: str, ref: str) -> str | None:
    nested = item.get(key)
    value = nested.get(ref) if isinstance(nested, dict) else None
    return value if isinstance(value, str) and value else None


def comment_author_ref(comment: dict[str, Any]) -> str | None:
    return _nested_ref(comment, "user", "user_ref")


def owner_hold_cleared(issue: dict[str, Any], owner_label: str) -> bool:
    """Return True only when the label list is complete and lacks the owner label."""
    labels = issue.get("labels")
    if not isinstance(labels, dict) or not isinstance(labels.get("nodes"), list):
        return False
    if len(labels["nodes"]) >= _NATIVE_LABEL_LIMIT:
        return False
    return not _named(_nodes(labels), owner_label)


class ProjectTracker:
    """One project's tracker policy bound to one account."""

    def __init__(self, policy: TrackerPolicy, credential_ref: str, call: OperationCall) -> None:
        self.policy = policy
        self.credential_ref = credential_ref
        self._call = call
        self._viewer_ref: str | None = None

    def _request(self, contract: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return {
            "project_id": self.policy.project_id,
            "action_ref": self.policy.actions[contract],
            "credential_ref": self.credential_ref,
            "input_json": arguments,
            "response_mode": "raw",
            "output_policy_json": {"mode": "inline"},
        }

    @staticmethod
    def _root(result: dict[str, Any], root: str) -> dict[str, Any]:
        output = result.get("output_json")
        data = output.get("data") if isinstance(output, dict) else None
        value = data.get(root) if isinstance(data, dict) else None
        if result.get("status") != "success" or not isinstance(value, dict):
            raise ValueError(f"missing {root}")
        return value

    def _call_read(self, name: str, request: dict[str, Any]) -> Any:
        """Read without storing the result. Store it only when it is too large for that."""
        transient = {"mode": "transient", "max_inline_bytes": MAX_TRANSIENT_OUTPUT_BYTES}
        try:
            return self._call(name, request | {"output_policy_json": transient})
        except DaemonAPIError as exc:
            if not _exceeds_transient_limit(exc):
                raise
        return self._call(name, request)

    def _read(self, contract: str, root: str, **arguments: Any) -> dict[str, Any]:
        result = _read_operation(self._call_read, "action.run", self._request(contract, arguments))
        try:
            return self._root(result, root)
        except ValueError as exc:
            raise TrackerError(
                "TRACKER_READ_FAILED", f"{self.policy.actions[contract]} returned {exc}"
            ) from None

    def _write(
        self, contract: str, root: str, *, attempt: str, summary: str, **arguments: Any
    ) -> dict[str, Any]:
        """Dispatch one write once. The attempt scopes its key to one slice lease."""
        action = self.policy.actions[contract]
        identity = json.dumps([attempt, action, arguments], sort_keys=True)
        request = self._request(contract, arguments) | {
            "confirm_direct": True,
            "intent_summary": summary,
            "idempotency_key": f"headless-{hashlib.sha256(identity.encode()).hexdigest()}",
        }
        try:
            value = self._root(_operation_data(self._call("action.run", request)), root)
        except (DaemonAPIError, OSError, HTTPException, ValueError) as exc:
            if _write_was_rejected(exc):
                raise TrackerError(
                    "TRACKER_WRITE_REJECTED", f"{action}: {_describe_failure(exc)}"
                ) from None
            raise TrackerError(
                "TRACKER_WRITE_OUTCOME_UNKNOWN",
                f"{action}: {_describe_failure(exc)}. The change may have been applied. "
                "Check the issue before you rerun. StackOS did not retry it.",
            ) from None
        if value.get("success") is not True:
            raise TrackerError("TRACKER_WRITE_REJECTED", f"{action} did not report success")
        return value

    def _pages(self, contract: str, root: str, **arguments: Any) -> Iterator[list[dict[str, Any]]]:
        cursor: str | None = None
        for _ in range(_MAX_PAGES):
            after = {"after": cursor} if cursor else {}
            page = self._read(contract, root, first=_PAGE_SIZE, **after, **arguments)
            yield _nodes(page)
            info = page.get("pageInfo")
            if isinstance(info, dict) and info.get("hasNextPage") is False:
                return
            following = info.get("endCursor") if isinstance(info, dict) else None
            if not isinstance(following, str) or not following or following == cursor:
                raise TrackerError(
                    "TRACKER_READ_FAILED",
                    f"{self.policy.actions[contract]} returned no usable next-page cursor",
                )
            cursor = following
        raise TrackerError(
            "TRACKER_PAGINATION_LIMIT",
            f"{self.policy.actions[contract]} has more than {_MAX_PAGES * _PAGE_SIZE} results. "
            "StackOS will not act on a partial list.",
        )

    def _list(self, contract: str, root: str, **arguments: Any) -> list[dict[str, Any]]:
        return [node for page in self._pages(contract, root, **arguments) for node in page]

    def viewer_ref(self) -> str:
        """Return the connected account's own user."""
        if self._viewer_ref is None:
            ref = self._read("viewer", "viewer").get("user_ref")
            if not isinstance(ref, str) or not ref:
                raise TrackerError("TRACKER_READ_FAILED", "The connected account has no user")
            self._viewer_ref = ref
        return self._viewer_ref

    def fetch_issue(self, identifier: str) -> dict[str, Any]:
        """Return the exact issue with every comment, oldest first."""
        wanted = identifier.strip().upper()
        found = next(
            (
                node
                for page in self._pages("search", "searchIssues", term=wanted)
                for node in page
                if str(node.get("identifier") or "").upper() == wanted
            ),
            None,
        )
        if found is None:
            raise TrackerError("TRACKER_ISSUE_NOT_FOUND", f"No issue {wanted} in this account")
        issue = self._read("issue", "issue", issue_ref=found.get("issue_ref"))
        if str(issue.get("identifier") or "").upper() != wanted:
            raise TrackerError("TRACKER_READ_FAILED", f"Issue {wanted} changed during lookup")
        comments = self._list("comments", "comments", issue_ref=issue["issue_ref"])
        comments.sort(key=lambda item: str(item.get("createdAt") or ""))
        return {**issue, "comments": {"nodes": comments}}

    def authorized_owner_refs(self, issue: dict[str, Any]) -> set[str]:
        """Return the configured principals and the assignee.

        The connected account counts only when the project lists it as a principal. Being the
        assignee is not enough, because agents also comment through that account.
        """
        refs = set(self.policy.owner_principal_refs)
        assignee = _nested_ref(issue, "assignee", "user_ref")
        if assignee and assignee != self.viewer_ref():
            refs.add(assignee)
        return refs

    def transition(self, issue: dict[str, Any], state_name: str, *, attempt: str) -> None:
        team_ref = _nested_ref(issue, "team", "team_ref")
        states = self._list("states", "workflowStates", team_ref=team_ref)
        matches = _named(states, state_name)
        if len(matches) != 1:
            raise TrackerError(
                "TRACKER_STATE_NOT_FOUND",
                f"Expected one {state_name!r} state for {issue.get('identifier')}, "
                f"found {len(matches)}",
            )
        self._write(
            "move",
            "issueUpdate",
            attempt=attempt,
            summary=f"Move {issue.get('identifier')} to {state_name} for headless delivery",
            issue_ref=issue["issue_ref"],
            workflow_state_ref=matches[0]["workflow_state_ref"],
        )

    def add_owner_label(self, issue: dict[str, Any], *, attempt: str) -> None:
        name = self.policy.owner_label
        team_ref = _nested_ref(issue, "team", "team_ref")
        usable = [
            label
            for label in _named(self._list("labels", "issueLabels"), name)
            if not label.get("isGroup")
        ]
        own_team = [x for x in usable if _nested_ref(x, "team", "team_ref") == team_ref]
        matches = own_team or [x for x in usable if x.get("team") is None]
        if len(matches) != 1:
            raise TrackerError(
                "TRACKER_LABEL_NOT_FOUND",
                f"Expected one {name!r} label for {issue.get('identifier')}, found {len(matches)}",
            )
        self._write(
            "escalate",
            "issueAddLabel",
            attempt=attempt,
            summary=f"Hold {issue.get('identifier')} for its owner",
            issue_ref=issue["issue_ref"],
            issue_label_ref=matches[0]["issue_label_ref"],
        )

    def post_comment(self, issue: dict[str, Any], body: str, *, attempt: str) -> str:
        created = self._write(
            "comment",
            "commentCreate",
            attempt=attempt,
            summary=f"Report headless delivery on {issue.get('identifier')}",
            issue_ref=issue["issue_ref"],
            body=body,
        )
        ref = _nested_ref(created, "comment", "comment_ref")
        if ref is None:
            raise TrackerError(
                "TRACKER_WRITE_OUTCOME_UNKNOWN",
                "The comment was accepted without a reference. Check the issue before you rerun.",
            )
        return ref

    def escalate(
        self,
        issue: dict[str, Any],
        *,
        question: str,
        recommendation: str,
        blocked_step: str,
        attempt: str,
    ) -> str:
        """Add the owner label, then post one Decision Card."""
        self.add_owner_label(issue, attempt=attempt)
        card = format_decision_card(
            question=question,
            recommendation=recommendation,
            blocked_step=blocked_step,
            issue_id=str(issue.get("identifier") or ""),
        )
        return self.post_comment(issue, card, attempt=attempt)

    def queue_candidates(self) -> list[dict[str, Any]]:
        """Return claimable queued issues, most recently updated first.

        Native filters take one ref each and cannot exclude a label, so each matching
        label and state pair is read in full and the owner hold is applied here.
        """
        labels: list[dict[str, Any]] = [{}]
        states: list[dict[str, Any]] = [{}]
        if self.policy.queue_label:
            labels = _named(self._list("labels", "issueLabels"), self.policy.queue_label)
            if not labels:
                raise TrackerError(
                    "TRACKER_LABEL_NOT_FOUND", f"No queue label {self.policy.queue_label!r}"
                )
        if self.policy.queue_state:
            states = _named(self._list("states", "workflowStates"), self.policy.queue_state)
            if not states:
                raise TrackerError(
                    "TRACKER_STATE_NOT_FOUND", f"No queue state {self.policy.queue_state!r}"
                )
        found: dict[str, dict[str, Any]] = {}
        for label, state in product(labels, states):
            filters = {
                key: source[key]
                for source, key in ((label, "issue_label_ref"), (state, "workflow_state_ref"))
                if key in source
            }
            for issue in self._list("queue", "issues", order_by="updatedAt", **filters):
                status = issue.get("state")
                done = isinstance(status, dict) and status.get("type") in {"completed", "canceled"}
                if not done and owner_hold_cleared(issue, self.policy.owner_label):
                    found[str(issue["issue_ref"])] = issue
        return sorted(found.values(), key=lambda x: str(x.get("updatedAt") or ""), reverse=True)


def format_decision_card(
    *, question: str, recommendation: str, blocked_step: str, issue_id: str
) -> str:
    return (
        f"{_HEADLESS_COMMENT_PREFIX}Decision Card ({issue_id})\n\n"
        f"- **Question:** {question.strip()}\n"
        f"- **Recommendation:** {recommendation.strip()}\n"
        f"- **Blocked step:** {blocked_step.strip()}"
    )


def parse_iso(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)


def format_delivery_note(*, issue_id: str, pr_url: str, note: str) -> str:
    return (
        f"{_HEADLESS_COMMENT_PREFIX}Delivery ({issue_id})\n\n"
        "Verified candidate passed deterministic proof and "
        f"independent review{note}.\nDraft PR opened: {pr_url}"
    )


@dataclass(frozen=True)
class ParkedResumeCheck:
    ready_to_resume: bool
    owner_reply_body: str | None = None
    owner_reply_id: str | None = None
    owner_author_id: str | None = None
    reason: str = ""


def evaluate_parked_issue_resume(
    issue: dict[str, Any],
    *,
    parked_at_iso: str,
    owner_label: str,
    authorized_owner_refs: set[str],
    bot_comment_id: str | None = None,
    consumed_comment_ids: set[str] | tuple[str, ...] = (),
    answered_through_iso: str | None = None,
) -> ParkedResumeCheck:
    """Determine if an authorized owner cleared the hold and posted an unconsumed reply."""
    if not owner_hold_cleared(issue, owner_label):
        return ParkedResumeCheck(
            ready_to_resume=False,
            reason=f"Label {owner_label!r} is present, or the label list may be incomplete",
        )
    excluded = {*consumed_comment_ids, bot_comment_id}
    after = max(parse_iso(ts) for ts in (parked_at_iso, answered_through_iso) if ts)
    replies = [
        c
        for c in _nodes(issue.get("comments"))
        if isinstance(c.get("createdAt"), str)
        and isinstance(c.get("body"), str)
        and c.get("comment_ref")
        and c["comment_ref"] not in excluded
        and parse_iso(c["createdAt"]) > after
        and not c["body"].lstrip().startswith(_HEADLESS_COMMENT_PREFIX)
        and comment_author_ref(c) in authorized_owner_refs
    ]
    if not replies:
        return ParkedResumeCheck(
            ready_to_resume=False,
            reason="Hold cleared; waiting for an unconsumed reply from an authorized owner",
        )
    latest = max(replies, key=lambda c: parse_iso(c["createdAt"]))
    return ParkedResumeCheck(
        ready_to_resume=True,
        owner_reply_body=latest["body"],
        owner_reply_id=str(latest["comment_ref"]),
        owner_author_id=comment_author_ref(latest),
        reason="An authorized owner cleared the hold and replied",
    )
