"""The generic tracker client, against a scripted daemon."""

from __future__ import annotations

import copy
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from stackos.actions.repository.execution import MAX_TRANSIENT_OUTPUT_BYTES
from stackos.cli_transport import DaemonAPIError
from stackos.headless.tracker import Issue, Tracker, TrackerError, TrackerOutcomeUnknown
from tests.helpers.headless_world import CONTRACTS

ISSUE = Issue("t-1", "ZED-1", "Title", "Body", "Todo", "", ())


def _tracker(run: Callable[[str, dict[str, Any]], Any], ready: bool = True) -> tuple[Tracker, list]:
    contracts = [
        SimpleNamespace(
            key=key, action=f"x.{op}", provider="x", config_json={"tracker_map": mapping}
        )
        for key, (op, mapping) in CONTRACTS.items()
    ]
    calls: list[dict[str, Any]] = []

    def call(name: str, arguments: dict[str, Any]) -> Any:
        if name == "toolProfile.resolve":
            account = {"credential_ref": "cred-1"}
            return {"data": {"ready": ready, "missing": ["sign-in"], "credential": account}}
        calls.append(arguments)
        operation = arguments["action_ref"].removeprefix("x.")
        answer = run(operation, arguments["input_json"])
        return {"data": {"status": "success", "output_json": answer}}

    return Tracker(1, contracts, call, "lease-1"), calls


def _too_large(size: int) -> DaemonAPIError:
    facts = {"output_bytes": size, "max_inline_bytes": 100, "error": "output is too large"}
    return DaemonAPIError(422, {"data": facts})


def test_reads_are_transient_and_stored_only_when_the_output_is_too_large() -> None:
    answers: list[Any] = [_too_large(101), {"me": {"id": "u-1"}}, _too_large(99)]

    def run(_operation: str, _inputs: dict[str, Any]) -> Any:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    tracker, calls = _tracker(run)
    assert tracker.verify({}) == "signed in as u-1"
    transient = {"mode": "transient", "max_inline_bytes": MAX_TRANSIENT_OUTPUT_BYTES}
    assert [call["output_policy_json"] for call in calls] == [transient, {"mode": "inline"}]
    assert {call["credential_ref"] for call in calls} == {"cred-1"}
    with pytest.raises(TrackerError, match="too large"):
        tracker.verify({})
    assert len(calls) == 3


def test_a_list_that_is_not_complete_is_never_used() -> None:
    pages = iter(range(1, 10_000))
    endless, calls = _tracker(lambda *_: {"rows": [], "more": True, "next": str(next(pages))})
    with pytest.raises(TrackerError, match="more than 1000 items"):
        endless.comments(ISSUE)
    assert len(calls) == 40 and {call["input_json"]["size"] for call in calls} == {25}

    for cursor in ("same", None):
        stuck, calls = _tracker(lambda *_, c=cursor: {"rows": [], "more": True, "next": c})
        with pytest.raises(TrackerError, match="unusable page cursor"):
            stuck.comments(ISSUE)
        assert len(calls) <= 2


@pytest.mark.parametrize("landed", [True, False])
def test_an_uncertain_write_is_looked_up_and_never_repeated(landed: bool) -> None:
    stage = ["Todo"]

    def run(operation: str, inputs: dict[str, Any]) -> Any:
        if operation == "stages":
            return {"rows": [{"id": "s-1", "name": "Done"}], "more": False}
        if operation == "shift":
            stage[0] = "Done" if landed else "Todo"
            raise DaemonAPIError(504, {"detail": "timed out"})
        return {"ticket": {"id": inputs["ticket"], "code": "ZED-1", "stage": stage[0]}}

    tracker, calls = _tracker(run)
    if landed:
        tracker.move(ISSUE, "Done", "Todo")
    else:
        with pytest.raises(TrackerOutcomeUnknown):
            tracker.move(ISSUE, "Done", "Todo")
    (write,) = [call for call in calls if call["action_ref"] == "x.shift"]
    assert write["confirm_direct"] and write["idempotency_key"].startswith("headless:")


def _ticket(code: str, stage: str = "Todo", *tags: str) -> dict[str, Any]:
    return {"id": f"t-{code}", "code": code, "headline": "x", "stage": stage, "tags": [*tags]}


def test_only_the_exact_issue_is_found() -> None:
    rows = [_ticket("ZED-10"), _ticket("ZED-1")]

    def run(operation: str, inputs: dict[str, Any]) -> Any:
        if operation == "find":
            return {"rows": rows, "more": False}
        return {"ticket": next(row for row in rows if row["id"] == inputs["ticket"])}

    tracker, _ = _tracker(run)
    assert tracker.find("zed-1").key == "ZED-1"
    with pytest.raises(TrackerError, match="no issue ZED-2"):
        tracker.find("ZED-2")
    # The key becomes a folder and a branch name.
    for code in ("../ZED-1", "ZED-1/x", "ZED-0", ""):
        rows[:] = [{**_ticket("ZED-1"), "code": code}]
        with pytest.raises(TrackerError, match="usable key"):
            tracker.issue("t-ZED-1")


@pytest.mark.parametrize("mapped", [True, False])
def test_the_queue_is_checked_again_and_stays_within_one_team(mapped: bool) -> None:
    states = [{"id": f"s-{team}", "name": "Todo", "team": team} for team in "ab"]
    labels = [{"id": "g-a", "name": "go", "team": "a"}, {"id": "g", "name": "go", "team": None}]
    listed = [_ticket("ZED-1", "Todo", "go"), _ticket("ZED-2", "Done", "go"), _ticket("ZED-3")]
    asked: list[tuple[str, str]] = []

    def run(operation: str, inputs: dict[str, Any]) -> Any:
        if operation == "board":
            asked.append((inputs["stage"], inputs["tag"]))
        rows = {"stages": states, "tags": labels, "board": listed}[operation]
        return {"rows": rows, "more": False}

    tracker, _ = _tracker(run)
    if not mapped:
        for key in ("states", "labels"):
            contract = copy.deepcopy(tracker._contracts[key])
            del contract.config_json["tracker_map"]["fields"]["team_ref"]
            tracker._contracts[key] = contract
    assert [issue.key for issue in tracker.queue("Todo", "go")] == ["ZED-1"]
    assert (("s-b", "g-a") in asked) is not mapped
    assert {("s-a", "g-a"), ("s-a", "g"), ("s-b", "g")} <= set(asked)


def test_an_account_that_is_not_ready_is_never_used() -> None:
    tracker, calls = _tracker(lambda *_: {}, ready=False)
    with pytest.raises(TrackerError, match="not ready for this project: sign-in"):
        tracker.issue("t-1")
    assert calls == []


@pytest.mark.parametrize("bad_ref", [None, "", "   ", 123, ["u-1"]])
def test_viewer_rejects_non_string_or_blank_principal_refs(bad_ref: Any) -> None:
    tracker, _ = _tracker(lambda *_: {"me": {"id": bad_ref}})
    with pytest.raises(TrackerError):
        tracker.viewer()


def test_checks_step_preserves_ok_status_against_dict_payloads() -> None:
    from stackos.headless.runner import Checks

    checks = Checks()
    checks.step(
        "sample", lambda: {"detail": "abc123", "status": "ACTION_REQUIRED", "warnings": ["w1"]}
    )
    assert checks["sample"]["status"] == "ok"
    assert checks["sample"]["detail"] == "abc123"
    assert checks["sample"]["warnings"] == ["w1"]
    assert checks.problems == ""
