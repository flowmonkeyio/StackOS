"""Host-side Git and proof checks for the bounded-slice workflow.

Run from the bound workspace. The agent owns the workflow and external tools.
This helper has no provider or model clients and cannot publish a candidate.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml


def command_env() -> dict[str, str]:
    env = {**os.environ, "CI": "true", "GIT_TERMINAL_PROMPT": "0"}
    for key in (
        "LINEAR_API_KEY",
        "GH_REPO",
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
    ):
        env.pop(key, None)
    return env


def load_repos() -> dict[str, Path]:
    """Read one trusted file, resolving relative paths beside that file."""
    override = os.getenv("STACKOS_REPOS_FILE")
    config = Path.home() / ".config/stackos/repos.yaml"
    if override is not None:
        config = Path(override).expanduser()
    elif not config.exists():
        config = Path.cwd() / "repos.yaml"
        if config.is_symlink() or not config.is_file():
            raise ValueError("Missing local configuration")
        if any((parent / ".git").exists() for parent in config.parents):
            tracked = subprocess.run(
                ["git", "ls-files", "--", "repos.yaml"],
                env=command_env(),
                capture_output=True,
                check=True,
                timeout=10,
            )
            if tracked.stdout:
                raise ValueError("Tracked repository configuration")

    settings = yaml.safe_load(config.read_text(encoding="utf-8"))
    if not isinstance(settings, dict):
        raise ValueError("Expected a repository mapping")
    repos = settings.get("repos", settings)
    if not isinstance(repos, dict) or not repos:
        raise ValueError("Expected a nonempty repository mapping")
    paths = {}
    for name, value in repos.items():
        if (
            not isinstance(name, str)
            or not name.strip()
            or not isinstance(value, str)
            or not value.strip()
        ):
            raise ValueError("Expected repository names and paths")
        paths[name] = config.parent / Path(value).expanduser()
    return paths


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
        owner = issue.get("project") or issue.get("team") or {}
        name = (owner.get("name") or "").strip().casefold()
    matches = [k for k in repos if k.casefold() == name]
    if len(matches) != 1:
        raise ValueError("Specify one registered repository")
    path = repos[matches[0]].resolve(strict=True)
    if not (path / ".git").exists():
        raise ValueError("Expected the root of a local Git checkout")
    return path


_PR = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/[1-9][0-9]*")


def summary(url: str | None) -> str:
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


def prepare(logs: Path, repos: dict[str, Path], issue: dict[str, Any], base: str) -> Path:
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
    receipt = {"repo": str(repo), "base": start}
    (logs / "checkout.json").write_text(json.dumps(receipt))
    return tree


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


def verify(
    logs: Path,
    repos: dict[str, Path],
    limit: int,
    *,
    proof: list[str] | None = None,
    approved: str | None = None,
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
    if rejection.exists():
        previous = json.loads(rejection.read_text())
        if previous != json.loads(original.read_text()) or previous["base"] != base:
            raise ValueError("Inconsistent repair evidence")
        if snapshot == previous["tree"]:
            raise ValueError("Rejected tree cannot be proved or published")
        stem = "proof-repair"
    receipt = logs / f"{stem}.json"
    if proof:
        with (logs / f"{stem}.log").open("xb") as output:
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
        with receipt.open("x") as saved:
            json.dump({"tree": snapshot, "base": base}, saved)
        return snapshot

    if approved != snapshot or json.loads(receipt.read_text()) != {"tree": snapshot, "base": base}:
        raise ValueError("Candidate does not match proof and independent review")
    git(tree, logs, "commit", "-m", f"Implement {logs.name}")
    commit = git(tree, logs, "rev-parse", "HEAD")
    if git(tree, logs, "show", "-s", "--format=%T %P", commit) != f"{snapshot} {base}" or git(
        tree, logs, "status", "--porcelain"
    ):
        raise ValueError("Commit changed after review")
    return commit


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "operation", choices=["check", "prepare", "repair", "prove", "seal", "summary"]
    )
    parser.add_argument("issue", type=str.upper)
    parser.add_argument("--base")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--approved")
    parser.add_argument("--rejected")
    parser.add_argument("--url")
    split = argv.index("--") if "--" in argv else len(argv)
    options, proof = argv[:split], argv[split + 1 :]
    args = parser.parse_args(options)
    if not re.fullmatch(r"[A-Z][A-Z0-9]*-[1-9][0-9]*", args.issue):
        return 1
    logs = Path.cwd() / ".stackos" / "runs" / args.issue
    try:
        if args.operation == "summary":
            print(summary(args.url))
            return 0
        repos = load_repos()
        if args.operation == "check":
            if logs.exists():
                raise ValueError("Inspect the existing run")
            return 0
        if args.operation == "prepare" and args.base:
            print(prepare(logs, repos, json.load(sys.stdin), args.base))
        elif args.operation == "repair" and args.limit and args.rejected:
            print(verify(logs, repos, args.limit, rejected=args.rejected))
        elif args.operation == "prove" and args.limit and proof:
            print(verify(logs, repos, args.limit, proof=proof))
        elif args.operation == "seal" and args.limit and args.approved:
            print(verify(logs, repos, args.limit, approved=args.approved))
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
        print(
            "Check the local mappings and any existing run evidence before retrying.\n"
            "Use STACKOS_REPOS_FILE, ~/.config/stackos/repos.yaml or an untracked repos.yaml.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
