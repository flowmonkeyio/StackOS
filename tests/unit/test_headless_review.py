"""One exact commit, judged only by finished reviews from separate sessions."""

from __future__ import annotations

import json
import sys
import time
from dataclasses import replace
from pathlib import Path
from threading import Thread
from typing import Any

import pytest

from stackos.headless.review import REVIEW_SCHEMA, judge, review, review_prompt
from stackos.host_mcp.adapters import codex
from stackos.host_mcp.adapters.antigravity_execution import MISSING_STRUCTURED_OUTPUT
from stackos.host_mcp.agent_execution import ManagedProcessControl
from stackos.host_mcp.result import AgentRunResult
from tests.unit.test_host_antigravity_execution import documented_stream

COMMIT = "a1" * 20
OTHER = "b2" * 20


def _verdict(verdict: str = "PASS", commit: str = COMMIT, *severities: str) -> dict[str, Any]:
    findings = [{"severity": s, "title": f"{s} title", "detail": "why"} for s in severities]
    summary = f"{verdict} summary"
    return {
        **{"verdict": verdict, "candidate_commit": commit},
        **{"summary": summary, "findings": findings},
    }


def _run(result: Any = None, session: str = "r1", **facts: Any) -> AgentRunResult:
    raw = facts.pop("raw", json.dumps(result) if result else "")
    return AgentRunResult(
        facts.pop("code", 0), result=result, thread_id=session, raw_text=raw, **facts
    )


FAILED = AgentRunResult(1, error="connection reset", raw_text="")


def _decide(roster: list[str], *answers: AgentRunResult) -> tuple[Any, list[str]]:
    queue, asked = list(answers), []

    def run(role: str, _prompt: str, _attempt: int) -> AgentRunResult:
        asked.append(role)
        return queue.pop(0)

    return review(roster, COMMIT, "Review.", run, {"builder"}), asked


def test_a_clean_pass_from_its_own_session_passes() -> None:
    decision, asked = _decide(["review_agent"], _run(_verdict("PASS", COMMIT, "P2")))
    assert (decision.outcome, asked) == ("PASS", ["review_agent"])
    assert judge(_run(_verdict(), session="builder"), COMMIT, {"builder"}).verdict is None


@pytest.mark.parametrize("severity", ["P0", "P1"])
@pytest.mark.parametrize("form", ["pass", "malformed", "failed process", "contradictory"])
def test_a_serious_finding_on_the_candidate_blocks_before_any_retry(
    severity: str, form: str
) -> None:
    block = _verdict("PASS", COMMIT, severity)
    answer = {
        "pass": _run(block),
        "malformed": _run(None, raw=json.dumps({**block, "extra": 1}), error="bad schema"),
        "failed process": _run(None, raw=f"noise {json.dumps(block)}", code=1, error="reset"),
        "contradictory": _run(_verdict(), raw=json.dumps([_verdict(), block])),
    }[form]
    decision, asked = _decide(["review_agent"], answer)
    assert (decision.outcome, len(asked)) == ("BLOCK", 1)
    assert decision.findings[0]["severity"] == severity


@pytest.mark.parametrize(
    "findings",
    [
        *([{"severity": s, "title": "t", "detail": "d"}] for s in ("[P1]", "**P0**", "P1_HIGH")),
        ["P0: deletes the table"],
        {"severity": "P1", "title": "t"},
        [{"priority": "P1", "title": "t"}],
    ],
)
def test_a_badly_written_serious_finding_still_blocks(findings: Any) -> None:
    raw = json.dumps({**_verdict("PASS"), "findings": findings})
    decision, asked = _decide(["review_agent"], _run(None, raw=raw, error="bad schema"))
    assert (decision.outcome, len(asked)) == ("BLOCK", 1)


def test_a_cut_off_or_malformed_block_is_not_a_missing_reviewer() -> None:
    cut = json.dumps(_verdict("BLOCK", COMMIT, "P0"))[:-9]
    assert judge(_run(None, raw=cut, code=1, error="killed"), COMMIT, set()).verdict == "BLOCK"
    odd = json.dumps({**_verdict("BLOCK"), "extra": 1})
    assert judge(_run(None, raw=odd, error="bad schema"), COMMIT, set()).verdict == "BLOCK"

    three = ["review_agent", "review_agent_b", "review_agent_c"]
    good = [_run(_verdict(), session=f"r{n}") for n in range(2)]
    unclear = _run(None, raw=json.dumps({**_verdict(), "extra": 1}), error="bad schema")
    assert _decide(three, *good, unclear, FAILED)[0].outcome == "review_invalid"

    stopped = json.dumps(_verdict("BLOCK"))
    for end, outcome in ((-20, "BLOCK"), (20, "review_invalid")):
        late = _run(None, raw=stopped[:end], code=1, error="killed")
        assert _decide(three, *good, late, FAILED)[0].outcome == outcome


def _blocks(commit: str | None) -> list[dict[str, Any]]:
    block = {**_verdict("BLOCK", COMMIT, "P0"), "candidate_commit": commit}
    if commit is None:
        del block["candidate_commit"]
    return [block, {**block, "findings": []}]


@pytest.mark.parametrize("commit", [COMMIT[:-1] + "2", COMMIT[:9]])
def test_a_block_that_mistypes_the_commit_is_not_overruled_by_a_later_pass(commit: str) -> None:
    for said in _blocks(commit):
        raw = json.dumps(said) + json.dumps(_verdict())
        assert judge(_run(_verdict(), raw=raw), COMMIT, set()).verdict != "PASS"


@pytest.mark.parametrize("commit", [None, "", " "])
def test_a_block_without_a_commit_counts_only_as_the_reviewers_own_answer(
    commit: str | None,
) -> None:
    for said in _blocks(commit):
        # A finished reviewer signed its answer, so this is a file or a diff that it read.
        event = json.dumps({"type": "tool_result", "content": json.dumps(said)})
        clean = _run(_verdict(), raw=event + json.dumps(_verdict()))
        assert judge(clean, COMMIT, set()).verdict == "PASS"
        assert judge(_run(said), COMMIT, set()).verdict == "BLOCK"
        broken = _run(None, raw=event, error="bad schema")
        assert judge(broken, COMMIT, set()).verdict == "BLOCK"
        crashed = _run(None, raw=event, code=1, error="reset")
        assert judge(crashed, COMMIT, set()).verdict == "BLOCK"


def test_a_pass_needs_its_own_known_session_and_the_validated_result() -> None:
    two = ["review_agent", "review_agent_b"]
    shared = _run(_verdict())
    assert _decide(two, shared, shared, shared)[0].outcome == "review_invalid"
    assert judge(_run(_verdict(), session=""), COMMIT, set()).verdict is None
    unrelated = _run({"note": "done"}, raw=json.dumps(_verdict()))
    assert judge(unrelated, COMMIT, set()).verdict is None


def test_verdicts_the_reviewer_merely_read_are_not_its_own() -> None:
    seen = [{"verdict": "guilty"}, _verdict("BLOCK", OTHER, "P0")]
    assert judge(_run(_verdict(), raw=json.dumps([*seen, _verdict()])), COMMIT, set()).verdict == (
        "PASS"
    )


def test_findings_about_another_commit_do_not_decide_this_one() -> None:
    stale = _run(_verdict("BLOCK", OTHER, "P0"))
    decision, asked = _decide(["review_agent"], stale, stale)
    assert (decision.outcome, len(asked)) == ("review_invalid", 2)


def test_more_than_one_verdict_is_unusable_not_unavailable() -> None:
    both = _run(_verdict(), raw=json.dumps(_verdict()) + json.dumps(_verdict("BLOCK")))
    opinion = judge(both, COMMIT, set())
    assert (opinion.verdict, opinion.genuine_unavailable) == (None, False)
    decision, _ = _decide(["review_agent"], both, _run(_verdict(), session="r2"))
    assert decision.outcome == "PASS"


def test_a_denied_tool_without_a_verdict_cannot_count_as_an_outage() -> None:
    denied = _run(
        code=1,
        error="no answer",
        diagnostics=[{"code": "tool_permission_denied", "source": "antigravity.tool", "count": 1}],
    )
    good = [_run(_verdict(), session=s) for s in ("review1", "review2")]
    result, asked = _decide(["one", "two", "three"], *good, denied, FAILED)
    assert result.outcome == "review_invalid" and asked == ["one", "two", "three", "three"]
    blocked = replace(denied, raw_text=json.dumps(_verdict("BLOCK", COMMIT, "P1")))
    assert _decide(["one"], blocked)[0].outcome == "BLOCK"


def test_one_reviewer_never_passes_by_being_unavailable() -> None:
    decision, asked = _decide(["review_agent"], FAILED, FAILED)
    assert (decision.outcome, len(asked)) == ("review_transport_blocked", 2)


def test_the_roster_size_alone_allows_one_of_three_to_be_missing() -> None:
    good = [_run(_verdict(), session=f"r{n}") for n in range(2)]
    three = ["review_agent", "review_agent_b", "review_agent_c"]
    decision, _ = _decide(three, *good, FAILED, FAILED)
    assert (decision.outcome, decision.degraded) == ("PASS", True)

    decision, _ = _decide(three[:2], good[0], FAILED, FAILED)
    assert decision.outcome == "review_transport_blocked"
    decision, _ = _decide(three, good[0], FAILED, FAILED, FAILED, FAILED)
    assert decision.outcome == "review_transport_blocked"
    odd = _run(_verdict("PASS", OTHER), session="r9")
    decision, _ = _decide(three, *good, odd, odd)
    assert decision.outcome == "review_invalid"
    decision, asked = _decide(three, good[0], _run(_verdict("BLOCK"), session="r8"))
    assert (decision.outcome, asked) == ("BLOCK", three[:2])


def _native_stream(text: str, **end: Any) -> str:
    events = documented_stream(structured=False)
    events[-1]["result"].update({"response": text, **end})
    return "\n".join(json.dumps(event) for event in events)


def test_terminal_text_counts_only_when_the_structured_field_alone_is_missing() -> None:
    text = json.dumps(_verdict())

    def opinion(raw: str, **facts: Any) -> str | None:
        facts = {"error": MISSING_STRUCTURED_OUTPUT, **facts}
        return judge(_run(None, raw=raw, **facts), COMMIT, set()).verdict

    assert opinion(_native_stream(text)) == "PASS"
    assert opinion(_native_stream(text), error="another problem") is None
    assert opinion(_native_stream(text), code=1) is None
    assert opinion(_native_stream(text, error="late failure")) is None
    assert opinion(_native_stream(text, conversation_id="someone-else")) is None
    assert opinion(_native_stream(text + text.replace("PASS", "BLOCK"))) is None
    assert opinion(_native_stream('{"verdict": "BLOCK", ' + text[1:])) is None
    assert opinion(_native_stream(text + json.dumps(_verdict("PASS", "b" * 40)))) is None
    assert opinion(text) is None

    # It finished, so an unsigned block that is not in its last answer is a file it read.
    first, step, end = _native_stream(text).split("\n")
    event = json.loads(step)
    event["step_update"]["output"] = json.dumps(_verdict("BLOCK", "", "P0"))
    read = "\n".join([first, json.dumps(event), end])
    assert opinion(read) == "PASS"
    assert opinion(read, code=1) == "BLOCK"
    assert opinion(_native_stream(json.dumps(_verdict("BLOCK", "")))) == "BLOCK"

    # When the final response has no verdict at all, an earlier unsigned P0 still blocks.
    for final in ("", "My verdict is above."):
        unanswered = "\n".join([first, json.dumps(event), _native_stream(final).split("\n")[-1]])
        assert opinion(unanswered) == "BLOCK"


def test_a_reviewer_is_told_what_does_not_exist_yet() -> None:
    prompt = review_prompt("Issue", "base", COMMIT, ["a.txt"], [], "make test")
    assert "pull request and tracker updates do not exist yet" in prompt


@pytest.mark.parametrize("repeated", ["findings", "severity", "candidate_commit", "verdict"])
def test_a_repeated_field_never_hides_a_serious_finding(repeated: str) -> None:
    text = json.dumps(_verdict("PASS", COMMIT, "P1"))
    later = {
        "findings": ('"why"}]}', '"why"}], "findings": []}'),
        "severity": ('"severity": "P1"', '"severity": "P1", "severity": "P3"'),
        "candidate_commit": ('"findings"', f'"candidate_commit": "{OTHER}", "findings"'),
        "verdict": ('"findings"', '"verdict": "PASS", "findings"'),
    }[repeated]
    raw = text.replace(*later)
    # The app keeps only the last value of each field when it parses its own answer.
    for quoted in (raw, json.dumps({"type": "message", "text": raw})):
        decision, asked = _decide(["review_agent"], _run(json.loads(raw), raw=quoted))
        assert (decision.outcome, len(asked)) == ("BLOCK", 1), quoted


def test_a_reviewer_knows_what_the_owner_decided() -> None:
    prompt = review_prompt("Issue\n\nOwner: keep the header", "base", COMMIT, [], [], "make test")
    assert "keep the header" in prompt and "owner" in prompt.split("<issue")[0]


def test_a_stopped_codex_reviewer_still_blocks_with_what_it_had_said(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A real process that reports a P1 on the exact commit and is then stopped."""
    item = {"type": "agent_message", "text": json.dumps(_verdict("BLOCK", COMMIT, "P1"))}
    said = [{"type": "thread.started", "thread_id": "t"}, {"type": "item.completed", "item": item}]
    lines = "\n".join(map(json.dumps, said))
    native, spoke = tmp_path / "codex", tmp_path / "spoke"
    native.write_text(
        f"#!{sys.executable}\nimport pathlib, time\nprint({lines!r}, flush=True)\n"
        f"pathlib.Path({str(spoke)!r}).touch()\ntime.sleep(30)\n",
        encoding="utf-8",
    )
    native.chmod(0o755)
    monkeypatch.setattr(codex, "_select_codex_bin", lambda: str(native))
    control = ManagedProcessControl()

    def stop_once_it_spoke() -> None:
        while not spoke.exists():
            time.sleep(0.05)
        control.stop()

    Thread(target=stop_once_it_spoke, daemon=True).start()
    result = codex.run_agent(tmp_path, "role", "prompt", REVIEW_SCHEMA, process_control=control)
    assert not result.ok and control.cancelled.is_set()
    assert judge(replace(result, exit_code=None), COMMIT, set()).verdict == "BLOCK"


@pytest.mark.parametrize("twice", ['"verdict": "BLOCK"', f'"candidate_commit": "{COMMIT}"'])
def test_one_repeated_field_is_enough_to_recognize_a_verdict(twice: str) -> None:
    findings = json.dumps(_verdict("BLOCK", COMMIT, "P0")["findings"])
    raw = f'{{{twice}, {twice}, "findings": {findings}}}'
    opinion = judge(_run(None, raw=raw, code=1, error="cut"), COMMIT, set())
    assert (opinion.verdict, opinion.findings[0]["severity"]) == ("BLOCK", "P0")


@pytest.mark.parametrize(
    "extra",
    [
        {"details": {"findings": [{"severity": "P0", "title": "Loses data"}]}},
        {"review": _verdict("BLOCK", COMMIT, "P0")},
        {"issues": [{"severity": "p1"}]},
        {"finding": {"severity": ["P2", "P0"]}},
    ],
)
def test_a_serious_finding_in_an_unexpected_place_still_blocks(extra: dict[str, Any]) -> None:
    assert judge(_run({**_verdict(), **extra}), COMMIT, set()).verdict == "BLOCK"


def test_a_quoted_finding_in_a_valid_pass_does_not_block() -> None:
    quoted = {**_verdict(), "summary": json.dumps({"severity": "P0", "title": "From a fixture"})}
    assert judge(_run(quoted), COMMIT, set()).verdict == "PASS"


def test_a_cut_off_finding_counts_after_a_draft_and_at_any_quoting() -> None:
    cut = f'{{"verdict": "PASS", "candidate_commit": "{COMMIT}", "findings": [{{"severity": "P1'
    for raw in (json.dumps(_verdict()) + "\n" + cut, json.dumps(json.dumps(cut))[:-3]):
        opinion = judge(AgentRunResult(None, error="stopped", raw_text=raw), COMMIT, set())
        assert opinion.verdict == "BLOCK"


def test_unreadable_output_does_not_hide_a_readable_answer() -> None:
    opinion = judge(_run(_verdict("BLOCK", COMMIT, "P0"), raw="{" * 100_002), COMMIT, set())
    assert opinion.verdict == "BLOCK"
