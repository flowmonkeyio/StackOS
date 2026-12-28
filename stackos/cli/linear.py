"""Linear transport for the local issue runner. Never pass its key to child processes."""

from __future__ import annotations

from typing import Any

import httpx

_BRIEF = """
query Brief($id: String!) {
  issue(id: $id) {
    id identifier title description
    project { name }
    labels { nodes { name } }
    team { id name states { nodes { id name } } }
  }
  issueLabels(filter: {name: {eq: "needs-owner"}}) { nodes { id team { id } } }
}
"""


class Linear:
    def __init__(self, key: str):
        self._key = key

    def _call(self, query: str, **variables: str) -> dict[str, Any]:
        response = httpx.post(
            "https://api.linear.app/graphql",
            headers={"Authorization": self._key},
            json={"query": query, "variables": variables},
            timeout=30,
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("errors") or not payload.get("data"):
            raise ValueError("Linear rejected the request")
        return payload["data"]

    def fetch(self, identifier: str) -> dict[str, Any]:
        data = self._call(_BRIEF, id=identifier)
        issue = data["issue"]
        if not issue or issue["identifier"] != identifier:
            raise ValueError("Unexpected Linear issue")
        self.issue_id = issue["id"]
        team = issue["team"]
        self.states = {s["name"]: s["id"] for s in team["states"]["nodes"]}
        labels = {
            (label["team"] or {}).get("id"): label["id"] for label in data["issueLabels"]["nodes"]
        }
        self.owner_label = labels.get(team["id"]) or labels.get(None)
        return issue

    def _mutate(self, field: str, query: str, **variables: str) -> None:
        result = self._call(query, id=self.issue_id, **variables)
        if result[field]["success"] is not True:
            raise ValueError(f"Linear {field} failed")

    def move(self, state: str) -> None:
        self._mutate(
            "issueUpdate",
            """mutation Move($id: String!, $state: String!) {
              issueUpdate(id: $id, input: {stateId: $state}) { success }
            }""",
            state=self.states[state],
        )

    def escalate(self) -> None:
        if not self.owner_label:
            raise ValueError("Missing needs-owner label")
        self._mutate(
            "issueAddLabel",
            """mutation Escalate($id: String!, $label: String!) {
              issueAddLabel(id: $id, labelId: $label) { success }
            }""",
            label=self.owner_label,
        )

    def comment(self, body: str) -> None:
        self._mutate(
            "commentCreate",
            """mutation Summary($id: String!, $body: String!) {
              commentCreate(input: {issueId: $id, body: $body}) { success }
            }""",
            body=body,
        )
