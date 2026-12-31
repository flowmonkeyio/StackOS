"""Which comments may resume a parked issue, and which run may use them up."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest

from stackos.headless.lease import SliceLease, SliceLeaseError, SliceLeases
from stackos.headless.tracker import COMMENT_PREFIX, Comment, Issue, ReplyCursor

ISSUE = Issue("i-1", "ZED-1", "Title", "Body", "In Progress", "", ())
CARD = Comment("c-0", f"{COMMENT_PREFIX}Decision Card", "robot", "2030-01-01T10:00:00Z")


def _comment(ref: str, author: str, minute: int, body: str = "Use the second option") -> Comment:
    return Comment(ref, body, author, f"2030-01-01T10:{minute:02}:00+00:00")


@pytest.fixture
def lease(tmp_path: Path) -> SliceLease:
    return SliceLeases(tmp_path).acquire(tmp_path, "ZED-1", 7)


@pytest.fixture
def cursor(tmp_path: Path, lease: SliceLease) -> ReplyCursor:
    cursor = ReplyCursor(tmp_path, 7)
    cursor.park(lease, ISSUE, CARD, reason="A question")
    return cursor


def _unread(cursor: ReplyCursor, *comments: Comment, owners: tuple[str, ...]) -> list[str]:
    rows = cursor.rows()
    return [c.ref for c in cursor.unread(rows["i-1"], [CARD, *comments], set(owners))]


def test_one_shared_account_cannot_answer_itself(cursor: ReplyCursor) -> None:
    own = [
        _comment("c-1", "robot", 1, f"{COMMENT_PREFIX}Decision Card\n\nAgain"),
        _comment("c-2", "robot", 2, f"\n  {COMMENT_PREFIX}Delivery Note"),
        _comment("c-3", "robot", 3, "   "),
    ]
    assert _unread(cursor, *own, owners=("robot",)) == []
    typed = _comment("c-4", "robot", 4)
    assert _unread(cursor, *own, typed, owners=("robot",)) == ["c-4"]
    assert _unread(cursor, *own, typed, owners=("person",)) == []
    assert _unread(cursor, *own, typed, owners=()) == []


def test_only_answers_after_the_card_count_in_the_order_given(cursor: ReplyCursor) -> None:
    late, early = _comment("c-2", "person", 9), _comment("c-1", "person", 3)
    before = Comment("c-x", "Old remark", "person", "2030-01-01T09:59:59Z")
    undated = Comment("c-y", "No date", "person", "")
    assert _unread(cursor, late, before, undated, early, owners=("person",)) == ["c-1", "c-2"]


def test_a_claim_belongs_to_one_lease_and_is_used_up_once(
    cursor: ReplyCursor, lease: SliceLease, tmp_path: Path
) -> None:
    reply = _comment("c-1", "person", 1)
    cursor.claim(lease, ISSUE)
    assert cursor.rows()["i-1"]["running"] == lease.lease_id
    assert _unread(cursor, reply, owners=("person",)) == ["c-1"], "a claim uses nothing up"

    other_scope = tmp_path / "other"
    other_scope.mkdir()
    other = SliceLeases(tmp_path).acquire(other_scope, "ZED-1", 7)
    cursor.release(other, ISSUE)
    with pytest.raises(SliceLeaseError, match="not claimed"):
        cursor.complete(other, ISSUE, [reply])
    assert cursor.rows()["i-1"]["running"] == lease.lease_id

    cursor.release(lease, ISSUE)
    assert _unread(cursor, reply, owners=("person",)) == ["c-1"]
    cursor.claim(lease, ISSUE)
    cursor.complete(lease, ISSUE, [reply])
    row = cursor.rows()["i-1"]
    assert (row["parked"], row["running"]) == (False, lease.lease_id)
    assert row["consumed_comment_ids"] == ["c-1"]

    cursor.park(lease, ISSUE, CARD, reason="Another question")
    assert _unread(cursor, reply, owners=("person",)) == []
    assert _unread(cursor, reply, _comment("c-2", "person", 2), owners=("person",)) == ["c-2"]


def test_a_released_lease_cannot_touch_the_record(cursor: ReplyCursor, lease: SliceLease) -> None:
    lease.release()
    with pytest.raises(SliceLeaseError):
        cursor.claim(lease, ISSUE)
    assert cursor.rows()["i-1"]["running"] is None


def test_records_are_private_and_never_follow_a_link(cursor: ReplyCursor, tmp_path: Path) -> None:
    path = tmp_path / "headless" / "owner_replies.7.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    moved = path.rename(tmp_path / "moved.json")
    path.symlink_to(moved)
    with pytest.raises(SliceLeaseError):
        cursor.rows()
