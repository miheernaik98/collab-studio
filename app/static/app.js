/* ═══════════════════════════════════════════════════════════════════════════
   Collab Studio — Mission Desk Client (ES2022, Zero External Dependencies)
   ═══════════════════════════════════════════════════════════════════════════ */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  const state = {
    view: "studio",
    mode: "council",
    settings: {},
    agents: [],
    health: { agents: {}, diagnostic_count: 0, jarvis_available: false },
    diagnostics: [],
    catalog: { opencode: [], ollama: [], gemini: [], claude: [], openai_compat: [] },
    sessions: [],
    currentSession: null,
    files: [],
    activeAbort: null,
    jarvisRunId: null,
    jarvisAbort: null,
    flowTimerId: null,
    flowStartMs: 0,
    cardTimers: new Map(),
    drawerOpenWide: true,
  };

  const AGENT_TEMPLATES = {
    jarvis_gemini: {
      name: "Jarvis Operator (Gemini)",
      avatar: "JV",
      color: "#0f766e",
      kind: "gemini",
      model: "gemini-2.5-flash",
      role: "Desktop Operator",
      description: "Vision-driven Windows automation operator (observe, plan, click, type, verify).",
      system_prompt: "You are Jarvis, a careful Windows desktop automation operator. Execute tasks safely step-by-step and confirm before destructive changes.",
      capabilities: ["files", "vision", "desktop_control"],
      enabled: true,
    },
    opencode_builder: {
      name: "OpenCode Builder",
      avatar: "OC",
      color: "#0284c7",
      kind: "opencode",
      model: "",
      role: "Implementer & File Editor",
      description: "Runs OpenCode CLI directly against your workspace and attached -f files.",
      system_prompt: "You are OpenCode, an expert software engineer. Produce clean, minimal, verified code edits.",
      capabilities: ["files"],
      enabled: true,
    },
    openrouter_r1: {
      name: "DeepSeek R1",
      avatar: "R1",
      color: "#4f46e5",
      kind: "openai_compat",
      model: "deepseek/deepseek-r1",
      role: "Deep Reasoner",
      base_url: "https://openrouter.ai/api/v1",
      description: "Step-by-step analytical reasoning via OpenRouter.",
      system_prompt: "Think carefully through edge cases, math, and trade-offs. Be concise and precise.",
      capabilities: ["files"],
      enabled: true,
    },
    claude_reviewer: {
      name: "Claude Reviewer",
      avatar: "CL",
      color: "#c2410c",
      kind: "claude",
      model: "sonnet",
      role: "Architect & Code Reviewer",
      description: "Spots edge cases, regressions, security issues, and design flaws.",
      system_prompt: "You are a principal systems architect and strict code reviewer. Identify concrete bugs and propose minimal fixes.",
      capabilities: ["files", "vision"],
      enabled: true,
    },
    ollama_vision: {
      name: "Ollama Vision Local",
      avatar: "OL",
      color: "#15803d",
      kind: "ollama",
      model: "llama3.2-vision",
      role: "Private Local Vision",
      description: "Local on-device vision & chat via Ollama (requires a vision model pulled).",
      system_prompt: "Give concise, accurate answers using local private reasoning.",
      capabilities: ["files", "vision", "desktop_control"],
      enabled: true,
    },
    security_auditor: {
      name: "Security Auditor",
      avatar: "SA",
      color: "#b45309",
      kind: "gemini",
      model: "gemini-2.5-flash",
      role: "Security Auditor",
      description: "Audits code, configs, and uploads for injection, secret leaks, and auth bugs.",
      system_prompt: "You are an application security auditor. Hunt for vulnerabilities, secret exposure, path traversal, and unsafe subprocess calls.",
      capabilities: ["files"],
      enabled: true,
    },
  };

  const ROLE_PRESETS = {
    security_audit: ["Threat Modeler", "Vulnerability Hunter", "Remediation Engineer", "Security Verifier"],
    code_review: ["Correctness Reviewer", "Edge-Case & Test Auditor", "Maintainability Lead", "Lead Synthesizer"],
    architecture_rfc: ["Systems Architect", "Trade-Off Critic", "Implementation Lead", "RFC Editor"],
    default: ["Implementer & Tool Runner", "Architect & Code Reviewer", "Researcher & Lead Synthesizer", "Specialist"],
  };

  // ── Utilities ─────────────────────────────────────────────────────────────
  function escapeHtml(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtBytes(b) {
    const n = Number(b || 0);
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
    return `${(n / (1024 * 1024)).toFixed(2)} MB`;
  }

  function countWords(text) {
    const t = String(text || "").trim();
    return t ? t.split(/\s+/).length : 0;
  }

  function showToast(message, kind = "info") {
    const stack = $("toastStack");
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = message;
    stack.appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transition = "opacity 0.2s";
      setTimeout(() => el.remove(), 220);
    }, 3400);
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const data = await res.json();
        detail = data.detail || data.error || detail;
      } catch {
        detail = (await res.text()).slice(0, 180) || detail;
      }
      throw new Error(detail);
    }
    const ct = res.headers.get("content-type") || "";
    return ct.includes("application/json") ? res.json() : res.text();
  }

  async function openExternalUrl(url) {
    try {
      await api("/api/open-external", { method: "POST", body: JSON.stringify({ url }) });
    } catch (err) {
      showToast(`Could not open URL: ${err.message}`, "error");
    }
  }

  function showDialog({ title, message, mode = "confirm", defaultValue = "", confirmText = "Confirm" }) {
    return new Promise((resolve) => {
      const modal = $("dialogModal");
      const input = $("dialogInput");
      $("dialogTitle").textContent = title || "Confirm";
      $("dialogMessage").textContent = message || "";
      $("dialogConfirmBtn").textContent = confirmText;
      input.classList.toggle("hidden", mode !== "prompt");
      input.value = defaultValue;
      modal.classList.remove("hidden");
      if (mode === "prompt") setTimeout(() => input.focus(), 30);

      const cleanup = (val) => {
        modal.classList.add("hidden");
        $("dialogConfirmBtn").onclick = null;
        $("dialogCancelBtn").onclick = null;
        $("dialogCloseBtn").onclick = null;
        input.onkeydown = null;
        resolve(val);
      };
      $("dialogConfirmBtn").onclick = () => cleanup(mode === "prompt" ? input.value : true);
      $("dialogCancelBtn").onclick = () => cleanup(mode === "prompt" ? null : false);
      $("dialogCloseBtn").onclick = () => cleanup(mode === "prompt" ? null : false);
      input.onkeydown = (e) => {
        if (e.key === "Enter") cleanup(input.value);
        if (e.key === "Escape") cleanup(null);
      };
    });
  }

  const uiConfirm = (message, title = "Confirm") => showDialog({ title, message, mode: "confirm" });
  const uiPrompt = (message, defaultValue = "", title = "Input") =>
    showDialog({ title, message, mode: "prompt", defaultValue, confirmText: "Save" });

  // ── Backtick-safe Markdown Renderer ───────────────────────────────────────
  function renderInlineMarkdown(raw) {
    const codeSpans = [];
    let s = escapeHtml(raw).replace(/`([^`]+)`/g, (_, code) => {
      codeSpans.push(`<code>${code}</code>`);
      return `\x00CODE${codeSpans.length - 1}\x00`;
    });
    s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/\*([^*]+)\*/g, "<em>$1</em>");
    s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, lbl, url) =>
      `<a href="#" data-ext="${escapeHtml(url)}">${lbl}</a>`
    );
    return s.replace(/\x00CODE(\d+)\x00/g, (_, i) => codeSpans[Number(i)]);
  }

  function renderMarkdown(md) {
    const src = String(md || "").replace(/\r\n/g, "\n");
    const lines = src.split("\n");
    let html = "";
    let inCode = false;
    let codeLang = "";
    let codeBuf = [];
    let inList = false;
    let listTag = "ul";
    let inTable = false;

    const closeList = () => {
      if (inList) { html += `</${listTag}>`; inList = false; }
    };
    const closeTable = () => {
      if (inTable) { html += "</tbody></table>"; inTable = false; }
    };

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      if (line.startsWith("```")) {
        if (!inCode) {
          closeList(); closeTable();
          inCode = true;
          codeLang = line.slice(3).trim();
          codeBuf = [];
        } else {
          const codeText = codeBuf.join("\n");
          html += `<div class="code-wrap"><button type="button" class="copy-code-btn">Copy</button><pre><code class="lang-${escapeHtml(codeLang)}">${escapeHtml(codeText)}</code></pre></div>`;
          inCode = false;
        }
        continue;
      }
      if (inCode) { codeBuf.push(line); continue; }

      if (/^\|.+\|$/.test(line.trim())) {
        closeList();
        const cells = line.trim().slice(1, -1).split("|").map((c) => c.trim());
        if (!inTable) {
          if (i + 1 < lines.length && /^\|[\s:|-]+\|$/.test(lines[i + 1].trim())) {
            html += "<table><thead><tr>" + cells.map((c) => `<th>${renderInlineMarkdown(c)}</th>`).join("") + "</tr></thead><tbody>";
            inTable = true;
            i++;
            continue;
          }
        } else {
          html += "<tr>" + cells.map((c) => `<td>${renderInlineMarkdown(c)}</td>`).join("") + "</tr>";
          continue;
        }
      } else {
        closeTable();
      }

      if (/^(-{3,}|\*{3,})$/.test(line.trim())) { closeList(); html += "<hr />"; continue; }
      const hMatch = line.match(/^(#{1,4})\s+(.*)$/);
      if (hMatch) {
        closeList();
        const lvl = hMatch[1].length;
        html += `<h${lvl}>${renderInlineMarkdown(hMatch[2])}</h${lvl}>`;
        continue;
      }
      if (line.startsWith("> ")) {
        closeList();
        html += `<blockquote>${renderInlineMarkdown(line.slice(2))}</blockquote>`;
        continue;
      }
      const ulMatch = line.match(/^\s*[-*]\s+(.*)$/);
      const olMatch = line.match(/^\s*\d+\.\s+(.*)$/);
      if (ulMatch || olMatch) {
        const want = olMatch ? "ol" : "ul";
        if (!inList || listTag !== want) {
          closeList();
          listTag = want;
          html += `<${listTag}>`;
          inList = true;
        }
        html += `<li>${renderInlineMarkdown((ulMatch || olMatch)[1])}</li>`;
        continue;
      }
      closeList();
      if (line.trim()) html += `<p>${renderInlineMarkdown(line)}</p>`;
    }
    if (inCode) {
      html += `<div class="code-wrap"><pre><code>${escapeHtml(codeBuf.join("\n"))}</code></pre></div>`;
    }
    closeList(); closeTable();
    return html;
  }

  function wireRichLinksAndCopy(container) {
    container.querySelectorAll(".copy-code-btn").forEach((btn) => {
      btn.onclick = () => {
        const code = btn.parentElement.querySelector("code")?.textContent || "";
        navigator.clipboard?.writeText(code).catch(() => {});
        btn.textContent = "Copied!";
        setTimeout(() => { btn.textContent = "Copy"; }, 1200);
      };
    });
    container.querySelectorAll("a[data-ext]").forEach((a) => {
      a.onclick = (e) => {
        e.preventDefault();
        openExternalUrl(a.dataset.ext);
      };
    });
  }

  // ── Line Diff Utility ─────────────────────────────────────────────────────
  function computeLineDiff(aText, bText) {
    const a = String(aText || "").split("\n");
    const b = String(bText || "").split("\n");
    const m = Math.min(a.length, 300);
    const n = Math.min(b.length, 300);
    const dp = Array.from({ length: m + 1 }, () => new Uint16Array(n + 1));
    for (let i = m - 1; i >= 0; i--) {
      for (let j = n - 1; j >= 0; j--) {
        dp[i][j] = a[i] === b[j] ? 1 + dp[i + 1][j + 1] : Math.max(dp[i + 1][j], dp[i][j + 1]);
      }
    }
    const out = [];
    let i = 0, j = 0;
    while (i < m && j < n) {
      if (a[i] === b[j]) { out.push({ t: "same", s: a[i] }); i++; j++; }
      else if (dp[i + 1][j] >= dp[i][j + 1]) { out.push({ t: "del", s: a[i] }); i++; }
      else { out.push({ t: "add", s: b[j] }); j++; }
    }
    while (i < m) out.push({ t: "del", s: a[i++] });
    while (j < n) out.push({ t: "add", s: b[j++] });
    return out;
  }

  // ── Polarity & Navigation ─────────────────────────────────────────────────
  function applyPolarity(pol) {
    const next = pol === "dark" ? "dark" : "light";
    document.body.dataset.polarity = next;
    $("polarityLabel").textContent = next === "dark" ? "Light" : "Dark";
    $("polarityIcon").textContent = next === "dark" ? "☀" : "◐";
    state.settings.ui_polarity = next;
  }

  function switchView(view) {
    state.view = view;
    document.querySelectorAll(".rail-btn[data-view]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.view === view);
    });
    const map = {
      studio: "viewStudio",
      agents: "viewAgents",
      jarvis: "viewJarvis",
      files: "viewFiles",
      keys: "viewKeys",
    };
    Object.entries(map).forEach(([k, id]) => {
      $(id).classList.toggle("hidden", k !== view);
    });
    $("composerBar").classList.toggle("hidden", view !== "studio");
    if (view === "agents") renderAgentsView();
    if (view === "jarvis") refreshJarvisStatus();
    if (view === "files") renderFilesView();
    if (view === "keys") { populateSettingsForm(); renderDiagnostics(); }
  }

  function setMode(mode) {
    state.mode = mode;
    document.querySelectorAll(".mode-tab").forEach((b) => {
      b.classList.toggle("active", b.dataset.mode === mode);
    });
    $("synthControl").classList.toggle("hidden", mode !== "council" && mode !== "debate");
    $("roundsControl").classList.toggle("hidden", mode !== "debate");
    $("debateScopeControl").classList.toggle("hidden", mode !== "debate");
    const labels = { council: "Run Council", pipeline: "Run Pipeline", debate: "Run Debate", direct: "Send Direct" };
    $("runBtn").textContent = labels[mode] || "Run";
    renderAgentChips();
  }

  // ── Initial Load & Refresh ────────────────────────────────────────────────
  async function loadInitial() {
    try {
      const [settings, agents, sessions] = await Promise.all([
        api("/api/settings"),
        api("/api/agents"),
        api("/api/sessions"),
      ]);
      state.settings = settings;
      state.agents = agents;
      state.sessions = sessions;
      applyPolarity(settings.ui_polarity || "light");
      $("workspaceInput").value = settings.workspace_dir || "";
      $("roundsSelect").value = String(settings.debate_rounds || 2);
      $("synthAllRoundsCheck").checked = settings.debate_synthesis_scope === "all";
      checkWorkspacePath();
      renderAll();
      refreshHealth();
      refreshDiagnostics();
      refreshCatalog();
    } catch (err) {
      showToast(`Startup error: ${err.message}`, "error");
    }
  }

  async function refreshHealth() {
    try {
      state.health = await api("/api/health");
      $("railJarvisDot").classList.toggle("hidden", !state.health.jarvis_active_run_id);
      renderReadinessStrip();
      renderAgentsView();
      renderJarvisAgentSelect();
    } catch { /* ignore transient */ }
  }

  async function refreshDiagnostics() {
    try {
      const data = await api("/api/diagnostics");
      state.diagnostics = data.issues || [];
      const badge = $("railDiagBadge");
      badge.textContent = String(state.diagnostics.length);
      badge.classList.toggle("hidden", state.diagnostics.length === 0);
      renderHygieneInlineBanner();
      renderDiagnostics();
    } catch { /* ignore */ }
  }

  async function refreshCatalog() {
    try {
      state.catalog = await api("/api/models/catalog");
      Object.entries(state.catalog).forEach(([k, list]) => {
        const dl = $(`models-${k}`);
        if (dl) dl.innerHTML = (list || []).map((m) => `<option value="${escapeHtml(m)}"></option>`).join("");
      });
    } catch { /* ignore */ }
  }

  async function checkWorkspacePath() {
    const val = $("workspaceInput").value.trim();
    const dot = $("workspaceValidDot");
    if (!val) { dot.className = "path-dot bad"; return; }
    try {
      const r = await api(`/api/workspace/check?path=${encodeURIComponent(val)}`);
      dot.className = `path-dot ${r.exists ? "ok" : "bad"}`;
    } catch { dot.className = "path-dot bad"; }
  }

  function renderAll() {
    $("railAgentCount").textContent = String(state.agents.filter((a) => a.enabled).length);
    $("drawerSessionCount").textContent = String(state.sessions.length);
    $("railFileCount").textContent = String(state.files.length);
    $("railFileCount").classList.toggle("hidden", state.files.length === 0);
    $("drawerFileCount").textContent = String(state.files.length);
    $("sessionTitleText").textContent = state.currentSession?.title || "New Session";
    renderAgentChips();
    renderSynthSelect();
    renderReadinessStrip();
    renderHygieneInlineBanner();
    renderDrawerRoster();
    renderSessionsList();
    renderFilesEverywhere();
    renderAgentsView();
    renderJarvisAgentSelect();
  }

  // ── Readiness & Config Hygiene ────────────────────────────────────────────
  function renderReadinessStrip() {
    const strip = $("readinessStrip");
    if (!strip) return;
    const hAgents = state.health.agents || {};
    const kinds = [
      { key: "opencode", label: "OpenCode CLI" },
      { key: "claude", label: "Claude" },
      { key: "gemini", label: "Gemini / Antigravity" },
      { key: "openai_compat", label: "OpenRouter / OpenAI" },
      { key: "ollama", label: "Ollama Local" },
    ];
    strip.innerHTML = kinds.map((k) => {
      const matching = state.agents.filter((a) => a.kind === k.key);
      const ok = matching.some((a) => hAgents[a.id]?.available) ||
        (k.key === "gemini" && !!state.settings.gemini_api_key) ||
        (k.key === "openai_compat" && !!(state.settings.openrouter_api_key || state.settings.openai_api_key)) ||
        (k.key === "opencode" && !!state.settings.opencode_bin) ||
        (k.key === "claude" && !!(state.settings.claude_bin || state.settings.anthropic_api_key));
      return `<span class="ready-pill"><span class="ready-dot ${ok ? "ok" : "off"}"></span>${escapeHtml(k.label)}</span>`;
    }).join("") +
      `<span class="ready-pill"><span class="ready-dot ${state.health.jarvis_available ? "ok" : "off"}"></span>Jarvis Windows Driver</span>`;
  }

  function renderHygieneInlineBanner() {
    const b = $("hygieneInlineBanner");
    if (!b) return;
    if (!state.diagnostics.length) { b.classList.add("hidden"); return; }
    b.classList.remove("hidden");
    b.innerHTML = `<span>⚠ ${state.diagnostics.length} config issue(s) found (mis-pasted keys or model typos — redacted safely).</span><button type="button" class="btn secondary sm" id="jumpKeysBtn">Review & Fix</button>`;
    $("jumpKeysBtn").onclick = () => switchView("keys");
  }

  function renderDiagnostics() {
    const panel = $("diagnosticsPanel");
    if (!panel) return;
    if (!state.diagnostics.length) {
      panel.innerHTML = `<div class="ready-pill" style="display:inline-flex;"><span class="ready-dot ok"></span>Config hygiene clean — no malformed or mismatched keys detected.</div>`;
      return;
    }
    panel.innerHTML = state.diagnostics.map((iss) => {
      const acts = [];
      if (iss.allowed_actions.includes("move_agent_key_to_settings")) {
        const occ = iss.target_occupied;
        acts.push(
          occ
            ? `<label class="inline-toggle" style="color:var(--ink);"><input type="checkbox" class="ow-chk" data-id="${escapeHtml(iss.id)}" />Replace existing</label>
               <button type="button" class="btn secondary sm diag-fix-btn" data-action="move_agent_key_to_settings" data-id="${escapeHtml(iss.id)}" data-agent="${escapeHtml(iss.agent_id || "")}" data-target="${escapeHtml(iss.target_field || "")}">Move to ${escapeHtml(iss.target_field)}</button>`
            : `<button type="button" class="btn primary sm diag-fix-btn" data-action="move_agent_key_to_settings" data-id="${escapeHtml(iss.id)}" data-agent="${escapeHtml(iss.agent_id || "")}" data-target="${escapeHtml(iss.target_field || "")}">Move to ${escapeHtml(iss.target_field)}</button>`
        );
      }
      if (iss.allowed_actions.includes("clear_agent_key")) {
        acts.push(`<button type="button" class="btn secondary sm diag-fix-btn" data-action="clear_agent_key" data-id="${escapeHtml(iss.id)}" data-agent="${escapeHtml(iss.agent_id || "")}">Clear Key</button>`);
      }
      if (iss.allowed_actions.includes("clear_settings_key")) {
        acts.push(`<button type="button" class="btn secondary sm diag-fix-btn" data-action="clear_settings_key" data-id="${escapeHtml(iss.id)}" data-source="${escapeHtml(iss.source_field || "")}">Clear Slot</button>`);
      }
      if (iss.allowed_actions.includes("clear_model")) {
        acts.push(`<button type="button" class="btn secondary sm diag-fix-btn" data-action="clear_model" data-id="${escapeHtml(iss.id)}" data-agent="${escapeHtml(iss.agent_id || "")}">Reset Model</button>`);
      }
      return `<div class="diag-card ${iss.severity === "error" ? "error" : ""}">
        <div><strong>${escapeHtml(iss.title)}</strong><span>${escapeHtml(iss.detail)}</span></div>
        <div class="diag-actions">${acts.join("")}</div>
      </div>`;
    }).join("");

    panel.querySelectorAll(".diag-fix-btn").forEach((btn) => {
      btn.onclick = async () => {
        const ow = panel.querySelector(`.ow-chk[data-id="${CSS.escape(btn.dataset.id)}"]`)?.checked || false;
        try {
          const res = await api("/api/diagnostics/fix", {
            method: "POST",
            body: JSON.stringify({
              issue_id: btn.dataset.id,
              action: btn.dataset.action,
              agent_id: btn.dataset.agent || "",
              source_field: btn.dataset.source || "",
              target_field: btn.dataset.target || "",
              overwrite: ow,
            }),
          });
          state.settings = await api("/api/settings");
          state.agents = await api("/api/agents");
          state.diagnostics = res.issues || [];
          showToast(res.message || "Fixed!", "ok");
          populateSettingsForm();
          renderAll();
          refreshHealth();
          refreshDiagnostics();
        } catch (err) {
          showToast(err.message, "error");
        }
      };
    });
  }

  // ── Agents Chips, Roster, View & Builder Wizard ───────────────────────────
  function renderAgentChips() {
    const bar = $("inlineAgentChips");
    bar.innerHTML = "";
    let stageNum = 0;
    state.agents.forEach((ag) => {
      if (ag.enabled) stageNum++;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `agent-chip ${ag.enabled ? "on" : ""}`;
      const prefix = state.mode === "pipeline" && ag.enabled ? `#${stageNum} ` : "";
      btn.innerHTML = `<span class="chip-dot" style="background:${escapeHtml(ag.color)}"></span>${escapeHtml(prefix + ag.name)}`;
      btn.title = `${ag.role} (${ag.kind}: ${ag.model || "default"})`;
      btn.onclick = async () => {
        ag.enabled = !ag.enabled;
        await api("/api/agents", { method: "PUT", body: JSON.stringify(state.agents) });
        renderAll();
      };
      bar.appendChild(btn);
    });
  }

  function renderSynthSelect() {
    const sel = $("synthSelect");
    const cur = sel.value || state.settings.synthesizer_agent_id;
    sel.innerHTML = state.agents.map((a) => `<option value="${escapeHtml(a.id)}">${escapeHtml(a.name)}</option>`).join("");
    if (state.agents.some((a) => a.id === cur)) sel.value = cur;
  }

  function renderDrawerRoster() {
    const list = $("drawerRosterList");
    list.innerHTML = state.agents.map((a, idx) => `
      <div class="drawer-item ${a.enabled ? "active" : ""}">
        <div class="drawer-item-main" data-edit="${escapeHtml(a.id)}">
          <strong>${escapeHtml(a.name)}</strong>
          <span>${escapeHtml(a.kind)} · ${escapeHtml(a.model || "default")}</span>
        </div>
        <div style="display:flex;gap:3px;">
          <button type="button" class="mini-btn" data-mv="-1" data-idx="${idx}" ${idx === 0 ? "disabled" : ""}>↑</button>
          <button type="button" class="mini-btn" data-mv="1" data-idx="${idx}" ${idx === state.agents.length - 1 ? "disabled" : ""}>↓</button>
        </div>
      </div>`).join("");
    list.querySelectorAll("[data-edit]").forEach((el) => {
      el.onclick = () => openAgentModal(state.agents.find((a) => a.id === el.dataset.edit));
    });
    list.querySelectorAll("[data-mv]").forEach((btn) => {
      btn.onclick = async () => {
        const i = Number(btn.dataset.idx);
        const j = i + Number(btn.dataset.mv);
        if (j < 0 || j >= state.agents.length) return;
        const [item] = state.agents.splice(i, 1);
        state.agents.splice(j, 0, item);
        await api("/api/agents", { method: "PUT", body: JSON.stringify(state.agents) });
        renderAll();
      };
    });
  }

  function renderAgentsView() {
    const grid = $("agentsGrid");
    if (!grid) return;
    const hAgents = state.health.agents || {};
    grid.innerHTML = state.agents.map((a, idx) => {
      const st = hAgents[a.id] || {};
      const vis = st.vision || {};
      const initials = (a.avatar || a.name.slice(0, 2)).toUpperCase();
      return `<div class="agent-tile ${a.enabled ? "" : "disabled"}">
        <div class="agent-tile-head">
          <div class="agent-identity">
            <div class="agent-avatar" style="background:${escapeHtml(a.color)}">${escapeHtml(initials)}</div>
            <div>
              <strong>${escapeHtml(a.name)}</strong>
              <span>${escapeHtml(a.role)}</span>
            </div>
          </div>
          <label class="inline-toggle">
            <input type="checkbox" class="ag-en-chk" data-id="${escapeHtml(a.id)}" ${a.enabled ? "checked" : ""} />
            <span>${a.enabled ? "On" : "Off"}</span>
          </label>
        </div>
        <div class="agent-tile-meta">
          <span class="badge-tag">${escapeHtml(a.kind)}</span>
          <span class="badge-tag mono">${escapeHtml(a.model || "default")}</span>
          <span class="badge-tag ${st.available ? "ok" : "bad"}">${st.available ? "Ready" : "Check Key/CLI"}</span>
          ${vis.eligible ? `<span class="badge-tag teal">Jarvis Vision</span>` : ""}
          ${(a.reference_file_ids || []).length ? `<span class="badge-tag amber">${a.reference_file_ids.length} ref file(s)</span>` : ""}
        </div>
        <div class="micro-note">${escapeHtml(a.description || a.system_prompt.slice(0, 96))}</div>
        <div class="agent-tile-foot">
          <div style="display:flex;gap:4px;">
            <button type="button" class="mini-btn" data-ag-mv="-1" data-idx="${idx}" ${idx === 0 ? "disabled" : ""}>↑</button>
            <button type="button" class="mini-btn" data-ag-mv="1" data-idx="${idx}" ${idx === state.agents.length - 1 ? "disabled" : ""}>↓</button>
          </div>
          <div style="display:flex;gap:5px;">
            <button type="button" class="mini-btn" data-ag-edit="${escapeHtml(a.id)}">Edit</button>
            <button type="button" class="mini-btn" data-ag-dup="${escapeHtml(a.id)}">Duplicate</button>
            <button type="button" class="mini-btn" data-ag-del="${escapeHtml(a.id)}">Delete</button>
          </div>
        </div>
      </div>`;
    }).join("");

    grid.querySelectorAll(".ag-en-chk").forEach((chk) => {
      chk.onchange = async () => {
        const a = state.agents.find((x) => x.id === chk.dataset.id);
        if (!a) return;
        a.enabled = chk.checked;
        await api(`/api/agents/${encodeURIComponent(a.id)}`, { method: "PUT", body: JSON.stringify(a) });
        renderAll();
      };
    });
    grid.querySelectorAll("[data-ag-mv]").forEach((btn) => {
      btn.onclick = async () => {
        const i = Number(btn.dataset.idx), j = i + Number(btn.dataset.mv);
        if (j < 0 || j >= state.agents.length) return;
        const [item] = state.agents.splice(i, 1);
        state.agents.splice(j, 0, item);
        await api("/api/agents", { method: "PUT", body: JSON.stringify(state.agents) });
        renderAll();
      };
    });
    grid.querySelectorAll("[data-ag-edit]").forEach((b) => {
      b.onclick = () => openAgentModal(state.agents.find((x) => x.id === b.dataset.agEdit));
    });
    grid.querySelectorAll("[data-ag-dup]").forEach((b) => {
      b.onclick = async () => {
        const orig = state.agents.find((x) => x.id === b.dataset.agDup);
        if (!orig) return;
        try {
          const created = await api("/api/agents", {
            method: "POST",
            body: JSON.stringify({ ...orig, id: "", name: `${orig.name} Copy`, reference_file_ids: [] }),
          });
          state.agents.push(created);
          showToast(`Duplicated as ${created.name}`, "ok");
          renderAll();
          refreshHealth();
        } catch (err) { showToast(err.message, "error"); }
      };
    });
    grid.querySelectorAll("[data-ag-del]").forEach((b) => {
      b.onclick = async () => {
        const a = state.agents.find((x) => x.id === b.dataset.agDel);
        if (!a) return;
        const ok = await uiConfirm(`Delete agent "${a.name}"?`, "Delete Agent");
        if (!ok) return;
        try {
          await api(`/api/agents/${encodeURIComponent(a.id)}`, { method: "DELETE" });
          state.agents = state.agents.filter((x) => x.id !== a.id);
          showToast(`Deleted ${a.name}`, "ok");
          renderAll();
          refreshHealth();
        } catch (err) { showToast(err.message, "error"); }
      };
    });
  }

  function applyTemplateToAgentForm(tplKey) {
    const t = AGENT_TEMPLATES[tplKey];
    if (!t) return;
    const f = $("agentForm");
    f.elements.name.value = t.name;
    f.elements.avatar.value = t.avatar || "";
    f.elements.color.value = t.color || "#0f766e";
    f.elements.role.value = t.role || "Specialist";
    f.elements.kind.value = t.kind;
    f.elements.model.value = t.model || "";
    f.elements.base_url.value = t.base_url || "";
    f.elements.description.value = t.description || "";
    f.elements.system_prompt.value = t.system_prompt || "";
    f.elements.cap_files.checked = (t.capabilities || []).includes("files");
    f.elements.cap_vision.checked = (t.capabilities || []).includes("vision");
    f.elements.cap_desktop_control.checked = (t.capabilities || []).includes("desktop_control");
    f.elements.enabled.checked = true;
    updateAgentFormKindHints();
  }

  function updateAgentFormKindHints() {
    const f = $("agentForm");
    const kind = f.elements.kind.value;
    f.elements.model.setAttribute("list", `models-${kind}`);
    const list = (state.catalog[kind] || []).slice(0, 8);
    $("agentModelPills").innerHTML = list.map((m) =>
      `<button type="button" class="tpl-pill" data-pick-m="${escapeHtml(m)}">${escapeHtml(m)}</button>`
    ).join("");
    $("agentModelPills").querySelectorAll("[data-pick-m]").forEach((btn) => {
      btn.onclick = () => { f.elements.model.value = btn.dataset.pickM; };
    });
    const note = $("agentVisionStatus");
    if (kind === "opencode") {
      note.className = "vision-note warn";
      note.textContent = "OpenCode CLI supports workspace edits & -f files, but cannot drive the live Jarvis screenshot loop.";
    } else if (kind === "ollama") {
      note.className = "vision-note";
      note.textContent = "Local private models via Ollama. Pull a vision model (e.g. llama3.2-vision) to enable Jarvis desktop control.";
    } else {
      note.className = "vision-note ok";
      note.textContent = "Supports direct Vision + Multimodal attachments and Jarvis desktop automation (when API key is set).";
    }
  }

  async function renderAgentRefFiles(agentId) {
    const box = $("agentRefFilesList");
    if (!agentId) { box.innerHTML = ""; return; }
    try {
      const files = await api(`/api/agents/${encodeURIComponent(agentId)}/files`);
      box.innerHTML = files.length
        ? files.map((f) => `<span class="att-chip"><span>${escapeHtml(f.name)} (${fmtBytes(f.size_bytes)})</span><button type="button" data-rm-ref="${escapeHtml(f.id)}">✕</button></span>`).join("")
        : `<span class="micro-note">No persistent reference files attached.</span>`;
      box.querySelectorAll("[data-rm-ref]").forEach((btn) => {
        btn.onclick = async () => {
          await api(`/api/agents/${encodeURIComponent(agentId)}/files/${encodeURIComponent(btn.dataset.rmRef)}`, { method: "DELETE" });
          const ag = state.agents.find((a) => a.id === agentId);
          if (ag) ag.reference_file_ids = (ag.reference_file_ids || []).filter((x) => x !== btn.dataset.rmRef);
          renderAgentRefFiles(agentId);
          renderAgentsView();
        };
      });
    } catch { box.innerHTML = ""; }
  }

  function openAgentModal(agent = null, tplKey = null) {
    const f = $("agentForm");
    f.reset();
    f.elements.editing_id.value = agent ? agent.id : "";
    $("agentModalTitle").textContent = agent ? `Edit Agent — ${agent.name}` : "Create AI Agent";
    $("agentSubmitBtn").textContent = agent ? "Save Changes" : "Create Agent";
    $("agentRefFilesSection").classList.toggle("hidden", !agent);
    if (agent) {
      f.elements.name.value = agent.name;
      f.elements.avatar.value = agent.avatar || "";
      f.elements.color.value = agent.color || "#0f766e";
      f.elements.role.value = agent.role || "Specialist";
      f.elements.kind.value = agent.kind;
      f.elements.model.value = agent.model || "";
      f.elements.base_url.value = agent.extra?.base_url || "";
      f.elements.api_key.value = agent.extra?.api_key || "";
      f.elements.description.value = agent.description || "";
      f.elements.system_prompt.value = agent.system_prompt || "";
      const caps = agent.capabilities || [];
      f.elements.cap_files.checked = caps.length ? caps.includes("files") : true;
      f.elements.cap_vision.checked = caps.includes("vision");
      f.elements.cap_desktop_control.checked = caps.includes("desktop_control");
      f.elements.enabled.checked = !!agent.enabled;
      renderAgentRefFiles(agent.id);
    } else if (tplKey) {
      applyTemplateToAgentForm(tplKey);
    } else {
      f.elements.color.value = "#0f766e";
      f.elements.cap_files.checked = true;
      f.elements.enabled.checked = true;
    }
    updateAgentFormKindHints();
    $("agentModal").classList.remove("hidden");
  }

  // ── Session Management ────────────────────────────────────────────────────
  async function ensureSession() {
    if (state.currentSession) return state.currentSession;
    const rec = await api("/api/sessions", {
      method: "POST",
      body: JSON.stringify({
        title: "New Session",
        workspace_dir: $("workspaceInput").value.trim() || state.settings.workspace_dir,
        mode: state.mode,
      }),
    });
    state.currentSession = rec;
    state.files = rec.files || [];
    state.sessions = await api("/api/sessions");
    renderAll();
    return rec;
  }

  async function openSession(sid) {
    try {
      const rec = await api(`/api/sessions/${encodeURIComponent(sid)}`);
      state.currentSession = rec;
      state.files = rec.files || [];
      if (rec.mode) setMode(rec.mode);
      renderAll();
      renderTimelineFromSession(rec);
      switchView("studio");
    } catch (err) {
      showToast(`Could not load session: ${err.message}`, "error");
    }
  }

  function startNewSession() {
    state.currentSession = null;
    state.files = [];
    $("timeline").innerHTML = "";
    $("timeline").classList.add("hidden");
    $("flowRibbon").classList.add("hidden");
    $("emptyStudio").classList.remove("hidden");
    renderAll();
    switchView("studio");
  }

  function renderSessionsList() {
    const q = ($("sessionSearchInput")?.value || "").toLowerCase().trim();
    const list = $("sessionList");
    const filtered = state.sessions.filter((s) => !q || (s.title || "").toLowerCase().includes(q));
    if (!filtered.length) {
      list.innerHTML = `<div class="muted-empty">No sessions yet.</div>`;
      return;
    }
    list.innerHTML = filtered.map((s) => `
      <div class="drawer-item ${state.currentSession?.id === s.id ? "active" : ""}">
        <div class="drawer-item-main" data-open-s="${escapeHtml(s.id)}">
          <strong>${escapeHtml(s.title)}</strong>
          <span>${escapeHtml(s.mode)} · ${s.message_count} turn(s)</span>
        </div>
        <button type="button" class="mini-btn" data-del-s="${escapeHtml(s.id)}">✕</button>
      </div>`).join("");
    list.querySelectorAll("[data-open-s]").forEach((el) => {
      el.onclick = () => openSession(el.dataset.openS);
    });
    list.querySelectorAll("[data-del-s]").forEach((btn) => {
      btn.onclick = async () => {
        const sid = btn.dataset.delS;
        if (!(await uiConfirm("Delete this session permanently?", "Delete Session"))) return;
        await api(`/api/sessions/${encodeURIComponent(sid)}`, { method: "DELETE" });
        if (state.currentSession?.id === sid) startNewSession();
        state.sessions = await api("/api/sessions");
        renderAll();
      };
    });
  }

  // ── File Upload, Paste, Preview & OpenCode / Antigravity Handoff ──────────
  function fileToBase64(file) {
    return new Promise((resolve, reject) => {
      const r = new FileReader();
      r.onload = () => resolve(String(r.result || ""));
      r.onerror = () => reject(new Error(`Failed to read ${file.name}`));
      r.readAsDataURL(file);
    });
  }

  async function uploadBrowserFiles(fileList, source = "upload") {
    const arr = Array.from(fileList || []);
    if (!arr.length) return;
    const sess = await ensureSession();
    let count = 0;
    for (const file of arr) {
      if (file.size > 25 * 1024 * 1024) {
        showToast(`${file.name} exceeds 25 MB limit`, "error");
        continue;
      }
      try {
        const dataUrl = await fileToBase64(file);
        const rec = await api(`/api/sessions/${encodeURIComponent(sess.id)}/files`, {
          method: "POST",
          body: JSON.stringify({
            name: file.name || `paste-${Date.now()}.png`,
            mime_type: file.type || "",
            data_base64: dataUrl,
            source,
          }),
        });
        state.files.push(rec);
        sess.files = state.files;
        count++;
      } catch (err) {
        showToast(`Upload failed (${file.name}): ${err.message}`, "error");
      }
    }
    if (count) {
      showToast(`Attached ${count} file(s)`, "ok");
      renderAll();
    }
  }

  async function pickFilesNative() {
    const sess = await ensureSession();
    try {
      const res = await api(`/api/sessions/${encodeURIComponent(sess.id)}/files/pick`, { method: "POST" });
      state.files = res.files || [];
      sess.files = state.files;
      if ((res.added || []).length) showToast(`Attached ${res.added.length} file(s)`, "ok");
      renderAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function removeFile(fileId) {
    if (!state.currentSession) return;
    try {
      const res = await api(`/api/sessions/${encodeURIComponent(state.currentSession.id)}/files/${encodeURIComponent(fileId)}`, { method: "DELETE" });
      state.files = res.files || [];
      state.currentSession.files = state.files;
      renderAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function previewFile(file) {
    if (!state.currentSession) return;
    const url = `/api/sessions/${encodeURIComponent(state.currentSession.id)}/files/${encodeURIComponent(file.id)}/preview`;
    $("filePreviewTitle").textContent = file.name;
    $("filePreviewMeta").textContent = `${file.rel_path || file.path} · ${file.mime_type} · ${fmtBytes(file.size_bytes)}`;
    const body = $("filePreviewBody");
    if (file.is_image) {
      body.innerHTML = `<img src="${url}" style="max-width:100%;border-radius:8px;" alt="${escapeHtml(file.name)}" />`;
    } else {
      body.innerHTML = `<div class="muted-empty">Loading preview…</div>`;
      try {
        const data = await api(url);
        body.innerHTML = `<div class="code-wrap"><pre><code>${escapeHtml(data.preview || "")}</code></pre></div>${data.truncated ? `<span class="micro-note">Preview truncated to first 16 KB.</span>` : ""}`;
      } catch (err) {
        body.innerHTML = `<div class="error-box">${escapeHtml(err.message)}</div>`;
      }
    }
    $("filePreviewModal").classList.remove("hidden");
  }

  async function triggerHandoff(target, launch = false) {
    const sess = await ensureSession();
    try {
      const prompt = $("promptInput").value.trim() || $("jarvisGoalInput").value.trim();
      const res = await api(`/api/sessions/${encodeURIComponent(sess.id)}/files/handoff`, {
        method: "POST",
        body: JSON.stringify({ target, prompt, launch }),
      });
      if (target === "folder") {
        showToast(res.ok ? "Opened uploads folder." : "Folder unavailable", res.ok ? "ok" : "error");
        return;
      }
      if (target === "opencode") {
        showToast(launch ? "OpenCode terminal opened & command copied!" : "Copied OpenCode -f command!", "ok");
      } else if (target === "antigravity") {
        showToast("Antigravity brief copied & uploads folder opened!", "ok");
      } else {
        showToast("Copied staged file paths!", "ok");
      }
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function renderFilesEverywhere() {
    // Composer chips
    const bar = $("composerAttachments");
    bar.classList.toggle("hidden", state.files.length === 0);
    bar.innerHTML = state.files.map((f) => {
      const thumb = f.is_image && state.currentSession
        ? `<img src="/api/sessions/${encodeURIComponent(state.currentSession.id)}/files/${encodeURIComponent(f.id)}/preview" alt="" />`
        : "";
      return `<span class="att-chip" title="${escapeHtml(f.rel_path || f.path)}">${thumb}<span>${escapeHtml(f.name)}</span><button type="button" data-rm-f="${escapeHtml(f.id)}">✕</button></span>`;
    }).join("");
    bar.querySelectorAll("[data-rm-f]").forEach((b) => { b.onclick = () => removeFile(b.dataset.rmF); });

    // Drawer list
    const dl = $("drawerFilesList");
    dl.innerHTML = state.files.length
      ? state.files.map((f) => `
          <div class="drawer-item">
            <div class="drawer-item-main" data-prev-f="${escapeHtml(f.id)}">
              <strong>${escapeHtml(f.name)}</strong>
              <span>${fmtBytes(f.size_bytes)} · ${escapeHtml(f.source)}</span>
            </div>
            <button type="button" class="mini-btn" data-rm-f="${escapeHtml(f.id)}">✕</button>
          </div>`).join("")
      : `<div class="muted-empty">Drop files anywhere or click + Attach.</div>`;
    dl.querySelectorAll("[data-prev-f]").forEach((el) => {
      el.onclick = () => previewFile(state.files.find((x) => x.id === el.dataset.prevF));
    });
    dl.querySelectorAll("[data-rm-f]").forEach((b) => { b.onclick = () => removeFile(b.dataset.rmF); });

    if (state.view === "files") renderFilesView();
  }

  function renderFilesView() {
    const grid = $("filesGrid");
    if (!grid) return;
    if (!state.files.length) {
      grid.innerHTML = `<div class="muted-empty">No files attached to this session yet. Drop files above or press Ctrl+V to paste a screenshot.</div>`;
      return;
    }
    grid.innerHTML = state.files.map((f) => {
      const thumbUrl = state.currentSession
        ? `/api/sessions/${encodeURIComponent(state.currentSession.id)}/files/${encodeURIComponent(f.id)}/preview`
        : "";
      const ext = (f.name.split(".").pop() || "FILE").toUpperCase().slice(0, 6);
      return `<div class="file-card">
        <div class="file-thumb">${f.is_image && thumbUrl ? `<img src="${thumbUrl}" alt="${escapeHtml(f.name)}" />` : `<span>${escapeHtml(ext)}</span>`}</div>
        <div class="file-body">
          <div class="file-name" title="${escapeHtml(f.name)}">${escapeHtml(f.name)}</div>
          <div class="file-meta">${fmtBytes(f.size_bytes)} · ${escapeHtml(f.source)} · #${escapeHtml(f.sha256_short)}</div>
        </div>
        <div class="file-actions">
          <button type="button" class="mini-btn" style="flex:1;" data-prev-f="${escapeHtml(f.id)}">Preview</button>
          <button type="button" class="mini-btn" data-rm-f="${escapeHtml(f.id)}">Remove</button>
        </div>
      </div>`;
    }).join("");
    grid.querySelectorAll("[data-prev-f]").forEach((b) => {
      b.onclick = () => previewFile(state.files.find((x) => x.id === b.dataset.prevF));
    });
    grid.querySelectorAll("[data-rm-f]").forEach((b) => { b.onclick = () => removeFile(b.dataset.rmF); });
  }

  // ── Collaboration SSE Runner & Timeline ───────────────────────────────────
  async function consumeSse(resp, onEvent) {
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const parts = buf.split("\n\n");
      buf = parts.pop() || "";
      for (const block of parts) {
        const line = block.split("\n").find((l) => l.startsWith("data: "));
        if (!line) continue;
        try { onEvent(JSON.parse(line.slice(6))); } catch { /* ignore malformed */ }
      }
    }
  }

  function updateFlowRibbon(phaseText, nodes = []) {
    const ribbon = $("flowRibbon");
    ribbon.classList.remove("hidden");
    $("flowPhaseLabel").textContent = phaseText;
    if (nodes.length) {
      $("flowNodes").innerHTML = nodes.map((n, i) =>
        `${i > 0 ? `<span class="flow-arrow">→</span>` : ""}<span class="flow-node ${n.status || ""}">${escapeHtml(n.label)}</span>`
      ).join("");
    }
  }

  function startFlowTimer() {
    clearInterval(state.flowTimerId);
    state.flowStartMs = performance.now();
    state.flowTimerId = setInterval(() => {
      $("flowTimer").textContent = `${((performance.now() - state.flowStartMs) / 1000).toFixed(1)}s`;
    }, 100);
  }

  function stopFlowTimer() {
    clearInterval(state.flowTimerId);
    state.flowTimerId = null;
  }

  function createAgentCard(meta, isSynth = false) {
    const card = document.createElement("div");
    card.className = `agent-card ${isSynth ? "synthesis" : ""}`;
    card.dataset.agentId = meta.agent_id;
    card.dataset.round = String(meta.round || 1);
    card.innerHTML = `
      <div class="agent-card-head">
        <div class="agent-card-title">
          <span class="agent-swatch" style="background:${escapeHtml(meta.color || "#0f766e")}"></span>
          <div>
            <strong>${isSynth ? "Synthesis · " : ""}${escapeHtml(meta.agent_name || meta.agent_id)}${meta.round > 1 && !isSynth ? ` · R${meta.round}` : ""}</strong>
            <div class="agent-card-sub">${escapeHtml(meta.role || "")} · <span class="mono">${escapeHtml(meta.model || "default")}</span></div>
          </div>
        </div>
        <div class="agent-card-tools">
          <span class="card-stat">running…</span>
          <button type="button" class="mini-btn card-copy-btn">Copy</button>
          <button type="button" class="mini-btn card-fold-btn">Hide</button>
        </div>
      </div>
      <div class="agent-card-body md-body"></div>`;
    const body = card.querySelector(".agent-card-body");
    card.querySelector(".card-fold-btn").onclick = (e) => {
      body.classList.toggle("collapsed");
      e.target.textContent = body.classList.contains("collapsed") ? "Show" : "Hide";
    };
    card.querySelector(".card-copy-btn").onclick = () => {
      navigator.clipboard?.writeText(card.dataset.raw || "").catch(() => {});
      showToast("Copied response", "ok");
    };
    card.dataset.raw = "";
    return card;
  }

  function finishAgentCard(card, res, turnIndex = null) {
    const stat = card.querySelector(".card-stat");
    const body = card.querySelector(".agent-card-body");
    const secs = ((res.duration_ms || 0) / 1000).toFixed(1);
    const words = countWords(res.content);
    const chars = (res.content || "").length;
    stat.textContent = res.status === "ok" ? `${secs}s · ${words}w · ${chars}ch` : `${secs}s · ${res.status}`;
    card.dataset.raw = res.content || "";
    if (res.status === "error" && !res.content) {
      body.innerHTML = `<div class="error-box">${escapeHtml(res.error || "Agent failed.")}</div>`;
    } else {
      body.innerHTML = (res.error ? `<div class="error-box" style="margin-bottom:8px;">${escapeHtml(res.error)}</div>` : "") + renderMarkdown(res.content || "");
      wireRichLinksAndCopy(body);
    }
    if (turnIndex !== null && !card.querySelector(".card-retry-btn")) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "mini-btn card-retry-btn";
      btn.textContent = "Retry";
      btn.onclick = () => retryAgentInTurn(turnIndex, res.agent_id, res.round_index || 1, card);
      card.querySelector(".agent-card-tools").prepend(btn);
    }
  }

  function buildCompareWidget(entry) {
    const cands = [
      ...(entry.turns || []).map((t) => ({ id: `${t.agent_id}:r${t.round_index || 1}`, label: `${t.agent_name} (R${t.round_index || 1})`, content: t.content || "" })),
      ...(entry.synthesis ? [{ id: "synthesis", label: `Synthesis (${entry.synthesis.agent_name})`, content: entry.synthesis.content || "" }] : []),
    ];
    if (cands.length < 2) return null;
    const wrap = document.createElement("div");
    wrap.className = "compare-box hidden";
    const opts = cands.map((c, i) => `<option value="${i}">${escapeHtml(c.label)}</option>`).join("");
    wrap.innerHTML = `
      <div class="compare-toolbar">
        <span class="strip-label">Compare:</span>
        <select class="cmp-a">${opts}</select>
        <span>vs</span>
        <select class="cmp-b">${opts}</select>
        <button type="button" class="mini-btn cmp-mode-btn" data-m="side">Side-by-Side</button>
        <button type="button" class="mini-btn cmp-mode-btn" data-m="diff">Line Diff</button>
      </div>
      <div class="cmp-out"></div>`;
    const selA = wrap.querySelector(".cmp-a");
    const selB = wrap.querySelector(".cmp-b");
    selB.value = "1";
    let mode = "side";
    const render = () => {
      const a = cands[Number(selA.value)] || cands[0];
      const b = cands[Number(selB.value)] || cands[1];
      const out = wrap.querySelector(".cmp-out");
      if (mode === "side") {
        out.innerHTML = `<div class="compare-side-grid"><div class="compare-col md-body"><h4>${escapeHtml(a.label)}</h4>${renderMarkdown(a.content)}</div><div class="compare-col md-body"><h4>${escapeHtml(b.label)}</h4>${renderMarkdown(b.content)}</div></div>`;
        wireRichLinksAndCopy(out);
      } else {
        const diff = computeLineDiff(a.content, b.content);
        out.innerHTML = `<div class="diff-view">${diff.map((d) => `<div class="diff-line ${d.t}">${d.t === "add" ? "+ " : d.t === "del" ? "− " : "  "}${escapeHtml(d.s)}</div>`).join("")}</div>`;
      }
    };
    selA.onchange = render;
    selB.onchange = render;
    wrap.querySelectorAll(".cmp-mode-btn").forEach((b) => {
      b.onclick = () => { mode = b.dataset.m; render(); };
    });
    render();
    return wrap;
  }

  function renderTurnGroup(entry, msgIdx) {
    const group = document.createElement("div");
    group.className = "turn-group";
    const user = document.createElement("div");
    user.className = "user-prompt-card";
    user.innerHTML = `
      <div class="user-prompt-meta">
        <span>${escapeHtml((entry.mode || "council").toUpperCase())}${(entry.attachment_ids || []).length ? ` · ${entry.attachment_ids.length} file(s)` : ""}</span>
        <div style="display:flex;gap:6px;">
          <button type="button" class="mini-btn cmp-toggle-btn hidden">Compare / Diff</button>
          <button type="button" class="mini-btn resynth-btn">Re-synthesize</button>
        </div>
      </div>
      <div class="user-prompt-text">${escapeHtml(entry.prompt || "")}</div>`;
    group.appendChild(user);

    const grid = document.createElement("div");
    grid.className = "agent-cards-grid";
    (entry.turns || []).forEach((t) => {
      const ag = state.agents.find((a) => a.id === t.agent_id) || {};
      const card = createAgentCard({ ...t, color: ag.color || "#0f766e", round: t.round_index });
      finishAgentCard(card, t, msgIdx);
      grid.appendChild(card);
    });
    if (entry.synthesis) {
      const s = entry.synthesis;
      const ag = state.agents.find((a) => a.id === s.agent_id) || {};
      const scard = createAgentCard({ ...s, color: ag.color || "#0f766e" }, true);
      finishAgentCard(scard, s, null);
      grid.appendChild(scard);
    }
    group.appendChild(grid);

    const cmp = buildCompareWidget(entry);
    if (cmp) {
      const btn = user.querySelector(".cmp-toggle-btn");
      btn.classList.remove("hidden");
      btn.onclick = () => cmp.classList.toggle("hidden");
      group.appendChild(cmp);
    }
    user.querySelector(".resynth-btn").onclick = () => resynthesizeTurn(msgIdx, group);
    return group;
  }

  function renderTimelineFromSession(rec) {
    const tl = $("timeline");
    tl.innerHTML = "";
    const hasTurns = (rec?.messages || []).length > 0;
    $("emptyStudio").classList.toggle("hidden", hasTurns);
    tl.classList.toggle("hidden", !hasTurns);
    if (!hasTurns) return;
    rec.messages.forEach((entry, idx) => tl.appendChild(renderTurnGroup(entry, idx)));
  }

  async function runCollaboration() {
    const prompt = $("promptInput").value.trim();
    const selected = state.agents.filter((a) => a.enabled).map((a) => a.id);
    if (!prompt) { showToast("Enter a task prompt first.", "error"); return; }
    if (!selected.length) { showToast("Enable at least one agent.", "error"); return; }

    $("emptyStudio").classList.add("hidden");
    $("timeline").classList.remove("hidden");
    $("promptInput").value = "";

    const abort = new AbortController();
    state.activeAbort = abort;
    $("stopBtn").classList.remove("hidden");
    $("runBtn").disabled = true;
    $("statusBadge").textContent = "Running…";
    document.body.dataset.runState = "running";
    startFlowTimer();

    const flowNodes = selected.map((id) => ({
      id,
      label: state.agents.find((a) => a.id === id)?.name || id,
      status: "",
    }));
    updateFlowRibbon(`Starting ${state.mode}…`, flowNodes);

    const group = document.createElement("div");
    group.className = "turn-group";
    group.innerHTML = `<div class="user-prompt-card"><div class="user-prompt-meta"><span>${escapeHtml(state.mode.toUpperCase())}${state.files.length ? ` · ${state.files.length} file(s)` : ""}</span></div><div class="user-prompt-text">${escapeHtml(prompt)}</div></div><div class="agent-cards-grid"></div>`;
    const grid = group.querySelector(".agent-cards-grid");
    $("timeline").appendChild(group);
    group.scrollIntoView({ behavior: "smooth", block: "end" });

    const liveCards = new Map();

    try {
      const resp = await fetch("/api/collaborate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: abort.signal,
        body: JSON.stringify({
          session_id: state.currentSession?.id || null,
          prompt,
          mode: state.mode,
          agent_ids: selected,
          synthesizer_id: $("synthSelect").value || null,
          workspace_dir: $("workspaceInput").value.trim() || state.settings.workspace_dir,
          rounds: Number($("roundsSelect").value || 2),
          auto_approve_tools: $("autoApproveCheck").checked,
          synthesize_all_rounds: $("synthAllRoundsCheck").checked,
          attachment_ids: state.files.map((f) => f.id),
        }),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);

      await consumeSse(resp, (ev) => {
        if (ev.type === "session") {
          if (!state.currentSession) {
            state.currentSession = { id: ev.session_id, title: ev.title, messages: [], files: state.files };
          }
          $("sessionTitleText").textContent = ev.title;
        } else if (ev.type === "agent_start") {
          const isSynth = ev.phase === "synthesis";
          const key = isSynth ? "synth" : `${ev.agent_id}:r${ev.round}`;
          const card = createAgentCard(ev, isSynth);
          grid.appendChild(card);
          liveCards.set(key, card);
          const fn = flowNodes.find((n) => n.id === ev.agent_id);
          if (fn) fn.status = "running";
          updateFlowRibbon(isSynth ? "Synthesizing consensus…" : `${ev.phase.toUpperCase()} · ${ev.agent_name} (R${ev.round}/${ev.total})`, flowNodes);
        } else if (ev.type === "agent_chunk") {
          const isSynth = ev.phase === "synthesis";
          const key = isSynth ? "synth" : `${ev.agent_id}:r${ev.round}`;
          const card = liveCards.get(key);
          if (card) {
            card.dataset.raw = (card.dataset.raw || "") + ev.chunk;
            card.querySelector(".agent-card-body").textContent = card.dataset.raw;
          }
        } else if (ev.type === "agent_done") {
          const isSynth = ev.phase === "synthesis";
          const key = isSynth ? "synth" : `${ev.result.agent_id}:r${ev.round}`;
          const card = liveCards.get(key);
          if (card) finishAgentCard(card, ev.result, null);
          const fn = flowNodes.find((n) => n.id === ev.result.agent_id);
          if (fn) fn.status = ev.result.status === "ok" ? "ok" : "error";
          updateFlowRibbon(isSynth ? "Synthesis done" : `${ev.result.agent_name} ${ev.result.status}`, flowNodes);
        } else if (ev.type === "complete") {
          updateFlowRibbon("Completed", flowNodes);
          api(`/api/sessions/${encodeURIComponent(ev.session_id)}`).then((rec) => {
            state.currentSession = rec;
            renderTimelineFromSession(rec);
          }).catch(() => {});
          api("/api/sessions").then((s) => { state.sessions = s; renderSessionsList(); $("drawerSessionCount").textContent = String(s.length); }).catch(() => {});
        } else if (ev.type === "error") {
          showToast(ev.error || "Run error", "error");
        }
      });
    } catch (err) {
      if (err.name === "AbortError") {
        liveCards.forEach((c) => {
          const st = c.querySelector(".card-stat");
          if (st && st.textContent.includes("running")) st.textContent = "stopped";
        });
        updateFlowRibbon("Stopped by user", flowNodes);
        showToast("Run stopped.");
      } else {
        showToast(err.message, "error");
      }
    } finally {
      state.activeAbort = null;
      stopFlowTimer();
      $("stopBtn").classList.add("hidden");
      $("runBtn").disabled = false;
      $("statusBadge").textContent = "Ready";
      document.body.dataset.runState = "idle";
    }
  }

  async function retryAgentInTurn(msgIdx, agentId, roundIdx, card) {
    if (!state.currentSession) return;
    card.querySelector(".card-stat").textContent = "retrying…";
    card.dataset.raw = "";
    try {
      const resp = await fetch(`/api/sessions/${encodeURIComponent(state.currentSession.id)}/retry-agent`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message_index: msgIdx,
          agent_id: agentId,
          round_index: roundIdx,
          auto_approve_tools: $("autoApproveCheck").checked,
        }),
      });
      await consumeSse(resp, (ev) => {
        if (ev.type === "agent_chunk") {
          card.dataset.raw += ev.chunk;
          card.querySelector(".agent-card-body").textContent = card.dataset.raw;
        } else if (ev.type === "agent_done") {
          finishAgentCard(card, ev.result, msgIdx);
        } else if (ev.type === "complete") {
          openSession(state.currentSession.id);
        }
      });
    } catch (err) { showToast(err.message, "error"); }
  }

  async function resynthesizeTurn(msgIdx) {
    if (!state.currentSession) return;
    const synthId = $("synthSelect").value || state.settings.synthesizer_agent_id;
    showToast("Re-synthesizing…");
    try {
      const resp = await fetch(`/api/sessions/${encodeURIComponent(state.currentSession.id)}/resynthesize`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message_index: msgIdx,
          synthesizer_id: synthId,
          synthesize_all_rounds: $("synthAllRoundsCheck").checked,
        }),
      });
      await consumeSse(resp, (ev) => {
        if (ev.type === "complete") {
          showToast("Synthesis updated!", "ok");
          openSession(state.currentSession.id);
        }
      });
    } catch (err) { showToast(err.message, "error"); }
  }

  // ── Jarvis Full Desktop Automation View ───────────────────────────────────
  let jarvisEligibility = {};

  async function refreshJarvisStatus() {
    try {
      const st = await api("/api/jarvis/status");
      jarvisEligibility = st.eligibility || {};
      renderJarvisAgentSelect();
      renderWindowsList(st.windows || []);
      const pill = $("jarvisStatusPill");
      if (st.active_run_id) {
        pill.textContent = `Active (${st.active_run_id})`;
        pill.className = "status-chip live";
      } else if (!st.driver_available) {
        pill.textContent = "Windows Only";
        pill.className = "status-chip warn";
      } else {
        pill.textContent = `Ready · ${st.screen_size[0]}×${st.screen_size[1]}`;
        pill.className = "status-chip";
      }
    } catch { /* ignore */ }
  }

  function renderJarvisAgentSelect() {
    const sel = $("jarvisAgentSelect");
    if (!sel) return;
    const prev = sel.value;
    let eligibleCount = 0;
    sel.innerHTML = state.agents.map((a) => {
      const el = jarvisEligibility[a.id] || state.health.agents?.[a.id]?.vision || {};
      if (el.eligible) eligibleCount++;
      const tag = el.eligible ? "✓ Vision" : "No Vision API";
      return `<option value="${escapeHtml(a.id)}" ${el.eligible ? "" : "disabled"}>${escapeHtml(a.name)} — ${tag}</option>`;
    }).join("");

    const firstOk = state.agents.find((a) => (jarvisEligibility[a.id] || state.health.agents?.[a.id]?.vision)?.eligible);
    if (prev && state.agents.some((a) => a.id === prev && !sel.querySelector(`option[value="${CSS.escape(prev)}"]`)?.disabled)) {
      sel.value = prev;
    } else if (firstOk) {
      sel.value = firstOk.id;
    }

    const banner = $("jarvisIneligibleBanner");
    if (eligibleCount === 0) {
      banner.classList.remove("hidden");
      banner.innerHTML = `<span>No vision-capable agent configured for Jarvis yet. Add a Gemini or OpenRouter key, or create a Jarvis preset.</span><button type="button" class="btn primary sm" id="quickCreateJarvisBtn">+ Create Jarvis (Gemini)</button>`;
      $("quickCreateJarvisBtn").onclick = () => openAgentModal(null, "jarvis_gemini");
      $("jarvisLaunchBtn").disabled = true;
    } else {
      banner.classList.add("hidden");
      $("jarvisLaunchBtn").disabled = false;
    }
    updateJarvisAgentHint();
  }

  function updateJarvisAgentHint() {
    const id = $("jarvisAgentSelect").value;
    const info = jarvisEligibility[id] || state.health.agents?.[id]?.vision || {};
    const h = $("jarvisAgentHint");
    h.className = `field-hint ${info.eligible ? "" : "bad"}`;
    h.textContent = info.reason || (info.provider_mode ? `Provider mode: ${info.provider_mode}` : "");
  }

  function renderWindowsList(wins) {
    const list = $("jarvisWindowsList");
    if (!list) return;
    list.innerHTML = wins.length
      ? wins.slice(0, 14).map((w) => `<div class="win-row ${w.is_active ? "active" : ""}" title="${escapeHtml(w.title)}">${escapeHtml(w.title)}</div>`).join("")
      : `<div class="muted-empty">No windows listed.</div>`;
  }

  async function captureJarvisPreview() {
    try {
      const res = await api("/api/jarvis/screenshot", {
        method: "POST",
        body: JSON.stringify({
          all_screens: $("jarvisAllScreensCheck").checked,
          auto_hide_window: $("jarvisAutoHideCheck").checked,
        }),
      });
      $("jarvisScreenImg").src = res.image_data_url;
      $("jarvisScreenImg").classList.remove("hidden");
      $("jarvisEmptyScreen").classList.add("hidden");
      $("jarvisMarker").classList.add("hidden");
      $("screenFrameMeta").textContent = `${res.physical_width}×${res.physical_height} px (vision ${res.vision_width}×${res.vision_height})`;
      renderWindowsList(res.windows || []);
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function appendJarvisLog(step) {
    const list = $("jarvisLogList");
    if (list.querySelector(".muted-empty")) list.innerHTML = "";
    const row = document.createElement("div");
    row.className = "jarvis-log-row";
    const act = step.action || {};
    row.innerHTML = `
      <div>
        <strong>Step ${step.step} · ${escapeHtml(act.type || "?")}</strong>
        <span class="risk-badge ${escapeHtml(act.risk || "medium")}">${escapeHtml(act.risk || "medium")}</span>
        <div class="micro-note">${escapeHtml(act.reason || step.thought || "")}</div>
        <div class="mono" style="font-size:11px;margin-top:2px;">${escapeHtml(step.result || "")}</div>
      </div>
      <span class="badge-tag ${step.status === "ok" || step.status === "done" ? "ok" : step.status === "error" ? "bad" : ""}">${escapeHtml(step.status)}</span>`;
    list.prepend(row);
  }

  async function launchJarvisRun() {
    const goal = $("jarvisGoalInput").value.trim();
    const agentId = $("jarvisAgentSelect").value;
    if (!goal) { showToast("Enter a goal for Jarvis first.", "error"); return; }
    if (!agentId) { showToast("Select a vision-capable agent.", "error"); return; }

    const sess = await ensureSession();
    $("jarvisLogList").innerHTML = `<div class="muted-empty">Starting Jarvis…</div>`;
    $("jarvisLaunchBtn").disabled = true;
    $("jarvisStopBtn").classList.remove("hidden");
    $("railJarvisDot").classList.remove("hidden");
    $("jarvisStatusPill").textContent = "Running…";
    $("jarvisStatusPill").className = "status-chip live";

    const abort = new AbortController();
    state.jarvisAbort = abort;

    try {
      const resp = await fetch("/api/jarvis/runs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: abort.signal,
        body: JSON.stringify({
          session_id: sess.id,
          agent_id: agentId,
          goal,
          execution_mode: $("jarvisExecMode").value,
          allow_high_risk: $("jarvisAllowHighRiskCheck").checked,
          auto_hide_window: $("jarvisAutoHideCheck").checked,
          max_steps: Number($("jarvisMaxSteps").value || 15),
          all_screens: $("jarvisAllScreensCheck").checked,
          attachment_ids: state.files.map((f) => f.id),
        }),
      });
      if (!resp.ok) {
        const d = await resp.json().catch(() => ({}));
        throw new Error(d.detail || `HTTP ${resp.status}`);
      }

      await consumeSse(resp, (ev) => {
        if (ev.type === "jarvis_started") {
          state.jarvisRunId = ev.run_id;
          $("jarvisStatusPill").textContent = `Active · ${ev.execution_mode}`;
        } else if (ev.type === "jarvis_screenshot") {
          $("jarvisScreenImg").src = `${ev.thumb_url}?t=${Date.now()}`;
          $("jarvisScreenImg").classList.remove("hidden");
          $("jarvisEmptyScreen").classList.add("hidden");
          $("jarvisStepCounter").textContent = `Step ${ev.step}`;
          $("screenFrameMeta").textContent = `Step ${ev.step} · vision ${ev.vision_width}×${ev.vision_height}`;
          renderWindowsList(ev.windows || []);
        } else if (ev.type === "jarvis_action_pending") {
          const m = $("jarvisMarker");
          if (ev.marker) {
            m.style.left = `${ev.marker.x_pct}%`;
            m.style.top = `${ev.marker.y_pct}%`;
            m.classList.remove("hidden");
          } else {
            m.classList.add("hidden");
          }
          if (ev.needs_approval) {
            $("approvalRiskBadge").textContent = String(ev.action.risk || "medium").toUpperCase();
            $("approvalRiskBadge").className = `risk-badge ${ev.action.risk || "medium"}`;
            $("approvalActionType").textContent = ev.action.type;
            $("approvalReason").textContent = ev.action.reason || ev.thought || "";
            $("approvalParams").textContent = JSON.stringify(ev.action.params || {}, null, 2);
            $("jarvisApprovalCard").classList.remove("hidden");
          }
        } else if (ev.type === "jarvis_action_result") {
          $("jarvisApprovalCard").classList.add("hidden");
          appendJarvisLog(ev);
        } else if (ev.type === "jarvis_stopped") {
          $("jarvisApprovalCard").classList.add("hidden");
          showToast(ev.reason || "Jarvis stopped.");
        } else if (ev.type === "jarvis_error") {
          showToast(ev.error || "Jarvis error", "error");
        } else if (ev.type === "jarvis_done") {
          $("jarvisApprovalCard").classList.add("hidden");
          $("jarvisMarker").classList.add("hidden");
          showToast(`Jarvis ${ev.status}: ${ev.final_message || ""}`.slice(0, 120), ev.status === "completed" ? "ok" : "info");
        }
      });
    } catch (err) {
      if (err.name !== "AbortError") showToast(err.message, "error");
    } finally {
      state.jarvisRunId = null;
      state.jarvisAbort = null;
      $("jarvisLaunchBtn").disabled = false;
      $("jarvisStopBtn").classList.add("hidden");
      $("jarvisApprovalCard").classList.add("hidden");
      $("railJarvisDot").classList.add("hidden");
      refreshJarvisStatus();
    }
  }

  async function sendJarvisDecision(decision) {
    if (!state.jarvisRunId) return;
    $("jarvisApprovalCard").classList.add("hidden");
    try {
      await api(`/api/jarvis/runs/${encodeURIComponent(state.jarvisRunId)}/decision`, {
        method: "POST",
        body: JSON.stringify({ decision }),
      });
    } catch (err) { showToast(err.message, "error"); }
  }

  async function stopJarvisRun() {
    if (state.jarvisRunId) {
      await api(`/api/jarvis/runs/${encodeURIComponent(state.jarvisRunId)}/stop`, { method: "POST" }).catch(() => {});
    }
    state.jarvisAbort?.abort();
  }

  // ── Settings & Smart Key Paste ────────────────────────────────────────────
  function populateSettingsForm() {
    const f = $("settingsForm");
    if (!f) return;
    ["gemini_api_key", "agy_bin", "openrouter_api_key", "openai_api_key", "openai_base_url",
      "anthropic_api_key", "claude_bin", "opencode_bin", "ollama_url", "timeout_seconds", "debate_rounds"].forEach((k) => {
      if (f.elements[k] && state.settings[k] !== undefined) f.elements[k].value = state.settings[k];
    });
  }

  // ── Event Wiring ──────────────────────────────────────────────────────────
  function wireEvents() {
    document.querySelectorAll(".rail-btn[data-view]").forEach((b) => {
      b.onclick = () => switchView(b.dataset.view);
    });
    $("brandHomeBtn").onclick = () => switchView("studio");
    $("topbarJarvisBtn").onclick = () => switchView("jarvis");
    $("railNewAgentBtn").onclick = () => openAgentModal();
    $("openCreateAgentBtn").onclick = () => openAgentModal();
    $("composerAddAgentBtn").onclick = () => openAgentModal();
    $("drawerCreateAgentBtn").onclick = () => openAgentModal();
    $("emptyNewAgentBtn").onclick = () => openAgentModal();
    $("emptyOpenKeysBtn").onclick = () => switchView("keys");
    $("emptyAttachBtn").onclick = pickFilesNative;
    $("composerAttachBtn").onclick = pickFilesNative;
    $("drawerAttachBtn").onclick = pickFilesNative;
    $("filesPickNativeBtn").onclick = pickFilesNative;
    $("filesUploadBtn").onclick = () => $("hiddenFileInput").click();
    $("hiddenFileInput").onchange = (e) => { uploadBrowserFiles(e.target.files, "upload"); e.target.value = ""; };
    $("filesOpenFolderBtn").onclick = () => triggerHandoff("folder", false);
    $("drawerOpenUploadsBtn").onclick = () => triggerHandoff("folder", false);

    $("watchGuideBtn").onclick = () => $("videoGuideModal").classList.remove("hidden");
    $("polarityToggleBtn").onclick = async () => {
      applyPolarity(document.body.dataset.polarity === "dark" ? "light" : "dark");
      await api("/api/settings", { method: "PUT", body: JSON.stringify(state.settings) }).catch(() => {});
    };

    document.querySelectorAll(".mode-tab").forEach((b) => { b.onclick = () => setMode(b.dataset.mode); });
    document.querySelectorAll(".starter-card").forEach((c) => {
      c.onclick = () => {
        if (c.dataset.action === "jarvis") { switchView("jarvis"); return; }
        if (c.dataset.mode) setMode(c.dataset.mode);
        $("promptInput").value = c.dataset.prompt || "";
        $("promptInput").focus();
      };
    });

    $("runBtn").onclick = runCollaboration;
    $("stopBtn").onclick = () => state.activeAbort?.abort();
    $("promptInput").onkeydown = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); runCollaboration(); }
    };

    $("newSessionBtn").onclick = startNewSession;
    $("sessionTitleBtn").onclick = async () => {
      if (!state.currentSession) return;
      const next = await uiPrompt("Rename session:", state.currentSession.title, "Rename Session");
      if (!next) return;
      const rec = await api(`/api/sessions/${encodeURIComponent(state.currentSession.id)}`, {
        method: "PATCH", body: JSON.stringify({ title: next }),
      });
      state.currentSession.title = rec.title;
      state.sessions = await api("/api/sessions");
      renderAll();
    };

    $("browseWorkspaceBtn").onclick = async () => {
      const res = await api("/api/workspace/browse", { method: "POST" });
      if (res.path) {
        $("workspaceInput").value = res.path;
        state.settings.workspace_dir = res.path;
        await api("/api/settings", { method: "PUT", body: JSON.stringify(state.settings) });
        checkWorkspacePath();
        showToast("Workspace updated!", "ok");
      }
    };
    $("workspaceInput").onchange = async () => {
      state.settings.workspace_dir = $("workspaceInput").value.trim();
      await api("/api/settings", { method: "PUT", body: JSON.stringify(state.settings) });
      checkWorkspacePath();
    };

    $("exportBtn").onclick = async () => {
      if (!state.currentSession) { showToast("Open or run a session first.", "error"); return; }
      const res = await api(`/api/sessions/${encodeURIComponent(state.currentSession.id)}/export-save`, { method: "POST" });
      if (res.saved) showToast(`Saved to ${res.path}`, "ok");
      else if (res.fallback_url) openExternalUrl(window.location.origin + res.fallback_url);
    };

    $("toggleDrawerBtn").onclick = () => {
      const d = $("contextDrawer");
      if (window.innerWidth <= 1180) d.classList.toggle("force-open");
      else d.classList.toggle("collapsed");
    };
    document.querySelectorAll(".dtab").forEach((t) => {
      t.onclick = () => {
        document.querySelectorAll(".dtab").forEach((x) => x.classList.toggle("active", x === t));
        $("dtabFiles").classList.toggle("hidden", t.dataset.dtab !== "files");
        $("dtabSessions").classList.toggle("hidden", t.dataset.dtab !== "sessions");
        $("dtabRoster").classList.toggle("hidden", t.dataset.dtab !== "roster");
      };
    });
    $("sessionSearchInput").oninput = renderSessionsList;

    $("teamRolePresetSelect").onchange = async (e) => {
      const roles = ROLE_PRESETS[e.target.value];
      if (!roles) return;
      state.agents.forEach((a, i) => { a.role = roles[i % roles.length]; });
      await api("/api/agents", { method: "PUT", body: JSON.stringify(state.agents) });
      e.target.value = "";
      showToast("Applied team role preset!", "ok");
      renderAll();
    };

    document.querySelectorAll("[data-handoff]").forEach((btn) => {
      btn.onclick = () => triggerHandoff(btn.dataset.handoff, btn.dataset.launch === "true");
    });

    // Agents view buttons
    $("refreshAgentsHealthBtn").onclick = () => { refreshHealth(); refreshCatalog(); refreshDiagnostics(); showToast("Refreshed status."); };
    $("resetAgentsBtn").onclick = async () => {
      if (!(await uiConfirm("Restore default 4 built-in agents? Custom agents will be replaced.", "Restore Defaults"))) return;
      state.agents = await api("/api/agents/reset", { method: "POST" });
      renderAll();
      refreshHealth();
      refreshDiagnostics();
    };
    document.querySelectorAll("[data-tpl]").forEach((b) => { b.onclick = () => openAgentModal(null, b.dataset.tpl); });
    document.querySelectorAll("[data-form-tpl]").forEach((b) => { b.onclick = () => applyTemplateToAgentForm(b.dataset.formTpl); });
    $("agentKindSelect").onchange = updateAgentFormKindHints;

    $("agentAddRefFileBtn").onclick = () => $("agentRefFileInput").click();
    $("agentRefFileInput").onchange = async (e) => {
      const aid = $("agentForm").elements.editing_id.value;
      if (!aid) return;
      for (const file of Array.from(e.target.files || [])) {
        const b64 = await fileToBase64(file);
        await api(`/api/agents/${encodeURIComponent(aid)}/files`, {
          method: "POST",
          body: JSON.stringify({ name: file.name, mime_type: file.type, data_base64: b64 }),
        });
      }
      e.target.value = "";
      state.agents = await api("/api/agents");
      renderAgentRefFiles(aid);
      renderAgentsView();
      showToast("Reference file added!", "ok");
    };

    $("agentForm").onsubmit = async (e) => {
      e.preventDefault();
      const f = e.target;
      const editId = f.elements.editing_id.value;
      const existing = editId ? state.agents.find((a) => a.id === editId) : null;
      const caps = [];
      if (f.elements.cap_files.checked) caps.push("files");
      if (f.elements.cap_vision.checked) caps.push("vision");
      if (f.elements.cap_desktop_control.checked) caps.push("desktop_control");
      const extra = { ...(existing?.extra || {}) };
      const bu = f.elements.base_url.value.trim();
      const ak = f.elements.api_key.value.trim();
      if (bu) extra.base_url = bu; else delete extra.base_url;
      if (ak) extra.api_key = ak; else delete extra.api_key;
      const payload = {
        id: editId || "",
        name: f.elements.name.value.trim(),
        avatar: f.elements.avatar.value.trim(),
        color: f.elements.color.value || "#0f766e",
        role: f.elements.role.value.trim() || "Specialist",
        kind: f.elements.kind.value,
        model: f.elements.model.value.trim(),
        description: f.elements.description.value.trim(),
        system_prompt: f.elements.system_prompt.value.trim(),
        capabilities: caps,
        enabled: f.elements.enabled.checked,
        extra,
        reference_file_ids: existing?.reference_file_ids || [],
      };
      try {
        if (editId) {
          await api(`/api/agents/${encodeURIComponent(editId)}`, { method: "PUT", body: JSON.stringify(payload) });
          showToast(`Updated ${payload.name}`, "ok");
        } else {
          await api("/api/agents", { method: "POST", body: JSON.stringify(payload) });
          showToast(`Added ${payload.name}`, "ok");
        }
        state.agents = await api("/api/agents");
        $("agentModal").classList.add("hidden");
        renderAll();
        refreshHealth();
        refreshDiagnostics();
      } catch (err) { showToast(err.message, "error"); }
    };

    // Jarvis controls
    $("jarvisAgentSelect").onchange = updateJarvisAgentHint;
    $("jarvisCaptureBtn").onclick = captureJarvisPreview;
    $("jarvisLaunchBtn").onclick = launchJarvisRun;
    $("jarvisStopBtn").onclick = stopJarvisRun;
    $("jarvisApproveBtn").onclick = () => sendJarvisDecision("approve");
    $("jarvisSkipBtn").onclick = () => sendJarvisDecision("skip");
    $("jarvisRejectStopBtn").onclick = () => sendJarvisDecision("stop");

    // Keys & Settings
    $("refreshDiagnosticsBtn").onclick = refreshDiagnostics;
    $("smartKeyInput").oninput = async (e) => {
      const val = e.target.value.trim();
      if (!val) { $("smartKeyStatus").textContent = "Waiting for key…"; return; }
      try {
        const d = await api("/api/detect-key", { method: "POST", body: JSON.stringify({ api_key: val }) });
        $("smartKeyStatus").textContent = d.label || "Unknown prefix";
      } catch { /* ignore */ }
    };
    $("smartPasteApplyBtn").onclick = async () => {
      const val = $("smartKeyInput").value.trim();
      if (!val) return;
      const d = await api("/api/detect-key", { method: "POST", body: JSON.stringify({ api_key: val }) });
      if (!d.field) { showToast(d.hint || "Paste manually into the provider card.", "error"); return; }
      const f = $("settingsForm");
      if (f.elements[d.field]) f.elements[d.field].value = val;
      if (d.field === "openai_api_key" && d.base_url) f.elements.openai_base_url.value = d.base_url;
      $("smartKeyInput").value = "";
      $("smartKeyStatus").textContent = `Routed to ${d.label} — click Save Settings`;
      showToast(`Routed key into ${d.label}! Click Save Settings.`, "ok");
    };
    $("settingsForm").onsubmit = async (e) => {
      e.preventDefault();
      const f = e.target;
      const updated = { ...state.settings };
      ["gemini_api_key", "agy_bin", "openrouter_api_key", "openai_api_key", "openai_base_url",
        "anthropic_api_key", "claude_bin", "opencode_bin", "ollama_url"].forEach((k) => {
        updated[k] = f.elements[k].value.trim();
      });
      updated.timeout_seconds = Number(f.elements.timeout_seconds.value || 180);
      updated.debate_rounds = Number(f.elements.debate_rounds.value || 2);
      state.settings = await api("/api/settings", { method: "PUT", body: JSON.stringify(updated) });
      showToast("Settings saved!", "ok");
      refreshHealth();
      refreshDiagnostics();
      refreshCatalog();
    };
    document.querySelectorAll(".test-prov-btn").forEach((btn) => {
      btn.onclick = async () => {
        const f = $("settingsForm");
        const kind = btn.dataset.kind;
        const base = btn.dataset.base || (kind === "openai_compat" ? f.elements.openai_base_url.value.trim() : "");
        const keyMap = { gemini: "gemini_api_key", claude: "anthropic_api_key" };
        const key = btn.dataset.base?.includes("openrouter")
          ? f.elements.openrouter_api_key.value.trim()
          : (keyMap[kind] ? f.elements[keyMap[kind]].value.trim() : f.elements.openai_api_key.value.trim());
        const outId = btn.dataset.base?.includes("openrouter") ? "test-res-openrouter" : `test-res-${kind}`;
        const out = $(outId);
        out.className = "test-res";
        out.textContent = "Testing…";
        try {
          const r = await api("/api/test-provider", {
            method: "POST",
            body: JSON.stringify({ kind, api_key: key, base_url: base }),
          });
          out.className = `test-res ${r.ok ? "ok" : "bad"}`;
          out.textContent = r.message || (r.ok ? "Connected" : "Failed");
        } catch (err) {
          out.className = "test-res bad";
          out.textContent = err.message;
        }
      };
    });
    document.querySelectorAll("[data-ext]").forEach((btn) => {
      btn.onclick = () => openExternalUrl(btn.dataset.ext);
    });
    $("copyInstallCmdBtn").onclick = () => {
      navigator.clipboard?.writeText($("installCmdPreview").textContent.trim()).catch(() => {});
      showToast("Copied install command!", "ok");
    };

    // Modal close buttons
    document.querySelectorAll("[data-close]").forEach((b) => {
      b.onclick = () => {
        const m = $(b.dataset.close);
        m.classList.add("hidden");
        if (b.dataset.close === "videoGuideModal") $("guideModalVideo").pause();
      };
    });

    // Global Drag & Drop + Clipboard Image Paste
    let dragDepth = 0;
    window.addEventListener("dragenter", (e) => {
      if (!Array.from(e.dataTransfer?.types || []).includes("Files")) return;
      e.preventDefault();
      dragDepth++;
      $("dropOverlay").classList.remove("hidden");
    });
    window.addEventListener("dragover", (e) => {
      if (!Array.from(e.dataTransfer?.types || []).includes("Files")) return;
      e.preventDefault();
    });
    window.addEventListener("dragleave", () => {
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) $("dropOverlay").classList.add("hidden");
    });
    window.addEventListener("drop", (e) => {
      e.preventDefault();
      dragDepth = 0;
      $("dropOverlay").classList.add("hidden");
      if (e.dataTransfer?.files?.length) uploadBrowserFiles(e.dataTransfer.files, "upload");
    });
    window.addEventListener("paste", (e) => {
      const items = Array.from(e.clipboardData?.items || []);
      const imgs = items.filter((it) => it.type.startsWith("image/")).map((it) => it.getAsFile()).filter(Boolean);
      if (imgs.length) uploadBrowserFiles(imgs, "paste");
    });
  }

  wireEvents();
  loadInitial();
})();
