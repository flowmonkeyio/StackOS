"""Zero-popup Linear GraphQL client and label/comment bus for headless delivery (Phase 5).

Operates strictly over `LINEAR_API_KEY` and `https://api.linear.app/graphql` without
interactive chat-client MCP prompts or secret exposure.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from stackos.artifacts import redact_secret_text

LINEAR_GRAPHQL_ENDPOINT = "https://api.linear.app/graphql"
_ISSUE_IDENTIFIER_RE = re.compile(r"^([A-Za-z][A-Za-z0-9]*)-([1-9][0-9]*)$")

_VIEWER_QUERY = """
query StackOSHeadlessViewer {
  viewer {
    id
    name
    email
  }
}
"""

_ISSUE_BY_TEAM_NUMBER_QUERY = """
query StackOSHeadlessIssue($teamKey: String!, $number: Float!) {
  issues(filter: { team: { key: { eq: $teamKey } }, number: { eq: $number } }, first: 2) {
    nodes {
      id
      identifier
      number
      title
      description
      url
      updatedAt
      state {
        id
        name
        type
      }
      team {
        id
        key
        name
      }
      project {
        id
        name
      }
      labels(first: 250) {
        nodes {
          id
          name
        }
      }
      comments(first: 100) {
        nodes {
          id
          body
          createdAt
          user {
            id
            name
            email
          }
        }
      }
    }
  }
}
"""

_ISSUE_LABELS_QUERY = """
query StackOSHeadlessIssueLabels($id: String!) {
  issue(id: $id) {
    id
    labels(first: 250) {
      nodes {
        id
        name
      }
      pageInfo {
        hasNextPage
      }
    }
  }
}
"""

_TEAM_STATES_AND_LABELS_QUERY = """
query StackOSHeadlessTeamMeta($teamId: String!) {
  team(id: $teamId) {
    id
    key
    name
    states(first: 100) {
      nodes {
        id
        name
        type
      }
    }
    labels(first: 250) {
      nodes {
        id
        name
      }
    }
  }
  issueLabels(first: 250) {
    nodes {
      id
      name
    }
  }
}
"""

_ISSUE_UPDATE_MUTATION = """
mutation StackOSHeadlessIssueUpdate($id: String!, $input: IssueUpdateInput!) {
  issueUpdate(id: $id, input: $input) {
    success
    issue {
      id
      identifier
      state {
        id
        name
      }
      labels(first: 250) {
        nodes {
          id
          name
        }
      }
    }
  }
}
"""

_COMMENT_CREATE_MUTATION = """
mutation StackOSHeadlessCommentCreate($issueId: String!, $body: String!) {
  commentCreate(input: { issueId: $issueId, body: $body }) {
    success
    comment {
      id
      createdAt
    }
  }
}
"""

_QUEUE_ISSUES_QUERY = """
query StackOSHeadlessQueue($first: Int!, $filter: IssueFilter!) {
  issues(
    first: $first
    orderBy: updatedAt
    filter: $filter
  ) {
    nodes {
      id
      identifier
      number
      title
      description
      url
      updatedAt
      state {
        id
        name
        type
      }
      team {
        id
        key
        name
      }
      project {
        id
        name
      }
      labels(first: 250) {
        nodes {
          id
          name
        }
      }
      comments(first: 50) {
        nodes {
          id
          body
          createdAt
          user {
            id
            name
          }
        }
      }
    }
  }
}
"""


class LinearBusError(RuntimeError):
    """Sanitized error from the headless Linear GraphQL bus."""


def format_decision_card(
    *,
    question: str,
    recommendation: str,
    blocked_step: str,
    issue_id: str | None = None,
) -> str:
    header = f"### StackOS Decision Card{f' ({issue_id})' if issue_id else ''}\n\n"
    return (
        f"{header}"
        f"- **Question:** {question.strip()}\n"
        f"- **Recommendation:** {recommendation.strip()}\n"
        f"- **Blocked step:** {blocked_step.strip()}"
    )


def _parse_iso(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)


@dataclass(frozen=True)
class ParkedResumeCheck:
    ready_to_resume: bool
    owner_reply_body: str | None = None
    owner_reply_id: str | None = None
    owner_reply_at: str | None = None
    reason: str = ""


def evaluate_parked_issue_resume(
    issue: dict[str, Any],
    *,
    parked_at_iso: str,
    owner_label: str = "needs-owner",
    bot_comment_id: str | None = None,
) -> ParkedResumeCheck:
    """Determine if an owner cleared `needs-owner` and posted a reply after `parked_at_iso`."""
    labels = [
        str(node.get("name") or "").strip().casefold()
        for node in (issue.get("labels") or {}).get("nodes", [])
        if isinstance(node, dict)
    ]
    if owner_label.strip().casefold() in labels:
        return ParkedResumeCheck(
            ready_to_resume=False,
            reason=f"Label {owner_label!r} is still present on {issue.get('identifier')}",
        )

    parked_dt = _parse_iso(parked_at_iso)
    comments = [
        node
        for node in (issue.get("comments") or {}).get("nodes", [])
        if isinstance(node, dict)
        and isinstance(node.get("createdAt"), str)
        and isinstance(node.get("body"), str)
    ]
    comments.sort(key=lambda c: _parse_iso(c["createdAt"]))

    newer_replies = [
        c
        for c in comments
        if c.get("id") != bot_comment_id
        and _parse_iso(c["createdAt"]) > parked_dt
        and not c["body"].lstrip().startswith("### StackOS Decision Card")
    ]
    if not newer_replies:
        return ParkedResumeCheck(
            ready_to_resume=False,
            reason="needs-owner cleared; waiting for owner reply comment after parked timestamp",
        )
    latest = newer_replies[-1]
    return ParkedResumeCheck(
        ready_to_resume=True,
        owner_reply_body=latest["body"],
        owner_reply_id=str(latest.get("id") or ""),
        owner_reply_at=latest["createdAt"],
        reason="Owner cleared needs-owner and replied",
    )


class LinearHeadlessClient:
    """Direct LINEAR_API_KEY GraphQL client with secret-redacted errors."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        endpoint: str = LINEAR_GRAPHQL_ENDPOINT,
        transport: httpx.BaseTransport | None = None,
        timeout_seconds: float = 20.0,
    ) -> None:
        raw_key = (api_key if api_key is not None else os.getenv("LINEAR_API_KEY", "")).strip()
        if not raw_key:
            raise LinearBusError("LINEAR_API_KEY is not set in the environment")
        self._api_key = raw_key
        self._endpoint = endpoint
        self._transport = transport
        self._timeout = timeout_seconds

    def _auth_header(self) -> str:
        return self._api_key

    def graphql(self, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        headers = {
            "Authorization": self._auth_header(),
            "Content-Type": "application/json",
        }
        try:
            with httpx.Client(transport=self._transport, timeout=self._timeout) as client:
                response = client.post(
                    self._endpoint,
                    headers=headers,
                    json={"query": query, "variables": variables or {}},
                )
        except httpx.HTTPError as exc:
            safe_msg = redact_secret_text(str(exc)).replace(self._api_key, "[REDACTED]")
            raise LinearBusError(f"Linear GraphQL transport failed: {safe_msg}") from None

        if response.status_code != 200:
            safe_body = redact_secret_text(response.text[:300]).replace(self._api_key, "[REDACTED]")
            raise LinearBusError(f"Linear GraphQL HTTP {response.status_code}: {safe_body}")
        try:
            payload = response.json()
        except ValueError:
            raise LinearBusError("Linear GraphQL returned non-JSON response") from None
        if not isinstance(payload, dict):
            raise LinearBusError("Linear GraphQL returned invalid envelope")
        if payload.get("errors"):
            first_err = payload["errors"][0]
            msg = first_err.get("message") if isinstance(first_err, dict) else str(first_err)
            safe_err = redact_secret_text(str(msg)).replace(self._api_key, "[REDACTED]")
            raise LinearBusError(f"Linear GraphQL error: {safe_err}")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise LinearBusError("Linear GraphQL response missing data payload")
        return data

    def verify_viewer(self) -> dict[str, Any]:
        data = self.graphql(_VIEWER_QUERY)
        viewer = data.get("viewer")
        if not isinstance(viewer, dict) or not viewer.get("id"):
            raise LinearBusError("Linear viewer check returned empty identity")
        return viewer

    def fetch_issue(self, identifier: str) -> dict[str, Any]:
        match = _ISSUE_IDENTIFIER_RE.fullmatch(identifier.strip())
        if not match:
            raise LinearBusError(f"Invalid Linear issue identifier: {identifier!r}")
        team_key = match.group(1).upper()
        number = int(match.group(2))
        data = self.graphql(
            _ISSUE_BY_TEAM_NUMBER_QUERY,
            {"teamKey": team_key, "number": number},
        )
        nodes = (data.get("issues") or {}).get("nodes") or []
        exact = [
            n
            for n in nodes
            if isinstance(n, dict)
            and str(n.get("identifier") or "").upper() == f"{team_key}-{number}"
        ]
        if len(exact) != 1:
            raise LinearBusError(f"Linear issue {team_key}-{number} not found or ambiguous")
        issue = dict(exact[0])
        comments = list((issue.get("comments") or {}).get("nodes") or [])
        comments.sort(key=lambda c: str(c.get("createdAt") or ""))
        issue["comments"] = {"nodes": comments}
        return issue

    def _fetch_live_issue_label_ids(self, issue: dict[str, Any]) -> list[str]:
        """Re-fetch current issue label IDs right before mutation to avoid stale overwrites."""
        issue_uuid = str(issue["id"])
        data = self.graphql(_ISSUE_LABELS_QUERY, {"id": issue_uuid})
        live_issue = data.get("issue")
        if isinstance(live_issue, dict) and isinstance(live_issue.get("labels"), dict):
            labels_obj = live_issue["labels"]
            page_info = labels_obj.get("pageInfo") or {}
            if page_info.get("hasNextPage"):
                raise LinearBusError(
                    f"Issue {issue.get('identifier') or issue_uuid} has >250 labels; "
                    "refusing non-atomic labelIds replacement"
                )
            return [
                str(node["id"])
                for node in (labels_obj.get("nodes") or [])
                if isinstance(node, dict) and node.get("id")
            ]
        return [
            str(node["id"])
            for node in (issue.get("labels") or {}).get("nodes", [])
            if isinstance(node, dict) and node.get("id")
        ]

    def _team_meta(self, team_id: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        data = self.graphql(_TEAM_STATES_AND_LABELS_QUERY, {"teamId": team_id})
        team = data.get("team") or {}
        states = list((team.get("states") or {}).get("nodes") or [])
        team_labels = list((team.get("labels") or {}).get("nodes") or [])
        ws_labels = list((data.get("issueLabels") or {}).get("nodes") or [])
        seen_ids: set[str] = set()
        merged_labels: list[dict[str, Any]] = []
        for lbl in (*team_labels, *ws_labels):
            if (
                isinstance(lbl, dict)
                and isinstance(lbl.get("id"), str)
                and lbl["id"] not in seen_ids
            ):
                seen_ids.add(lbl["id"])
                merged_labels.append(lbl)
        return states, merged_labels

    def transition_issue_state(
        self, issue: dict[str, Any], target_state_name: str
    ) -> dict[str, Any]:
        team = issue.get("team") or {}
        team_id = team.get("id")
        if not isinstance(team_id, str) or not team_id:
            raise LinearBusError("Issue is missing team.id")
        states, _ = self._team_meta(team_id)
        needle = target_state_name.strip().casefold()
        matches = [s for s in states if str(s.get("name") or "").strip().casefold() == needle]
        if not matches:
            raise LinearBusError(
                f"Workflow state {target_state_name!r} not found on team {team.get('key')}"
            )
        updated = self.graphql(
            _ISSUE_UPDATE_MUTATION,
            {"id": issue["id"], "input": {"stateId": matches[0]["id"]}},
        )
        return (updated.get("issueUpdate") or {}).get("issue") or {}

    def add_label(self, issue: dict[str, Any], label_name: str) -> dict[str, Any]:
        team = issue.get("team") or {}
        team_id = team.get("id")
        if not isinstance(team_id, str) or not team_id:
            raise LinearBusError("Issue is missing team.id")
        _, labels = self._team_meta(team_id)
        needle = label_name.strip().casefold()
        matches = [lbl for lbl in labels if str(lbl.get("name") or "").strip().casefold() == needle]
        if not matches:
            raise LinearBusError(f"Linear label {label_name!r} not found in workspace/team")
        existing_ids = self._fetch_live_issue_label_ids(issue)
        merged = list(dict.fromkeys([*existing_ids, str(matches[0]["id"])]))
        updated = self.graphql(
            _ISSUE_UPDATE_MUTATION,
            {"id": issue["id"], "input": {"labelIds": merged}},
        )
        return (updated.get("issueUpdate") or {}).get("issue") or {}

    def post_comment(self, issue_id: str, body: str) -> str:
        data = self.graphql(_COMMENT_CREATE_MUTATION, {"issueId": issue_id, "body": body})
        comment = (data.get("commentCreate") or {}).get("comment") or {}
        comment_id = comment.get("id")
        if not isinstance(comment_id, str) or not comment_id:
            raise LinearBusError("Linear commentCreate did not return comment.id")
        return comment_id

    def escalate_needs_owner(
        self,
        issue: dict[str, Any],
        *,
        question: str,
        recommendation: str,
        blocked_step: str,
        owner_label: str = "needs-owner",
    ) -> tuple[str, str]:
        self.add_label(issue, owner_label)
        card = format_decision_card(
            question=question,
            recommendation=recommendation,
            blocked_step=blocked_step,
            issue_id=str(issue.get("identifier") or ""),
        )
        comment_id = self.post_comment(str(issue["id"]), card)
        return comment_id, card

    def list_queue_candidates(
        self,
        *,
        queue_label: str | None = "stackos",
        queue_state: str | None = "Todo",
        owner_label: str = "needs-owner",
        first: int = 50,
    ) -> list[dict[str, Any]]:
        # Push state and label predicates server-side into Linear's IssueFilter so active
        # unrelated issues in the workspace cannot starve queued StackOS items.
        state_filter: dict[str, Any] = {"type": {"nin": ["completed", "canceled"]}}
        if queue_state and queue_state.strip():
            state_filter["name"] = {"eqIgnoreCase": queue_state.strip()}

        gql_filter: dict[str, Any] = {"state": state_filter}
        and_clauses: list[dict[str, Any]] = []
        if queue_label and queue_label.strip():
            and_clauses.append(
                {"labels": {"some": {"name": {"eqIgnoreCase": queue_label.strip()}}}}
            )
        if owner_label and owner_label.strip():
            and_clauses.append(
                {"not": {"labels": {"some": {"name": {"eqIgnoreCase": owner_label.strip()}}}}}
            )
        if and_clauses:
            gql_filter["and"] = and_clauses

        data = self.graphql(
            _QUEUE_ISSUES_QUERY,
            {"first": min(max(1, first), 100), "filter": gql_filter},
        )
        nodes = (data.get("issues") or {}).get("nodes") or []
        owner_needle = owner_label.strip().casefold()
        label_needle = queue_label.strip().casefold() if queue_label else None
        state_needle = queue_state.strip().casefold() if queue_state else None

        eligible: list[dict[str, Any]] = []
        for node in nodes:
            if not isinstance(node, dict):
                continue
            label_names = {
                str(lbl.get("name") or "").strip().casefold()
                for lbl in (node.get("labels") or {}).get("nodes", [])
                if isinstance(lbl, dict)
            }
            if owner_needle and owner_needle in label_names:
                continue
            if label_needle and label_needle not in label_names:
                continue
            state_name = str((node.get("state") or {}).get("name") or "").strip().casefold()
            if state_needle and state_name != state_needle:
                continue
            eligible.append(node)
        return eligible
