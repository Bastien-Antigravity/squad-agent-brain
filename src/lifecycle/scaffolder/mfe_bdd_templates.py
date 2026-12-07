#!/usr/bin/env python
# coding:utf-8
# cli:allow-print

"""
ESSENTIAL PROCESS:
Generates standardized OpenMFE Web Component JavaScript bundles and Gherkin BDD feature
specifications for newly scaffolded Bastien-Antigravity microservices.

DATA FLOW:
1. Converts service slugs into BastienMFEElement Web Components wired to /api/v1/health & /api/v1/contracts.
2. Emits FEAT-001 Gherkin specifications under 02-Business-BDD and service hubs under 06-Microservices.

KEY PARAMETERS:
- name: Kebab-case microservice identifier.
- cap_name: Snake-case capability key.
- desc: Service mission description.
"""

from pathlib import Path as pathPath
from typing import Callable as typeCallable

from .workspace_wiring import _to_pascal_case

# -----------------------------------------------------------------------------------------------


def generate_openmfe_component_js(name: str, cap_name: str, desc: str) -> str:
    """Generates a standardized BastienMFEElement Web Component with dynamic Exchange Contract tabs."""
    class_name = _to_pascal_case(name) + "MFE"
    tag_name = f"{name}-mfe"
    tabs_id = f"{cap_name}-tabs-bar"
    panels_id = f"{cap_name}-panels-host"
    return f"""// ============================================================================
// Standardized OpenMFE Web Component for {name}
// Consumes authoritative Exchange Contracts from GET /api/v1/contracts via BastienMFEContracts.
// ============================================================================

class {class_name} extends (window.BastienMFEElement || HTMLElement) {{
    render() {{
        this.innerHTML = `
            <div class="openmfe-container">
                <div class="openmfe-kpi-grid">
                    <div class="openmfe-kpi-card">
                        <span class="openmfe-kpi-label"><i class="fa fa-heartbeat"></i> Status</span>
                        <span class="openmfe-kpi-val" id="{cap_name}-kpi-status">Checking...</span>
                        <span class="openmfe-kpi-sub">{desc}</span>
                    </div>
                    <div class="openmfe-kpi-card">
                        <span class="openmfe-kpi-label"><i class="fa fa-tag"></i> Version</span>
                        <span class="openmfe-kpi-val" id="{cap_name}-kpi-version">—</span>
                        <span class="openmfe-kpi-sub">VERSION.txt</span>
                    </div>
                    <div class="openmfe-kpi-card">
                        <span class="openmfe-kpi-label"><i class="fa fa-exchange"></i> Exchange Contracts</span>
                        <span class="openmfe-kpi-val" id="{cap_name}-kpi-contracts">—</span>
                        <span class="openmfe-kpi-sub">Authoritative Service Introspection</span>
                    </div>
                </div>

                <div class="openmfe-tabs-bar" id="{tabs_id}" role="tablist">
                    <button type="button" class="openmfe-tab-btn is-active" data-tab="overview" role="tab">
                        <i class="fa fa-tachometer"></i> Live Overview
                    </button>
                </div>

                <div id="{panels_id}">
                    <div class="openmfe-panel is-active" id="panel-overview">
                        <div class="openmfe-card">
                            <div class="openmfe-card__header">
                                <h4 class="openmfe-card__title"><i class="fa fa-sliders"></i> {name} Live Operations</h4>
                                <button type="button" class="openmfe-btn openmfe-btn--sm" id="{cap_name}-btn-refresh">
                                    <i class="fa fa-refresh"></i> Refresh
                                </button>
                            </div>
                            <div class="openmfe-card__body" id="{cap_name}-overview-body">
                                <p class="openmfe-text-muted"><i class="fa fa-spinner fa-spin"></i> Loading service telemetry...</p>
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        `;
    }}

    cacheDom() {{
        this.activeTab = this.activeTab || 'overview';
        this.dom = {{
            kpiStatus: this.querySelector('#{cap_name}-kpi-status'),
            kpiVersion: this.querySelector('#{cap_name}-kpi-version'),
            kpiContracts: this.querySelector('#{cap_name}-kpi-contracts'),
            tabsBar: this.querySelector('#{tabs_id}'),
            panelsHost: this.querySelector('#{panels_id}'),
            overviewBody: this.querySelector('#{cap_name}-overview-body'),
            btnRefresh: this.querySelector('#{cap_name}-btn-refresh')
        }};
    }}

    bindEvents() {{
        if (this.dom.btnRefresh) {{
            this.dom.btnRefresh.addEventListener('click', () => {{
                this.fetchHealth();
                this.loadContracts();
            }});
        }}
        if (this.dom.tabsBar) {{
            this.dom.tabsBar.querySelectorAll('.openmfe-tab-btn').forEach(btn => {{
                btn.addEventListener('click', () => this.switchTab(btn.getAttribute('data-tab') || 'overview'));
            }});
        }}
    }}

    switchTab(tabId) {{
        this.activeTab = tabId;
        if (!this.dom.tabsBar || !this.dom.panelsHost) return;
        this.dom.tabsBar.querySelectorAll('.openmfe-tab-btn').forEach(btn => {{
            btn.classList.toggle('is-active', btn.getAttribute('data-tab') === tabId);
        }});
        this.dom.panelsHost.querySelectorAll('.openmfe-panel').forEach(panel => {{
            panel.classList.toggle('is-active', panel.id === `panel-${{tabId}}`);
        }});
    }}

    onMount() {{
        this.fetchHealth();
        this.loadContracts();
        this.registerPoll(() => this.fetchHealth(), 5000);
    }}

    async fetchHealth() {{
        try {{
            const data = await this.apiFetch('/api/v1/health');
            if (this.dom.kpiStatus) this.dom.kpiStatus.textContent = (data && data.status) || 'Healthy';
            if (this.dom.kpiVersion && data && data.version) this.dom.kpiVersion.textContent = `v${{data.version}}`;
            if (this.dom.overviewBody) {{
                this.dom.overviewBody.innerHTML = `<pre class="openmfe-code-preview">${{JSON.stringify(data, null, 2)}}</pre>`;
            }}
        }} catch (err) {{
            if (this.dom.kpiStatus) this.dom.kpiStatus.textContent = 'Offline';
            if (this.showError && this.dom.overviewBody) {{
                this.showError(this.dom.overviewBody, `Health check failed: ${{err.message}}`, () => this.fetchHealth());
            }}
        }}
    }}

    async loadContracts() {{
        const helper = window.BastienMFEContracts;
        if (!helper || !this.dom.tabsBar || !this.dom.panelsHost) return;
        const envelope = await helper.fetchContracts({{
            primaryUrls: [this.apiUrl('/api/v1/contracts')],
            serviceName: '{cap_name}'
        }});
        if (this.dom.kpiContracts) {{
            const count = Array.isArray(envelope.contracts) ? envelope.contracts.length : 0;
            this.dom.kpiContracts.textContent = envelope.reliable ? `${{count}} contract(s)` : 'Unavailable';
        }}
        helper.mountContractTabs({{
            rootEl: this,
            tabsBarEl: this.dom.tabsBar,
            panelsHostEl: this.dom.panelsHost,
            envelope,
            activeTab: this.activeTab,
            onSwitchTab: (tab) => this.switchTab(tab),
            onRetry: () => this.loadContracts()
        }});
    }}
}}

if (window.BastienMFEElement && typeof window.BastienMFEElement.register === 'function') {{
    window.BastienMFEElement.register('{tag_name}', {class_name});
}} else if (typeof customElements !== 'undefined' && !customElements.get('{tag_name}')) {{
    customElements.define('{tag_name}', {class_name});
}}
"""


# -----------------------------------------------------------------------------------------------


def generate_bdd_spec_impl(
    *,
    brain_dir: pathPath,
    name: str,
    desc: str,
    dry_run: bool,
    create_file_fn: typeCallable,
) -> None:
    """Generates the initial BDD behavior specification note in 02-Business-BDD and service spec in 06-Microservices."""
    bdd_dir = brain_dir / "02-Business-BDD" / "02-Behavior-Specs" / name
    feat_file = bdd_dir / "FEAT-001-Initialization.md"

    content = f"""---
microservice: {name}
type: note
status: active
tags:
- '#service/{name}'
- '#type/note'
- '#state/active'
- '#zone/3-fleet'
---
# FEAT-001: Initialization & Lifecycle Management

*Back-link: [[{name}/README|⬅️ {name}]]*
---

# Feature: Service Bootstrap & Health Supervision

## 🎯 Business Intent
- **User Story**: As a platform operator, I want `{name}` to bootstrap reliably using microservice-toolbox and report health status so that the fleet orchestrator and watchdog-agent can supervise it.
- **Problem Solved**: Eliminates configuration drift, unmonitored crashes, and unhandled SIGINT/SIGTERM terminations.

## 🎬 Scenarios (Gherkin)

### Scenario 1: Clean Startup with Valid Configuration
- **Given** the ecosystem configuration file `standalone.yaml` is present
- **When** `{name}` is launched
- **Then** it must connect to required capabilities without panicking
- **And** it must log an initial startup confirmation via universal-logger
- **And** it must register cleanly with the process lifecycle manager

### Scenario 2: Graceful Termination on OS Signal
- **Given** `{name}` is running
- **When** a SIGINT or SIGTERM signal is received
- **Then** the service must execute all registered shutdown hooks
- **And** it must flush active log buffers
- **And** it must exit with status code 0

## 🛠️ Technical Constraints
- **Bootstrap**: MUST initialize via `microservice-toolbox`.
- **Secrets**: MUST decrypt any `ENC(...)` parameters on demand.
"""
    create_file_fn(feat_file, content, dry_run)

    if (brain_dir / "06-Microservices").is_dir():
        svc_doc = brain_dir / "06-Microservices" / f"{name}.md"
        svc_doc_content = f"""---
microservice: {name}
type: specification
status: active
tags:
- '#service/{name}'
- '#type/specification'
- '#state/active'
- '#zone/3-fleet'
---
# 📦 Microservice Specification: {name}

## 🎯 Mission
{desc}

## 🔗 Behavioral Specifications
- [[02-Business-BDD/02-Behavior-Specs/{name}/FEAT-001-Initialization|FEAT-001: Initialization & Lifecycle Management]]
"""
        create_file_fn(svc_doc, svc_doc_content, dry_run)
