#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Root-level environment bootstrapper and singleton manager for 08-Squad-Agent.
Enforces local .venv execution, detects daemon vs single-shot CLI mode dynamically,
and initializes AppConfig, UniLog, trace, and WireTap via microservice-toolbox init_microservice.

DATA FLOW:
1. Captures caller CWD (BASTIEN_CALLER_CWD) and enforces 08-Squad-Agent/.venv pre-import.
2. Classifies daemon subcommands vs single-shot CLI utilities dynamically.
3. Delegates configuration, UniLog, trace, and WireTap initialization to init_microservice.

KEY PARAMETERS:
- config: Singleton AppConfig instance.
- config_data: Underlying configuration dictionary.
- logger: Singleton UniLog logger instance.
"""

from os import environ as osEnviron, execl as osExecl, name as osName
from pathlib import Path as pathPath
from sys import (
    argv as sysArgv,
    base_prefix as sysBasePrefix,
    exit as sysExit,
    prefix as sysPrefix,
    stderr as sysStderr,
)

# -----------------------------------------------------------------------------------------------
# 1. Caller CWD Capture & Local Virtual Environment Guard (Pre-Import)
# -----------------------------------------------------------------------------------------------
osEnviron.setdefault("BASTIEN_CALLER_CWD", str(pathPath.cwd()))

_repo_root = pathPath(__file__).resolve().parent.parent.parent
_venv_dir = _repo_root / ".venv"
if pathPath(sysPrefix).resolve() != _venv_dir.resolve():
    _venv_py = (_venv_dir / "Scripts" / "python.exe") if osName == "nt" else (_venv_dir / "bin" / "python")
    if _venv_py.is_file() and osEnviron.get("_BASTIEN_VENV_REEXEC") != str(_venv_dir.resolve()):
        osEnviron["_BASTIEN_VENV_REEXEC"] = str(_venv_dir.resolve())
        osEnviron.pop("PYTHONPATH", None)
        osExecl(str(_venv_py), str(_venv_py), *sysArgv)
    if not (pathPath(sysPrefix) != pathPath(sysBasePrefix) and (_venv_dir / "pyvenv.cfg").is_file()):
        sysStderr.write(
            f"ERROR [squad_agent]: Local Python virtual environment not found or incomplete at {_venv_dir}. "
            "Run 'make setup' first.\n"
        )
        sysExit(1)

# -----------------------------------------------------------------------------------------------
# 2. Dynamic Daemon vs Single-Shot CLI Classification & Canonical Toolbox Startup
# -----------------------------------------------------------------------------------------------
from microservice_toolbox import init_microservice as toolboxInitMicroservice

_DAEMON_SUBCOMMANDS = frozenset({"squad_agent", "controller", "discord_client"})

_cli_profile = None
for _idx in range(1, len(sysArgv) - 1):
    if sysArgv[_idx] == "--profile":
        _cli_profile = sysArgv[_idx + 1]
        break
    if sysArgv[_idx] == "-p" and sysArgv[_idx + 1] in ("standalone", "production", "docker", "local", "staging"):
        _cli_profile = sysArgv[_idx + 1]
        break

_cmd_slug = ""
if len(sysArgv) >= 2:
    _first_arg = sysArgv[1]
    _entry_name = pathPath(sysArgv[0]).name if sysArgv and sysArgv[0] else ""
    if _entry_name == "main.py" or (
        not _first_arg.startswith("-")
        and not _first_arg.endswith(".py")
        and "/" not in _first_arg
        and "\\" not in _first_arg
    ):
        _cand = _first_arg.replace("-", "_").lower()
        if _cand != "main.py" and not _cand.startswith("_"):
            _cmd_slug = _cand

_is_daemon_cmd = _cmd_slug in _DAEMON_SUBCOMMANDS
if osEnviron.get("DOCKER_ENV") == "true" and _is_daemon_cmd:
    _app_name = "squad-agent"
elif _cmd_slug:
    _app_name = f"squad_agent_{_cmd_slug}"
else:
    _app_name = "squad_agent"

_profile = _cli_profile if _cli_profile else (None if _is_daemon_cmd else "standalone")

_json_mode = "--json" in sysArgv or "-j" in sysArgv
if _json_mode:
    _lvl = "warning"
elif "-v" in sysArgv or "--verbose" in sysArgv:
    _lvl = "debug"
else:
    _lvl = None

_explicit_logger_profile = (osEnviron.get("APP_LOGGER_PROFILE") or osEnviron.get("LOGGER_PROFILE") or "").strip()
if _explicit_logger_profile:
    _logger_profile = _explicit_logger_profile
elif not _is_daemon_cmd:
    _logger_profile = "minimal"
    osEnviron.setdefault("LOGGER_PROFILE", "minimal")
else:
    _logger_profile = None

config, logger = toolboxInitMicroservice(
    _app_name,
    config_profile=_profile,
    logger_profile=_logger_profile,
    log_level=_lvl,
    file_path=__file__,
    input_args=[],
)
config_data = config.data

if config is None:
    raise RuntimeError("08-Squad-Agent bootstrap failed to initialize configuration")
if logger is None:
    raise RuntimeError("08-Squad-Agent bootstrap failed to initialize UniLog logger")



