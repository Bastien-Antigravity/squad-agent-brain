// =============================================================================
// ESSENTIAL PROCESS:
// OpenMFE web component for 08-Squad-Agent (<squad-agent-mfe>), encapsulating
// autonomous agent mode switching, subcommand execution streaming, interactive
// collaborative chat, and dynamic exchange contract inspection.
//
// DATA FLOW:
// 1. Input: Fetches status, active mode, commands, chat history/SSE, and contracts.
// 2. Logic: Inherits BastienMFEElement lifecycle and renders shared openmfe-components UI.
// 3. Output: Dispatches CSRF-authenticated REST mutations and streams live outputs.
//
// KEY PARAMETERS:
// - SquadAgentMFE: Standardized OpenMFE component (<squad-agent-mfe>).
// - Complies strictly with Bastien UI tokens and openmfe-components.css (Light DOM).
// =============================================================================

(function () {
    'use strict';

const BaseElementClass = (typeof window !== 'undefined' && window.BastienMFEElement)
    ? window.BastienMFEElement
    : class extends (typeof HTMLElement !== 'undefined' ? HTMLElement : class {}) {
        constructor() {
            super();
            this.baseUrl = '';
            this.pollTimers = [];
            this.dom = {};
            this.state = 'IDLE';
            this.logger = (typeof window !== 'undefined' && window.BastienLogger)
                ? window.BastienLogger.get('squad-agent-mfe')
                : console;
        }
        connectedCallback() {
            let origin = this.getAttribute('base-url') || (typeof window !== 'undefined' && window.location ? window.location.origin : '');
            if (origin.endsWith('/')) origin = origin.slice(0, -1);
            this.baseUrl = origin;
            this.render();
            this.cacheDom();
            this.bindEvents();
            this.onMount();
        }
        disconnectedCallback() {
            this.clearPollTimers();
            this.onUnmount();
        }
        clearPollTimers() {
            if (this.pollTimers) this.pollTimers.forEach(t => clearInterval(t));
            this.pollTimers = [];
        }
        escapeHTML(str) {
            if (str === null || str === undefined) return '';
            return String(str).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
        }
        showToast(msg, variant = 'info') {
            console.log(`[SquadAgentMFE:${variant}] ${msg}`);
        }
        async apiFetchRaw(endpoint, options = {}) {
            const clean = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;
            const method = String(options.method || 'GET').toUpperCase();
            const headers = { 'Accept': 'application/json', ...(options.headers || {}) };
            if (['POST', 'PUT', 'DELETE', 'PATCH'].includes(method) && !headers['X-CSRF-Token'] && typeof window !== 'undefined' && window.CSRF_TOKEN) {
                headers['X-CSRF-Token'] = window.CSRF_TOKEN;
            }
            if (typeof options.body === 'string' && !headers['Content-Type']) {
                headers['Content-Type'] = 'application/json';
            }
            const opts = { ...options, method, headers };
            let res = await fetch(`${this.baseUrl}${clean}`, opts).catch(() => null);
            if ((!res || !res.ok) && typeof window !== 'undefined' && window.location && this.baseUrl !== window.location.origin) {
                res = await fetch(`${window.location.origin}${clean}`, opts).catch(() => null);
            }
            const data = res ? await res.json().catch(() => null) : null;
            return { ok: Boolean(res && res.ok), status: res ? res.status : 0, data, response: res };
        }
        render() {}
        cacheDom() {}
        bindEvents() {}
        onMount() {}
        onUnmount() {}
    };

class SquadAgentMFE extends BaseElementClass {
    constructor() {
        super();
        this.activeTab = 'chat';
        this.statusData = { healthy: false, status: 'Offline', version: 'N/A', timestamp: 0 };
        this.activeMode = { mode: '4', name: 'Direct-Action', description: '' };
        this.commands = [];
        this.brains = [];
        this.eventSource = null;
        this.chatEventSource = null;

        const savedBrain = typeof localStorage !== 'undefined' ? localStorage.getItem('squad_agent_selected_brain') : null;
        this.selectedBrainId = savedBrain || '';
        const savedActive = typeof localStorage !== 'undefined' ? localStorage.getItem('squad_agent_active_session') : null;
        const savedListRaw = typeof localStorage !== 'undefined' ? localStorage.getItem('squad_agent_session_list') : null;
        this.activeSessionId = savedActive || 'squad_sync_session';
        try {
            this.sessions = JSON.parse(savedListRaw || '["squad_sync_session", "feature_dev_1", "qa_audit_1"]');
        } catch (e) {
            this.sessions = ['squad_sync_session', 'feature_dev_1', 'qa_audit_1'];
        }
        if (!Array.isArray(this.sessions) || !this.sessions.includes(this.activeSessionId)) {
            this.sessions = [this.activeSessionId, ...(Array.isArray(this.sessions) ? this.sessions : [])];
        }
        this.isProcessing = false;
    }

    onMount() {
        this.logger.info('SquadAgentMFE mounted into DOM', { baseUrl: this.baseUrl, session: this.activeSessionId });
        this.loadAll();
        this.renderSessionList();
        this.loadChatHistory(this.activeSessionId).then(() => {
            this.startChatStream(this.activeSessionId);
        });
    }

    onUnmount() {
        if (this.eventSource) {
            this.eventSource.close();
            this.eventSource = null;
        }
        if (this.chatEventSource) {
            this.chatEventSource.close();
            this.chatEventSource = null;
        }
    }

    async loadAll() {
        await Promise.all([
            this.loadStatus(),
            this.loadActiveMode(),
            this.loadCommands(),
            this.loadBrains(),
            this.loadContracts()
        ]);
        this.updateUI();
    }

    async loadBrains() {
        const res = await this.apiFetchRaw('/api/v1/squad/brains');
        if (res.ok && res.data && res.data.success && Array.isArray(res.data.brains)) {
            this.brains = res.data.brains;
            const validIds = this.brains.map(b => b.brain_id);
            if (!this.selectedBrainId || !validIds.includes(this.selectedBrainId)) {
                this.selectedBrainId = res.data.active_brain_id || (this.brains[0] ? this.brains[0].brain_id : 'obsidian-brain');
            }
        }
    }

    async reloadBrains() {
        const res = await this.apiFetchRaw('/api/v1/squad/brains/reload', { method: 'POST' });
        if (res.ok && res.data && res.data.success) {
            this.brains = Array.isArray(res.data.brains) ? res.data.brains : this.brains;
            const added = Array.isArray(res.data.added_agents) ? res.data.added_agents.length : 0;
            this.showToast(`Brains reloaded (${this.brains.length} workspace(s), +${added} agent(s))`, 'success');
            this.updateUI();
        } else {
            this.showToast('Failed to reload brains/workspaces.', 'error');
        }
    }

    getSelectedBrainEntry() {
        const activeId = this.selectedBrainId || this.statusData.brain_id || 'obsidian-brain';
        return this.brains.find(b => b.brain_id === activeId) || null;
    }

    async switchBrain(brainId) {
        if (!brainId || this.selectedBrainId === brainId) return;
        this.selectedBrainId = brainId;
        if (typeof localStorage !== 'undefined') {
            localStorage.setItem('squad_agent_selected_brain', brainId);
        }
        this.updateUI();
        await this.loadChatHistory(this.activeSessionId);
        this.startChatStream(this.activeSessionId);
    }

    async loadContracts() {
        const contractsApi = typeof window !== 'undefined' ? window.BastienMFEContracts : null;
        if (!contractsApi || !this.dom.tabsBar || !this.dom.container) return;
        const origin = (typeof window !== 'undefined' && window.location) ? window.location.origin : '';
        const base = this.baseUrl || origin;
        const envelope = await contractsApi.fetchContracts({
            primaryUrls: [`${base}/api/v1/contracts`],
            serviceName: 'squad_agent',
            origin
        });
        contractsApi.mountContractTabs({
            rootEl: this,
            tabsBarEl: this.dom.tabsBar,
            panelsHostEl: this.dom.container,
            envelope,
            activeTab: this.activeTab,
            onSwitchTab: (tab) => this.switchTab(tab),
            onRetry: () => this.loadContracts()
        });
    }

    switchTab(tabName) {
        this.activeTab = tabName;
        this.querySelectorAll('#squad-tabs-bar .openmfe-tab-btn').forEach(btn => {
            btn.classList.toggle('is-active', btn.dataset.tab === tabName);
        });
        this.querySelectorAll('.openmfe-container > .openmfe-panel').forEach(panel => {
            panel.classList.toggle('is-active', panel.id === `panel-${tabName}`);
        });
    }

    async loadStatus() {
        const res = await this.apiFetchRaw('/api/v1/status');
        if (res.ok && res.data) {
            this.statusData = res.data;
        } else if (res.status > 0) {
            this.statusData.healthy = false;
            this.statusData.status = 'Degraded';
        } else {
            this.statusData.healthy = false;
            this.statusData.status = 'Offline';
        }
    }

    async loadActiveMode() {
        const res = await this.apiFetchRaw('/api/v1/squad/active-mode');
        if (res.ok && res.data && res.data.success) {
            this.activeMode = {
                mode: res.data.mode,
                name: res.data.name,
                description: res.data.description
            };
        }
    }

    async loadCommands() {
        const res = await this.apiFetchRaw('/api/v1/squad/commands');
        if (res.ok && res.data && res.data.success && Array.isArray(res.data.commands)) {
            this.commands = res.data.commands;
        }
    }

    render() {
        this.innerHTML = `
        <div class="openmfe-container">
            <div class="openmfe-toolbar">
                <div class="openmfe-toolbar__title">
                    <i class="fa fa-users" style="color: #10b981;"></i>
                    <span>Squad Control Centre</span>
                    <span id="status-badge" class="openmfe-badge openmfe-badge--offline">
                        <span class="openmfe-dot openmfe-dot--offline"></span>
                        <span id="status-text">Connecting...</span>
                    </span>
                </div>
                <div class="openmfe-toolbar__actions">
                    <select id="brain-selector" class="openmfe-form-input" style="min-width:170px; padding:4px 8px; font-size:0.75rem;" aria-label="Target Brain or Workspace"></select>
                    <button id="reload-brains-btn" class="openmfe-btn openmfe-btn--sm openmfe-btn--outline" type="button" title="Reload external brains and repositories"><i class="fa fa-refresh"></i></button>
                    <span id="chat-brain-badge" class="openmfe-badge openmfe-badge--info">Brain: obsidian-brain</span>
                    <span id="chat-live-status" class="openmfe-badge openmfe-badge--success">Live SSE Active</span>
                </div>
            </div>

            <div id="github-token-banner" class="openmfe-card" style="display:none; margin-bottom:16px; border-color:rgba(244,63,94,0.45);">
                <div class="openmfe-card__body" style="color:var(--color-danger, #fb7185); font-size:0.875rem;">
                    <strong>GitHub Authentication Token ($GITHUB_TOKEN) Missing — Squad Disabled</strong>
                    <div style="margin-top:4px; color:var(--color-text-secondary, #cbd5e1); font-size:0.8125rem;">
                        Configure <code>GITHUB_TOKEN</code> in the host environment to enable git operations and squad workflows.
                    </div>
                </div>
            </div>

            <div class="openmfe-tabs-bar" id="squad-tabs-bar" role="tablist">
                <button class="openmfe-tab-btn is-active" data-tab="chat" type="button">
                    <i class="fa fa-comments"></i> Squad Chat
                </button>
                <button class="openmfe-tab-btn" data-tab="runner" type="button">
                    <i class="fa fa-terminal"></i> Command Control
                </button>
            </div>

            <div class="openmfe-panel is-active" id="panel-chat">
                <div class="openmfe-chat-layout">
                    <div class="openmfe-chat-sidebar">
                        <div style="display:flex; justify-content:space-between; align-items:center;">
                            <strong style="font-size:0.8125rem; color:var(--color-text-muted, #94a3b8); text-transform:uppercase;">Sessions</strong>
                            <button id="new-session-btn" class="openmfe-btn openmfe-btn--sm openmfe-btn--outline" type="button">+ New</button>
                        </div>
                        <div id="session-list" style="display:flex; flex-direction:column; gap:6px; overflow-y:auto;"></div>
                    </div>

                    <div class="openmfe-chat-main">
                        <div style="display:flex; justify-content:space-between; align-items:center; padding:10px 14px; border-bottom:1px solid var(--color-border-subtle, rgba(255,255,255,0.08));">
                            <span id="current-session-label" style="font-size:0.8125rem;">Session: <strong>squad_sync_session</strong></span>
                        </div>

                        <div id="chat-messages" class="openmfe-chat-window">
                            <div class="openmfe-chat-bubble">
                                <div>
                                    <div style="font-size:0.75rem; font-weight:700; color:var(--color-text-muted, #94a3b8);">SYSTEM</div>
                                    <div style="margin-top:4px; font-size:0.875rem;">Welcome to the AI Squad Chat room. Select a target Brain/Workspace above, then type a goal or mention an agent (@orchestrator, @developer, @qa, @architect, @oracle).</div>
                                </div>
                            </div>
                        </div>

                        <div class="openmfe-chip-bar">
                            <span class="openmfe-chip agent-chip" data-tag="@orchestrator ">@orchestrator</span>
                            <span class="openmfe-chip agent-chip" data-tag="@developer ">@developer</span>
                            <span class="openmfe-chip agent-chip" data-tag="@qa ">@qa</span>
                            <span class="openmfe-chip agent-chip" data-tag="@architect ">@architect</span>
                            <span class="openmfe-chip agent-chip" data-tag="@fleetcommander ">@fleetcommander</span>
                            <span class="openmfe-chip agent-chip" data-tag="@sentinel ">@sentinel</span>
                            <span class="openmfe-chip agent-chip" data-tag="@oracle ">@oracle</span>
                            <span class="openmfe-chip agent-chip" data-tag="@docindexer ">@docindexer</span>
                            <span class="openmfe-chip agent-chip" data-tag="@codeindexer ">@codeindexer</span>
                            <span class="openmfe-chip agent-chip" data-tag="@autorepair ">@autorepair</span>
                        </div>

                        <div style="display:flex; gap:8px; padding:12px 14px; border-top:1px solid var(--color-border-subtle, rgba(255,255,255,0.08));">
                            <input type="text" id="chat-input-box" class="openmfe-form-input" placeholder="Ask the squad or target @agent..." style="flex:1;">
                            <button id="chat-send-btn" class="openmfe-btn openmfe-btn--primary" type="button">Send</button>
                        </div>
                    </div>
                </div>
            </div>

            <div class="openmfe-panel" id="panel-runner">
                <div class="openmfe-kpi-grid" style="grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));">
                    <div class="openmfe-card">
                        <div class="openmfe-card__header">
                            <h4 class="openmfe-card__title"><i class="fa fa-sliders"></i> Active Squad Mode</h4>
                        </div>
                        <div class="openmfe-card__body" id="mode-selector" style="display:flex; flex-direction:column; gap:8px;">
                            <button type="button" class="openmfe-btn openmfe-btn--outline mode-item" data-mode="1" style="justify-content:space-between;"><span>Spec-First</span><small>High safety, BDD mandatory</small></button>
                            <button type="button" class="openmfe-btn openmfe-btn--outline mode-item" data-mode="2" style="justify-content:space-between;"><span>Free-Labs</span><small>High speed, experimentation</small></button>
                            <button type="button" class="openmfe-btn openmfe-btn--outline mode-item" data-mode="3" style="justify-content:space-between;"><span>Fleet-Commander</span><small>Global sync, multi-repo</small></button>
                            <button type="button" class="openmfe-btn openmfe-btn--outline mode-item" data-mode="4" style="justify-content:space-between;"><span>Direct-Action</span><small>Direct execution path</small></button>
                        </div>
                    </div>

                    <div class="openmfe-card">
                        <div class="openmfe-card__header">
                            <h4 class="openmfe-card__title"><i class="fa fa-cogs"></i> Subcommand Execution</h4>
                        </div>
                        <div class="openmfe-card__body" style="display:flex; flex-direction:column; gap:8px;">
                            <input type="text" id="cmd-args-input" class="openmfe-form-input" placeholder="Optional CLI args (e.g., --fleet or --repo web-interface)..." style="font-size:0.8125rem;">
                            <div id="commands-list" style="display:flex; flex-direction:column; gap:8px; max-height:260px; overflow-y:auto;">
                                <div style="color:var(--color-text-muted, #94a3b8); font-size:0.8125rem;">Loading command manifest...</div>
                            </div>
                        </div>
                    </div>
                </div>

                <div class="openmfe-terminal" style="margin-top:16px;">
                    <div class="openmfe-terminal__header">
                        <div style="display:flex; align-items:center; gap:8px;">
                            <span class="openmfe-terminal__dot openmfe-terminal__dot--red"></span>
                            <span class="openmfe-terminal__dot openmfe-terminal__dot--yellow"></span>
                            <span class="openmfe-terminal__dot openmfe-terminal__dot--green"></span>
                            <span class="openmfe-terminal__title">live_execution_feed.log</span>
                        </div>
                        <button id="btn-clear-term" class="openmfe-btn openmfe-btn--sm openmfe-btn--outline" type="button">Clear Log</button>
                    </div>
                    <div id="terminal-body" class="openmfe-terminal__body" style="min-height:240px; max-height:420px;">
                        <div>[SYSTEM] Ready for command dispatch. Select a command above to execute.</div>
                    </div>
                </div>
            </div>
        </div>`;
    }

    cacheDom() {
        this.dom = {
            container: this.querySelector('.openmfe-container'),
            tabsBar: this.querySelector('#squad-tabs-bar'),
            statusBadge: this.querySelector('#status-badge'),
            statusText: this.querySelector('#status-text'),
            ghBanner: this.querySelector('#github-token-banner'),
            commandsList: this.querySelector('#commands-list'),
            terminalBody: this.querySelector('#terminal-body'),
            chatMessages: this.querySelector('#chat-messages'),
            chatInputBox: this.querySelector('#chat-input-box'),
            chatSendBtn: this.querySelector('#chat-send-btn'),
            newSessionBtn: this.querySelector('#new-session-btn'),
            sessionList: this.querySelector('#session-list'),
            currentSessionLabel: this.querySelector('#current-session-label'),
            chatLiveStatus: this.querySelector('#chat-live-status'),
            brainBadge: this.querySelector('#chat-brain-badge'),
            brainSelector: this.querySelector('#brain-selector'),
            reloadBrainsBtn: this.querySelector('#reload-brains-btn'),
            cmdArgsInput: this.querySelector('#cmd-args-input')
        };
    }

    bindEvents() {
        this.querySelectorAll('#squad-tabs-bar .openmfe-tab-btn').forEach(btn => {
            btn.addEventListener('click', () => this.switchTab(btn.dataset.tab));
        });

        if (this.dom.brainSelector) {
            this.dom.brainSelector.addEventListener('change', (e) => {
                this.switchBrain(e.target.value);
            });
        }
        if (this.dom.reloadBrainsBtn) {
            this.dom.reloadBrainsBtn.addEventListener('click', () => this.reloadBrains());
        }

        const clearBtn = this.querySelector('#btn-clear-term');
        if (clearBtn && this.dom.terminalBody) {
            clearBtn.addEventListener('click', () => {
                this.dom.terminalBody.innerHTML = '<div>[SYSTEM] Terminal logs cleared.</div>';
            });
        }

        this.querySelectorAll('.mode-item').forEach(item => {
            item.addEventListener('click', () => this.switchMode(item.dataset.mode));
        });

        if (this.dom.newSessionBtn) {
            this.dom.newSessionBtn.addEventListener('click', () => {
                const sessionName = typeof prompt === 'function'
                    ? prompt('Enter new session name (e.g., feature_dev_2):', `session_${Date.now().toString().slice(-4)}`)
                    : `session_${Date.now().toString().slice(-4)}`;
                if (sessionName && sessionName.trim()) {
                    const cleanName = sessionName.trim().replace(/\s+/g, '_');
                    if (!this.sessions.includes(cleanName)) {
                        this.sessions.push(cleanName);
                        if (typeof localStorage !== 'undefined') {
                            localStorage.setItem('squad_agent_session_list', JSON.stringify(this.sessions));
                        }
                    }
                    this.switchSession(cleanName);
                }
            });
        }

        this.querySelectorAll('.agent-chip').forEach(chip => {
            chip.addEventListener('click', () => {
                if (!this.dom.chatInputBox) return;
                const tag = chip.dataset.tag;
                if (!this.dom.chatInputBox.value.includes(tag.trim())) {
                    this.dom.chatInputBox.value = tag + this.dom.chatInputBox.value;
                }
                this.dom.chatInputBox.focus();
            });
        });

        if (this.dom.chatSendBtn && this.dom.chatInputBox) {
            const sendMsg = async () => {
                const text = this.dom.chatInputBox.value.trim();
                if (!text) return;
                this.dom.chatInputBox.value = '';
                await this.handleUserSend(text);
            };
            this.dom.chatSendBtn.addEventListener('click', sendMsg);
            this.dom.chatInputBox.addEventListener('keydown', (e) => {
                if (e.key === 'Enter') sendMsg();
            });
        }
    }

    renderSessionList() {
        const list = this.dom.sessionList;
        if (!list) return;
        list.innerHTML = '';
        this.sessions.forEach(sessId => {
            const item = document.createElement('button');
            item.type = 'button';
            item.className = `openmfe-btn openmfe-btn--sm ${sessId === this.activeSessionId ? 'openmfe-btn--primary' : 'openmfe-btn--outline'}`;
            item.style.justifyContent = 'flex-start';
            item.textContent = sessId;
            item.addEventListener('click', () => this.switchSession(sessId));
            list.appendChild(item);
        });
        if (this.dom.currentSessionLabel) {
            this.dom.currentSessionLabel.innerHTML = `Session: <strong>${this.escapeHTML(this.activeSessionId)}</strong>`;
        }
    }

    async switchSession(sessionId) {
        if (this.activeSessionId === sessionId) return;
        this.activeSessionId = sessionId;
        if (typeof localStorage !== 'undefined') {
            localStorage.setItem('squad_agent_active_session', sessionId);
        }
        this.renderSessionList();
        await this.loadChatHistory(this.activeSessionId);
        this.startChatStream(this.activeSessionId);
    }

    async switchMode(mode) {
        if (this.statusData.github_configured === false) {
            this.printTerminalLine('[ERROR] Cannot switch mode: Squad Agent is disabled (missing GITHUB_TOKEN).');
            return;
        }
        const res = await this.apiFetchRaw('/api/v1/squad/active-mode', {
            method: 'POST',
            body: JSON.stringify({ mode })
        });
        if (res.ok && res.data && res.data.success) {
            this.printTerminalLine(`[SYSTEM] Mode switched: ${res.data.message}`);
            this.showToast(`Switched mode: ${res.data.message}`, 'success');
            await this.loadActiveMode();
            this.updateUI();
        } else {
            const msg = (res.data && res.data.message) || `HTTP ${res.status || 'network error'}`;
            this.printTerminalLine(`[SYSTEM] Mode switch failed: ${msg}`);
            this.showToast(`Mode switch failed: ${msg}`, 'error');
        }
    }

    runCommand(cmdName) {
        if (this.statusData.github_configured === false) {
            this.printTerminalLine(`[ERROR] Cannot execute "${cmdName}": Squad Agent is disabled (missing GITHUB_TOKEN).`);
            return;
        }
        if (this.eventSource) this.eventSource.close();
        if (this.dom.terminalBody) this.dom.terminalBody.innerHTML = '';
        const rawArgs = this.dom.cmdArgsInput ? this.dom.cmdArgsInput.value.trim() : '';
        const query = rawArgs ? `?args=${encodeURIComponent(rawArgs)}` : '';
        this.printTerminalLine(`[SYSTEM] Connecting to stream for subcommand "${cmdName}${rawArgs ? ' ' + rawArgs : ''}"...`);

        this.eventSource = new EventSource(`${this.baseUrl}/api/v1/squad/run/${encodeURIComponent(cmdName)}${query}`);
        this.eventSource.onmessage = (event) => {
            this.printTerminalLine(event.data);
        };
        this.eventSource.onerror = () => {
            this.printTerminalLine('[SYSTEM] EventSource stream closed.');
            if (this.eventSource) {
                this.eventSource.close();
                this.eventSource = null;
            }
        };
    }

    printTerminalLine(text) {
        const body = this.dom.terminalBody;
        if (!body) return;
        const line = document.createElement('div');
        line.textContent = text;
        body.appendChild(line);
        body.scrollTop = body.scrollHeight;
    }

    async loadChatHistory(sessionId) {
        const activeBrain = this.selectedBrainId || this.statusData.brain_id || '';
        const brainQuery = activeBrain ? `?brain_id=${encodeURIComponent(activeBrain)}` : '';
        const res = await this.apiFetchRaw(`/api/v1/squad/chat/${encodeURIComponent(sessionId)}${brainQuery}`);
        const chatMessages = this.dom.chatMessages;
        if (!res.ok || !res.data || !chatMessages) return;
        chatMessages.innerHTML = `
            <div class="openmfe-chat-bubble">
                <div>
                    <div style="font-size:0.75rem; font-weight:700; color:var(--color-text-muted, #94a3b8);">SYSTEM</div>
                    <div style="margin-top:4px; font-size:0.875rem;">Session <strong>${this.escapeHTML(sessionId)}</strong> loaded (${this.escapeHTML(activeBrain || 'obsidian-brain')}). Ask the squad to implement, test, or review code.</div>
                </div>
            </div>`;
        if (res.data.success && Array.isArray(res.data.history)) {
            res.data.history.forEach(msg => this.appendChatMessage(msg));
        }
    }

    startChatStream(sessionId) {
        if (this.chatEventSource) this.chatEventSource.close();
        const activeBrain = this.selectedBrainId || this.statusData.brain_id || '';
        const brainQuery = activeBrain ? `?brain_id=${encodeURIComponent(activeBrain)}` : '';
        this.chatEventSource = new EventSource(`${this.baseUrl}/api/v1/squad/chat/stream/${encodeURIComponent(sessionId)}${brainQuery}`);
        this.chatEventSource.onmessage = (event) => {
            try {
                const msg = JSON.parse(event.data);
                if (msg.event === 'connected') {
                    if (this.dom.chatLiveStatus) {
                        const target = msg.brain_id || this.statusData.brain_id || 'root';
                        this.dom.chatLiveStatus.className = 'openmfe-badge openmfe-badge--success';
                        this.dom.chatLiveStatus.textContent = `Connected (${target})`;
                    }
                    return;
                }
                this.removeThinkingIndicator();
                this.updateLastUserBadge('delivered');
                this.setProcessingState(false);
                this.appendChatMessage(msg);
            } catch (e) {
                this.logger.error('Failed to parse SSE chat message:', e);
                this.setProcessingState(false);
            }
        };
        this.chatEventSource.onerror = () => {
            this.setProcessingState(false);
        };
    }

    async handleUserSend(text) {
        if (this.statusData.github_configured === false) {
            this.appendChatMessage({
                sender: 'system',
                content: 'Squad Agent is disabled: GITHUB_TOKEN is not configured.'
            });
            return;
        }
        const msgId = 'user_msg_' + Date.now();
        this.setProcessingState(true);
        this.appendChatMessage({ id: msgId, sender: 'user', content: text, status: 'sending' });

        const activeBrain = this.selectedBrainId || this.statusData.brain_id || undefined;
        const brainEntry = this.getSelectedBrainEntry();
        const payload = {
            message: text,
            brain_id: activeBrain
        };
        if (brainEntry && !brainEntry.is_primary) {
            payload.task_context = {
                target_brain_id: brainEntry.brain_id,
                target_workspace_path: brainEntry.workspace_path,
                target_vault_path: brainEntry.vault_path,
                workspace_kind: brainEntry.workspace_kind || 'domain_brain',
                fleet_mode: 'docker',
                handoff_hops: 0
            };
        }

        const res = await this.apiFetchRaw(`/api/v1/squad/chat/${encodeURIComponent(this.activeSessionId)}`, {
            method: 'POST',
            body: JSON.stringify(payload)
        });

        if (res.ok) {
            this.updateUserBadge(msgId, 'processing');
            this.showThinkingIndicator('Squad AI', 'Analyzing workspace context & executing agent pipeline...');
        } else {
            this.updateUserBadge(msgId, 'error');
            this.setProcessingState(false);
            this.showToast('Failed to dispatch message to Squad Agent.', 'error');
        }
    }

    setProcessingState(isProcessing) {
        this.isProcessing = isProcessing;
        const sendBtn = this.dom.chatSendBtn;
        const inputBox = this.dom.chatInputBox;
        const statusLabel = this.dom.chatLiveStatus;
        const isGhConfigured = this.statusData.github_configured !== false;

        if (sendBtn) {
            sendBtn.disabled = !isGhConfigured || isProcessing;
            sendBtn.textContent = !isGhConfigured ? 'Send' : (isProcessing ? 'Processing...' : 'Send');
        }
        if (inputBox) {
            inputBox.disabled = !isGhConfigured || isProcessing;
            if (isGhConfigured && !isProcessing && typeof inputBox.focus === 'function') {
                inputBox.focus();
            }
        }
        if (statusLabel) {
            if (!isGhConfigured) {
                statusLabel.className = 'openmfe-badge openmfe-badge--error';
                statusLabel.textContent = 'Squad Disabled (No GitHub Token)';
            } else if (isProcessing) {
                statusLabel.className = 'openmfe-badge openmfe-badge--warning';
                statusLabel.textContent = 'Task Processing Active';
            } else {
                statusLabel.className = 'openmfe-badge openmfe-badge--success';
                statusLabel.textContent = 'Live SSE Ready';
            }
        }
    }

    showThinkingIndicator(agentName = 'Squad AI', stepText = 'Analyzing prompt & generating turn...') {
        this.removeThinkingIndicator();
        const chatMessages = this.dom.chatMessages;
        if (!chatMessages) return;
        const thinking = document.createElement('div');
        thinking.id = 'agent-thinking-indicator';
        thinking.className = 'openmfe-chat-bubble';
        thinking.innerHTML = `
            <div style="flex:1;">
                <div style="display:flex; justify-content:space-between; font-size:0.75rem; font-weight:700; color:var(--color-text-muted, #94a3b8);">
                    <span>${this.escapeHTML(agentName)}</span>
                    <span class="openmfe-badge openmfe-badge--warning">Processing</span>
                </div>
                <div style="margin-top:4px; font-size:0.875rem;">
                    <strong>${this.escapeHTML(stepText)}</strong>
                    <div style="font-size:0.75rem; color:var(--color-text-muted, #94a3b8); margin-top:4px;">
                        <i class="fa fa-spinner fa-spin"></i> Evaluating workspace context...
                    </div>
                </div>
            </div>`;
        chatMessages.appendChild(thinking);
        chatMessages.scrollTop = chatMessages.scrollHeight;
    }

    removeThinkingIndicator() {
        const thinking = this.querySelector('#agent-thinking-indicator');
        if (thinking) thinking.remove();
    }

    updateUserBadge(msgId, status) {
        const msgEl = this.querySelector(`#${msgId}`);
        if (!msgEl) return;
        const badgeEl = msgEl.querySelector('[data-msg-status="true"]');
        if (badgeEl) {
            badgeEl.textContent = status === 'sending' ? 'Sending' : (status === 'processing' ? 'Thinking' : (status === 'error' ? 'Failed' : 'Delivered'));
        }
    }

    updateLastUserBadge(status) {
        const userBubbles = this.querySelectorAll('.openmfe-chat-bubble--user');
        if (userBubbles.length > 0) {
            const badgeEl = userBubbles[userBubbles.length - 1].querySelector('[data-msg-status="true"]');
            if (badgeEl && status === 'delivered') {
                badgeEl.textContent = 'Delivered';
            }
        }
    }

    appendChatMessage(msg) {
        const chatMessages = this.dom.chatMessages;
        if (!chatMessages) return;
        if (msg.sender === 'user' && msg.id && this.querySelector(`#${msg.id}`)) return;

        const bubble = document.createElement('div');
        if (msg.id) bubble.id = msg.id;
        bubble.className = `openmfe-chat-bubble ${msg.sender === 'user' ? 'openmfe-chat-bubble--user' : ''}`;

        let statusBadgeHtml = '';
        if (msg.sender === 'user') {
            const st = msg.status || 'delivered';
            const badgeLabel = st === 'sending' ? 'Sending' : (st === 'processing' ? 'Thinking' : 'Delivered');
            statusBadgeHtml = `<span class="openmfe-badge openmfe-badge--info" data-msg-status="true">${this.escapeHTML(badgeLabel)}</span>`;
        }

        let toolCalls = msg.tool_calls;
        if (typeof toolCalls === 'string') {
            try { toolCalls = JSON.parse(toolCalls); } catch (e) { toolCalls = []; }
        }
        let toolCallsHtml = '';
        if (Array.isArray(toolCalls) && toolCalls.length > 0) {
            toolCalls.forEach(tool => {
                const toolArgs = this.escapeHTML(JSON.stringify(tool.args || {}));
                const toolResult = this.escapeHTML(typeof tool.result === 'string' ? tool.result : JSON.stringify(tool.result || ''));
                toolCallsHtml += `
                    <details style="margin-top:8px; font-size:0.75rem;">
                        <summary style="cursor:pointer; color:var(--color-accent-primary, #38bdf8);">Tool: ${this.escapeHTML(tool.name || 'Action')}</summary>
                        <pre class="openmfe-code-preview" style="margin-top:4px;">Args: ${toolArgs}\nResult: ${toolResult}</pre>
                    </details>`;
            });
        }

        const formattedContent = this.escapeHTML(msg.content || '').replace(
            /@([a-zA-Z0-9_-]+(?::[a-zA-Z0-9_-]+)?)/g,
            '<strong style="color:var(--color-accent-primary, #38bdf8);">@$1</strong>'
        );

        bubble.innerHTML = `
            <div style="flex:1; min-width:0;">
                <div style="display:flex; justify-content:space-between; font-size:0.75rem; font-weight:700; color:var(--color-text-muted, #94a3b8);">
                    <span>${this.escapeHTML((msg.sender || 'system').toUpperCase())}</span>
                    ${statusBadgeHtml}
                </div>
                <div style="margin-top:4px; font-size:0.875rem; white-space:pre-wrap;">${formattedContent}</div>
                ${toolCallsHtml}
            </div>`;
        chatMessages.appendChild(bubble);
        chatMessages.scrollTop = chatMessages.scrollHeight;
    }

    updateUI() {
        const isGhConfigured = this.statusData.github_configured !== false;
        if (this.dom.statusBadge && this.dom.statusText) {
            if (!isGhConfigured) {
                this.dom.statusBadge.className = 'openmfe-badge openmfe-badge--offline';
                this.dom.statusText.textContent = 'Squad Disabled (No GitHub Token)';
            } else {
                this.dom.statusBadge.className = `openmfe-badge ${this.statusData.healthy ? 'openmfe-badge--online' : 'openmfe-badge--offline'}`;
                this.dom.statusText.textContent = this.statusData.healthy
                    ? `Healthy (v${this.statusData.version || 'runtime'})`
                    : (this.statusData.status || 'Offline');
            }
        }
        if (this.dom.ghBanner) {
            this.dom.ghBanner.style.display = isGhConfigured ? 'none' : 'block';
        }
        this.querySelectorAll('.mode-item').forEach(item => {
            item.disabled = !isGhConfigured;
            item.classList.toggle('openmfe-btn--primary', isGhConfigured && item.dataset.mode === String(this.activeMode.mode));
        });

        const list = this.dom.commandsList;
        if (list && this.commands.length > 0) {
            list.innerHTML = '';
            this.commands.forEach(cmd => {
                if (cmd.name === 'squad-agent') return;
                const restAllowed = cmd.allowed_over_rest !== false;
                const item = document.createElement('div');
                item.style.cssText = 'display:flex; justify-content:space-between; align-items:center; gap:8px; padding:8px 10px; border:1px solid var(--color-border-subtle, rgba(255,255,255,0.08)); border-radius:6px;';
                item.innerHTML = `
                    <div style="min-width:0;">
                        <div style="font-weight:600; font-family:var(--font-mono, monospace); font-size:0.8125rem; display:flex; align-items:center; gap:6px;">
                            <span>${this.escapeHTML(cmd.name)}</span>
                            ${restAllowed ? '' : '<span class="openmfe-badge openmfe-badge--offline" style="font-size:0.65rem;">CLI only</span>'}
                        </div>
                        <div style="font-size:0.75rem; color:var(--color-text-muted, #94a3b8);">${this.escapeHTML(cmd.description || '')}</div>
                    </div>
                    <button type="button" class="openmfe-btn openmfe-btn--sm ${restAllowed ? 'openmfe-btn--primary' : 'openmfe-btn--outline'} cmd-run-btn" data-cmd="${this.escapeHTML(cmd.name)}" ${(!isGhConfigured || !restAllowed) ? 'disabled' : ''} title="${restAllowed ? 'Run via REST SSE stream' : `Run via CLI: python3 main.py ${this.escapeHTML(cmd.name)}`}">${restAllowed ? 'Execute' : 'CLI Only'}</button>`;
                list.appendChild(item);
            });
            if (isGhConfigured) {
                list.querySelectorAll('.cmd-run-btn:not([disabled])').forEach(btn => {
                    btn.addEventListener('click', () => this.runCommand(btn.dataset.cmd));
                });
            }
        }

        if (this.dom.brainSelector && this.brains.length > 0) {
            const activeBrain = this.selectedBrainId || this.statusData.brain_id || 'obsidian-brain';
            this.dom.brainSelector.innerHTML = this.brains.map(b => {
                const suffix = b.is_primary ? ' (root)' : (b.workspace_kind === 'external_repo' ? ' (external repo)' : ' (brain)');
                const selected = b.brain_id === activeBrain ? ' selected' : '';
                return `<option value="${this.escapeHTML(b.brain_id)}"${selected}>${this.escapeHTML(b.brain_id)}${suffix}</option>`;
            }).join('');
        }
        if (this.dom.reloadBrainsBtn) {
            this.dom.reloadBrainsBtn.disabled = !isGhConfigured;
        }

        const displayBrain = this.selectedBrainId || this.statusData.brain_id;
        if (this.dom.brainBadge && displayBrain) {
            const brainEntry = this.getSelectedBrainEntry();
            const label = brainEntry && brainEntry.workspace_kind === 'external_repo'
                ? `Repo: ${this.escapeHTML(displayBrain)}`
                : (displayBrain === 'obsidian-brain' ? 'Brain: obsidian-brain (root)' : `Brain: ${this.escapeHTML(displayBrain)}`);
            this.dom.brainBadge.textContent = label;
        }
        this.setProcessingState(this.isProcessing);
    }
}

const registerMFE = (typeof window !== 'undefined' && window.BastienMFEElement && window.BastienMFEElement.register)
    ? window.BastienMFEElement.register
    : (tag, cls) => {
        if (typeof customElements !== 'undefined' && !customElements.get(tag)) {
            try { customElements.define(tag, cls); }
            catch (e) { class Alias extends cls {} customElements.define(tag, Alias); }
        }
    };

const _currentScript = typeof document !== 'undefined' ? document.currentScript : null;
let _requestedTag = '';
if (_currentScript && _currentScript.src) {
    try {
        _requestedTag = new URL(_currentScript.src, window.location.href).searchParams.get('tag') || '';
    } catch (e) {
        _requestedTag = '';
    }
}

registerMFE('squad-agent-mfe', SquadAgentMFE);
if (_requestedTag && _requestedTag !== 'squad-agent-mfe') {
    registerMFE(_requestedTag, SquadAgentMFE);
}

})();
