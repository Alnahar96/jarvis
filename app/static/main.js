// JARVIS UI. All user/model content is inserted with textContent (never innerHTML).
import { api, newKey, setSessionEndedHandler } from "./api.js";
import { language, setLanguage, t } from "./i18n.js";
import { ensureDialogStop, initDashboard, pollControl, refreshRun, renderFiles, renderControl, renderPermissions, renderPreview, setSessionForRuns, stopWatching, watchActiveRun } from "./dashboard.js";
import { initModeBar, renderSystem, reportClient, currentModes } from "./system.js";
import { renderExtensions, renderIntegrations, renderWorkflows } from "./connect.js";
import { HandsFree, Speaker, listDevices } from "./handsfree.js";
import { VoiceInput, browserRecognitionAvailable, installOnDevice, onDeviceStatus, recordingAvailable, speak, stopSpeaking, voicesFor, listVoices } from "./voice.js";

const $ = (id) => document.getElementById(id);
const SESSION_KEY = "jarvis.session_id";
const UI_LANG_KEY = "jarvis.ui_language";
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

const state = {
  sessionId: null, busy: false, voicePrefs: null, voiceConfig: null, providers: null,
  lastInputVoice: false, voice: null, timer: null,
};
try { state.sessionId = localStorage.getItem(SESSION_KEY); } catch (_) { /* storage unavailable */ }

// ------------------------------------------------------------------ helpers
function el(tag, opts = {}, ...children) {
  const node = document.createElement(tag);
  if (opts.className) node.className = opts.className;
  if (opts.text !== undefined) node.textContent = opts.text;
  if (opts.dir) node.dir = opts.dir;
  if (opts.attrs) for (const [k, v] of Object.entries(opts.attrs)) node.setAttribute(k, v);
  if (opts.on) for (const [k, v] of Object.entries(opts.on)) node.addEventListener(k, v);
  for (const child of children) if (child) node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
  return node;
}

function setState(stateName, label) {
  $("orb").dataset.state = stateName;
  $("orb-label").textContent = label || t({ idle: "idle", thinking: "thinking", error: "error", listening: "listening", speaking: "speaking" }[stateName]);
}

function showBanner(text) { $("banner-text").textContent = text; $("banner").hidden = false; }
setSessionEndedHandler(() => showBanner(t("session_ended")));

function setSession(id) {
  state.sessionId = id;
  $("session-id").textContent = id || "new";
  try { if (id) localStorage.setItem(SESSION_KEY, id); else localStorage.removeItem(SESSION_KEY); } catch (_) { /* ignore */ }
}

function scrollToEnd(node) { node.scrollIntoView({ block: "end", behavior: reducedMotion ? "auto" : "smooth" }); }

function confirmDialog({ title, text, yes, no }) {
  return new Promise((resolve) => {
    const dlg = $("dlg-confirm");
    $("confirm-title").textContent = title;
    $("confirm-text").textContent = text;
    $("confirm-yes").textContent = yes || t("confirm");
    $("confirm-no").textContent = no || t("cancel");
    const done = (value) => { dlg.close(); resolve(value); };
    $("confirm-yes").onclick = () => done(true);
    $("confirm-no").onclick = () => done(false);
    dlg.oncancel = () => resolve(false);
    dlg.showModal();
    $("confirm-no").focus();
  });
}

function openDialog(id, render) {
  const dlg = $(id);
  ensureDialogStop(dlg);
  if (render) render();
  dlg.showModal();
  pollControl();
}
for (const btn of document.querySelectorAll("[data-close]")) btn.addEventListener("click", () => btn.closest("dialog").close());

// ------------------------------------------------------------------ messages
function sourceTag(source, provider) {
  if (source === "system") return el("span", { className: "tag tag-system", text: "system" });
  if (source === "live") return el("span", { className: "tag", text: t("gemini_live_tag") });
  if (source === "user" || source === "voice") return null;
  const real = provider && provider.kind === "real";
  return el("span", { className: `tag tag-${real ? "real" : "fake"}`, text: real ? `${provider.name} · ${provider.model}` : "fake provider" });
}

function addMessage({ role, content, source, provider, requestId, actions, agents, error, voice }) {
  const li = el("li", { className: `msg msg-${role}` });
  li.appendChild(el("div", { className: "bubble", text: content, dir: "auto" }));
  const meta = el("div", { className: "meta" });
  if (voice) meta.appendChild(el("span", { className: "tag", text: "🎤" }));
  if (role === "assistant") {
    const tag = error ? el("span", { className: "tag tag-error", text: t("error") }) : sourceTag(source, provider);
    if (tag) meta.appendChild(tag);
  }
  for (const agent of agents || []) {
    meta.appendChild(el("span", { className: `tag tag-agent tag-${agent.status}`, text: agent.title }));
  }
  if (requestId) meta.appendChild(el("code", { text: requestId, attrs: { title: "Request ID" } }));
  for (const action of actions || []) {
    meta.appendChild(el("span", { className: `tag tag-${action.status}`, text: `${action.tool}: ${action.status}` }));
  }
  if (meta.childNodes.length) li.appendChild(meta);
  for (const action of actions || []) {
    if (action.status === "pending_approval" && action.approval) li.appendChild(approvalCard(action.approval));
  }
  $("transcript").appendChild(li);
  scrollToEnd(li);
  return li;
}

function approvalCard(approval) {
  const box = el("div", { className: "approval", attrs: { role: "group", "aria-label": t("confirm") } });
  box.appendChild(el("p", { text: approval.summary, dir: "auto" }));
  const preview = renderPreview(approval.preview);
  if (preview) box.appendChild(preview);
  box.appendChild(el("p", { className: "muted", text: `${t("one_time")} ${new Date(approval.expires_at).toLocaleTimeString()}` }));
  const confirmBtn = el("button", { className: "btn btn-danger", text: t("confirm"), attrs: { type: "button" } });
  const cancelBtn = el("button", { className: "btn", text: t("cancel"), attrs: { type: "button" } });
  const row = el("div", { className: "actions" }, confirmBtn, cancelBtn);
  box.appendChild(row);
  const decide = async (decision) => {
    confirmBtn.disabled = true; cancelBtn.disabled = true; setState("thinking");
    try {
      const res = await api("POST", `/api/approvals/${encodeURIComponent(approval.id)}`, { session_id: state.sessionId, decision });
      row.replaceWith(el("p", { className: "muted", text: decision === "approve" ? t("confirmed") : t("cancelled") }));
      logActivity(res.request_id, [{ tool: res.action.tool, status: res.action.status }]);
      if (res.action.tool === "clear_history" && res.action.status === "ok") $("transcript").replaceChildren();
      addMessage({ role: "assistant", content: res.reply, source: "system", requestId: res.request_id });
      if (res.continuation) showContinuation(res.continuation, res.request_id);
      else maybeSpeak(res.reply);
      setState("idle");
      if (res.run_id) refreshRun(res.run_id); else if (state.lastRunId) refreshRun(state.lastRunId);
    } catch (err) {
      row.replaceWith(el("p", { className: "muted", text: `${t("not_executed")}: ${err.message}` }));
      setState("error");
    }
    refreshSide();
  };
  confirmBtn.addEventListener("click", () => decide("approve"));
  cancelBtn.addEventListener("click", () => decide("reject"));
  return box;
}

function logActivity(requestId, actions) {
  for (const action of actions) {
    const li = el("li");
    li.appendChild(el("span", { className: `tag tag-${action.status}`, text: action.status }));
    li.appendChild(document.createTextNode(` ${action.tool}${action.agent ? ` · ${action.agent}` : ""} `));
    if (requestId) li.appendChild(el("code", { text: requestId }));
    if (action.error_code) li.appendChild(document.createTextNode(` (${action.error_code})`));
    $("activity-list").prepend(li);
  }
  $("activity-empty").hidden = $("activity-list").childElementCount > 0;
}

function renderAgentActivity(res, seconds) {
  const box = $("agent-activity");
  box.replaceChildren();
  if (res.route) {
    box.appendChild(el("p", { className: "muted", dir: "auto", text: `${t("route")}: ${res.route.method} · ${Math.round(res.route.confidence * 100)}% · ${t("duration", { s: seconds })}` }));
  }
  for (const agent of res.agents || []) {
    const card = el("div", { className: `agent-card agent-${agent.status}` });
    card.appendChild(el("strong", { text: agent.title }));
    card.appendChild(el("span", { className: `tag tag-${agent.status}`, text: agent.status }));
    card.appendChild(el("div", { className: "muted", dir: "ltr", text: `${agent.duration_ms} ms · ${agent.provider_calls} provider calls · ${agent.actions} actions${agent.error_code ? ` · ${agent.error_code}` : ""}` }));
    card.appendChild(el("div", { className: "agent-task", text: agent.task, dir: "auto" }));
    box.appendChild(card);
  }
  if ((res.memories_used || []).length) {
    box.appendChild(el("h3", { text: t("memories_used") }));
    const list = el("ul", { className: "item-list compact" });
    for (const m of res.memories_used) list.appendChild(el("li", { text: `#${m.id} [${m.category}] ${m.snippet}`, dir: "auto" }));
    box.appendChild(list);
  }
}

// ------------------------------------------------------------------ chat
async function sendMessage(text, voice = null, options = {}) {
  if (state.busy || !text.trim()) return { error: { code: "busy" }, reply: "" };
  state.busy = true; $("send").disabled = true;
  state.lastInputVoice = Boolean(voice);
  if (!options.hideUser) {
    addMessage({ role: "user", content: text, source: voice ? "voice" : "user", voice: Boolean(voice) });
  }
  setState("thinking");
  const started = performance.now();
  state.timer = setInterval(() => { $("exec-status").textContent = `${t("thinking")} ${((performance.now() - started) / 1000).toFixed(1)} s`; }, 200);
  const body = { message: text };
  if (state.sessionId) body.session_id = state.sessionId;
  if (voice) {
    body.input_mode = "voice";
    body.stt_engine = voice.engine;
  }
  if (options.untrustedInput) body.untrusted_input = true;
  const prefLang = state.voicePrefs && state.voicePrefs.language;
  if (prefLang && prefLang !== "auto") body.language = prefLang;
  watchActiveRun(state.sessionId);
  try {
    const res = await api("POST", "/api/chat", body, { idempotencyKey: newKey() });
    stopWatching();
    setSession(res.session_id);
    setSessionForRuns(res.session_id);
    state.lastRunId = res.run_id;
    refreshRun(res.run_id);
    if (!options.hideAssistant) {
      addMessage({ role: "assistant", content: res.reply, source: res.reply_source === "system" ? "system" : "provider",
        provider: res.provider, requestId: res.request_id, actions: res.actions, agents: res.agents });
    }
    logActivity(res.request_id, res.actions);
    const seconds = ((performance.now() - started) / 1000).toFixed(1);
    renderAgentActivity(res, seconds);
    $("exec-status").textContent = t("duration", { s: seconds });
    setState(res.partial ? "error" : "idle", res.partial ? `${t("error")} · partial` : undefined);
    if (!options.suppressSpeak) maybeSpeak(res.reply);
    return res;
  } catch (err) {
    if (err.code === "session_not_found") setSession(null);
    addMessage({ role: "assistant", content: `${err.message} (${err.code})`, requestId: err.requestId, error: true });
    $("exec-status").textContent = "";
    setState("error");
    return { error: { code: err.code || "request_failed", message: err.message }, reply: "" };
  } finally {
    stopWatching();
    clearInterval(state.timer);
    state.busy = false; $("send").disabled = false;
    refreshSide();
  }
}

$("composer").addEventListener("submit", (event) => {
  event.preventDefault();
  const text = $("message").value;
  $("message").value = "";
  sendMessage(text);
  $("message").focus();
});
$("message").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); $("composer").requestSubmit(); }
});

$("clear-history").addEventListener("click", async () => {
  if (!state.sessionId) return;
  const ok = await confirmDialog({ title: t("clear_history"), text: t("confirm_clear", { n: $("transcript").querySelectorAll(".msg").length }), yes: t("delete") });
  if (!ok) return;
  try {
    const res = await api("DELETE", `/api/sessions/${encodeURIComponent(state.sessionId)}`);
    $("transcript").replaceChildren();
    setSession(null);
    logActivity(null, [{ tool: "clear_history", status: "ok" }]);
    addMessage({ role: "assistant", content: `${t("clear_history")}: ${res.deleted_messages}`, source: "system" });
  } catch (err) { addMessage({ role: "assistant", content: `${err.message} (${err.code})`, error: true }); }
  refreshSide();
});

// ------------------------------------------------------------------ voice
function detectLang(text) {
  if (/[؀-ۿ]/.test(text)) return "ar";
  if (/[äöüßÄÖÜ]|\b(ich|du|ist|und|nicht|bitte|wie|was)\b/i.test(text)) return "de";
  return "en";
}

// 0.6: speech output sentence by sentence (browser voices or a local server engine), stoppable at once (barge-in)
const speaker = new Speaker({
  onStart: () => { setState("speaking"); $("stop-speech").hidden = false; },
  onEnd: () => { setState(handsFree.active ? "listening" : "idle"); $("stop-speech").hidden = true; },
});

function privateMode() { const m = currentModes(); return Boolean(m && m.privacy && m.privacy.private); }

function pickVoice(lang, name) {
  // private mode: only voices that run on this computer (Edge "Online" voices send the text to Microsoft)
  const candidates = voicesFor(lang).filter((v) => !privateMode() || v.localService);
  return candidates.find((v) => v.name === name) || candidates[0] || null;
}

async function maybeSpeak(text) {
  const prefs = state.voicePrefs;
  if (!prefs || !text) return;
  if (prefs.tts_mode === "off" || (prefs.tts_mode === "voice_only" && !state.lastInputVoice)) return;
  const lang = detectLang(text);
  const engine = prefs.tts_engine || "browser";
  const sink = localStorage.getItem("jarvis.speaker") || "";
  if (sink) await speaker.setSink(sink);
  const result = await speaker.say(text, { lang, engine, voice: engine === "browser" ? pickVoice(lang, (prefs.voices || {})[lang]) : null,
    rate: prefs.tts_rate || 1 });
  if (!result.ok && result.reason === "no_voice") {
    $("exec-status").textContent = t("no_voice_for_lang", { lang: t(`lang_${lang}`) });
  } else if (result.ok && result.online) {
    $("exec-status").textContent = `🔊 ${result.voice} (${t("online_voice")})`;
  }
}
$("stop-speech").addEventListener("click", () => { speaker.stop(); stopSpeaking(); setState("idle"); $("stop-speech").hidden = true; });

// ------------------------------------------------------------------ 0.6: hands-free, wake word, mute
const handsFree = new HandsFree({
  speaker,
  language: () => state.voicePrefs?.language || "auto",
  deviceId: () => localStorage.getItem("jarvis.microphone") || null,
  prefs: () => state.voicePrefs || {},
  onCommand: async (text, meta) => { $("message").value = ""; await sendMessage(text, { engine: meta.engine }); },
  onLiveCommand: async (text) => {
    $("message").value = "";
    return sendMessage(text, { engine: "gemini" }, {
      hideUser: true, hideAssistant: true, suppressSpeak: true, untrustedInput: true,
    });
  },
  onLiveTranscript: (role, content) => addMessage({
    role, content, source: role === "assistant" ? "live" : "voice", voice: role === "user",
  }),
  onState: (phase, detail) => renderHandsFree(phase, detail),
  onError: (code, detail) => {
    renderHandsFree("off");
    $("exec-status").textContent = `${t(`hf_${code}`) !== `hf_${code}` ? t(`hf_${code}`) : code}${detail ? ` (${detail})` : ""}`;
  },
});

function renderHandsFree(phase, detail) {
  const on = phase !== "off";
  $("handsfree").setAttribute("aria-pressed", String(on));
  $("handsfree").classList.toggle("recording", on);
  const label = t(on ? "handsfree_stop" : "handsfree_start");
  $("handsfree").setAttribute("aria-label", label); $("handsfree").title = label;
  const indicator = $("rec-indicator");
  if (on) {
    indicator.hidden = false;
    $("rec-text").textContent = t(`hf_phase_${phase}`) !== `hf_phase_${phase}` ? t(`hf_phase_${phase}`) : phase;
    $("rec-engine").textContent = detail ? String(detail) : "";
    if (phase === "speaking") setState("speaking");
    else if (phase === "live_connecting") setState("thinking");
    else if (phase === "listening" || phase === "waiting") setState("listening");
  } else if (!state.voice?.active) {
    indicator.hidden = true;
  }
}

$("handsfree").addEventListener("click", async () => {
  if (handsFree.active) { handsFree.stop(); return; }
  const kind = state.voicePrefs?.wake_mode || "conversation";
  await handsFree.start(kind);
});

async function refreshMute() {
  try {
    const cfg = await api("GET", "/api/voice/config");
    renderMute(cfg.muted);
  } catch (_) { /* offline */ }
}
function renderMute(muted) {
  $("mute").setAttribute("aria-pressed", String(muted));
  $("mute").classList.toggle("muted", muted);
  $("mute").querySelector("span").textContent = muted ? "🔇" : "🔈";
  const label = t(muted ? "mute_off" : "mute_on");
  $("mute").setAttribute("aria-label", label); $("mute").title = label;
  $("mic").disabled = muted; $("handsfree").disabled = muted;
}
$("mute").addEventListener("click", async () => {
  const muted = $("mute").getAttribute("aria-pressed") !== "true";
  try {
    await api("PUT", "/api/voice/mute", { muted });
    if (muted) { handsFree.stop(); if (state.voice?.active) state.voice.cancel(); }
    renderMute(muted);
  } catch (err) { $("exec-status").textContent = err.message; }
});
refreshMute();
setInterval(() => { if (!document.hidden) refreshMute(); }, 10000);
document.addEventListener("jarvis:mode", () => { if (handsFree.active) handsFree.stop(); });

function currentEngine() { return (state.voicePrefs && state.voicePrefs.stt_engine) || "browser"; }

function voiceLanguage() {
  const pref = state.voicePrefs && state.voicePrefs.language;
  return pref && pref !== "auto" ? pref : language();
}

function engineProblem(engine) {
  if (engine === "off") return "off";
  if (engine === "browser" && !browserRecognitionAvailable()) return "this browser has no Web Speech API (use Chrome/Edge or local Whisper).";
  if (engine !== "browser" && !recordingAvailable()) return "this browser cannot record audio.";
  if (engine !== "browser") {
    const info = (state.voiceConfig?.engines || []).find((e) => e.name === engine);
    if (info && !info.available) return info.reason;
  }
  return null;
}

async function ensureDisclosure(engine) {
  if (engine === "local_whisper") return true;
  const key = `jarvis.voiceDisclosure.${engine}`;
  try { if (localStorage.getItem(key) === "yes") return true; } catch (_) { /* ignore */ }
  const ok = await confirmDialog({ title: t("disclosure_title"), text: engine === "gemini" ? t("disclosure_gemini") : t("disclosure_browser"), yes: t("agree"), no: t("cancel") });
  if (ok) { try { localStorage.setItem(key, "yes"); } catch (_) { /* ignore */ } }
  return ok;
}

let recStarted = 0;
let recTicker = null;
function setRecording(on) {
  $("rec-indicator").hidden = !on;
  $("mic").setAttribute("aria-pressed", String(on));
  $("mic").classList.toggle("recording", on);
  const label = on ? t("mic_stop") : t("mic_start");
  $("mic").setAttribute("aria-label", label); $("mic").title = label;
  clearInterval(recTicker);
  if (on) {
    recStarted = performance.now();
    $("rec-engine").textContent = currentEngine() === "local_whisper" ? "local" : currentEngine();
    recTicker = setInterval(() => { $("rec-text").textContent = `${t("recording")} ${((performance.now() - recStarted) / 1000).toFixed(0)} s`; }, 250);
  }
}

state.voice = new VoiceInput({
  maxSeconds: 60,
  onInterim: (text) => { $("message").value = text; },
  onFinal: ({ text, engine }) => {
    $("message").value = text;
    if (state.voicePrefs?.auto_send !== false) { $("message").value = ""; sendMessage(text, { engine }); }
  },
  onError: (code) => {
    setRecording(false); setState("idle");
    if (code === "denied") $("exec-status").textContent = t("mic_denied");
    else if (code === "unsupported") $("exec-status").textContent = t("voice_unsupported", { reason: "" });
    else $("exec-status").textContent = `${t("error")}: ${code}`;
    $("message").focus();
  },
  onState: (s) => {
    if (s === "listening") { setState("listening"); setRecording(true); }
    else if (s === "thinking") { setRecording(false); setState("thinking"); }
    else { setRecording(false); if ($("orb").dataset.state === "listening") setState("idle"); }
  },
});

async function toggleMic() {
  if (state.voice.active) { state.voice.stop(); return; }
  if (handsFree.active) handsFree.stop();
  stopSpeaking();
  const engine = currentEngine();
  const problem = engineProblem(engine);
  if (problem) { $("exec-status").textContent = t("voice_unsupported", { reason: problem }); $("message").focus(); return; }
  let onDevice = false;
  if (engine === "browser" && state.voicePrefs?.browser_on_device !== false) {
    const lang = voiceLanguage();
    let status = await onDeviceStatus(lang);
    if (status === "downloadable" || status === "downloading") {
      const ok = await confirmDialog({ title: t("ondevice_title"), text: t("ondevice_download", { lang: t(`lang_${lang}`) }), yes: t("agree") });
      if (ok && (await installOnDevice(lang))) status = "available";
    }
    onDevice = status === "available";
    if (!onDevice && status !== "unsupported") $("exec-status").textContent = t("ondevice_unavailable", { lang: t(`lang_${lang}`) });
  }
  if (!onDevice && !(await ensureDisclosure(engine))) return;
  state.voice.maxSeconds = state.voiceConfig?.max_seconds || 60;
  state.voice.start({ engine, onDevice, language: engine === "browser" ? voiceLanguage() : (state.voicePrefs?.language || "auto") });
  if (engine === "browser") $("rec-engine").textContent = onDevice ? t("ondevice_badge") : "browser · cloud";
}
$("mic").addEventListener("click", toggleMic);
$("rec-cancel").addEventListener("click", () => {
  if (handsFree.active) { handsFree.stop(); return; }
  state.voice.cancel(); $("message").value = "";
});
document.addEventListener("keydown", (event) => {
  if (event.altKey && (event.key === "m" || event.key === "M")) { event.preventDefault(); toggleMic(); }
  if (event.key === "Escape" && handsFree.active) { event.preventDefault(); handsFree.stop(); return; }
  if (event.key === "Escape" && state.voice.active) { event.preventDefault(); state.voice.cancel(); $("message").value = ""; }
});

// ------------------------------------------------------------------ side panels
for (const tab of document.querySelectorAll(".tab")) {
  tab.addEventListener("click", () => selectTab(tab));
  tab.addEventListener("keydown", (event) => {
    const tabs = [...document.querySelectorAll(".tab")];
    const i = tabs.indexOf(tab);
    const dir = document.documentElement.dir === "rtl" ? -1 : 1;
    if (event.key === "ArrowRight") { selectTab(tabs[(i + dir + tabs.length) % tabs.length]); }
    if (event.key === "ArrowLeft") { selectTab(tabs[(i - dir + tabs.length) % tabs.length]); }
  });
}
function selectTab(tab) {
  for (const other of document.querySelectorAll(".tab")) {
    const selected = other === tab;
    other.setAttribute("aria-selected", String(selected));
    other.tabIndex = selected ? 0 : -1;
    $(other.getAttribute("aria-controls")).hidden = !selected;
  }
  tab.focus();
  if (tab.id === "tab-usage") refreshUsage();
  if (tab.id === "tab-audit") refreshAudit();
  if (tab.id === "tab-timeline" && state.lastRunId) refreshRun(state.lastRunId);
}

async function refreshUsage() {
  try {
    const u = await api("GET", "/api/usage");
    const box = $("usage");
    box.replaceChildren();
    const today = u.today;
    const grid = el("dl", { className: "stats" });
    const add = (k, v) => { grid.appendChild(el("dt", { text: k })); grid.appendChild(el("dd", { text: String(v) })); };
    add(t("requests"), `${today.requests} / ${u.limits.daily_request_budget}`);
    add(t("tokens"), `${today.input_tokens + today.output_tokens} / ${u.limits.daily_token_budget}`);
    add(t("billed"), `$${Number(today.billed_cost_usd || 0).toFixed(4)}${u.limits.allow_paid_usage ? ` / $${u.limits.daily_cost_limit_usd}` : ""}`);
    box.appendChild(el("h3", { text: t("usage_today") }));
    box.appendChild(grid);
    if (u.breakdown.length) {
      const table = el("table", { className: "usage-table" });
      table.appendChild(el("tr", {}, el("th", { text: "Day" }), el("th", { text: t("model") }), el("th", { text: "Calls" }),
        el("th", { text: t("tokens") }), el("th", { text: t("est_cost") })));
      for (const r of u.breakdown.slice(0, 30)) {
        table.appendChild(el("tr", {}, el("td", { text: r.day.slice(5) }), el("td", { text: `${r.model || r.provider} (${r.purpose})` }),
          el("td", { text: String(r.calls) }), el("td", { text: String(r.input_tokens + r.output_tokens) }),
          el("td", { text: r.list_cost_usd == null ? "?" : `$${Number(r.list_cost_usd).toFixed(4)}` })));
      }
      box.appendChild(table);
    }
    box.appendChild(el("p", { className: "muted", text: `${t("usage_note")} (${u.pricing_checked_on})` }));
  } catch (_) { /* banner handles auth errors */ }
}

async function refreshAudit() {
  try {
    const data = await api("GET", "/api/audit?limit=60");
    const s = data.summary;
    $("audit-summary").textContent = `${s.events_total} events · provider calls: ${s.provider_calls} · external: ${s.external_provider_calls}`;
    $("audit-list").replaceChildren(...data.events.map((e) => el("li", { dir: "ltr",
      text: `${e.timestamp.slice(11, 19)} ${e.event_type} ${e.agent ? `[${e.agent}] ` : ""}${e.tool || e.provider || ""} → ${e.status}`
        + `${e.error_code ? ` (${e.error_code})` : ""}${e.item_count != null ? ` ×${e.item_count}` : ""}${e.external ? " EXTERNAL" : ""}`,
    })));
  } catch (_) { /* ignore */ }
}

function refreshSide() {
  if (!$("panel-usage").hidden) refreshUsage();
  if (!$("panel-audit").hidden) refreshAudit();
  refreshProviderBadge();
}

// ------------------------------------------------------------------ provider badge & settings
async function refreshProviderBadge() {
  try {
    state.providers = await api("GET", "/api/providers");
    const a = state.providers.active;
    const badge = $("provider-badge");
    badge.textContent = a.kind === "fake" ? "FAKE · offline" : `${a.name} · ${a.model}${a.billable ? " · $" : " · free tier"}`;
    badge.classList.toggle("real", a.kind !== "fake");
    badge.title = a.data_use;
  } catch (_) { $("provider-badge").textContent = "?"; }
}
$("provider-badge").addEventListener("click", () => openDialog("dlg-settings", renderSettings));
$("open-settings").addEventListener("click", () => openDialog("dlg-settings", renderSettings));

function field(labelText, control) {
  const id = `f-${Math.random().toString(36).slice(2, 8)}`;
  control.id = id;
  return el("div", { className: "field" }, el("label", { text: labelText, attrs: { for: id } }), control);
}
function select(options, value) {
  const s = el("select");
  for (const [v, label, disabled] of options) {
    const o = el("option", { text: label, attrs: { value: v } });
    if (disabled) o.disabled = true;
    if (v === value) o.selected = true;
    s.appendChild(o);
  }
  return s;
}

async function renderSettings() {
  const body = $("settings-body");
  body.replaceChildren(el("p", { className: "muted", text: "…" }));
  await Promise.all([refreshProviderBadge(), loadVoiceConfig()]);
  const status = state.providers;
  body.replaceChildren();

  // provider
  const sec = el("section", { className: "settings-section" }, el("h3", { text: t("provider") }));
  const providerSel = select(status.providers.map((p) => [p.name, p.name === "fake"
    ? `fake — ${t("engine_off_line")}`
    : `${p.name} — ${p.configured ? t("configured") : t("not_configured")} · ${p.billable ? t("billable") : t("free")}${p.selectable ? "" : ` · ${t("not_selectable")}`}`, !p.selectable]), status.active.name);
  const modelSel = el("select");
  const fillModels = () => {
    const p = status.providers.find((x) => x.name === providerSel.value);
    modelSel.replaceChildren(...(p.models.length ? p.models : ["—"]).map((m) => el("option", { text: m, attrs: { value: m } })));
    if (status.active.name === p.name && status.active.model) modelSel.value = status.active.model;
    modelSel.disabled = !p.models.length;
    reason.textContent = p.reason || p.data_use;
  };
  const reason = el("p", { className: "muted", dir: "auto" });
  providerSel.addEventListener("change", fillModels);
  const result = el("p", { className: "muted", attrs: { role: "status" } });
  const activate = el("button", { className: "btn btn-primary", text: t("activate"), attrs: { type: "button" } });
  activate.addEventListener("click", async () => {
    try {
      await api("POST", "/api/providers/select", { provider: providerSel.value, model: modelSel.disabled ? null : modelSel.value });
      result.textContent = t("saved"); refreshProviderBadge();
    } catch (err) { result.textContent = `${err.message} ${err.detail || ""}`; }
  });
  const check = el("button", { className: "btn", text: t("test_conn"), attrs: { type: "button" } });
  check.addEventListener("click", async () => {
    result.textContent = "…";
    try {
      const r = await api("POST", "/api/providers/check", { provider: providerSel.value });
      result.textContent = r.reachable ? `✓ reachable · model available: ${r.model_available}` : `✗ ${r.error_code}`;
    } catch (err) { result.textContent = `${err.message} ${err.detail || ""}`; }
  });
  sec.append(field(t("provider"), providerSel), field(t("model"), modelSel), reason,
    el("div", { className: "actions" }, activate, check), result);
  if (!status.paid_usage_allowed) sec.appendChild(el("p", { className: "muted", text: t("paid_disabled") }));
  body.appendChild(sec);
  fillModels();

  // voice
  const prefs = state.voicePrefs;
  const vsec = el("section", { className: "settings-section" }, el("h3", { text: t("voice") }));
  const engineSel = select(state.voiceConfig.engines.map((e) => [e.name, `${t(`engine_${e.name}`)}${e.available ? "" : ` (${t("not_selectable")})`}`, !e.available]), prefs.stt_engine);
  const engineInfo = el("p", { className: "muted", dir: "auto" });
  const showEngine = () => {
    const e = state.voiceConfig.engines.find((x) => x.name === engineSel.value);
    engineInfo.textContent = (e && (e.reason || e.disclosure)) || "";
  };
  engineSel.addEventListener("change", showEngine); showEngine();
  const langSel = select([["auto", t("auto")], ["ar", t("lang_ar")], ["de", t("lang_de")], ["en", t("lang_en")]], prefs.language);
  const ttsSel = select([["off", t("tts_off")], ["voice_only", t("tts_voice_only")], ["always", t("tts_always")]], prefs.tts_mode);
  const onDeviceBox = el("input", { attrs: { type: "checkbox" } });
  onDeviceBox.checked = prefs.browser_on_device !== false;
  const rate = el("input", { attrs: { type: "range", min: "0.5", max: "2", step: "0.1", value: String(prefs.tts_rate) } });
  const voiceSels = {};
  const voiceFields = ["ar", "de", "en"].map((lang) => {
    const voices = voicesFor(lang);
    const sel = select([["", t("default_voice")], ...voices.map((v) => [v.name, `${v.name}${v.localService ? "" : " ☁"}`])], prefs.voices[lang] || "");
    voiceSels[lang] = sel;
    const test = el("button", { className: "btn btn-quiet", text: t("test_voice"), attrs: { type: "button" } });
    const samples = { ar: "مرحبًا، أنا جارفيس.", de: "Hallo, ich bin JARVIS.", en: "Hello, I am JARVIS." };
    test.addEventListener("click", () => {
      const r = speak(samples[lang], { lang, voiceName: sel.value, rate: Number(rate.value) });
      if (!r.ok) vmsg.textContent = t("no_voice_for_lang", { lang: t(`lang_${lang}`) });
    });
    const wrap = field(`${t("tts_voice")} (${t(`lang_${lang}`)})`, sel);
    wrap.appendChild(test);
    if (!voices.length) wrap.appendChild(el("span", { className: "muted", text: t("no_voice_for_lang", { lang: t(`lang_${lang}`) }) }));
    return wrap;
  });
  // 0.6: speech output engine, hands-free style, activation phrases, voice detection, devices
  const ttsEngineSel = select((state.voiceConfig.tts_engines || []).map((e) => [e.name, `${t(`tts_engine_${e.name}`)}${e.available ? "" : ` (${t("not_selectable")})`}`, !e.available]), prefs.tts_engine || "browser");
  const liveStatus = state.voiceConfig.live_speech || { available: false, reason_code: "key_required" };
  const speechSel = select([
    ["standard", t("speech_mode_standard")],
    ["gemini_live", `${t("speech_mode_live")}${liveStatus.available ? "" : ` (${t("not_selectable")})`}`, !liveStatus.available],
  ], prefs.speech_mode || "standard");
  const speechInfo = el("p", { className: "muted", dir: "auto" });
  const showSpeechInfo = () => {
    if (speechSel.value === "gemini_live") {
      const reason = liveStatus.reason_code ? t(`speech_live_reason_${liveStatus.reason_code}`) : "";
      speechInfo.textContent = `${t("speech_mode_live_disclosure")} ${t("speech_mode_live_session")}${reason ? ` ${reason}` : ""}`;
    } else {
      const reason = liveStatus.reason_code ? t(`speech_live_reason_${liveStatus.reason_code}`) : "";
      speechInfo.textContent = `${t("speech_mode_standard_info")}${reason ? ` ${reason}` : ""}`;
    }
  };
  speechSel.addEventListener("change", showSpeechInfo); showSpeechInfo();
  const wakeSel = select([["conversation", t("wake_conversation")], ["wake", t("wake_hey_jarvis")],
    ["phrase", t("wake_phrase")], ["any_speech", t("wake_any_speech")]], prefs.wake_mode || "conversation");
  const wakeInfo = el("p", { className: "muted", dir: "auto" });
  const phrases = el("input", { attrs: { type: "text", dir: "auto", placeholder: "Hey JARVIS, Hallo JARVIS, يا جارفس" } });
  phrases.value = (prefs.wake_phrases || []).join(", ");
  const wakePhraseField = field(t("wake_phrases"), phrases);
  const updateWakeModeInfo = () => {
    const wakeWord = state.voiceConfig.wake_word;
    wakeInfo.textContent = wakeSel.value === "wake" && wakeWord && !wakeWord.available
      ? `${t("wake_hey_jarvis")}: ${wakeWord.reason}` : "";
    wakePhraseField.hidden = wakeSel.value !== "phrase";
  };
  wakeSel.addEventListener("change", updateWakeModeInfo);
  updateWakeModeInfo();
  const silence = el("input", { attrs: { type: "number", min: "300", max: "4000", step: "100", value: String(prefs.vad_silence_ms || 900) } });
  const sensitivity = el("input", { attrs: { type: "range", min: "1", max: "6", step: "0.5", value: String(prefs.vad_sensitivity || 2.5) } });
  const devices = await listDevices().catch(() => ({ inputs: [], outputs: [] }));
  const micSel = select([["", t("default_device")], ...devices.inputs.map((d, i) => [d.deviceId, d.label || `${t("microphone")} ${i + 1}`])], localStorage.getItem("jarvis.microphone") || "");
  const spkSel = select([["", t("default_device")], ...devices.outputs.map((d, i) => [d.deviceId, d.label || `${t("speaker")} ${i + 1}`])], localStorage.getItem("jarvis.speaker") || "");
  const devInfo = el("p", { className: "muted", text: devices.inputs.some((d) => d.label) ? t("speaker_note") : `${t("device_labels_hint")} ${t("speaker_note")}` });
  const vmsg = el("p", { className: "muted", attrs: { role: "status" } });
  const metricsLine = el("p", { className: "muted small", dir: "ltr" });
  api("GET", "/api/voice/metrics").then((m) => {
    const parts = Object.entries(m.metrics).map(([k, v]) => `${k}: ${v.median} ms (n=${v.n})`);
    metricsLine.textContent = parts.length ? `${t("voice_metrics")}: ${parts.join(" · ")}` : "";
  }).catch(() => {});
  const vsave = el("button", { className: "btn btn-primary", text: t("save"), attrs: { type: "button" } });
  vsave.addEventListener("click", async () => {
    try {
      const res = await api("PATCH", "/api/voice/settings", {
        stt_engine: engineSel.value, language: langSel.value, tts_mode: ttsSel.value, speech_mode: speechSel.value,
        tts_rate: Number(rate.value),
        browser_on_device: onDeviceBox.checked,
        voices: { ar: voiceSels.ar.value, de: voiceSels.de.value, en: voiceSels.en.value },
        tts_engine: ttsEngineSel.value, wake_mode: wakeSel.value,
        wake_phrases: phrases.value.split(",").map((x) => x.trim()).filter(Boolean).slice(0, 12),
        vad_silence_ms: Number(silence.value), vad_sensitivity: Number(sensitivity.value),
      });
      localStorage.setItem("jarvis.microphone", micSel.value);
      localStorage.setItem("jarvis.speaker", spkSel.value);
      state.voiceConfig = res; state.voicePrefs = res.preferences; vmsg.textContent = t("saved");
    } catch (err) { vmsg.textContent = `${err.message} ${err.detail || ""}`; }
  });
  vsec.append(field(t("stt_engine"), engineSel), engineInfo,
    el("label", { className: "check" }, onDeviceBox, t("ondevice_option")),
    field(t("voice_lang"), langSel), field(t("speech_mode"), speechSel), speechInfo, field(t("tts_mode"), ttsSel),
    field(t("tts_rate"), rate), ...voiceFields,
    field(t("tts_engine"), ttsEngineSel), field(t("wake_mode"), wakeSel), wakeInfo, wakePhraseField,
    field(t("vad_silence"), silence), field(t("vad_sensitivity"), sensitivity),
    field(t("microphone"), micSel), field(t("speaker"), spkSel), devInfo,
    el("div", { className: "actions" }, vsave), vmsg, metricsLine);
  body.appendChild(vsec);

  // language
  const lsec = el("section", { className: "settings-section" }, el("h3", { text: t("reply_language") }));
  const settings = await api("GET", "/api/settings");
  const replySel = select([["auto", t("auto")], ["ar", t("lang_ar")], ["de", t("lang_de")], ["en", t("lang_en")]], settings.reply_language);
  replySel.addEventListener("change", () => api("PATCH", "/api/settings", { reply_language: replySel.value }));
  lsec.append(field(t("reply_language"), replySel));
  body.appendChild(lsec);

  // memory & privacy
  const msec = el("section", { className: "settings-section" }, el("h3", { text: t("memory_privacy") }));
  const mmsg = el("p", { className: "muted", attrs: { role: "status" } });
  const shareAll = el("button", { className: "btn", text: t("share_all"), attrs: { type: "button" } });
  shareAll.addEventListener("click", async () => { const r = await api("POST", "/api/memories/share", { allow_external: true }); mmsg.textContent = `${r.changed} · ${r.note}`; });
  const revokeAll = el("button", { className: "btn", text: t("revoke_all"), attrs: { type: "button" } });
  revokeAll.addEventListener("click", async () => { const r = await api("POST", "/api/memories/share", { allow_external: false }); mmsg.textContent = `${r.changed}`; });
  const retention = el("button", { className: "btn", text: t("retention"), attrs: { type: "button" } });
  retention.addEventListener("click", async () => {
    const r = await api("POST", "/api/memories/retention");
    mmsg.textContent = t("retention_done", { n: Object.values(r.deleted).reduce((a, b) => a + b, 0) });
  });
  const exportBtn = el("button", { className: "btn", text: t("export"), attrs: { type: "button" } });
  exportBtn.addEventListener("click", exportData);
  msec.append(el("div", { className: "actions wrap" }, shareAll, revokeAll, retention, exportBtn), mmsg);
  body.appendChild(msec);
}

async function exportData() {
  const res = await fetch("/api/memories/export", { credentials: "same-origin", cache: "no-store" });
  const blob = await res.blob();
  const a = el("a", { attrs: { href: URL.createObjectURL(blob), download: "jarvis-export.json" } });
  document.body.appendChild(a); a.click(); a.remove();
}

async function loadVoiceConfig() {
  try {
    state.voiceConfig = await api("GET", "/api/voice/config");
    state.voicePrefs = state.voiceConfig.preferences;
  } catch (_) { /* ignore */ }
}

// ------------------------------------------------------------------ memory manager
const CATEGORIES = ["preference", "semantic", "project", "task", "episodic", "conversation"];
$("open-memory").addEventListener("click", () => openDialog("dlg-memory", renderMemory));

async function renderMemory(query = "", category = "") {
  const body = $("memory-body");
  const search = el("input", { attrs: { type: "search", placeholder: t("search_memories"), "aria-label": t("search_memories") } });
  search.value = query;
  const filter = select([["", t("all_categories")], ...CATEGORIES.map((c) => [c, c])], category);
  filter.setAttribute("aria-label", t("all_categories"));
  const run = () => renderMemory(search.value.trim(), filter.value);
  search.addEventListener("keydown", (e) => { if (e.key === "Enter") run(); });
  filter.addEventListener("change", run);

  const addText = el("textarea", { attrs: { rows: "2", maxlength: "1000", dir: "auto", "aria-label": t("add_memory"), placeholder: `${t("add_memory")}…` } });
  const addCat = select(["preference", "semantic", "project", "task"].map((c) => [c, c]), "semantic");
  addCat.setAttribute("aria-label", "category");
  const addShare = el("input", { attrs: { type: "checkbox", "aria-label": t("share_cloud") } });
  const addBtn = el("button", { className: "btn btn-primary", text: t("add_memory"), attrs: { type: "button" } });
  const msg = el("p", { className: "muted", attrs: { role: "status" } });
  addBtn.addEventListener("click", async () => {
    const payload = { content: addText.value.trim(), category: addCat.value, allow_external: addShare.checked };
    if (!payload.content) return;
    try { await saveWithConsent("POST", "/api/memories", payload); addText.value = ""; run(); }
    catch (err) { msg.textContent = `${err.message}`; }
  });

  const list = el("ul", { className: "memory-list" });
  body.replaceChildren(
    el("div", { className: "memory-toolbar" }, search, filter),
    el("div", { className: "memory-add" }, addText, addCat, el("label", { className: "check" }, addShare, t("share_cloud")), addBtn),
    msg, list);
  try {
    const params = new URLSearchParams();
    if (query) params.set("query", query);
    if (category) params.set("category", category);
    const data = await api("GET", `/api/memories?${params}`);
    if (!data.memories.length) list.appendChild(el("li", { className: "muted", text: t("no_memories") }));
    for (const m of data.memories) list.appendChild(memoryItem(m, run));
    body.appendChild(el("p", { className: "muted", text: `${data.total} · ${data.stats.search} · ${data.stats.embedder} · cloud: ${data.stats.shared_with_cloud}` }));
  } catch (err) { msg.textContent = err.message; }
  search.focus();
}

async function saveWithConsent(method, path, payload) {
  try { return await api(method, path, payload); }
  catch (err) {
    if (err.code !== "consent_required") throw err;
    const ok = await confirmDialog({ title: t("consent_title"), text: t("consent_text", { kind: err.detail }), yes: t("yes_store") });
    if (!ok) throw err;
    return api(method, path, { ...payload, consent: true });
  }
}

function memoryItem(m, rerender) {
  const li = el("li", { className: "memory-item" });
  const text = el("p", { className: "memory-text", text: m.content, dir: "auto" });
  const badges = el("div", { className: "meta" },
    el("span", { className: "tag", text: m.category }),
    el("span", { className: "tag", text: m.provenance }),
    m.sensitive ? el("span", { className: "tag tag-pending_approval", text: `${t("sensitive")}: ${m.sensitivity}` }) : null,
    m.score != null ? el("span", { className: "tag", text: `score ${m.score}` }) : null,
    el("span", { className: "muted", text: `#${m.id} · ${new Date(m.created_at).toLocaleString()}` }));
  const share = el("input", { attrs: { type: "checkbox" } });
  share.checked = m.allow_external;
  share.addEventListener("change", async () => {
    try { await saveWithConsent("PATCH", `/api/memories/${m.id}`, { allow_external: share.checked }); }
    catch (_) { share.checked = !share.checked; }
  });
  const edit = el("button", { className: "btn btn-quiet", text: t("edit"), attrs: { type: "button" } });
  edit.addEventListener("click", () => {
    const area = el("textarea", { attrs: { rows: "3", maxlength: "1000", dir: "auto", "aria-label": t("edit") } });
    area.value = m.content;
    const save = el("button", { className: "btn btn-primary", text: t("save"), attrs: { type: "button" } });
    save.addEventListener("click", async () => {
      try { await saveWithConsent("PATCH", `/api/memories/${m.id}`, { content: area.value.trim() }); rerender(); }
      catch (err) { save.textContent = err.message; }
    });
    text.replaceWith(el("div", {}, area, save));
    area.focus();
  });
  const del = el("button", { className: "btn btn-quiet btn-danger", text: t("delete"), attrs: { type: "button" } });
  del.addEventListener("click", async () => {
    if (!(await confirmDialog({ title: t("delete"), text: `${t("confirm_delete_memory")}\n\n“${m.content.slice(0, 120)}”`, yes: t("delete") }))) return;
    await api("DELETE", `/api/memories/${m.id}`);
    rerender();
  });
  li.append(text, badges, el("div", { className: "actions" }, el("label", { className: "check" }, share, t("share_cloud")), edit, del));
  return li;
}

// ------------------------------------------------------------------ tasks
$("open-tasks").addEventListener("click", () => openDialog("dlg-tasks", renderTasks));
$("open-files").addEventListener("click", () => openDialog("dlg-files", () => renderFiles($("files-body"))));
$("open-system").addEventListener("click", () => openDialog("dlg-system", () => renderSystem($("system-body"))));
initModeBar();
reportClient();
$("open-control").addEventListener("click", () => openDialog("dlg-control", () => renderControl($("control-body"))));
// 0.7.0
$("open-integrations").addEventListener("click", () => openDialog("dlg-integrations", () => renderIntegrations($("integrations-body"))));
$("open-extensions").addEventListener("click", () => openDialog("dlg-extensions", () => renderExtensions($("extensions-body"))));
$("open-workflows").addEventListener("click", () => openDialog("dlg-workflows", () => renderWorkflows($("workflows-body"))));
$("open-permissions").addEventListener("click", () => openDialog("dlg-permissions", () => renderPermissions($("permissions-body"))));
document.addEventListener("jarvis:batch-decided", (event) => {
  for (const r of event.detail.results) {
    if (r.reply) addMessage({ role: "assistant", content: r.reply, source: "system" });
  }
  if (event.detail.continuation) showContinuation(event.detail.continuation);
  refreshSide();
});
document.addEventListener("jarvis:continued", (event) => {
  const res = event.detail || {};
  if (res.error) addMessage({ role: "assistant", content: `${t("not_executed")}: ${res.error}`, error: true });
  else showContinuation(res);
  refreshSide();
});
// 0.4: the task continued after a decision or a resume — show the reply and any new approvals.
function showContinuation(cont, requestId) {
  if (!cont || !cont.reply) return;
  addMessage({ role: "assistant", content: cont.reply, source: cont.reply_source === "provider" ? "provider" : "system",
    provider: cont.provider, requestId, actions: cont.actions, error: false });
  if (cont.actions) logActivity(requestId, cont.actions);
  maybeSpeak(cont.reply);
}
async function renderTasks() {
  const list = $("task-list");
  try {
    const data = await api("GET", "/api/tasks");
    list.replaceChildren(...(data.tasks.length ? data.tasks.map((task) => el("li", {
      className: task.status === "done" ? "done" : "", dir: "auto",
      text: `#${task.id} ${task.title}${task.due_at ? ` · ${t("due")} ${new Date(task.due_at).toLocaleString()}` : ""}`,
    })) : [el("li", { className: "muted", text: t("no_tasks") })]));
  } catch (_) { /* ignore */ }
}

// ------------------------------------------------------------------ language & startup
$("ui-lang").addEventListener("change", () => {
  const lang = setLanguage($("ui-lang").value);
  try { localStorage.setItem(UI_LANG_KEY, lang); } catch (_) { /* ignore */ }
  api("PATCH", "/api/settings", { ui_language: lang }).catch(() => {});
  setState($("orb").dataset.state);
  setRecording(false);
});
$("banner-reload").addEventListener("click", () => window.location.reload());
$("refresh-audit").addEventListener("click", refreshAudit);

async function init() {
  let lang = "en";
  try { lang = localStorage.getItem(UI_LANG_KEY) || ""; } catch (_) { /* ignore */ }
  if (!lang) {
    try { lang = (await api("GET", "/api/settings")).ui_language; } catch (_) { lang = "en"; }
  }
  $("ui-lang").value = setLanguage(lang || "en");
  setState("idle");
  setRecording(false);
  initDashboard();
  setSessionForRuns(state.sessionId);
  if (window.speechSynthesis) window.speechSynthesis.onvoiceschanged = () => listVoices();
  await Promise.all([refreshProviderBadge(), loadVoiceConfig()]);
  if (state.sessionId) {
    try {
      const data = await api("GET", `/api/sessions/${encodeURIComponent(state.sessionId)}/messages`);
      for (const m of data.messages) {
        addMessage({ role: m.role, content: m.content, requestId: m.request_id, voice: m.source === "voice",
          source: m.source === "system" ? "system" : (m.role === "user" ? "user" : "provider"),
          provider: { kind: m.source === "fake" ? "fake" : "real", name: m.source, model: "" } });
      }
      setSession(state.sessionId);
    } catch (err) { if (err.code === "session_not_found" || err.status === 422) setSession(null); }
  }
  $("message").focus();
  showSetupHint();
}

// 0.5: first-run wizard hint (the wizard itself is /setup)
async function showSetupHint() {
  try {
    const st = await api("GET", "/api/setup/status");
    if (st.done) return;
    const hint = $("setup-hint");
    if (hint) hint.hidden = false;
  } catch (_) { /* optional */ }
}
init();
