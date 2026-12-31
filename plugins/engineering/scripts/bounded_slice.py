"""Host-side Git and proof checks for the bounded-slice workflow.

Run from the bound workspace. The agent owns the workflow and external tools.
This helper has no provider or model clients and cannot publish a candidate.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import yaml


def command_env() -> dict[str, str]:
    env = {**os.environ, "CI": "true", "GIT_TERMINAL_PROMPT": "0"}
    for key in (
        "LINEAR_API_KEY",
        "GH_REPO",
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "GH_ENTERPRISE_TOKEN",
        "GITHUB_ENTERPRISE_TOKEN",
        "STACKOS_TOKEN",
        "STACKOS_API_TOKEN",
        "STACKOS_AUTH_TOKEN",
        "STACKOS_BOOTSTRAP_TOKEN",
        "GEMINI_GH_TOKEN_FILE",
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
    ):
        env.pop(key, None)
    return env


class _RepoLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        mapping = super().construct_mapping(node, deep=deep)
        if len(mapping) != len(node.value):
            raise ValueError("Duplicate repository configuration key")
        return mapping


_OPTIONAL_REPO_KEYS = frozenset(
    {
        "path",
        "baseBranch",
        "base_branch",
        "gateCommand",
        "gate_command",
        "allowedWriteGlobs",
        "allowed_write_globs",
        "maxFiles",
        "max_files",
        "projectId",
        "project_id",
    }
)


def _normalize_repo_command(raw: Any) -> tuple[str, ...] | None:
    if raw is None:
        return None
    if isinstance(raw, str) and raw.strip():
        import shlex

        parts = tuple(shlex.split(raw.strip()))
        return parts or None
    if isinstance(raw, list) and raw and all(isinstance(x, str) and x.strip() for x in raw):
        return tuple(x.strip() for x in raw)
    raise ValueError("gateCommand must be a non-empty string or string list")


def _normalize_repo_globs(raw: Any) -> tuple[str, ...] | None:
    if raw is None:
        return None
    if isinstance(raw, list) and all(isinstance(x, str) and x.strip() for x in raw):
        return tuple(x.strip() for x in raw)
    raise ValueError("allowedWriteGlobs must be a list of glob strings")


def _parse_repo_entry(value: Any) -> dict[str, Any]:
    if isinstance(value, str) and value.strip():
        return {
            "raw_path": value,
            "base_branch": None,
            "gate_command": None,
            "allowed_write_globs": None,
            "max_files": None,
            "project_id": None,
        }
    if isinstance(value, dict):
        unknown = set(value) - _OPTIONAL_REPO_KEYS
        if unknown:
            raise ValueError(f"Unsupported repository configuration keys: {sorted(unknown)}")
        raw_path = value.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ValueError("Expected repository names and paths")
        raw_branch = value.get("baseBranch", value.get("base_branch"))
        base_branch: str | None = None
        if raw_branch is not None:
            if not isinstance(raw_branch, str) or not raw_branch.strip():
                raise ValueError("baseBranch must be a non-empty string")
            base_branch = raw_branch.strip()
        gate_command = _normalize_repo_command(value.get("gateCommand", value.get("gate_command")))
        allowed_globs = _normalize_repo_globs(
            value.get("allowedWriteGlobs", value.get("allowed_write_globs"))
        )
        raw_max = value.get("maxFiles", value.get("max_files"))
        max_files: int | None = None
        if raw_max is not None:
            if type(raw_max) is not int or raw_max < 1:
                raise ValueError("maxFiles must be a positive integer")
            max_files = raw_max
        raw_pid = value.get("projectId", value.get("project_id"))
        project_id: int | None = None
        if raw_pid is not None:
            if type(raw_pid) is not int or raw_pid < 1:
                raise ValueError("projectId must be a positive integer")
            project_id = raw_pid
        return {
            "raw_path": raw_path,
            "base_branch": base_branch,
            "gate_command": gate_command,
            "allowed_write_globs": allowed_globs,
            "max_files": max_files,
            "project_id": project_id,
        }
    raise ValueError("Expected repository names and paths")


def repos_config_absent(*, cwd: Path | None = None, home: Path | None = None) -> bool:
    """Return True when no repos.yaml was named or exists in a trusted location."""
    return os.getenv("STACKOS_REPOS_FILE") is None and not any(
        os.path.lexists(path)
        for path in (
            (home if home is not None else Path.home()) / ".config/stackos/repos.yaml",
            (cwd if cwd is not None else Path.cwd()) / "repos.yaml",
        )
    )


def resolve_repos_config_path(*, cwd: Path | None = None, home: Path | None = None) -> Path:
    """Resolve the single trusted repos.yaml path."""
    override = os.getenv("STACKOS_REPOS_FILE")
    resolved_home = home if home is not None else Path.home()
    resolved_cwd = cwd if cwd is not None else Path.cwd()
    config = resolved_home / ".config/stackos/repos.yaml"
    if override is not None:
        config = Path(override).expanduser()
        if not config.is_file():
            raise ValueError("Missing local configuration")
        return config
    if config.exists():
        if not config.is_file():
            raise ValueError("Missing local configuration")
        return config
    config = resolved_cwd / "repos.yaml"
    if config.is_symlink() or not config.is_file():
        raise ValueError("Missing local configuration")
    if any((parent / ".git").exists() for parent in config.parents):
        tracked = subprocess.run(
            ["git", "ls-files", "--", "repos.yaml"],
            cwd=resolved_cwd,
            env=command_env(),
            capture_output=True,
            check=True,
            timeout=10,
        )
        if tracked.stdout:
            raise ValueError("Tracked repository configuration")
    return config


def load_repo_specs(
    *, cwd: Path | None = None, home: Path | None = None
) -> tuple[Path, dict[str, dict[str, Any]]]:
    """Read one trusted repos.yaml and validate optional repository metadata."""
    config = resolve_repos_config_path(cwd=cwd, home=home)
    settings = yaml.load(config.read_text(encoding="utf-8"), Loader=_RepoLoader)
    if not isinstance(settings, dict):
        raise ValueError("Expected a repository mapping")
    repos = settings.get("repos", settings)
    if not isinstance(repos, dict) or not repos:
        raise ValueError("Expected a nonempty repository mapping")
    specs: dict[str, dict[str, Any]] = {}
    for name, value in repos.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Expected repository names and paths")
        parsed = _parse_repo_entry(value)
        candidate = config.parent / Path(parsed["raw_path"]).expanduser()
        specs[name] = {
            **parsed,
            "path": candidate,
        }
    return config, specs


def load_repos() -> dict[str, Path]:
    """Read one trusted file, resolving relative paths beside that file."""
    _, specs = load_repo_specs()
    return {name: spec["path"] for name, spec in specs.items()}


def resolve_repo(repos: dict[str, Path], issue: dict[str, Any]) -> Path:
    description = issue.get("description") or ""
    declarations = re.findall(
        r"(?im)^[ \t]*(?:[-*][ \t]+)?\**repo(?:sitory)?\**[ \t]*:(.*)$", description
    )
    if declarations:
        explicit = {value.strip(" \t\r*`").casefold() for value in declarations}
        if len(explicit) != 1:
            raise ValueError("Multiple repositories requested")
        name = explicit.pop()
    else:
        # Linear URLs contain the workspace slug. Prose and links cannot select
        # a checkout, and a team can own several different projects.
        owner = (
            issue.get("team")
            if "project" in issue and issue["project"] is None
            else issue.get("project")
        )
        if not isinstance(owner, dict) or not isinstance(owner.get("name"), str):
            raise ValueError("Specify one registered repository or fetch complete issue ownership")
        name = owner["name"].strip().casefold()
    matches = [k for k in repos if k.casefold() == name]
    if len(matches) != 1:
        raise ValueError("Specify one registered repository")
    path = repos[matches[0]].resolve(strict=True)
    if not (path / ".git").exists():
        raise ValueError("Expected the root of a local Git checkout")
    return path


_PR = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/[1-9][0-9]*")


def summary(url: str | None, *, verified: bool = False) -> str:
    if verified:
        if url:
            raise ValueError("Verified unchanged checkout has no pull request")
        return (
            "The unchanged checkout passed checks and independent review.\n"
            "Ready for owner sign-off."
        )
    if not url:
        return "The change needs owner attention.\nCheck the build and review evidence."
    if not _PR.fullmatch(url):
        raise ValueError("Invalid pull request link")
    return f"The change passed checks and independent review.\nThe pull request is open.\n{url}"


def git(root: Path, logs: Path, *args: str) -> str:
    with (logs / "git.log").open("ab") as log:
        log.write((json.dumps(args) + "\n").encode())
        log.flush()
        result = subprocess.run(
            ["git", *args],
            cwd=root,
            env=command_env(),
            stdout=subprocess.PIPE,
            stderr=log,
            timeout=120,
        )
        log.write(result.stdout)
        result.check_returncode()
    return result.stdout.decode(errors="replace").rstrip("\n")


def prepare(
    logs: Path, repos: dict[str, Path], issue: dict[str, Any], base: str, run_plan_id: int
) -> Path:
    repo = resolve_repo(repos, issue)
    tree = repo / ".worktrees" / logs.name
    if tree.exists() or tree.is_symlink() or tree.parent.is_symlink():
        raise ValueError("Existing worktree")
    if issue["identifier"].upper() != logs.name or base.startswith("-"):
        raise ValueError("Mismatched issue or invalid branch")
    logs.mkdir(mode=0o700, parents=True, exist_ok=False)
    git(repo, logs, "check-ref-format", f"refs/heads/{base}")
    ref = f"refs/remotes/origin/{base}"
    git(repo, logs, "fetch", "origin", f"refs/heads/{base}:{ref}")
    start = git(repo, logs, "rev-parse", ref)
    git(repo, logs, "worktree", "add", "-b", f"stackos/{logs.name}", str(tree), start)
    _seed_node_modules(repo, tree)
    receipt = {"repo": str(repo), "base": start, "run_plan_id": run_plan_id}
    (logs / "checkout.json").write_text(json.dumps(receipt))
    return tree


def _seed_node_modules(repo: Path, tree: Path) -> None:
    """Clone verified gitignored node_modules offline without leaking branch caches."""
    source = repo / "node_modules"
    target = tree / "node_modules"
    repo_lock = repo / "package-lock.json"
    tree_lock = tree / "package-lock.json"
    if (
        target.exists()
        or target.is_symlink()
        or not source.is_dir()
        or source.is_symlink()
        or not repo_lock.is_file()
        or repo_lock.is_symlink()
        or not tree_lock.is_file()
        or tree_lock.is_symlink()
    ):
        return
    try:
        if (
            hashlib.sha256(repo_lock.read_bytes()).digest()
            != hashlib.sha256(tree_lock.read_bytes()).digest()
        ):
            return
        ignored = subprocess.run(
            ["git", "check-ignore", "-q", "node_modules/"],
            cwd=tree,
            env=command_env(),
            capture_output=True,
            timeout=10,
        )
        if ignored.returncode != 0:
            return
        source_root = source.resolve(strict=True)
        for dirpath, dirnames, filenames in os.walk(source, followlinks=False):
            current = Path(dirpath)
            for entry in (*dirnames, *filenames):
                candidate_path = current / entry
                if candidate_path.is_symlink():
                    resolved = (candidate_path.parent / os.readlink(candidate_path)).resolve()
                    if not resolved.is_relative_to(source_root):
                        return
        copied = False
        if sys.platform == "darwin":
            clone = subprocess.run(
                ["cp", "-cR", str(source), str(target)],
                env=command_env(),
                capture_output=True,
                timeout=120,
            )
            copied = clone.returncode == 0
            if not copied:
                shutil.rmtree(target, ignore_errors=True)
        if not copied:
            shutil.copytree(source, target, symlinks=True)
        for cache_name in (".cache", ".vite", ".parcel-cache", ".turbo"):
            shutil.rmtree(target / cache_name, ignore_errors=True)
    except (OSError, subprocess.SubprocessError):
        shutil.rmtree(target, ignore_errors=True)


def candidate(tree: Path, logs: Path, base: str, limit: int, *, stage: bool = True) -> str:
    if not 1 <= limit <= 5:
        raise ValueError("Invalid bounded-slice file budget")
    if (
        git(tree, logs, "rev-parse", "HEAD") != base
        or git(tree, logs, "branch", "--show-current") != f"stackos/{logs.name}"
    ):
        raise ValueError("Unexpected commit or branch")
    if stage:
        git(tree, logs, "add", "-A")
    elif git(tree, logs, "diff", "--name-only") or git(
        tree, logs, "ls-files", "--others", "--exclude-standard"
    ):
        raise ValueError("Worktree changed since review")
    snapshot = git(tree, logs, "write-tree")
    paths = git(tree, logs, "diff", "--name-only", "--no-renames", "-z", base, snapshot)
    if not 1 <= paths.count("\0") <= limit:
        raise ValueError("Outside the file budget")
    git(tree, logs, "diff", "--check", base, snapshot)
    return snapshot


def _read_operation(name: str, **arguments: Any) -> dict[str, Any]:
    result = subprocess.run(
        ["stackos", "ops", "call", name, "--input", "-", "--response-mode", "raw"],
        input=json.dumps(arguments),
        text=True,
        capture_output=True,
        env=command_env(),
        check=True,
        timeout=30,
    )
    return json.loads(result.stdout)


def _utc_timestamp(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("Missing or invalid handoff timestamp")
    dt = datetime.fromisoformat(value)
    try:
        return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
    except OverflowError as exc:
        raise ValueError("Handoff timestamp outside UTC range") from exc


def _verify_handoff(
    issue: str,
    run_plan_id: int,
    snapshot: str,
    rejected_tree: str | None,
    *,
    template_key: str = "engineering.bounded-slice",
    build_step: str = "build",
) -> None:
    """Read the current run and receipts from their owners, never from the builder."""
    root = str(Path.cwd())
    scope = _read_operation("workspace.resolve", cwd=root)
    project = scope["project_id"]
    if (
        not project
        or scope.get("needs_connect")
        or scope["binding"]["project_id"] != project
        or scope["binding"]["last_known_root"] != root
    ):
        raise ValueError("Workspace binding changed")
    plan = _read_operation("runPlan.get", project_id=project, run_plan_id=run_plan_id)
    steps = {step["step_id"]: step for step in plan["steps"]}
    if (
        plan["id"] != run_plan_id
        or plan["project_id"] != project
        or plan["template_key"] != template_key
        or plan["inputs_json"]["goal"].upper() != issue
        or plan["status"] != "started"
        or steps["handoff"]["status"] != "running"
    ):
        raise ValueError("No current handoff for this checkout")

    task = f"workflow-{run_plan_id}"
    records = _read_operation(
        "tracker.get",
        project_id=project,
        task_key=task,
        ticket_keys=[f"{task}-{build_step}", f"{task}-review"],
        include_graph=False,
    )
    tickets = {ticket["key"]: ticket for ticket in records["tickets"]}
    agents, sessions = set(), set()
    for name, phase, output, field, expected in (
        (build_step, "delivery", "candidate", "status", "proved"),
        ("review", "review", "assessment", "verdict", "PASS"),
    ):
        step = steps[name]
        ticket = tickets[f"{task}-{name}"]
        # Rejection is persisted before the builder creates the local marker.
        # A missing marker or a partial ticket update must not revive the first proof.
        context = ticket.get("context_json") or {}
        if rejected_tree is not None or "review_repair" in context:
            repair = context.get("review_repair")
            if (
                not rejected_tree
                or not isinstance(repair, dict)
                or repair.get("tree") != rejected_tree
                or ("candidate" in repair and repair["candidate"]["tree"] != rejected_tree)
            ):
                raise ValueError("Repair evidence does not match both tickets")
        current = ticket["completion_evidence_json"]["automatic_delivery"]
        receipt = current[phase]
        session = current["sessions"][phase]
        result = step["result_json"][output]
        # A reopen retains historical tracker evidence until the next result.
        claimed = _utc_timestamp(step.get("claimed_at"))
        launch = receipt["launch"]
        started = _utc_timestamp(launch.get("started_at"))
        if (
            step["status"] != "success"
            or ticket["status"] != "complete"
            or ticket["run_plan_step_id"] != step["id"]
            or ticket["run_id"] != plan["run_id"]
            or ticket["claimed_at"] != step["claimed_at"]
            or started < claimed
            or receipt["selected_role"] != f"{phase}_agent"
            or receipt["validated_outcome"] != "success"
            or receipt.get("superseded")
            or receipt["occurrence"]["attempt"] != current["attempt"]
            or not session["agent"].strip()
            or session["agent"] != receipt["agent"]
            or session["agent"] != launch["agent"]
            or not session["host_key"].strip()
            or session["host_key"] != launch["host_key"]
            or not session["thread_id"].strip()
            or session["thread_id"] != receipt["thread_id"]
            or session["project_dir"] != root
            or receipt["result"]["status"] != "success"
            or json.loads(receipt["result"]["outputs"]) != step["result_json"]
            or result[field] != expected
            or result["tree"] != snapshot
            or not result["evidence"].strip()
        ):
            raise ValueError("Missing or stale independent review")
        agents.add((session["host_key"], session["agent"]))
        sessions.add((session["host_key"], session["thread_id"]))
    if len(agents) != 2 or len(sessions) != 2:
        raise ValueError("Expected independent review")


def verify(
    logs: Path,
    repos: dict[str, Path],
    limit: int,
    *,
    proof: list[str] | None = None,
    rejected: str | None = None,
) -> str:
    checkout = json.loads((logs / "checkout.json").read_text())
    repo, base = Path(checkout["repo"]), checkout["base"]
    if repo not in (p.resolve() for p in repos.values()):
        raise ValueError("Repository is no longer mapped")
    tree = repo / ".worktrees" / logs.name
    if tree.resolve(strict=True) != tree or not (tree / ".git").is_file():
        raise ValueError("Invalid worktree")
    snapshot = candidate(tree, logs, base, limit, stage=rejected is None)
    original = logs / "proof.json"
    rejection = logs / "rejected.json"
    if rejected is not None:
        prior = json.loads(original.read_text())
        if rejected != snapshot or prior != {"tree": rejected, "base": base}:
            raise ValueError("Rejection does not match the proved tree")
        # One repair per issue checkout. Never overwrite the original evidence.
        with rejection.open("x") as marker:
            json.dump(prior, marker)
        return snapshot

    stem = "proof"
    rejected_tree = None
    if rejection.exists():
        previous = json.loads(rejection.read_text())
        if previous != json.loads(original.read_text()) or previous["base"] != base:
            raise ValueError("Inconsistent repair evidence")
        rejected_tree = previous["tree"]
        if snapshot == rejected_tree:
            raise ValueError("Rejected tree cannot be proved or published")
        stem = "proof-repair"
    receipt = logs / f"{stem}.json"
    expected = {"tree": snapshot, "base": base}
    if proof:
        if receipt.exists() and json.loads(receipt.read_text()) == expected:
            raise FileExistsError("Candidate already proved")
        # Leave failed output under its own name. Only promote a stable, passing tree.
        with NamedTemporaryFile(
            dir=logs, prefix=f"{stem}.attempt-", suffix=".log", delete=False
        ) as output:
            subprocess.run(
                proof,
                cwd=tree,
                env=command_env(),
                stdout=output,
                stderr=subprocess.STDOUT,
                timeout=1800,
                check=True,
            )
        if candidate(tree, logs, base, limit) != snapshot:
            raise ValueError("Proof changed the candidate")
        if stem == "proof" and rejection.exists():
            raise ValueError("Candidate rejected during proof")
        with NamedTemporaryFile("w", dir=logs, delete=False) as saved:
            json.dump(expected, saved)
        Path(output.name).replace(logs / f"{stem}.log")
        Path(saved.name).replace(receipt)
        return snapshot

    if json.loads(receipt.read_text()) != expected:
        raise ValueError("Candidate does not match proof and independent review")
    _verify_handoff(logs.name, checkout["run_plan_id"], snapshot, rejected_tree)
    if candidate(tree, logs, base, limit, stage=False) != snapshot:
        raise ValueError("Candidate changed during review verification")
    git(tree, logs, "commit", "-m", f"Implement {logs.name}")
    commit = git(tree, logs, "rev-parse", "HEAD")
    if git(tree, logs, "show", "-s", "--format=%T %P", commit) != f"{snapshot} {base}" or git(
        tree, logs, "status", "--porcelain"
    ):
        raise ValueError("Commit changed after review")
    return commit


def _unchanged_tree(tree: Path, logs: Path, base: str) -> str:
    if (
        git(tree, logs, "rev-parse", "HEAD") != base
        or git(tree, logs, "branch", "--show-current") != f"stackos/{logs.name}"
    ):
        raise ValueError("Unexpected commit or branch")
    if git(tree, logs, "status", "--porcelain", "--untracked-files=all"):
        raise ValueError("Verification worktree must remain unchanged")
    return git(tree, logs, "rev-parse", f"{base}^{{tree}}")


def verify_unchanged(
    logs: Path,
    repos: dict[str, Path],
    *,
    proof: list[str] | None = None,
) -> str:
    checkout = json.loads((logs / "checkout.json").read_text())
    repo, base = Path(checkout["repo"]), checkout["base"]
    if repo not in (p.resolve() for p in repos.values()):
        raise ValueError("Repository is no longer mapped")
    tree = repo / ".worktrees" / logs.name
    if tree.resolve(strict=True) != tree or not (tree / ".git").is_file():
        raise ValueError("Invalid worktree")
    snapshot = _unchanged_tree(tree, logs, base)
    receipt = logs / "proof-unchanged.json"
    expected = {"tree": snapshot, "base": base, "unchanged": True}
    if proof:
        if receipt.exists() and json.loads(receipt.read_text()) == expected:
            raise FileExistsError("Candidate already proved")
        with NamedTemporaryFile(
            dir=logs, prefix="proof-unchanged.attempt-", suffix=".log", delete=False
        ) as output:
            subprocess.run(
                proof,
                cwd=tree,
                env=command_env(),
                stdout=output,
                stderr=subprocess.STDOUT,
                timeout=1800,
                check=True,
            )
        if _unchanged_tree(tree, logs, base) != snapshot:
            raise ValueError("Proof modified the verification worktree")
        with NamedTemporaryFile("w", dir=logs, delete=False) as saved:
            json.dump(expected, saved)
        Path(output.name).replace(logs / "proof-unchanged.log")
        Path(saved.name).replace(receipt)
        return snapshot

    if json.loads(receipt.read_text()) != expected:
        raise ValueError("Candidate does not match proof and independent review")
    _verify_handoff(
        logs.name,
        checkout["run_plan_id"],
        snapshot,
        None,
        template_key="engineering.bounded-verification",
        build_step="verify",
    )
    if _unchanged_tree(tree, logs, base) != snapshot:
        raise ValueError("Candidate changed during review verification")
    return base


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "operation",
        choices=[
            "check",
            "prepare",
            "repair",
            "prove",
            "prove-unchanged",
            "seal",
            "verify-unchanged",
            "summary",
        ],
    )
    parser.add_argument("issue", type=str.upper)
    parser.add_argument("--base")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--run-plan-id", type=int)
    parser.add_argument("--rejected")
    parser.add_argument("--url")
    parser.add_argument("--verified", action="store_true")
    split = argv.index("--") if "--" in argv else len(argv)
    options, proof = argv[:split], argv[split + 1 :]
    args = parser.parse_args(options)
    if not re.fullmatch(r"[A-Z][A-Z0-9]*-[1-9][0-9]*", args.issue):
        return 1
    logs = Path.cwd() / ".stackos" / "runs" / args.issue
    try:
        if args.operation == "summary":
            print(summary(args.url, verified=args.verified))
            return 0
        repos = load_repos()
        if args.operation == "check":
            if logs.exists():
                raise ValueError("Inspect the existing run")
            return 0
        if args.operation == "prepare" and args.base and args.run_plan_id and args.run_plan_id > 0:
            print(prepare(logs, repos, json.load(sys.stdin), args.base, args.run_plan_id))
        elif args.operation == "repair" and args.limit and args.rejected:
            print(verify(logs, repos, args.limit, rejected=args.rejected))
        elif args.operation == "prove" and args.limit and proof:
            print(verify(logs, repos, args.limit, proof=proof))
        elif args.operation == "prove-unchanged" and proof:
            print(verify_unchanged(logs, repos, proof=proof))
        elif args.operation == "seal" and args.limit:
            print(verify(logs, repos, args.limit))
        elif args.operation == "verify-unchanged":
            print(verify_unchanged(logs, repos))
        else:
            return 1
    except (
        OSError,
        KeyError,
        TypeError,
        AttributeError,
        RuntimeError,
        ValueError,
        subprocess.SubprocessError,
        yaml.YAMLError,
    ):
        if args.operation in {"seal", "verify-unchanged"}:
            print(
                "Could not seal the change. Inspect the checkout, proof and current "
                "StackOS build and independent review receipts before retrying.",
                file=sys.stderr,
            )
            return 1
        print(
            "Check the local mappings and any existing run evidence before retrying.\n"
            "Use STACKOS_REPOS_FILE, ~/.config/stackos/repos.yaml or an untracked repos.yaml.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
