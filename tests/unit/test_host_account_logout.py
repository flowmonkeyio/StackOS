"""Saved login retirement with an isolated, restartable account registry."""

import json
from uuid import uuid4

import pytest

from stackos.host_mcp.accounts import (
    DesiredAccount,
    HostAccountError,
    HostAccounts,
    NativeAccountProfile,
    NativeIdentity,
)

HOST = "codex"
A = NativeIdentity(principal="one", workspace="alpha", email="shared@example.org")
B = A.model_copy(update={"workspace": "beta"})


class LocalLogins:
    def __init__(self):
        self.active = A
        self.saved = {}
        self.sign_outs = 0
        self.fail_cleanup = False

    def read_identity(self, profile):
        if profile.ref is None:
            return self.active or "needs_sign_in"
        return self.saved.get(profile.ref, "needs_sign_in")

    def capture(self, profile):
        self.saved[profile.ref] = self.active

    def start_login(self, profile):
        self.saved[profile.ref] = B

    def activate(self, profile, outgoing):
        assert (outgoing.expected_identity if outgoing else None) == self.active
        if outgoing:
            self.saved[outgoing.ref] = self.active
        self.active = self.saved[profile.ref]

    def sign_out(self, profile):
        profile.verify_sign_out(
            self.active or "needs_sign_in", credentials_present=self.active is not None
        )
        self.active = None
        self.sign_outs += 1

    def forget(self, profile):
        if self.fail_cleanup:
            raise RuntimeError("private native diagnostic")
        self.saved.pop(profile.ref, None)

    def discard_login(self, profile):
        self.forget(profile)
        return True


def enroll(store):
    ref = str(uuid4())
    store.add(HOST, ref)
    return ref, store.complete(HOST, ref).account_ref


@pytest.fixture
def accounts(tmp_path):
    native = LocalLogins()
    store = HostAccounts(tmp_path, {HOST: native})
    original = store.adopt(HOST).account_ref
    enrollment, added = enroll(store)
    return store, native, original, added, enrollment


def test_inactive_logout_preserves_matching_email_and_active_revision(accounts, tmp_path):
    store, native, original, added, enrollment = accounts
    desired = store.select(HOST, original, 0)
    pending = store.add(HOST, str(uuid4()))
    result = store.remove(HOST, added, desired.revision, expected_current=False)
    assert result.desired == desired
    assert result.pending_enrollment == pending
    assert [row.account_ref for row in result.accounts] == [original]
    assert native.sign_outs == 0 and native.active == A
    assert len(native.saved) == 2
    restarted = HostAccounts(tmp_path, {HOST: native})
    assert restarted.inventory().hosts[HOST] == result
    assert restarted.complete(HOST, enrollment).account_ref is None
    assert restarted.add(HOST, enrollment).status == "cancelled"
    assert restarted.complete(HOST, pending.enrollment_ref).account_ref != added


def test_current_logout_does_not_fall_back_to_previously_adopted_login(accounts, tmp_path):
    store, native, original, added, _ = accounts
    assert store.inventory().hosts[HOST].native_default_ref == original
    store.select(HOST, added, 0)
    result = store.remove(HOST, added, 1, expected_current=True, sign_out_native=True)
    assert result.desired == DesiredAccount(revision=2)
    assert result.native_default_ref is None
    assert list(native.saved.values()) == [A] and native.active is None
    restarted = HostAccounts(tmp_path, {HOST: native})
    with pytest.raises(HostAccountError, match="identity_unverified"):
        restarted.adopt(HOST)
    assert restarted.inventory().hosts[HOST] == result
    assert restarted.select(HOST, original, 2).revision == 3
    assert native.active == A


def test_last_implicit_account_can_be_removed_then_added_again(accounts):
    store, native, original, added, _ = accounts
    store.remove(HOST, added, 0, expected_current=False)
    result = store.remove(HOST, original, 0, expected_current=True, sign_out_native=True)
    assert not result.accounts and result.desired == DesiredAccount(revision=1)
    assert not native.saved and native.active is None
    _, new = enroll(store)
    assert new and new != added
    assert store.select(HOST, new, 1).revision == 2


@pytest.mark.parametrize("explicit", [False, True])
def test_remove_current_keeps_native_signin_and_never_auto_adds_it(accounts, tmp_path, explicit):
    store, native, original, added, _ = accounts
    revision = store.select(HOST, original, 0).revision if explicit else 0
    result = store.remove(HOST, original, revision, expected_current=True)
    assert native.active == A and native.sign_outs == 0
    assert list(native.saved.values()) == [B]
    assert result.desired == DesiredAccount(revision=revision + 1)
    assert [row.account_ref for row in result.accounts] == [added]
    assert result.native_default_ref is None
    restarted = HostAccounts(tmp_path, {HOST: native})
    native.active = A.model_copy(update={"email": "changed@example.org"})
    with pytest.raises(HostAccountError, match="native_account_removed"):
        restarted.adopt(HOST)
    assert restarted.inventory().hosts[HOST] == result
    assert restarted.select(HOST, added, revision + 1).account_ref == added
    assert native.active == B and list(native.saved.values()) == [B]
    assert len(restarted.inventory().hosts[HOST].accounts) == 1


def test_switch_failure_after_removing_current_restores_native_login(accounts, monkeypatch):
    store, native, original, added, _ = accounts
    before = store.remove(HOST, original, 0, expected_current=True)

    def fail_save(_state):
        raise OSError

    monkeypatch.setattr(store, "_save", fail_save)
    with pytest.raises(HostAccountError, match="account_store_unavailable"):
        store.select(HOST, added, 1)
    assert native.active == A and list(native.saved.values()) == [B]
    assert store.inventory().hosts[HOST] == before


def test_only_explicit_new_enrollment_restores_removed_account(accounts):
    store, native, original, added, _ = accounts
    store.select(HOST, added, 0)
    store.remove(HOST, added, 1, expected_current=True)
    store.remove(HOST, original, 2, expected_current=False)
    assert not store.inventory().hosts[HOST].accounts
    with pytest.raises(HostAccountError, match="native_account_removed"):
        store.adopt(HOST)
    _, restored = enroll(store)
    assert restored != added
    assert store.inventory().hosts[HOST].native_default_ref == restored
    assert store.adopt(HOST).account_ref == restored
    assert native.active == B and native.sign_outs == 0


def test_stale_confirmation_or_foreign_workspace_cannot_clear_logins(accounts):
    store, native, original, added, _ = accounts
    before = store.inventory()
    for ref, revision, scope in [(original, 0, False), (added, 0, True), (original, 1, True)]:
        with pytest.raises(HostAccountError, match="stale_selection"):
            store.remove(HOST, ref, revision, expected_current=scope)
    with pytest.raises(HostAccountError, match="stale_selection"):
        store.remove(HOST, added, 0, expected_current=False, sign_out_native=True)
    native.active = B
    with pytest.raises(HostAccountError, match="native_identity_changed"):
        store.remove(HOST, original, 0, expected_current=True, sign_out_native=True)
    assert native.sign_outs == 0 and len(native.saved) == 2
    assert store.inventory() == before


@pytest.mark.parametrize("failure", ["forget", "save"])
def test_retry_after_interrupted_cleanup_is_safe(accounts, tmp_path, failure, monkeypatch):
    store, native, original, _, _ = accounts
    if failure == "forget":
        native.fail_cleanup = True
        code = "logout_failed"
    else:

        def fail_save(_state):
            raise OSError("private file diagnostic")

        monkeypatch.setattr(store, "_save", fail_save)
        code = "account_store_unavailable"
    with pytest.raises(HostAccountError, match=code):
        store.remove(HOST, original, 0, expected_current=True, sign_out_native=True)
    assert native.active is None
    native.fail_cleanup = False
    restarted = HostAccounts(tmp_path, {HOST: native})
    assert len(restarted.inventory().hosts[HOST].accounts) == 2
    result = restarted.remove(HOST, original, 0, expected_current=True, sign_out_native=True)
    assert len(result.accounts) == 1 and list(native.saved.values()) == [B]


def test_superseded_enrollments_retire_without_replaying_them(accounts):
    store, native, _, added, first = accounts
    old = next(ref for ref, identity in native.saved.items() if identity == B)
    native.saved[old] = "expired"
    second, replacement = enroll(store)
    assert replacement == added
    store.remove(HOST, added, 0, expected_current=False)
    assert list(native.saved.values()) == [A]
    for ref in (first, second):
        assert store.complete(HOST, ref).status == "cancelled"


def test_reenrolling_a_stale_native_default_preserves_logout_scope(accounts):
    store, native, original, _, _ = accounts
    old = next(ref for ref, identity in native.saved.items() if identity == A)
    native.saved[old] = "expired"
    attempt = str(uuid4())
    store.add(HOST, attempt)
    pending = store._load().hosts[HOST].enrollments[attempt]
    native.saved[pending.profile_ref] = A
    assert store.complete(HOST, attempt).account_ref == original
    assert store.inventory().hosts[HOST].native_default_ref == original
    with pytest.raises(HostAccountError, match="stale_selection"):
        store.remove(HOST, original, 0, expected_current=False)
    store.remove(HOST, original, 0, expected_current=True, sign_out_native=True)
    assert native.active is None and list(native.saved.values()) == [B]


def test_shared_profile_ref_is_rejected_before_any_change(accounts, tmp_path):
    store, native, original, added, _ = accounts
    path = tmp_path / "host-accounts" / "accounts.json"
    state = json.loads(path.read_text())
    rows = state["hosts"][HOST]["accounts"]
    rows[original]["profile_ref"] = rows[added]["profile_ref"]
    path.write_text(json.dumps(state))
    with pytest.raises(HostAccountError, match="unsafe_profile"):
        store.remove(HOST, original, 0, expected_current=True, sign_out_native=True)
    assert native.sign_outs == 0 and len(native.saved) == 2


@pytest.mark.parametrize(
    "active,present,reason",
    [
        ("needs_sign_in", True, "native_identity_unverified"),
        ("conflicting_credentials", False, "native_identity_unverified"),
        ("expired", True, "native_identity_unverified"),
        (A, False, "native_credentials_unavailable"),
        (B, True, "native_identity_changed"),
    ],
)
def test_native_verification_requires_the_recorded_login(active, present, reason):
    with pytest.raises(HostAccountError, match=reason):
        NativeAccountProfile(None, None, A).verify_sign_out(active, credentials_present=present)
