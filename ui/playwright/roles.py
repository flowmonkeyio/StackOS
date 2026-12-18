"""Create an empty fixture folder or validate the daemon's saved launch choices."""

import json
import os
import sys
from pathlib import Path

from sqlmodel import Session


def main() -> None:
    home = Path.home()
    database = home / "data/stackos.db"
    if (
        home != Path.cwd()
        or home.parent != Path("/tmp").resolve()
        or not home.name.startswith("stackos-pw-")
        or not database.is_file()
        or database.resolve() != database
    ):
        raise RuntimeError("Expected an existing disposable browser database")
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from ui.playwright.daemon import offline

    sys.addaudithook(offline)
    port = int(sys.argv[1])
    if port in (5173, 5180, 5181) or not 0 < port < 65536:
        raise RuntimeError("Unsafe fixture listener")
    os.environ.update(
        STACKOS_HOST="127.0.0.1",
        STACKOS_PORT=str(port),
        STACKOS_DATA_DIR=str(home / "data"),
        STACKOS_STATE_DIR=str(home / "state"),
    )
    from stackos.db.connection import make_engine
    from stackos.db.models import WorkspaceBinding
    from stackos.host_mcp.bridge import resolve_bridge_command
    from stackos.host_mcp.service import agent_review_sandbox, agent_selection_error
    from stackos.repositories.projects import ProjectRepository

    data = json.load(sys.stdin)
    if "project_id" in data:
        project_id = int(data["project_id"])
        folder = home / f"project-{project_id}"
        with Session(make_engine(database)) as session:
            repo = ProjectRepository(session)
            repo.get(project_id)
            folder.mkdir()
            # Real role validation checks the selected app's local routing.
            # These files stay in this empty synthetic project and never run.
            for runtime, filename in (
                ("claude-code", ".mcp.json"),
                ("antigravity", ".agents/mcp_config.json"),
            ):
                bridge = resolve_bridge_command(runtime=runtime, workspace_root=folder)
                server = {"command": bridge[0], "args": bridge[1:]}
                config = folder / filename
                config.parent.mkdir(exist_ok=True)
                config.write_text(json.dumps({"mcpServers": {"stackos": server}}))
            grok = resolve_bridge_command(runtime="grok", workspace_root=folder)
            (folder / ".grok").mkdir()
            (folder / ".grok/config.toml").write_text(
                f"[mcp_servers.stackos]\ncommand = {json.dumps(grok[0])}\n"
                f"args = {json.dumps(grok[1:])}\n"
            )
            binding = WorkspaceBinding(
                project_id=project_id,
                repo_fingerprint=f"fixture:{folder}",
                last_known_root=str(folder),
            )
            session.add(binding)
            session.commit()
            result = repo.update(project_id, primary_workspace_binding_id=binding.id).data
            if result.project_dir != str(folder):
                raise RuntimeError("Fixture folder was not selected")
        print(json.dumps({"directory": str(folder)}))
        return

    errors = {}
    for role, agent in data["agents"].items():
        host = agent["host_key"]
        sandbox = agent_review_sandbox(host) if role == "review_agent" else "workspace-write"
        errors[role] = agent_selection_error(
            host,
            sandbox=sandbox,
            model=agent.get("model"),
            model_reasoning_effort=agent.get("model_reasoning_effort"),
            provider=agent.get("provider"),
            profile=agent.get("profile"),
        )
    print(json.dumps(errors))


if __name__ == "__main__":
    main()
