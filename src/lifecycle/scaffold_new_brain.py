#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Scaffolds a new Bastien-Antigravity ecosystem directory or external domain workspace by
orchestrating port allocation, YAML/repo-control seeding, vault/workspace template generation,
IDE skill baking, optional Docker satellite launch, and 09-RAG-Engine registration/purge.

DATA FLOW:
1. Inputs project name and destination path via CLI arguments or user prompts.
2. Allocates non-colliding host HTTP/gRPC ports via src.lifecycle.brain_templates.port_allocator.
3. Seeds workspace or satellite vault directories and templates via src.lifecycle.brain_templates.
4. Compiles IDE skills, optionally launches Docker, and registers or purges brain_id in RAG/PostgreSQL.

KEY PARAMETERS:
- target_name: Name of the new brain or external domain workspace (e.g. trading-brain).
- target_path: The filesystem path where the new brain or workspace will be built.
- dry_run: If True, previews creation without writing to disk.
"""

from argparse import ArgumentParser as argparseArgumentParser
from json import dumps as jsonDumps
from os import environ as osEnviron
from pathlib import Path as pathPath
from shutil import rmtree as shutilRmtree, which as shutilWhich
from subprocess import run as subprocessRun
from typing import Any as typeAny, Optional as typeOptional
from urllib.parse import quote as urllibQuote
from urllib.request import Request as urllibRequest, urlopen as urllibUrlopen

from lib.orchestration_lib import resolve_vault_and_workspace, setup_terminal
from src import bootstrap
from src.fleet.convert_agents import compile_skills
from src.lib.pg_pool import get_pg_pool, resolve_schema_name
from src.lifecycle.brain_templates import (
    _build_full_capabilities_yaml,
    _seed_workspace_cargo_config,
    _seed_workspace_go_work,
    bake_satellite_squad_skills,
    create_file,
    create_symlink,
    generate_sandbox_standalone_yaml,
    get_allocated_ecosystem_ports,
    is_port_in_use,
    resolve_active_fleet_host,
    resolve_available_ports,
    seed_domain_repo_control,
    seed_sandbox_repo_control,
    seed_satellite_brain_files,
    seed_workspace_files,
)

logger = bootstrap.logger

__all__ = [
    "is_port_in_use",
    "resolve_active_fleet_host",
    "get_allocated_ecosystem_ports",
    "resolve_available_ports",
    "create_file",
    "create_symlink",
    "_build_full_capabilities_yaml",
    "generate_sandbox_standalone_yaml",
    "seed_sandbox_repo_control",
    "seed_domain_repo_control",
    "_seed_workspace_cargo_config",
    "_seed_workspace_go_work",
    "_resolve_rag_base_url",
    "_resolve_rag_purge_url",
    "_register_workspace_with_rag",
    "launch_satellite_docker",
    "destroy_sandbox_brain",
    "scaffold_workspace",
    "scaffold_brain",
    "main",
]

# -----------------------------------------------------------------------------------------------


def _resolve_rag_base_url(app_config: typeAny) -> str:
    """
    Resolves the 09-RAG-Engine REST base URL via AppConfig.get_rest_addr('rag_engine')
    with container-safe and Docker-loopback host translation (zero hardcoded ports).
    """
    rest_addr = app_config.get_rest_addr("rag_engine")
    host, port_str = rest_addr.rsplit(":", 1)
    is_docker = osEnviron.get("DOCKER_ENV") == "true"

    if host in ("0.0.0.0", "", "::", "[::]"):
        host = "rag-engine" if is_docker else resolve_active_fleet_host(app_config)
    elif not is_docker and host == "127.0.0.1" and port_str.isdigit():
        port_num = int(port_str)
        if not is_port_in_use(port_num, "127.0.0.1") and is_port_in_use(port_num, "127.0.0.2"):
            host = "127.0.0.2"

    return f"http://{host}:{port_str}"


# -----------------------------------------------------------------------------------------------


def _resolve_rag_purge_url(app_config: typeAny) -> str:
    """Resolves the 09-RAG-Engine REST purge URL."""
    return f"{_resolve_rag_base_url(app_config)}/api/v1/vault/purge"


# -----------------------------------------------------------------------------------------------


def _register_workspace_with_rag(
    brain_id: str,
    target_path: pathPath,
    active_logger: typeAny,
) -> None:
    """
    Non-fatally registers a newly scaffolded brain workspace with 09-RAG-Engine
    via POST /api/v1/workspaces/register. Logs a warning if RAG Engine is offline.
    """
    try:
        register_url = f"{_resolve_rag_base_url(bootstrap.config)}/api/v1/workspaces/register"
        req_body = jsonDumps({
            "brain_id": brain_id,
            "workspace_path": str(target_path.parent),
            "vault_path": str(target_path),
        }).encode("utf-8")
        req = urllibRequest(
            register_url,
            data=req_body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllibUrlopen(req, timeout=2.5) as resp:
            if 200 <= resp.status < 300:
                active_logger.info(
                    f"ScaffoldNewBrain : Registered workspace '{brain_id}' with 09-RAG-Engine ({register_url})."
                )
    except Exception as e:
        active_logger.warning(
            f"ScaffoldNewBrain : Could not register workspace '{brain_id}' with 09-RAG-Engine (offline or unreachable): {e}"
        )


# -----------------------------------------------------------------------------------------------


def launch_satellite_docker(target_path: pathPath, brain_name: str, sa_port: int) -> bool:
    """Launches the newly scaffolded satellite brain squad-agent in Docker."""
    logger.info(f"ScaffoldNewBrain : Launching satellite squad-agent for '{brain_name}' in Docker...")
    if not shutilWhich("docker"):
        logger.warning(
            f"ScaffoldNewBrain : 'docker' CLI not available in this runtime. "
            f"Run on host: docker compose -f {target_path}/docker-compose.yaml up -d"
        )
        return False

    try:
        res = subprocessRun(["docker", "info"], capture_output=True, text=True)
        if res.returncode != 0:
            logger.warning("ScaffoldNewBrain : Docker daemon is not active. Skipping container launch.")
            return False

        net_check = subprocessRun(["docker", "network", "inspect", "teleremote-network"], capture_output=True, text=True)
        if net_check.returncode != 0:
            logger.info("ScaffoldNewBrain : Creating Docker bridge network 'teleremote-network'...")
            subprocessRun(["docker", "network", "create", "teleremote-network"], check=True)

        run_res = subprocessRun(["docker", "compose", "up", "-d"], cwd=str(target_path), capture_output=True, text=True)
        if run_res.returncode == 0:
            logger.info(f"   🐳 Successfully launched 'squad-agent-{brain_name}' in Docker on port {sa_port}!")
            return True
        logger.warning(f"ScaffoldNewBrain : docker compose failed: {run_res.stderr.strip()}")
        return False
    except Exception as e:
        logger.warning(f"ScaffoldNewBrain : Could not launch Docker container: {e}")
        return False


# -----------------------------------------------------------------------------------------------


def destroy_sandbox_brain(
    target_name: str,
    target_path: pathPath,
    vault_root: pathPath,
    dry_run: bool = False,
) -> bool:
    """
    Tears down an isolated sandbox satellite brain cleanly without leaving any trace:
    1. Refuses to destroy primary 'obsidian-brain' or workspace root.
    2. Stops and removes satellite Docker container & volumes if active.
    3. Purges brain_id vectors/AST from 09-RAG-Engine (POST /api/v1/vault/purge).
    4. Purges brain_id conversational turns and logs from PostgreSQL (psycopg2 %s).
    5. Removes the sandbox brain directory from disk.
    """
    resolved_target = target_path.resolve()
    resolved_vault = vault_root.resolve()
    _, ws_root = resolve_vault_and_workspace(__file__)
    resolved_ws = ws_root.resolve()
    vault_parent = resolved_vault.parent.resolve()
    home_dir = pathPath.home().resolve()

    if (
        target_name in ("obsidian-brain", "root", "main", "Bastien-Antigravity")
        or len(resolved_target.parts) <= 2
        or resolved_target in (resolved_vault, resolved_ws, vault_parent, resolved_target.parent, home_dir)
        or resolved_vault.is_relative_to(resolved_target)
        or resolved_ws.is_relative_to(resolved_target)
    ):
        logger.error(
            f"ScaffoldNewBrain : SAFETY BLOCK — Refusing to destroy protected path '{resolved_target}' ({target_name})."
        )
        return False

    if dry_run:
        logger.info(f"   [DRY-RUN] Would stop Docker container 'squad-agent-{target_name}'")
        logger.info(f"   [DRY-RUN] Would purge brain_id='{target_name}' from 09-RAG-Engine and PostgreSQL")
        logger.info(f"   [DRY-RUN] Would delete directory: {resolved_target}")
        return True

    compose_file = resolved_target / "docker-compose.yaml"
    if compose_file.is_file():
        if shutilWhich("docker"):
            try:
                down_res = subprocessRun(
                    ["docker", "compose", "down", "-v", "--remove-orphans"],
                    cwd=str(resolved_target),
                    capture_output=True,
                    text=True,
                )
                if down_res.returncode == 0:
                    logger.info(f"   🐳 Stopped Docker stack for '{target_name}'.")
                else:
                    logger.warning(f"ScaffoldNewBrain : docker compose down returned {down_res.returncode}: {down_res.stderr.strip()}")
            except Exception as e:
                logger.warning(f"ScaffoldNewBrain : Docker teardown failed: {e}")
        else:
            logger.warning(
                f"ScaffoldNewBrain : 'docker' CLI unavailable; if container is active, run on host: "
                f"docker compose -f {resolved_target}/docker-compose.yaml down -v --remove-orphans"
            )

    try:
        purge_url = _resolve_rag_purge_url(bootstrap.config)
        req_body = jsonDumps({"brain_id": target_name}).encode("utf-8")
        req = urllibRequest(
            purge_url,
            data=req_body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllibUrlopen(req, timeout=2.5) as resp:
            if resp.status == 200:
                logger.info(f"   🧹 Purged brain_id='{target_name}' vectors & AST from 09-RAG-Engine ({purge_url}).")
    except Exception as e:
        logger.debug(f"ScaffoldNewBrain : 09-RAG-Engine purge skipped (offline or unreachable): {e}")

    try:
        del_url = f"{_resolve_rag_base_url(bootstrap.config)}/api/v1/workspaces/{urllibQuote(target_name, safe='')}"
        del_req = urllibRequest(del_url, method="DELETE")
        with urllibUrlopen(del_req, timeout=2.5) as del_resp:
            if 200 <= del_resp.status < 300:
                logger.info(f"   🧹 Deregistered workspace '{target_name}' from 09-RAG-Engine ({del_url}).")
    except Exception as e:
        logger.debug(f"ScaffoldNewBrain : 09-RAG-Engine workspace deregister skipped (offline or unreachable): {e}")

    try:
        pool = get_pg_pool(config=bootstrap.config, logger=logger)
        if pool is not None:
            schema_name = resolve_schema_name(__file__)
            conn = pool.getconn()
            try:
                with conn.cursor() as cur:
                    cur.execute('SET search_path TO "{0}", public'.format(schema_name))
                    for table_name in (
                        "conversation_turns",
                        "squad_chat_logs",
                        "squad_short_term_memory",
                        "watchdog_agent.fleet_error_logs",
                        "watchdog_agent.fleet_incidents",
                    ):
                        cur.execute("SELECT to_regclass(%s)", (table_name,))
                        reg_row = cur.fetchone()
                        if reg_row and reg_row[0] is not None:
                            cur.execute(f"DELETE FROM {table_name} WHERE brain_id = %s", (target_name,))
                conn.commit()
                logger.info(f"   🧹 Purged brain_id='{target_name}' records from PostgreSQL.")
            finally:
                pool.putconn(conn)
    except Exception as e:
        logger.debug(f"ScaffoldNewBrain : PostgreSQL memory purge skipped: {e}")

    if target_path.is_symlink():
        target_path.unlink()
        logger.info(f"   🗑️ Removed sandbox symlink: {target_path}")
    elif resolved_target.is_dir():
        shutilRmtree(resolved_target)
        logger.info(f"   🗑️ Removed sandbox directory: {resolved_target}")

    logger.info(f"ScaffoldNewBrain : Sandbox '{target_name}' completely destroyed (zero trace).")
    return True


# -----------------------------------------------------------------------------------------------


def scaffold_workspace(
    target_name: str,
    workspace_dest: pathPath,
    vault_root: pathPath,
    *,
    dry_run: bool = False,
    sa_port: typeOptional[int] = None,
    sa_grpc_port: typeOptional[int] = None,
    fleet_mode: str = "auto",
) -> None:
    """
    Scaffolds a clean, zero-mixing external domain workspace container at workspace_dest
    with a pure domain vault at workspace_dest / target_name. Never copies 08-Squad-Agent,
    central 07-Core-KMS/Role-Prompts, or central 03-Tech-Stack; instead compiles merged
    Antigravity IDE skills (core engineering + domain personas) into .agents/skills/.
    """
    vault_dest = workspace_dest / target_name
    logger.info(
        f"ScaffoldNewBrain : Fabricating external domain workspace '{target_name}' "
        f"at {workspace_dest} (vault: {vault_dest})..."
    )

    if sa_port is None or sa_grpc_port is None:
        auto_port, auto_grpc = resolve_available_ports(workspace_dest)
        sa_port = sa_port or auto_port
        sa_grpc_port = sa_grpc_port or auto_grpc

    active_version = bootstrap.config.get_version()
    seed_workspace_files(
        target_name=target_name,
        workspace_dest=workspace_dest,
        vault_dest=vault_dest,
        vault_root=vault_root,
        sa_port=sa_port,
        sa_grpc_port=sa_grpc_port,
        fleet_mode=fleet_mode,
        active_version=active_version,
        dry_run=dry_run,
    )

    logger.info("ScaffoldNewBrain : Compiling merged Antigravity IDE skills into .agents/skills...")
    if not dry_run:
        compile_skills(
            brain_dir=str(vault_dest),
            merge_core=True,
            out_dir=str(workspace_dest / ".agents" / "skills"),
            skip_workspace_link=True,
        )
        _register_workspace_with_rag(target_name, vault_dest, logger)

    logger.info(
        f"ScaffoldNewBrain : SUCCESS! External domain workspace ready at: {workspace_dest} "
        f"(vault: {vault_dest})"
    )


# -----------------------------------------------------------------------------------------------


def scaffold_brain(
    target_name: str,
    target_path: pathPath,
    vault_root: pathPath,
    dry_run: bool = False,
    launch_docker: bool = False,
    sa_port: typeOptional[int] = None,
    sa_grpc_port: typeOptional[int] = None,
    sandbox: bool = False,
    fleet_mode: str = "auto",
    workspace: bool = False,
) -> None:
    """
    Executes complete scaffolding of a new Bastien-Antigravity brain vault.
    When workspace=True, delegates to scaffold_workspace() to fabricate a clean
    zero-mixing external domain workspace container.
    When sandbox=True, generates a self-contained standalone.yaml and isolated
    fleet inventory so testing never mutates live ecosystem files.
    """
    if workspace:
        scaffold_workspace(
            target_name,
            target_path,
            vault_root,
            dry_run=dry_run,
            sa_port=sa_port,
            sa_grpc_port=sa_grpc_port,
            fleet_mode=fleet_mode,
        )
        return

    mode_tag = " [ISOLATED SANDBOX]" if sandbox else ""
    logger.info(f"ScaffoldNewBrain : Fabricating '{target_name}'{mode_tag} at {target_path}...")

    if sa_port is None or sa_grpc_port is None:
        auto_port, auto_grpc = resolve_available_ports(target_path)
        sa_port = sa_port or auto_port
        sa_grpc_port = sa_grpc_port or auto_grpc
    logger.info(f"ScaffoldNewBrain : Allocated ports -> HTTP: {sa_port}, gRPC: {sa_grpc_port}")

    active_version = bootstrap.config.get_version()
    seed_satellite_brain_files(
        target_name=target_name,
        target_path=target_path,
        vault_root=vault_root,
        sa_port=sa_port,
        sa_grpc_port=sa_grpc_port,
        sandbox=sandbox,
        fleet_mode=fleet_mode,
        active_version=active_version,
        caller_file=__file__,
        dry_run=dry_run,
    )

    logger.info("ScaffoldNewBrain : Baking the AI Squad into the new ecosystem...")
    if not dry_run:
        bake_satellite_squad_skills(target_path=target_path, vault_root=vault_root)

    if launch_docker and not dry_run:
        launch_satellite_docker(target_path, target_name, sa_port)

    is_ephemeral_test_dir = "test_brain_scaffold_" in str(target_path).replace("\\", "/")
    if not dry_run and not sandbox and not is_ephemeral_test_dir:
        _register_workspace_with_rag(target_name, target_path, logger)

    logger.info(f"ScaffoldNewBrain : SUCCESS! Your new Command Center is ready at: {target_path}")


# -----------------------------------------------------------------------------------------------


def main() -> None:
    setup_terminal()
    vault_root, workspace_root = resolve_vault_and_workspace(__file__)

    parser = argparseArgumentParser(description="Bastien-Antigravity Ecosystem Scaffolder")
    parser.add_argument("--name", "-n", type=str, default="", help="New project name (e.g. trading-brain)")
    parser.add_argument("--dest", "-d", type=str, default="", help="Destination path (defaults to ../<name> or ../_sandbox/<name>)")
    parser.add_argument("--dry-run", action="store_true", help="Preview file fabrication without writing to disk")
    parser.add_argument("--docker", action="store_true", help="Automatically launch the newly scaffolded brain in Docker")
    parser.add_argument("--sandbox", "--isolated", dest="sandbox", action="store_true", help="Create an isolated sandbox brain with a self-contained standalone.yaml and isolated inventory")
    parser.add_argument("--workspace", action="store_true", default=False, help="Create a clean zero-mixing external domain workspace container (canonical default when --sandbox is False)")
    parser.add_argument("--legacy-satellite-copy", action="store_true", help="[DEPRECATED] Copy 08-Squad-Agent and 03-Tech-Stack into target directory instead of Zero-Mixing Workspace mode")
    parser.add_argument("--destroy", action="store_true", help="Destroy an isolated sandbox brain or domain workspace and purge its brain_id from RAG/PostgreSQL")
    parser.add_argument("--port", "-p", type=int, default=None, help="Explicit host HTTP port for squad-agent (defaults to auto-allocating 8185+)")
    parser.add_argument("--grpc-port", type=int, default=None, help="Explicit host gRPC port for squad-agent (defaults to port + 2)")
    parser.add_argument("--fleet-mode", choices=["auto", "local", "docker"], default="auto", help="Base fleet config target for standalone.yaml ('auto' probes active fleet, 'local' -> native.yaml 127.0.0.1, 'docker' -> host-bridge.yaml 127.0.0.2)")
    args = parser.parse_args()

    target_name = args.name.strip()
    if not target_name:
        try:
            target_name = input("Enter new project name (e.g. trading-brain): ").strip()
        except EOFError:
            target_name = ""

    if not target_name:
        logger.error("ScaffoldNewBrain : Project name is required.")
        return

    dest_input = args.dest.strip()
    if args.sandbox or args.destroy:
        default_target = (workspace_root / "_sandbox" / target_name).resolve()
    elif not args.legacy_satellite_copy:
        extra_ws_dir = osEnviron.get("EXTRA_WORKSPACES_DIR", "").strip()
        docker_ws_dir = workspace_root / "docker-deployment" / "workspaces"
        docker_active = (
            args.fleet_mode == "docker"
            or (args.fleet_mode == "auto" and resolve_active_fleet_host(bootstrap.config) == "127.0.0.2")
        )
        if extra_ws_dir and pathPath(extra_ws_dir).is_dir():
            default_target = (pathPath(extra_ws_dir).resolve() / f"{target_name}-workspace").resolve()
        elif docker_active and (workspace_root / "docker-deployment").is_dir():
            default_target = (docker_ws_dir / f"{target_name}-workspace").resolve()
        else:
            default_target = (workspace_root.parent / f"{target_name}-workspace").resolve()
    else:
        default_target = (workspace_root / target_name).resolve()

    if not dest_input:
        if args.sandbox or args.destroy or not args.legacy_satellite_copy:
            target_path = default_target
        else:
            try:
                dest_input = input(f"Enter destination path [default: {default_target}]: ").strip()
            except EOFError:
                dest_input = ""
            target_path = pathPath(dest_input).expanduser().resolve() if dest_input else default_target
    else:
        target_path = pathPath(dest_input).expanduser().resolve()

    if args.destroy:
        destroy_sandbox_brain(target_name, target_path, vault_root, dry_run=args.dry_run)
        return

    if target_path.exists() and not args.dry_run:
        logger.error(f"ScaffoldNewBrain : Path {target_path} already exists.")
        return

    use_workspace = not args.sandbox and not args.legacy_satellite_copy

    scaffold_brain(
        target_name,
        target_path,
        vault_root,
        dry_run=args.dry_run,
        launch_docker=args.docker,
        sa_port=args.port,
        sa_grpc_port=args.grpc_port,
        sandbox=args.sandbox,
        fleet_mode=args.fleet_mode,
        workspace=use_workspace,
    )


# -----------------------------------------------------------------------------------------------

if __name__ == "__main__":
    main()
