---
microservice: squad-agent-brain
type: documentation
status: active
tags:
- '#service/squad-agent-brain'
- '#type/documentation'
- '#state/active'
- '#zone/3-fleet'
---
# 🤝 Contributing to 08-Squad-Agent (`squad-agent-brain`)

Welcome to the **Engine Room** of the Bastien-Antigravity AI Squad and Knowledge Management System.

All Python coding rules (Triple-Block headers, 95-dash dividers, granular camelCase stdlib/external imports, local `.venv` execution, and portable `pathlib` path handling) are defined authoritatively in [[07-Core-KMS/Role-Prompts/03-Developer/Squad/Python-Integration-Specialist]] — do not duplicate those rules here.

---

## 🛠️ Adding a New CLI Command

Place new CLI command modules in the matching themed package under `src/` (`src/auditing/`, `src/core/`, `src/fleet/`, `src/lifecycle/`, or `src/maintenance/`).

### 1. Bootstrapping & Entrypoint Pattern
Rely on `08-Squad-Agent/.venv` and `microservice_toolbox.utils.bootstrap.bootstrap_microservice` (never climb upward with manual `sys.path` loops or call legacy `lib.bootstrap.ensure_virtualenv`):

```python
#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
[Concise description of what the command does]

DATA FLOW:
1. [Input]
2. [Processing]
3. [Output]

KEY PARAMETERS:
- [param]: [description]
"""

from pathlib import Path as pathPath

from microservice_toolbox.utils.bootstrap import bootstrap_microservice
bootstrap_microservice(__file__, app_name="squad_agent_my_command")

from src.lib.orchestration_lib import get_config, get_logger

# -----------------------------------------------------------------------------------------------


def main() -> None:
    config = get_config()
    logger = get_logger("MyCommand")
    logger.info(f"MyCommand : initialized (version {config.get_version()})")


if __name__ == "__main__":
    main()
```

### 2. Router Integration & Verification
1. Register the CLI alias in `COMMANDS_MAP` inside [main.py](main.py) and update the command table in [README.md](README.md).
2. Add unit tests under `tests/`.
3. Verify strictly inside the local `.venv`:
   ```bash
   cd 08-Squad-Agent
   make setup   # first time or when requirements.txt changes
   make verify  # runs ruff, validate_compliance.py, and pytest inside .venv
   ```

---

## 🤖 Adding a New AI Client Wrapper

AI client wrappers live under `src/clients/`.

1. Implement the client's API connection and session management logic adhering to [[07-Core-KMS/Role-Prompts/03-Developer/Squad/Python-Integration-Specialist]].
2. Register the client inside the `CLIENTS` mapping in `src/clients/registry.py`.
