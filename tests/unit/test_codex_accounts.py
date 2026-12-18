from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from threading import Event
from uuid import uuid4

import pytest

from stackos.host_mcp.accounts import (
    HostAccountError,
    HostAccounts,
    NativeAccountProfile,
    NativeIdentity,
)
from stackos.host_mcp.adapters import codex_accounts


@pytest.fixture
def homes(tmp_path):
    regular, isolated = tmp_path / "regular", tmp_path / "isolated"
    for home in (regular, isolated):
        home.mkdir(mode=0o700)
    for home, data in ((regular, b"original A"), (isolated, b"original B")):
        auth = home / "auth.json"
        auth.write_bytes(data)
        auth.chmod(0o600)
    return regular, isolated


def fixture_principal(home):
    data = (home / "auth.json").read_bytes()
    return (data.decode().split()[-1], "workspace")


@pytest.fixture
def registry(homes, tmp_path, monkeypatch):
    regular, _ = homes
    monkeypatch.setattr(
        codex_accounts, "subprocess_env_for_cli", lambda _: {"CODEX_HOME": str(regular)}
    )
    monkeypatch.setattr(
        codex_accounts, "_config", lambda *_a, **_kw: {"cli_auth_credentials_store": "file"}
    )

    def identity(_binary, env, **_kwargs):
        if not (codex_accounts._home(env) / "auth.json").exists():
            return "needs_sign_in"
        principal, workspace = fixture_principal(codex_accounts._home(env))
        return NativeIdentity(
            principal=principal, workspace=workspace, email=f"{principal}@example.invalid"
        )

    monkeypatch.setattr(codex_accounts, "native_identity", identity)
    adapter = codex_accounts.CodexAccounts(lambda: "codex")
    store = HostAccounts(tmp_path, {"codex": adapter})
    a = store.adopt("codex")

    def login(profile):
        auth = profile.directory / "auth.json"
        auth.write_bytes(b"original B")
        auth.chmod(0o600)

    monkeypatch.setattr(adapter, "start_login", login)
    enrollment = str(uuid4())
    store.add("codex", enrollment)
    b = store.complete("codex", enrollment)
    return store, a.account_ref, b.account_ref


def test_remove_current_keeps_native_login_until_switch(registry, homes):
    store, a, b = registry
    native = homes[0] / "auth.json"
    saved = store._account_profile(store._load().hosts["codex"].accounts[a]).directory
    native.write_bytes(b"refreshed A")

    store.remove("codex", a, 0, expected_current=True)
    host = store.inventory().hosts["codex"]
    assert [account.account_ref for account in host.accounts] == [b]
    assert native.read_bytes() == b"refreshed A"
    assert not (saved / "auth.json").exists()
    with pytest.raises(HostAccountError, match="native_account_removed"):
        store.adopt("codex")
    assert store.select("codex", b, host.desired.revision).account_ref == b
    assert native.read_bytes() == b"original B"
    assert not (saved / "auth.json").exists()


@pytest.mark.parametrize("active", [False, True])
def test_logout_clears_only_selected_local_credentials(registry, homes, active):
    store, a, b = registry
    home, _ = homes
    accounts = store._load().hosts["codex"].accounts
    selected, other = (a, b) if active else (b, a)
    saved = store._account_profile(accounts[selected])
    retained = store._account_profile(accounts[other]).directory / "auth.json"
    (home / "config.toml").write_text("preserve")
    (saved.directory / "history.jsonl").write_text("keep")

    store.remove("codex", selected, 0, expected_current=active, sign_out_native=active)
    assert not (saved.directory / "auth.json").exists()
    assert retained.read_bytes() == (b"original B" if active else b"original A")
    assert (home / "config.toml").read_text() == "preserve"
    assert (saved.directory / "history.jsonl").read_text() == "keep"
    if active:
        assert not (home / "auth.json").exists()
        store._adapter("codex").sign_out(saved)
    else:
        assert (home / "auth.json").read_bytes() == b"original A"
    store._adapter("codex").forget(saved)


@pytest.mark.parametrize("during_probe", [False, True])
def test_logout_rejects_foreign_or_changed_native_login(registry, homes, monkeypatch, during_probe):
    store, a, _ = registry
    native = homes[0] / "auth.json"
    saved = store._account_profile(store._load().hosts["codex"].accounts[a])
    if during_probe:
        identity = codex_accounts.native_identity

        def changed(*args, **kwargs):
            result = identity(*args, **kwargs)
            native.write_bytes(b"replacement B")
            return result

        monkeypatch.setattr(codex_accounts, "native_identity", changed)
    else:
        native.write_bytes(b"replacement B")
    error = "native_credentials_changed" if during_probe else "native_identity_changed"
    with pytest.raises(HostAccountError, match=error):
        store.remove("codex", a, 0, expected_current=True, sign_out_native=True)
    assert native.read_bytes() == b"replacement B"
    assert (saved.directory / "auth.json").read_bytes() == b"original A"


@pytest.mark.parametrize("alias", [True, False])
def test_logout_rejects_aliased_or_linked_saved_credential(registry, homes, monkeypatch, alias):
    store, a, _ = registry
    saved = store._account_profile(store._load().hosts["codex"].accounts[a])
    if alias:
        monkeypatch.setattr(
            codex_accounts, "subprocess_env_for_cli", lambda _: {"CODEX_HOME": str(saved.directory)}
        )
    else:
        auth = saved.directory / "auth.json"
        auth.unlink()
        auth.symlink_to(homes[1] / "auth.json")
    with pytest.raises(HostAccountError):
        store.remove("codex", a, 0, expected_current=True, sign_out_native=True)
    assert (homes[0] / "auth.json").read_bytes() == b"original A"
    assert (homes[1] / "auth.json").read_bytes() == b"original B"
    assert (saved.directory / "auth.json").exists()


@pytest.mark.parametrize("extra", [False, True])
def test_logout_requires_one_matching_codex_session(tmp_path, homes, monkeypatch, extra):
    regular = homes[0]
    monkeypatch.setattr(
        codex_accounts, "subprocess_env_for_cli", lambda _: {"CODEX_HOME": str(regular)}
    )
    monkeypatch.setattr(
        codex_accounts, "_config", lambda *_: {"cli_auth_credentials_store": "file"}
    )
    account = {
        "account": {"type": "chatgpt", "email": "a@example.invalid"},
        "userId": "A",
        "workspaceRouting": {"chatgptAccountId": "workspace"},
    }
    rows = [{"sessionId": "one", "userId": "A", "selectedWorkspaceAccountId": "workspace"}]
    if extra:
        rows.append({"sessionId": "two", "userId": "B", "selectedWorkspaceAccountId": "other"})
    sessions = {"activeSessionId": "one", "sessions": rows}
    monkeypatch.setattr(
        codex_accounts, "_rpc", lambda *a, **kw: [{}, {"result": account}, {"result": sessions}]
    )
    store = HostAccounts(tmp_path, {"codex": codex_accounts.CodexAccounts(lambda: "codex")})
    ref = store.adopt("codex").account_ref
    if extra:
        with pytest.raises(HostAccountError, match="native_identity_unverified"):
            store.remove("codex", ref, 0, expected_current=True, sign_out_native=True)
        assert (regular / "auth.json").read_bytes() == b"original A"
    else:
        store.remove("codex", ref, 0, expected_current=True, sign_out_native=True)
        assert not (regular / "auth.json").exists()


def test_select_persists_native_login_and_preserves_refreshed_accounts(registry, homes):
    store, a, b = registry
    home, _ = homes
    conversation = home / "sessions" / "C.jsonl"
    conversation.parent.mkdir()
    conversation.write_text("original conversation C")
    config = home / "config.toml"
    config.write_text('model = "operator-choice"')
    saved_a = store.resolve("codex").enrolled_directories
    assert any((path / "auth.json").read_bytes() == b"original A" for path in saved_a)
    (home / "auth.json").write_bytes(b"renewed A")
    assert store.select("codex", b, 0).revision == 1
    assert (home / "auth.json").read_bytes() == b"original B"
    (home / "auth.json").write_bytes(b"renewed B")
    assert store.select("codex", a, 1).revision == 2
    assert (home / "auth.json").read_bytes() == b"renewed A"
    assert store.select("codex", b, 2).revision == 3
    assert (home / "auth.json").read_bytes() == b"renewed B"
    assert conversation.read_text() == "original conversation C"
    assert config.read_text() == 'model = "operator-choice"'


def stale_saved_identity(monkeypatch, home, stale_bytes=b"original A"):
    read_identity = codex_accounts.native_identity

    def identity(binary, env, **kwargs):
        profile_home = codex_accounts._home(env)
        if profile_home != home and (profile_home / "auth.json").read_bytes() == stale_bytes:
            return "needs_sign_in"
        return read_identity(binary, env, **kwargs)

    monkeypatch.setattr(codex_accounts, "native_identity", identity)


def test_stale_saved_outgoing_uses_verified_live_registry_identity(registry, homes, monkeypatch):
    store, a, b = registry
    home, _ = homes
    (home / "auth.json").write_bytes(b"renewed A")
    stale_saved_identity(monkeypatch, home)
    original_a = store._account_profile(store._load().hosts["codex"].accounts[a])
    assert store._adapter("codex").read_identity(original_a) == "needs_sign_in"
    selected = store.select("codex", b, 0)
    assert selected.revision == 1 and selected.account_ref == b
    assert (original_a.directory / "auth.json").read_bytes() == b"renewed A"
    assert (home / "auth.json").read_bytes() == b"original B"
    store.select("codex", a, 1)
    assert (home / "auth.json").read_bytes() == b"renewed A"


@pytest.mark.parametrize("selected", [False, True])
def test_readopt_repairs_saved_profile_before_reporting_verified(
    registry, homes, monkeypatch, selected
):
    store, a, _ = registry
    home, _ = homes
    if selected:
        store.select("codex", a, 0)
    previous = store._load().hosts["codex"]
    (home / "auth.json").write_bytes(b"renewed A")
    stale_saved_identity(monkeypatch, home)
    adopted = store.adopt("codex")
    assert adopted.account_ref == a and adopted.identity_status == "verified"
    state = store._load().hosts["codex"]
    assert state.accounts[a].profile_ref != previous.accounts[a].profile_ref
    saved = store._account_profile(state.accounts[a])
    assert store._adapter("codex").read_identity(saved).principal_key == ("A", "workspace")
    assert (saved.directory / "auth.json").read_bytes() == b"renewed A"
    assert (home / "auth.json").read_bytes() == b"renewed A"
    assert state.desired.revision == previous.desired.revision + int(selected)
    assert state.desired.account_ref == previous.desired.account_ref


def test_reselect_stale_current_profile_recaptures_verified_live_login(
    registry, homes, monkeypatch
):
    store, a, b = registry
    home, _ = homes
    store.select("codex", a, 0)
    previous = store._load().hosts["codex"]
    (home / "auth.json").write_bytes(b"renewed A")
    stale_saved_identity(monkeypatch, home)
    reselected = store.select("codex", a, 1)
    assert reselected.account_ref == a and reselected.revision == 2
    current = store._load().hosts["codex"].accounts[a]
    assert current.profile_ref != previous.accounts[a].profile_ref
    assert (store._account_profile(current).directory / "auth.json").read_bytes() == b"renewed A"
    assert (home / "auth.json").read_bytes() == b"renewed A"
    store.select("codex", b, 2)
    store.select("codex", a, 3)
    assert (home / "auth.json").read_bytes() == b"renewed A"
    old_file = store._account_profile(previous.accounts[a]).directory / "auth.json"
    new_file = store._account_profile(current).directory / "auth.json"
    store.remove("codex", a, 4, expected_current=True, sign_out_native=True)
    assert not old_file.exists() and not new_file.exists()


@pytest.mark.parametrize("action", ["adopt", "select"])
@pytest.mark.parametrize("after_replace", [False, True])
def test_stale_recovery_save_failure_preserves_binding_and_retry(
    registry, homes, monkeypatch, action, after_replace
):
    store, a, b = registry
    home, _ = homes
    store.select("codex", a, 0)
    previous = store._load()
    old_profile = store._account_profile(previous.hosts["codex"].accounts[a])
    (home / "auth.json").write_bytes(b"renewed A")
    stale_saved_identity(monkeypatch, home)
    real_save = store._save
    failed = False

    def fail_once(state):
        nonlocal failed
        if not failed:
            failed = True
            if after_replace:
                real_save(state)
            raise OSError("disposable recovery store failure")
        real_save(state)

    monkeypatch.setattr(store, "_save", fail_once)
    with pytest.raises(HostAccountError, match="account_store_unavailable"):
        if action == "adopt":
            store.adopt("codex")
        else:
            store.select("codex", a, 1)
    assert store._load() == previous
    assert (home / "auth.json").read_bytes() == b"renewed A"
    if action == "select":
        # Activation renewed the old outgoing profile before metadata rollback.
        assert (old_profile.directory / "auth.json").read_bytes() == b"renewed A"
        assert store._adapter("codex").read_identity(old_profile).principal == "A"
        revision = store.select("codex", a, 1).revision
    else:
        assert (old_profile.directory / "auth.json").read_bytes() == b"original A"
        store.adopt("codex")
        revision = store._load().hosts["codex"].desired.revision
        assert revision == 2
    store.select("codex", b, revision)
    store.select("codex", a, revision + 1)
    assert (home / "auth.json").read_bytes() == b"renewed A"


def test_readopt_postrename_failure_never_deletes_referenced_stage(registry, homes, monkeypatch):
    store, a, _ = registry
    home, _ = homes
    store.select("codex", a, 0)
    old_ref = store._load().hosts["codex"].accounts[a].profile_ref
    (home / "auth.json").write_bytes(b"renewed A")
    stale_saved_identity(monkeypatch, home)
    real_save = store._save
    first = True

    def fail_save_and_restore(state):
        nonlocal first
        if first:
            first = False
            real_save(state)
        raise OSError("disposable persistent store failure")

    monkeypatch.setattr(store, "_save", fail_save_and_restore)
    with pytest.raises(HostAccountError, match="account_store_unavailable"):
        store.adopt("codex")
    current = store._load().hosts["codex"]
    assert current.accounts[a].profile_ref != old_ref
    assert current.desired.account_ref == a and current.desired.revision == 2
    saved = store._account_profile(current.accounts[a])
    assert store._adapter("codex").read_identity(saved).principal == "A"
    assert (saved.directory / "auth.json").read_bytes() == b"renewed A"
    assert (home / "auth.json").read_bytes() == b"renewed A"
    monkeypatch.setattr(store, "_save", real_save)
    assert store.adopt("codex").account_ref == a
    assert store._load().hosts["codex"].desired.revision == 2


@pytest.mark.parametrize("action", ["adopt", "select"])
@pytest.mark.parametrize(
    ("failure", "code"),
    [
        ("capture", "activation_failed"),
        ("unverified", "identity_unverified"),
        ("foreign", "native_identity_changed"),
    ],
)
def test_failed_staged_recovery_keeps_previous_metadata_and_credentials(
    registry, homes, monkeypatch, action, failure, code
):
    store, a, _ = registry
    home, _ = homes
    store.select("codex", a, 0)
    previous = store._load()
    old = store._account_profile(previous.hosts["codex"].accounts[a])
    (home / "auth.json").write_bytes(b"renewed A")
    stale_saved_identity(monkeypatch, home)
    adapter = store._adapter("codex")
    capture = adapter.capture

    def broken_capture(profile):
        if failure == "capture":
            raise RuntimeError("private fixture diagnostic must not escape")
        capture(profile)
        (profile.directory / "auth.json").write_bytes(
            b"original A" if failure == "unverified" else b"foreign C"
        )

    monkeypatch.setattr(adapter, "capture", broken_capture)
    with pytest.raises(HostAccountError) as error:
        if action == "adopt":
            store.adopt("codex")
        else:
            store.select("codex", a, 1)
    assert error.value.code == code
    assert "private fixture diagnostic" not in str(error.value)
    assert store._load() == previous
    assert (old.directory / "auth.json").read_bytes() == b"original A"
    assert (home / "auth.json").read_bytes() == b"renewed A"


@pytest.mark.parametrize("target_current", [False, True])
@pytest.mark.parametrize("changed_field", ["principal", "workspace"])
def test_stale_outgoing_rejects_foreign_live_identity_without_capture(
    registry, homes, monkeypatch, target_current, changed_field
):
    store, a, b = registry
    home, _ = homes
    store.select("codex", a, 0)
    previous = store._load()
    old = store._account_profile(previous.hosts["codex"].accounts[a])
    (home / "auth.json").write_bytes(b"renewed A")
    stale_saved_identity(monkeypatch, home)
    read_identity = codex_accounts.native_identity

    def foreign_live(binary, env, **kwargs):
        identity = read_identity(binary, env, **kwargs)
        if codex_accounts._home(env) == home:
            return identity.model_copy(update={changed_field: "foreign"})
        return identity

    monkeypatch.setattr(codex_accounts, "native_identity", foreign_live)
    with pytest.raises(HostAccountError, match="native_identity_changed"):
        store.select("codex", a if target_current else b, 1)
    assert store._load() == previous
    assert (old.directory / "auth.json").read_bytes() == b"original A"
    assert (home / "auth.json").read_bytes() == b"renewed A"


def test_stale_other_target_is_not_replaced_with_current_live_login(registry, homes, monkeypatch):
    store, _, b = registry
    home, _ = homes
    stale_saved_identity(monkeypatch, home, b"original B")
    previous = store._load().hosts["codex"]
    adapter = store._adapter("codex")
    monkeypatch.setattr(adapter, "capture", lambda _: pytest.fail("must not capture other target"))
    with pytest.raises(HostAccountError, match="identity_unverified"):
        store.select("codex", b, 0)
    current = store._load().hosts["codex"]
    assert current.desired == previous.desired
    assert current.accounts[b].profile_ref == previous.accounts[b].profile_ref
    assert (home / "auth.json").read_bytes() == b"original A"


def test_target_identity_change_after_refresh_is_rejected(registry, homes, monkeypatch):
    store, a, b = registry
    home, _ = homes
    previous = store._load()
    target = store._account_profile(previous.hosts["codex"].accounts[b])
    outgoing = store._account_profile(previous.hosts["codex"].accounts[a])
    read_identity = codex_accounts.native_identity
    reads = 0

    def changed_target(binary, env, **kwargs):
        nonlocal reads
        identity = read_identity(binary, env, **kwargs)
        if codex_accounts._home(env) == target.directory:
            reads += 1
            if reads == 2:
                return identity.model_copy(update={"workspace": "foreign"})
        return identity

    monkeypatch.setattr(codex_accounts, "native_identity", changed_target)
    with pytest.raises(HostAccountError, match="selected_identity_changed"):
        store.select("codex", b, 0)
    assert store._load() == previous
    assert (home / "auth.json").read_bytes() == b"original A"
    assert (outgoing.directory / "auth.json").read_bytes() == b"original A"


def test_live_change_during_identity_probe_is_rejected_before_outgoing_write(
    registry, homes, monkeypatch
):
    store, a, b = registry
    home, _ = homes
    previous = store._load()
    outgoing = store._account_profile(previous.hosts["codex"].accounts[a])
    read_identity = codex_accounts.native_identity

    def changed_live(binary, env, **kwargs):
        identity = read_identity(binary, env, **kwargs)
        if codex_accounts._home(env) == home:
            (home / "auth.json").write_bytes(b"foreign C")
        return identity

    monkeypatch.setattr(codex_accounts, "native_identity", changed_live)
    with pytest.raises(HostAccountError, match="native_credentials_changed"):
        store.select("codex", b, 0)
    assert store._load() == previous
    assert (outgoing.directory / "auth.json").read_bytes() == b"original A"
    assert (home / "auth.json").read_bytes() == b"foreign C"


def test_direct_adapter_without_registry_anchor_still_requires_saved_outgoing_identity(
    registry, homes, monkeypatch
):
    store, a, b = registry
    home, _ = homes
    state = store._load().hosts["codex"]
    saved_a = store._account_profile(state.accounts[a])
    saved_b = store._account_profile(state.accounts[b])
    (home / "auth.json").write_bytes(b"renewed A")
    stale_saved_identity(monkeypatch, home)
    with pytest.raises(HostAccountError, match="native_identity_changed"):
        store._adapter("codex").activate(
            NativeAccountProfile(saved_b.ref, saved_b.directory),
            NativeAccountProfile(saved_a.ref, saved_a.directory),
        )
    assert (home / "auth.json").read_bytes() == b"renewed A"
    assert (saved_a.directory / "auth.json").read_bytes() == b"original A"
    assert "expected_identity" not in repr(saved_a)


def test_selection_reuses_mode_check_but_rechecks_each_native_identity(
    registry, homes, monkeypatch
):
    store, _, b = registry
    regular, _ = homes
    config_reads = []
    identity_reads = []
    read_identity = codex_accounts.native_identity

    def config(_binary, env, **_kwargs):
        config_reads.append(codex_accounts._home(env))
        return {"cli_auth_credentials_store": "file"}

    def identity(binary, env, **kwargs):
        identity_reads.append((codex_accounts._home(env), kwargs.get("overrides", ())))
        return read_identity(binary, env, **kwargs)

    monkeypatch.setattr(codex_accounts, "_config", config)
    monkeypatch.setattr(codex_accounts, "native_identity", identity)
    store.select("codex", b, 0)

    # Verification and activation each read config once. Target and live
    # identities stay fresh; outgoing ownership comes from the saved registry.
    assert config_reads == [regular, regular]
    assert len(identity_reads) == 3
    assert identity_reads[0][0] == identity_reads[1][0]
    assert len({home for home, _ in identity_reads}) == 2
    assert identity_reads[-1] == (regular, ())
    assert all(
        overrides == ("-c", 'cli_auth_credentials_store="file"')
        for _, overrides in identity_reads[:-1]
    )
    assert (regular / "auth.json").read_bytes() == b"original B"


def test_failed_native_swap_retains_usable_login_and_selection(registry, homes, monkeypatch):
    store, a, b = registry
    home, _ = homes
    store.select("codex", a, 0)
    real_replace = Path.replace

    def fail_swap(source, destination):
        if destination == home / "auth.json":
            raise OSError("disposable native store refused replacement")
        return real_replace(source, destination)

    monkeypatch.setattr(Path, "replace", fail_swap)
    with pytest.raises(HostAccountError, match="activation_failed"):
        store.select("codex", b, 1)
    assert (home / "auth.json").read_bytes() == b"original A"
    assert store.resolve("codex").desired.account_ref == a
    assert store.resolve("codex").desired.revision == 1


def test_foreign_native_login_is_not_saved_as_outgoing_account(registry, homes):
    store, a, b = registry
    home, _ = homes
    store.select("codex", a, 0)
    saved_a = store.resolve("codex").profile.directory / "auth.json"
    (home / "auth.json").write_bytes(b"external C")
    with pytest.raises(HostAccountError, match="native_identity_changed"):
        store.select("codex", b, 1)
    assert saved_a.read_bytes() == b"original A"
    assert (home / "auth.json").read_bytes() == b"external C"
    assert store.resolve("codex").desired.account_ref == a


@pytest.mark.parametrize("after_replace", [False, True])
def test_failed_selection_save_restores_native_login_and_can_retry(
    registry, homes, monkeypatch, after_replace
):
    store, a, b = registry
    home, _ = homes
    store.select("codex", a, 0)
    (home / "auth.json").write_bytes(b"renewed A")
    real_save = store._save
    failed = False

    def fail_once(state):
        nonlocal failed
        if not failed:
            failed = True
            if after_replace:
                real_save(state)
            raise OSError("disposable selection store failure")
        real_save(state)

    monkeypatch.setattr(store, "_save", fail_once)
    with pytest.raises(HostAccountError, match="account_store_unavailable"):
        store.select("codex", b, 1)
    assert (home / "auth.json").read_bytes() == b"renewed A"
    assert store.resolve("codex").desired.account_ref == a
    assert store.resolve("codex").desired.revision == 1
    assert store.select("codex", b, 1).revision == 2
    assert (home / "auth.json").read_bytes() == b"original B"
    store.select("codex", a, 2)
    assert (home / "auth.json").read_bytes() == b"renewed A"


@pytest.mark.parametrize("fail_save", [False, True])
def test_first_enrolled_account_can_be_selected_and_failure_restores_signed_out_state(
    registry, homes, tmp_path, monkeypatch, fail_save
):
    existing, _, _ = registry
    home, _ = homes
    (home / "auth.json").unlink()
    data_dir = tmp_path / "first-login-store"
    data_dir.mkdir()
    store = HostAccounts(data_dir, {"codex": existing._adapter("codex")})
    enrollment = str(uuid4())
    store.add("codex", enrollment)
    account = store.complete("codex", enrollment).account_ref
    real_save = store._save
    if fail_save:

        def reject_save(_state):
            raise OSError("disposable first selection failure")

        monkeypatch.setattr(store, "_save", reject_save)
        with pytest.raises(HostAccountError, match="account_store_unavailable"):
            store.select("codex", account, 0)
        assert not (home / "auth.json").exists()
        assert store.resolve("codex").desired.account_ref is None
        monkeypatch.setattr(store, "_save", real_save)
    assert store.select("codex", account, 0).revision == 1
    assert (home / "auth.json").read_bytes() == b"original B"


@pytest.mark.parametrize("mode", ["keyring", "auto", "ephemeral"])
def test_unsupported_mode_keeps_native_store(registry, homes, monkeypatch, mode):
    store, _, b = registry
    home, _ = homes
    monkeypatch.setattr(
        codex_accounts, "_config", lambda *_a, **_kw: {"cli_auth_credentials_store": mode}
    )
    with pytest.raises(HostAccountError):
        store.select("codex", b, 0)
    assert (home / "auth.json").read_bytes() == b"original A"


def test_native_identity_requires_native_workspace_and_uses_email_for_display():
    response = {
        "account": {"type": "chatgpt", "email": "same@example.invalid"},
        "userId": "native-user",
    }
    assert codex_accounts._identity(response, {}) == "unavailable"
    selection = {
        "activeSessionId": "chosen",
        "sessions": [
            {
                "sessionId": "chosen",
                "selectedWorkspaceAccountId": "workspace",
                "userId": "native-user",
            },
        ],
    }
    identity = codex_accounts._identity(response, selection)
    assert identity.principal_key == ("native-user", "workspace")
    assert identity.email == "same@example.invalid"


def test_enrollment_starts_native_first_party_signin_in_isolated_home(homes, monkeypatch):
    regular, isolated = homes
    observed = {}
    completed = Event()

    class Session:
        def call(self, method, params):
            observed["call"] = (method, params)
            return {"authUrl": "https://auth.openai.com/authorize", "loginId": "native-login"}

        def wait_for_login(self, login_id, *, timeout):
            observed["login"] = login_id
            return True

    @contextmanager
    def backend(_binary, cwd, env, _control, *, overrides, pass_fds):
        assert len(pass_fds) == 1
        observed["home"] = env["CODEX_HOME"]
        observed["cwd"] = cwd
        observed["mode"] = overrides
        try:
            yield Session()
        finally:
            completed.set()

    monkeypatch.setattr(codex_accounts, "open_app_server", backend)
    monkeypatch.setattr(
        codex_accounts,
        "subprocess_env_for_cli",
        lambda _: {"CODEX_HOME": str(regular)},
    )
    monkeypatch.setattr(
        codex_accounts, "_config", lambda *_a, **_kw: {"cli_auth_credentials_store": "file"}
    )
    opened = []
    monkeypatch.setattr(codex_accounts.webbrowser, "open", lambda url: not opened.append(url))
    adapter = codex_accounts.CodexAccounts(lambda: "codex")
    adapter.start_login(NativeAccountProfile("fixture", isolated))
    assert completed.wait(3)
    assert opened == ["https://auth.openai.com/authorize"]
    assert observed == {
        "home": str(isolated),
        "cwd": isolated,
        "mode": ("-c", 'cli_auth_credentials_store="file"'),
        "call": ("account/login/start", {"type": "chatgpt"}),
        "login": "native-login",
    }
    assert (regular / "auth.json").read_bytes() == b"original A"


def test_login_thread_failure_is_cleanable_by_a_new_adapter(homes, monkeypatch):
    regular, isolated = homes
    monkeypatch.setattr(
        codex_accounts, "subprocess_env_for_cli", lambda _: {"CODEX_HOME": str(regular)}
    )
    monkeypatch.setattr(
        codex_accounts, "_config", lambda *_a, **_kw: {"cli_auth_credentials_store": "file"}
    )

    def interrupt_worker(_thread):
        raise OSError("fixture interrupts before native launch")

    monkeypatch.setattr(codex_accounts.Thread, "start", interrupt_worker)
    adapter = codex_accounts.CodexAccounts(lambda: "codex")
    profile = NativeAccountProfile("fixture", isolated)
    with pytest.raises(OSError, match="interrupts before native launch"):
        adapter.start_login(profile)
    recovered = codex_accounts.CodexAccounts(lambda: "codex")
    assert recovered.discard_login(profile)
    assert not (isolated / ".stackos-native-login").exists()
    assert (regular / "auth.json").read_bytes() == b"original A"
