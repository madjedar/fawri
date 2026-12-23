const el = {
  dot: document.getElementById("ollama-dot"),
  betaPill: document.getElementById("beta-pill"),
  hotkey: document.getElementById("hotkey-chip"),
  ram: document.getElementById("ram-chip"),
  providerSelect: document.getElementById("provider-select"),
  modelSelect: document.getElementById("model-select"),
  toggleFast: document.getElementById("toggle-fast"),
  toggleRoute: document.getElementById("toggle-route"),
  btnUndo: document.getElementById("btn-undo"),
  btnClear: document.getElementById("btn-clear"),
  btnDrawer: document.getElementById("btn-drawer"),
  workspace: document.getElementById("workspace"),
  chatPane: document.getElementById("chat-pane"),
  messages: document.getElementById("messages"),
  messagesInner: document.getElementById("messages-inner"),
  emptyState: document.getElementById("empty-state"),
  input: document.getElementById("prompt-input"),
  micBtn: document.getElementById("mic-btn"),
  liveBtn: document.getElementById("live-btn"),
  stopBtn: document.getElementById("stop-btn"),
  sendBtn: document.getElementById("send-btn"),
  connLabel: document.getElementById("conn-label"),
  toolsLabel: document.getElementById("tools-label"),
  tabHistory: document.getElementById("tab-history"),
  tabTasks: document.getElementById("tab-tasks"),
  tabSettings: document.getElementById("tab-settings"),
  paneHistory: document.getElementById("pane-history"),
  paneTasks: document.getElementById("pane-tasks"),
  paneSettings: document.getElementById("pane-settings"),
  indexCountBadge: document.getElementById("index-count-badge"),
  indexDirInput: document.getElementById("index-dir-input"),
  btnIndexFolder: document.getElementById("btn-index-folder"),
  schedName: document.getElementById("sched-name"),
  schedPrompt: document.getElementById("sched-prompt"),
  schedType: document.getElementById("sched-type"),
  schedTime: document.getElementById("sched-time"),
  btnAddSched: document.getElementById("btn-add-sched"),
  schedList: document.getElementById("sched-list"),
  cfgFast: document.getElementById("cfg-fast"),
  cfgRoute: document.getElementById("cfg-route"),
  cfgStream: document.getElementById("cfg-stream"),
  cfgMaxSteps: document.getElementById("cfg-max-steps"),
  cfgTemp: document.getElementById("cfg-temp"),
  cfgCloudModel: document.getElementById("cfg-cloud-model"),
  cfgCloudUrl: document.getElementById("cfg-cloud-url"),
  cfgVoiceAuto: document.getElementById("cfg-voice-auto"),
  cfgVoiceTts: document.getElementById("cfg-voice-tts"),
  cfgVoiceEngine: document.getElementById("cfg-voice-engine"),
  cfgVoiceLang: document.getElementById("cfg-voice-lang"),
  cfgVoiceSilence: document.getElementById("cfg-voice-silence"),
  btnTestTts: document.getElementById("btn-test-tts"),
  envStatusList: document.getElementById("env-status-list"),
  envPathLabel: document.getElementById("env-path-label"),
  btnReloadEnv: document.getElementById("btn-reload-env"),
  btnSaveSettings: document.getElementById("btn-save-settings"),
  betaModal: document.getElementById("beta-modal"),
  betaClose: document.getElementById("beta-close"),
  betaForm: document.getElementById("beta-form"),
  betaCode: document.getElementById("beta-code"),
  betaEmail: document.getElementById("beta-email"),
  betaUrl: document.getElementById("beta-url"),
  betaActiveBox: document.getElementById("beta-active-box"),
  betaActiveInfo: document.getElementById("beta-active-info"),
  betaLogoutBtn: document.getElementById("beta-logout-btn"),
  waitlistModal: document.getElementById("waitlist-modal"),
  wlClose: document.getElementById("wl-close"),
  wlTitle: document.getElementById("wl-title"),
  wlSub: document.getElementById("wl-sub"),
  wlForm: document.getElementById("wl-form"),
  wlEmail: document.getElementById("wl-email"),
  wlNote: document.getElementById("wl-note"),
  wlDone: document.getElementById("wl-done"),
  toasts: document.getElementById("toasts"),
};

let ws = null;
let isRunning = false;
let currentTurn = null;
let stateConfig = null;

function esc(str) {
  return String(str ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[c]));
}

function toast(message, kind = "") {
  const node = document.createElement("div");
  node.className = `toast ${kind}`;
  node.setAttribute("dir", "auto");
  node.textContent = message;
  el.toasts.appendChild(node);
  setTimeout(() => node.remove(), 3600);
}

function scrollToBottom() {
  el.messages.scrollTop = el.messages.scrollHeight;
}

function setRunning(busy) {
  isRunning = busy;
  el.sendBtn.disabled = busy;
  el.input.disabled = busy;
  if (el.stopBtn) el.stopBtn.hidden = !busy;
  if (!busy) el.input.focus();
}

function autoResize() {
  el.input.style.height = "auto";
  el.input.style.height = Math.min(el.input.scrollHeight, 160) + "px";
}

async function apiJson(url, options = {}) {
  const resp = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.detail || `HTTP ${resp.status}`);
  }
  return data;
}

async function refreshStatusAndModels() {
  try {
    const [status, models, cfg] = await Promise.all([
      apiJson("/api/status"),
      apiJson("/api/models"),
      apiJson("/api/config"),
    ]);
    stateConfig = cfg;

    const activeProv = status.provider || "gemini";
    const cloudMap = status.cloud_providers || {};
    el.providerSelect.value = activeProv;
    Array.from(el.providerSelect.options).forEach((opt) => {
      const base = opt.textContent.replace(/ \((?:ready|no key)\)$/, "");
      opt.textContent = `${base} (${cloudMap[opt.value] ? "ready" : "no key"})`;
    });

    const beta = status.cloud_beta || {};
    if (el.betaPill) {
      if (activeProv === "fawri_cloud" && beta.active && beta.quota) {
        el.betaPill.textContent = `${beta.quota.daily_remaining}/${beta.quota.daily_limit}`;
        el.betaPill.title = `Fawri Beta · ${beta.email} · ${beta.quota.vision_remaining}/${beta.quota.vision_limit} vision`;
        el.betaPill.classList.add("active");
      } else {
        el.betaPill.textContent = beta.active ? "Beta ✓" : "Beta";
        el.betaPill.title = beta.active ? `Beta active (${beta.email})` : "Activate free beta invite code";
        el.betaPill.classList.toggle("active", !!beta.active);
      }
    }
    if (el.betaActiveBox && el.betaActiveInfo) {
      el.betaActiveBox.hidden = !beta.active;
      if (beta.active && beta.quota) {
        el.betaActiveInfo.textContent = `${beta.email} · ${beta.quota.daily_remaining}/${beta.quota.daily_limit} أمر · ${beta.quota.vision_remaining}/${beta.quota.vision_limit} شاشة`;
      }
    }
    if (el.betaUrl && beta.base_url) el.betaUrl.value = beta.base_url;
    if (el.wlEmail && !el.wlEmail.value && beta.email) el.wlEmail.value = beta.email;

    const hasKey = !!cloudMap[activeProv];
    el.dot.className = `status-dot ${hasKey ? "online" : "offline"}`;
    el.dot.title = activeProv === "fawri_cloud"
      ? (hasKey ? "Fawri Beta active" : "Enter invite code to activate Beta")
      : (hasKey ? `${activeProv} key loaded from .env` : `${activeProv} API key missing in .env`);

    if (status.hotkey && status.hotkey !== "inactive" && status.hotkey !== "unavailable") {
      el.hotkey.textContent = status.hotkey;
    } else {
      el.hotkey.hidden = true;
    }
    if (status.ram && status.ram.used_gb != null) {
      el.ram.textContent = `RAM ${status.ram.used_gb}/${status.ram.total_gb} GB`;
    }
    el.btnUndo.textContent = `Undo (${status.undo_count ?? 0})`;
    el.btnUndo.disabled = (status.undo_count ?? 0) === 0;
    el.toolsLabel.textContent = `Online · ${activeProv} · ${status.tools_count} tools`;
    el.toggleFast.classList.toggle("active", !!status.fast_path_enabled);
    el.toggleRoute.classList.toggle("active", !!status.tool_routing_enabled);

    // Populate cloud model selector with Auto first + all preset options.
    const options = [{ value: "auto", label: "Auto (best for prompt)" }];
    const seen = new Set(["auto"]);
    const preset = (models.cloud_presets || {})[activeProv] || {};
    const listModels = [...(preset.models || [])];
    if (status.active_model && !listModels.includes(status.active_model)) {
      listModels.unshift(status.active_model);
    }
    if (preset.default_model && !listModels.includes(preset.default_model)) {
      listModels.push(preset.default_model);
    }
    for (const m of listModels) {
      if (!m || seen.has(m)) continue;
      seen.add(m);
      options.push({ value: m, label: m === preset.default_model ? `${m} (fast)` : m });
    }
    el.modelSelect.innerHTML = options
      .map((o) => `<option value="${esc(o.value)}" ${o.value === status.active_model ? "selected" : ""}>${esc(o.label)}</option>`)
      .join("");

    // Populate Settings inputs.
    el.cfgFast.checked = !!cfg.fast_path_enabled;
    el.cfgRoute.checked = !!cfg.tool_routing_enabled;
    el.cfgStream.checked = !!cfg.stream_output;
    el.cfgMaxSteps.value = cfg.max_steps;
    el.cfgTemp.value = cfg.temperature;
    el.cfgCloudModel.value = cfg.cloud_model || "";
    el.cfgCloudUrl.value = cfg.cloud_base_url || "";
    if (el.cfgVoiceAuto) el.cfgVoiceAuto.checked = cfg.voice_auto_send !== false;
    if (el.cfgVoiceTts) el.cfgVoiceTts.checked = !!cfg.voice_tts_enabled;
    if (el.cfgVoiceEngine) el.cfgVoiceEngine.value = cfg.voice_tts_engine || "edge";
    if (el.cfgVoiceLang) el.cfgVoiceLang.value = cfg.voice_language || "auto";
    if (el.cfgVoiceSilence) el.cfgVoiceSilence.value = cfg.voice_silence_ms ?? 1200;
    el.envStatusList.innerHTML = Object.entries(cloudMap)
      .map(([k, ok]) => `${ok ? "✓" : "—"} ${esc(k.toUpperCase())}_API_KEY`)
      .join("<br>");
    el.envPathLabel.textContent = status.env_path ? `File: ${status.env_path}` : "";
  } catch (err) {
    el.dot.className = "status-dot offline";
    toast(`Status error: ${err.message}`, "err");
  }
}

async function refreshHistory() {
  try {
    const data = await apiJson("/api/history?limit=40");
    el.btnUndo.textContent = `Undo (${data.undo_count ?? 0})`;
    el.btnUndo.disabled = (data.undo_count ?? 0) === 0;
    const items = data.items || [];
    if (!items.length) {
      el.paneHistory.innerHTML = `<div class="setting-desc" dir="auto">لا توجد عمليات منفذة بعد.</div>`;
      return;
    }
    const headerHtml = `
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:2px;">
        <span class="setting-desc">${items.length} action(s)</span>
        <button id="btn-clear-history" class="btn" type="button" style="height:26px;padding:0 10px;font-size:11.5px;color:var(--danger);">Clear history</button>
      </div>`;
    el.paneHistory.innerHTML =
      headerHtml +
      items
        .map((rec) => {
          const ts = String(rec.ts || "").replace("T", " ").slice(0, 19);
          const badge = rec.ok ? `<span class="badge ok">ok</span>` : `<span class="badge err">err</span>`;
          return `
            <div class="history-item">
              <div class="history-head">
                <span>${esc(rec.tool)}</span>
                ${badge}
              </div>
              <div class="history-summary" dir="auto">${esc(rec.summary || rec.error || "")}</div>
              <div class="setting-desc">${esc(ts)}</div>
            </div>`;
        })
        .join("");

    const clearBtn = document.getElementById("btn-clear-history");
    if (clearBtn) {
      let armed = false;
      let timer = null;
      clearBtn.addEventListener("click", async () => {
        if (!armed) {
          armed = true;
          clearBtn.textContent = "Confirm clear?";
          clearBtn.style.background = "var(--danger-soft)";
          timer = setTimeout(() => {
            armed = false;
            clearBtn.textContent = "Clear history";
            clearBtn.style.background = "";
          }, 3500);
          return;
        }
        if (timer) clearTimeout(timer);
        try {
          const res = await apiJson("/api/history/clear", { method: "POST" });
          toast(`Cleared ${res.cleared ?? 0} history item(s).`, "ok");
          refreshHistory();
        } catch (err) {
          toast(err.message, "err");
        }
      });
    }
  } catch (err) {
    el.paneHistory.innerHTML = `<div class="setting-desc">${esc(err.message)}</div>`;
  }
}

function createTurnUI(promptText) {
  if (el.emptyState) {
    el.emptyState.hidden = true;
  }
  if (el.chatPane) {
    el.chatPane.classList.remove("is-empty");
  }
  const userBubble = document.createElement("div");
  userBubble.className = "msg msg-user";
  userBubble.setAttribute("dir", "auto");
  userBubble.textContent = promptText;
  el.messagesInner.appendChild(userBubble);

  const card = document.createElement("div");
  card.className = "msg msg-assistant";
  card.innerHTML = `
    <div class="msg-meta">
      <div class="msg-meta-left">
        <span class="step-tool">Fawri</span>
        <span class="badge js-engine">working</span>
      </div>
      <span class="js-elapsed"></span>
    </div>
    <div class="pulse-row js-pulse">
      <span class="spinner"></span>
      <span class="js-pulse-text">Starting…</span>
    </div>
    <div class="steps-list js-steps"></div>
    <div class="msg-body js-body" dir="auto"></div>
  `;
  el.messagesInner.appendChild(card);
  scrollToBottom();

  return {
    card,
    engineBadge: card.querySelector(".js-engine"),
    elapsedEl: card.querySelector(".js-elapsed"),
    pulseRow: card.querySelector(".js-pulse"),
    pulseText: card.querySelector(".js-pulse-text"),
    stepsEl: card.querySelector(".js-steps"),
    bodyEl: card.querySelector(".js-body"),
  };
}

function connectWS() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws/chat`);
  ws.onopen = () => {
    el.connLabel.textContent = "Connected · 127.0.0.1";
  };
  ws.onclose = () => {
    el.connLabel.textContent = "Reconnecting…";
    setRunning(false);
    setTimeout(connectWS, 1500);
  };
  ws.onmessage = (event) => {
    const msg = JSON.parse(event.data);
    const d = msg.data || {};
    if (msg.type === "meta") {
      if (d.undo_count != null) {
        el.btnUndo.textContent = `Undo (${d.undo_count})`;
        el.btnUndo.disabled = d.undo_count === 0;
      }
      refreshHistory();
      function openBetaModal() {
  if (el.betaModal) el.betaModal.hidden = false;
}

function openWaitlistModal(code = "QUOTA_EXCEEDED", customMsg = "") {
  if (!el.waitlistModal) return;
  if (el.wlTitle) {
    el.wlTitle.textContent =
      code === "VISION_QUOTA_EXCEEDED" ? "انتهت حصة لقطات الشاشة اليومية" : "انتهت حصتك المجانية لليوم";
  }
  if (el.wlSub && customMsg) el.wlSub.textContent = customMsg;
  if (el.wlDone) el.wlDone.hidden = true;
  if (el.wlForm) el.wlForm.hidden = false;
  el.waitlistModal.hidden = false;
}

if (el.betaPill) el.betaPill.addEventListener("click", openBetaModal);
if (el.betaClose) el.betaClose.addEventListener("click", () => (el.betaModal.hidden = true));
if (el.betaModal) {
  el.betaModal.addEventListener("click", (e) => {
    if (e.target === el.betaModal) el.betaModal.hidden = true;
  });
}
if (el.betaForm) {
  el.betaForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiJson("/api/cloud/activate", {
        method: "POST",
        body: JSON.stringify({
          invite_code: el.betaCode.value.trim(),
          email: el.betaEmail.value.trim(),
          base_url: el.betaUrl.value.trim(),
        }),
      });
      el.betaModal.hidden = true;
      el.betaCode.value = "";
      await refreshStatusAndModels();
      toast("تم تفعيل النسخة التجريبية بنجاح!", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });
}
if (el.betaLogoutBtn) {
  el.betaLogoutBtn.addEventListener("click", async () => {
    try {
      await apiJson("/api/cloud/logout", { method: "POST" });
      await refreshStatusAndModels();
      toast("تم تسجيل الخروج من النسخة التجريبية.", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });
}
if (el.wlClose) el.wlClose.addEventListener("click", () => (el.waitlistModal.hidden = true));
if (el.waitlistModal) {
  el.waitlistModal.addEventListener("click", (e) => {
    if (e.target === el.waitlistModal) el.waitlistModal.hidden = true;
  });
}
if (el.wlForm) {
  el.wlForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiJson("/api/cloud/waitlist", {
        method: "POST",
        body: JSON.stringify({
          email: el.wlEmail.value.trim(),
          note: (el.wlNote && el.wlNote.value.trim()) || "",
        }),
      });
      el.wlForm.hidden = true;
      if (el.wlDone) el.wlDone.hidden = false;
      toast("تم تسجيلك في قائمة الانتظار!", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

if (new URLSearchParams(window.location.search).get("waitlist") === "1") {
  openWaitlistModal("QUOTA_EXCEEDED");
}

refreshStatusAndModels();
      return;
    }
    if (!currentTurn) return;

    if (msg.type === "thinking") {
      currentTurn.pulseRow.hidden = false;
      currentTurn.engineBadge.textContent = `${d.model} · ${d.routed_tools}/${d.total_tools}`;
      currentTurn.pulseText.textContent = `Step ${d.step} running…`;
    } else if (msg.type === "tool_start") {
      const row = document.createElement("div");
      row.className = "step-row";
      const badgeCls = d.fast_path ? "badge fast" : "badge";
      const badgeLabel = d.fast_path ? "fast-path" : `step ${d.step}`;
      row.innerHTML = `
        <div class="step-head">
          <span class="step-tool">${esc(d.tool)}</span>
          <span class="${badgeCls}">${esc(badgeLabel)}</span>
        </div>
        <div class="step-summary" dir="auto">${esc(JSON.stringify(d.args || {}))}</div>
      `;
      currentTurn.stepsEl.appendChild(row);
      scrollToBottom();
    } else if (msg.type === "tool_result") {
      const last = currentTurn.stepsEl.lastElementChild;
      if (last) {
        const badge = last.querySelector(".badge");
        if (badge && !badge.classList.contains("fast")) {
          badge.className = d.ok ? "badge ok" : "badge err";
          badge.textContent = d.ok ? "ok" : "error";
        }
        const sumEl = last.querySelector(".step-summary");
        if (sumEl) sumEl.textContent = d.summary || d.error || "";
      }
      scrollToBottom();
    } else if (msg.type === "stream_start") {
      currentTurn.pulseRow.hidden = true;
    } else if (msg.type === "stream_line") {
      currentTurn.pulseRow.hidden = true;
      currentTurn.bodyEl.textContent += (currentTurn.bodyEl.textContent ? "\n" : "") + (d.text || "");
      scrollToBottom();
    } else if (msg.type === "assistant_message") {
      currentTurn.pulseRow.hidden = true;
      if (!d.streamed) {
        currentTurn.bodyEl.textContent = d.text || "";
      }
      if (stateConfig && stateConfig.voice_tts_enabled && window.LocalAgentVoice && d.text) {
        window.LocalAgentVoice.speakReply(d.text, { engine: stateConfig.voice_tts_engine || "edge" });
      }
      scrollToBottom();
    } else if (msg.type === "quota_exceeded") {
      openWaitlistModal(d.code, d.message);
    } else if (msg.type === "error") {
      currentTurn.pulseRow.hidden = true;
      currentTurn.engineBadge.className = "badge err";
      currentTurn.engineBadge.textContent = "error";
      currentTurn.bodyEl.classList.add("error-text");
      currentTurn.bodyEl.textContent = d.message || "Error";
      setRunning(false);
    } else if (msg.type === "done") {
      currentTurn.pulseRow.hidden = true;
      const engine = d.engine || "llm";
      currentTurn.engineBadge.className = engine === "fast-path" ? "badge fast" : "badge ok";
      currentTurn.engineBadge.textContent = engine;
      currentTurn.elapsedEl.textContent = `${d.elapsed_sec}s · ${d.steps} step(s)`;
      setRunning(false);
      scrollToBottom();
    }
  };
}

function sendPrompt(text) {
  const clean = text.trim();
  if (!clean || isRunning || !ws || ws.readyState !== 1) return;
  currentTurn = createTurnUI(clean);
  setRunning(true);
  ws.send(JSON.stringify({ action: "run", prompt: clean }));
  el.input.value = "";
  autoResize();
}

async function patchConfig(patch, okMsg) {
  try {
    await apiJson("/api/config", { method: "PATCH", body: JSON.stringify(patch) });
    await function openBetaModal() {
  if (el.betaModal) el.betaModal.hidden = false;
}

function openWaitlistModal(code = "QUOTA_EXCEEDED", customMsg = "") {
  if (!el.waitlistModal) return;
  if (el.wlTitle) {
    el.wlTitle.textContent =
      code === "VISION_QUOTA_EXCEEDED" ? "انتهت حصة لقطات الشاشة اليومية" : "انتهت حصتك المجانية لليوم";
  }
  if (el.wlSub && customMsg) el.wlSub.textContent = customMsg;
  if (el.wlDone) el.wlDone.hidden = true;
  if (el.wlForm) el.wlForm.hidden = false;
  el.waitlistModal.hidden = false;
}

if (el.betaPill) el.betaPill.addEventListener("click", openBetaModal);
if (el.betaClose) el.betaClose.addEventListener("click", () => (el.betaModal.hidden = true));
if (el.betaModal) {
  el.betaModal.addEventListener("click", (e) => {
    if (e.target === el.betaModal) el.betaModal.hidden = true;
  });
}
if (el.betaForm) {
  el.betaForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiJson("/api/cloud/activate", {
        method: "POST",
        body: JSON.stringify({
          invite_code: el.betaCode.value.trim(),
          email: el.betaEmail.value.trim(),
          base_url: el.betaUrl.value.trim(),
        }),
      });
      el.betaModal.hidden = true;
      el.betaCode.value = "";
      await refreshStatusAndModels();
      toast("تم تفعيل النسخة التجريبية بنجاح!", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });
}
if (el.betaLogoutBtn) {
  el.betaLogoutBtn.addEventListener("click", async () => {
    try {
      await apiJson("/api/cloud/logout", { method: "POST" });
      await refreshStatusAndModels();
      toast("تم تسجيل الخروج من النسخة التجريبية.", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });
}
if (el.wlClose) el.wlClose.addEventListener("click", () => (el.waitlistModal.hidden = true));
if (el.waitlistModal) {
  el.waitlistModal.addEventListener("click", (e) => {
    if (e.target === el.waitlistModal) el.waitlistModal.hidden = true;
  });
}
if (el.wlForm) {
  el.wlForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiJson("/api/cloud/waitlist", {
        method: "POST",
        body: JSON.stringify({
          email: el.wlEmail.value.trim(),
          note: (el.wlNote && el.wlNote.value.trim()) || "",
        }),
      });
      el.wlForm.hidden = true;
      if (el.wlDone) el.wlDone.hidden = false;
      toast("تم تسجيلك في قائمة الانتظار!", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

if (new URLSearchParams(window.location.search).get("waitlist") === "1") {
  openWaitlistModal("QUOTA_EXCEEDED");
}

refreshStatusAndModels();
    if (okMsg) toast(okMsg, "ok");
  } catch (err) {
    toast(err.message, "err");
  }
}

el.sendBtn.addEventListener("click", () => sendPrompt(el.input.value));
if (el.stopBtn) {
  el.stopBtn.addEventListener("click", async () => {
    if (window.LocalAgentVoice) window.LocalAgentVoice.stopSpeaking();
    try {
      await apiJson("/api/stop", { method: "POST" });
      toast("Stopping task…", "");
    } catch (_) {}
  });
}
el.input.addEventListener("input", autoResize);
el.input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    sendPrompt(el.input.value);
  }
});

document.querySelectorAll(".quick-card").forEach((btn) => {
  btn.addEventListener("click", () => sendPrompt(btn.dataset.prompt || ""));
});

el.providerSelect.addEventListener("change", () => {
  const next = el.providerSelect.value;
  patchConfig({ provider: next, cloud_model: "" }, `Provider switched to ${next}`);
});

el.modelSelect.addEventListener("change", () => {
  patchConfig({ cloud_model: el.modelSelect.value }, `Model switched to ${el.modelSelect.value}`);
});

el.btnReloadEnv.addEventListener("click", async () => {
  try {
    await apiJson("/api/env/reload", { method: "POST" });
    await function openBetaModal() {
  if (el.betaModal) el.betaModal.hidden = false;
}

function openWaitlistModal(code = "QUOTA_EXCEEDED", customMsg = "") {
  if (!el.waitlistModal) return;
  if (el.wlTitle) {
    el.wlTitle.textContent =
      code === "VISION_QUOTA_EXCEEDED" ? "انتهت حصة لقطات الشاشة اليومية" : "انتهت حصتك المجانية لليوم";
  }
  if (el.wlSub && customMsg) el.wlSub.textContent = customMsg;
  if (el.wlDone) el.wlDone.hidden = true;
  if (el.wlForm) el.wlForm.hidden = false;
  el.waitlistModal.hidden = false;
}

if (el.betaPill) el.betaPill.addEventListener("click", openBetaModal);
if (el.betaClose) el.betaClose.addEventListener("click", () => (el.betaModal.hidden = true));
if (el.betaModal) {
  el.betaModal.addEventListener("click", (e) => {
    if (e.target === el.betaModal) el.betaModal.hidden = true;
  });
}
if (el.betaForm) {
  el.betaForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiJson("/api/cloud/activate", {
        method: "POST",
        body: JSON.stringify({
          invite_code: el.betaCode.value.trim(),
          email: el.betaEmail.value.trim(),
          base_url: el.betaUrl.value.trim(),
        }),
      });
      el.betaModal.hidden = true;
      el.betaCode.value = "";
      await refreshStatusAndModels();
      toast("تم تفعيل النسخة التجريبية بنجاح!", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });
}
if (el.betaLogoutBtn) {
  el.betaLogoutBtn.addEventListener("click", async () => {
    try {
      await apiJson("/api/cloud/logout", { method: "POST" });
      await refreshStatusAndModels();
      toast("تم تسجيل الخروج من النسخة التجريبية.", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });
}
if (el.wlClose) el.wlClose.addEventListener("click", () => (el.waitlistModal.hidden = true));
if (el.waitlistModal) {
  el.waitlistModal.addEventListener("click", (e) => {
    if (e.target === el.waitlistModal) el.waitlistModal.hidden = true;
  });
}
if (el.wlForm) {
  el.wlForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiJson("/api/cloud/waitlist", {
        method: "POST",
        body: JSON.stringify({
          email: el.wlEmail.value.trim(),
          note: (el.wlNote && el.wlNote.value.trim()) || "",
        }),
      });
      el.wlForm.hidden = true;
      if (el.wlDone) el.wlDone.hidden = false;
      toast("تم تسجيلك في قائمة الانتظار!", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

if (new URLSearchParams(window.location.search).get("waitlist") === "1") {
  openWaitlistModal("QUOTA_EXCEEDED");
}

refreshStatusAndModels();
    toast(".env reloaded.", "ok");
  } catch (err) {
    toast(err.message, "err");
  }
});

el.toggleFast.addEventListener("click", () => {
  const next = !el.toggleFast.classList.contains("active");
  patchConfig({ fast_path_enabled: next }, `Fast-path ${next ? "enabled" : "disabled"}`);
});

el.toggleRoute.addEventListener("click", () => {
  const next = !el.toggleRoute.classList.contains("active");
  patchConfig({ tool_routing_enabled: next }, `Tool routing ${next ? "enabled" : "disabled"}`);
});

el.btnUndo.addEventListener("click", async () => {
  try {
    const res = await apiJson("/api/undo", { method: "POST", body: JSON.stringify({ count: 1 }) });
    const out = (res.outcomes || [])[0];
    toast(out ? out.message : "Nothing to undo.", out && out.ok ? "ok" : "");
    refreshHistory();
  } catch (err) {
    toast(err.message, "err");
  }
});

el.btnClear.addEventListener("click", async () => {
  try {
    await apiJson("/api/reset", { method: "POST" });
    Array.from(el.messagesInner.children).forEach((child) => {
      if (child.id !== "empty-state") child.remove();
    });
    if (el.emptyState) el.emptyState.hidden = false;
    if (el.chatPane) el.chatPane.classList.add("is-empty");
    currentTurn = null;
    toast("Conversation cleared.", "ok");
  } catch (err) {
    toast(err.message, "err");
  }
});

el.btnDrawer.addEventListener("click", () => {
  el.workspace.classList.toggle("drawer-hidden");
});

function activateDrawerTab(tab) {
  el.tabHistory.classList.toggle("active", tab === "history");
  el.tabTasks.classList.toggle("active", tab === "tasks");
  el.tabSettings.classList.toggle("active", tab === "settings");
  el.paneHistory.hidden = tab !== "history";
  el.paneTasks.hidden = tab !== "tasks";
  el.paneSettings.hidden = tab !== "settings";
  if (tab === "history") refreshHistory();
  if (tab === "tasks") refreshTasksPanel();
}

async function refreshTasksPanel() {
  try {
    const [idxStats, schedData] = await Promise.all([
      apiJson("/api/index/stats"),
      apiJson("/api/schedules"),
    ]);
    el.indexCountBadge.textContent = `${idxStats.total_files || 0} files`;
    const tasks = schedData.tasks || [];
    if (!tasks.length) {
      el.schedList.innerHTML = `<div class="setting-desc" dir="auto">لا توجد مهام مجدولة بعد.</div>`;
      return;
    }
    el.schedList.innerHTML = tasks
      .map(
        (t) => `
        <div class="history-item">
          <div class="history-head">
            <span dir="auto">${esc(t.name)}</span>
            <span class="badge ${t.enabled ? "ok" : ""}">${t.enabled ? "on" : "paused"}</span>
          </div>
          <div class="history-summary" dir="auto">${esc(t.prompt)}</div>
          <div class="setting-desc">Next: ${esc((t.next_run_iso || "—").replace("T", " "))}</div>
          <div style="display:flex;gap:6px;margin-top:4px;">
            <button class="btn js-sched-run" data-id="${esc(t.id)}" style="height:24px;font-size:11px;">Run</button>
            <button class="btn js-sched-toggle" data-id="${esc(t.id)}" style="height:24px;font-size:11px;">${t.enabled ? "Pause" : "Resume"}</button>
            <button class="btn js-sched-del" data-id="${esc(t.id)}" style="height:24px;font-size:11px;">Delete</button>
          </div>
        </div>`
      )
      .join("");
    el.schedList.querySelectorAll(".js-sched-run").forEach((b) =>
      b.addEventListener("click", async () => {
        try {
          const r = await apiJson(`/api/schedules/${b.dataset.id}/run`, { method: "POST" });
          toast(`Task run: ${r.status}`, r.ok ? "ok" : "err");
          refreshTasksPanel();
          refreshHistory();
        } catch (err) {
          toast(err.message, "err");
        }
      })
    );
    el.schedList.querySelectorAll(".js-sched-toggle").forEach((b) =>
      b.addEventListener("click", async () => {
        await apiJson(`/api/schedules/${b.dataset.id}/toggle`, { method: "POST" });
        refreshTasksPanel();
      })
    );
    el.schedList.querySelectorAll(".js-sched-del").forEach((b) =>
      b.addEventListener("click", async () => {
        await apiJson(`/api/schedules/${b.dataset.id}`, { method: "DELETE" });
        toast("Schedule removed.", "ok");
        refreshTasksPanel();
      })
    );
  } catch (err) {
    el.schedList.innerHTML = `<div class="setting-desc">${esc(err.message)}</div>`;
  }
}

el.tabHistory.addEventListener("click", () => activateDrawerTab("history"));
el.tabTasks.addEventListener("click", () => activateDrawerTab("tasks"));
el.tabSettings.addEventListener("click", () => activateDrawerTab("settings"));

el.btnIndexFolder.addEventListener("click", async () => {
  const dir = el.indexDirInput.value.trim() || "~/Documents";
  el.btnIndexFolder.disabled = true;
  el.btnIndexFolder.textContent = "Indexing…";
  try {
    const res = await apiJson("/api/index/folder", {
      method: "POST",
      body: JSON.stringify({ directory: dir }),
    });
    toast(`Indexed ${res.indexed} file(s) (total: ${res.total_indexed}).`, "ok");
    refreshTasksPanel();
  } catch (err) {
    toast(err.message, "err");
  } finally {
    el.btnIndexFolder.disabled = false;
    el.btnIndexFolder.textContent = "Index";
  }
});

el.btnAddSched.addEventListener("click", async () => {
  const name = el.schedName.value.trim();
  const prompt = el.schedPrompt.value.trim();
  if (!name || !prompt) {
    toast("Enter task name and prompt.", "err");
    return;
  }
  const stype = el.schedType.value;
  try {
    await apiJson("/api/schedules", {
      method: "POST",
      body: JSON.stringify({
        name,
        prompt,
        schedule_type: stype,
        interval_minutes: stype === "interval" ? 60 : null,
        time_of_day: el.schedTime.value.trim() || "09:00",
        weekday: "sun",
      }),
    });
    el.schedName.value = "";
    el.schedPrompt.value = "";
    toast("Schedule added.", "ok");
    refreshTasksPanel();
  } catch (err) {
    toast(err.message, "err");
  }
});

el.btnSaveSettings.addEventListener("click", () => {
  patchConfig(
    {
      fast_path_enabled: el.cfgFast.checked,
      tool_routing_enabled: el.cfgRoute.checked,
      stream_output: el.cfgStream.checked,
      max_steps: Number(el.cfgMaxSteps.value),
      temperature: Number(el.cfgTemp.value),
      cloud_model: el.cfgCloudModel.value.trim(),
      cloud_base_url: el.cfgCloudUrl.value.trim(),
      voice_auto_send: el.cfgVoiceAuto ? el.cfgVoiceAuto.checked : true,
      voice_tts_enabled: el.cfgVoiceTts ? el.cfgVoiceTts.checked : false,
      voice_tts_engine: el.cfgVoiceEngine ? el.cfgVoiceEngine.value : "edge",
      voice_language: el.cfgVoiceLang ? el.cfgVoiceLang.value : "auto",
      voice_silence_ms: el.cfgVoiceSilence ? Number(el.cfgVoiceSilence.value) : 1200,
    },
    "Settings saved."
  );
});

if (el.btnTestTts) {
  el.btnTestTts.addEventListener("click", () => {
    if (!window.LocalAgentVoice) return;
    const eng = el.cfgVoiceEngine ? el.cfgVoiceEngine.value : "edge";
    window.LocalAgentVoice.speakReply("أهلاً بك، تم تشغيل اختبار الصوت بنجاح.", { engine: eng });
  });
}

if (window.LocalAgentVoice && el.micBtn && el.liveBtn) {
  window.LocalAgentVoice.createVoiceController({
    micBtn: el.micBtn,
    liveBtn: el.liveBtn,
    isAgentBusy: () => isRunning,
    getConfig: () => ({
      language: (stateConfig && stateConfig.voice_language) || "auto",
      silenceMs: (stateConfig && stateConfig.voice_silence_ms) || 1200,
    }),
    onState: (mode, note) => {
      if (mode === "transcribing") {
        el.connLabel.textContent = "Transcribing voice…";
      } else if (mode === "recording") {
        el.connLabel.textContent = note || "Recording…";
      } else if (mode === "listening") {
        el.connLabel.textContent = "Live voice ON — speak anytime";
      } else if (mode === "idle") {
        el.connLabel.textContent = "Connected · 127.0.0.1";
      }
    },
    onTranscript: (text, mode) => {
      const autoSend = !stateConfig || stateConfig.voice_auto_send !== false;
      if (autoSend || mode === "live") {
        sendPrompt(text);
      } else {
        el.input.value = text;
        autoResize();
        el.input.focus();
      }
    },
    onError: (msg) => toast(msg, "err"),
  });
}

function openBetaModal() {
  if (el.betaModal) el.betaModal.hidden = false;
}

function openWaitlistModal(code = "QUOTA_EXCEEDED", customMsg = "") {
  if (!el.waitlistModal) return;
  if (el.wlTitle) {
    el.wlTitle.textContent =
      code === "VISION_QUOTA_EXCEEDED" ? "انتهت حصة لقطات الشاشة اليومية" : "انتهت حصتك المجانية لليوم";
  }
  if (el.wlSub && customMsg) el.wlSub.textContent = customMsg;
  if (el.wlDone) el.wlDone.hidden = true;
  if (el.wlForm) el.wlForm.hidden = false;
  el.waitlistModal.hidden = false;
}

if (el.betaPill) el.betaPill.addEventListener("click", openBetaModal);
if (el.betaClose) el.betaClose.addEventListener("click", () => (el.betaModal.hidden = true));
if (el.betaModal) {
  el.betaModal.addEventListener("click", (e) => {
    if (e.target === el.betaModal) el.betaModal.hidden = true;
  });
}
if (el.betaForm) {
  el.betaForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiJson("/api/cloud/activate", {
        method: "POST",
        body: JSON.stringify({
          invite_code: el.betaCode.value.trim(),
          email: el.betaEmail.value.trim(),
          base_url: el.betaUrl.value.trim(),
        }),
      });
      el.betaModal.hidden = true;
      el.betaCode.value = "";
      await 
      toast("تم تفعيل النسخة التجريبية بنجاح!", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });
}
if (el.betaLogoutBtn) {
  el.betaLogoutBtn.addEventListener("click", async () => {
    try {
      await apiJson("/api/cloud/logout", { method: "POST" });
      await 
      toast("تم تسجيل الخروج من النسخة التجريبية.", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });
}
if (el.wlClose) el.wlClose.addEventListener("click", () => (el.waitlistModal.hidden = true));
if (el.waitlistModal) {
  el.waitlistModal.addEventListener("click", (e) => {
    if (e.target === el.waitlistModal) el.waitlistModal.hidden = true;
  });
}
if (el.wlForm) {
  el.wlForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiJson("/api/cloud/waitlist", {
        method: "POST",
        body: JSON.stringify({
          email: el.wlEmail.value.trim(),
          note: (el.wlNote && el.wlNote.value.trim()) || "",
        }),
      });
      el.wlForm.hidden = true;
      if (el.wlDone) el.wlDone.hidden = false;
      toast("تم تسجيلك في قائمة الانتظار!", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

if (new URLSearchParams(window.location.search).get("waitlist") === "1") {
  openWaitlistModal("QUOTA_EXCEEDED");
}


function openBetaModal() {
  if (el.betaModal) el.betaModal.hidden = false;
}

function openWaitlistModal(code = "QUOTA_EXCEEDED", customMsg = "") {
  if (!el.waitlistModal) return;
  if (el.wlTitle) {
    el.wlTitle.textContent =
      code === "VISION_QUOTA_EXCEEDED" ? "انتهت حصة لقطات الشاشة اليومية" : "انتهت حصتك المجانية لليوم";
  }
  if (el.wlSub && customMsg) el.wlSub.textContent = customMsg;
  if (el.wlDone) el.wlDone.hidden = true;
  if (el.wlForm) el.wlForm.hidden = false;
  el.waitlistModal.hidden = false;
}

if (el.betaPill) el.betaPill.addEventListener("click", openBetaModal);
if (el.betaClose) el.betaClose.addEventListener("click", () => (el.betaModal.hidden = true));
if (el.betaModal) {
  el.betaModal.addEventListener("click", (e) => {
    if (e.target === el.betaModal) el.betaModal.hidden = true;
  });
}
if (el.betaForm) {
  el.betaForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiJson("/api/cloud/activate", {
        method: "POST",
        body: JSON.stringify({
          invite_code: el.betaCode.value.trim(),
          email: el.betaEmail.value.trim(),
          base_url: el.betaUrl.value.trim(),
        }),
      });
      el.betaModal.hidden = true;
      el.betaCode.value = "";
      await refreshStatusAndModels();
      toast("تم تفعيل النسخة التجريبية بنجاح!", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });
}
if (el.betaLogoutBtn) {
  el.betaLogoutBtn.addEventListener("click", async () => {
    try {
      await apiJson("/api/cloud/logout", { method: "POST" });
      await refreshStatusAndModels();
      toast("تم تسجيل الخروج من النسخة التجريبية.", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });
}
if (el.wlClose) el.wlClose.addEventListener("click", () => (el.waitlistModal.hidden = true));
if (el.waitlistModal) {
  el.waitlistModal.addEventListener("click", (e) => {
    if (e.target === el.waitlistModal) el.waitlistModal.hidden = true;
  });
}
if (el.wlForm) {
  el.wlForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiJson("/api/cloud/waitlist", {
        method: "POST",
        body: JSON.stringify({
          email: el.wlEmail.value.trim(),
          note: (el.wlNote && el.wlNote.value.trim()) || "",
        }),
      });
      el.wlForm.hidden = true;
      if (el.wlDone) el.wlDone.hidden = false;
      toast("تم تسجيلك في قائمة الانتظار!", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

if (new URLSearchParams(window.location.search).get("waitlist") === "1") {
  openWaitlistModal("QUOTA_EXCEEDED");
}

refreshStatusAndModels();
refreshHistory();
connectWS();
setInterval(refreshStatusAndModels, 15000);
el.input.focus();
