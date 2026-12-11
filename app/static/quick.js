// 0.6: quick window (tray or Ctrl+Alt+J): operating mode, emergency STOP, microphone mute, a running screen watch
// and one command. Same session, CSRF and endpoints as the dashboard; approvals stay in the full window.
import { api, newKey } from "./api.js";
import { setLanguage, t } from "./i18n.js";
import { initModeBar } from "./system.js";

const $ = (id) => document.getElementById(id);
const SESSION_KEY = "jarvis.quick_session";

async function refresh() {
  try {
    const [caps, voice] = await Promise.all([api("GET", "/api/capabilities"), api("GET", "/api/voice/config")]);
    const stopped = caps.stop.latched;
    $("q-stopped").hidden = !stopped;
    $("q-stopped").textContent = stopped ? t("quick_stopped") : "";
    $("q-stop").disabled = stopped;
    const watching = caps.vision && caps.vision.watching;
    $("q-watch").hidden = !watching;
    if (watching) $("q-watch-text").textContent = t("watching_banner", { until: t(`watch_until_${caps.vision.watch.until}`), min: Math.max(0, Math.round((caps.vision.watch.ends_at * 1000 - Date.now()) / 60000)) });
    renderMute(voice.muted);
  } catch (_) { /* server restarting */ }
}

function renderMute(muted) {
  const b = $("q-mute");
  b.setAttribute("aria-pressed", String(muted));
  b.textContent = muted ? `🔇 ${t("mute_off")}` : `🔈 ${t("mute_on")}`;
  b.classList.toggle("muted", muted);
}

$("q-stop").addEventListener("click", async () => {
  $("q-stop").disabled = true;
  try { await api("POST", "/api/stop"); } catch (err) { $("q-reply").textContent = err.message; }
  refresh();
});
$("q-watch-stop").addEventListener("click", async () => { await api("DELETE", "/api/screen/watch").catch(() => {}); refresh(); });
$("q-mute").addEventListener("click", async () => {
  const muted = $("q-mute").getAttribute("aria-pressed") !== "true";
  try { renderMute((await api("PUT", "/api/voice/mute", { muted })).muted); } catch (err) { $("q-reply").textContent = err.message; }
});

$("q-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = $("q-text").value.trim();
  if (!text) return;
  $("q-send").disabled = true;
  $("q-reply").textContent = t("thinking");
  const body = { message: text };
  try { const sid = localStorage.getItem(SESSION_KEY); if (sid) body.session_id = sid; } catch (_) { /* private window */ }
  try {
    const res = await api("POST", "/api/chat", body, { idempotencyKey: newKey() });
    try { localStorage.setItem(SESSION_KEY, res.session_id); } catch (_) { /* ignore */ }
    const waiting = (res.actions || []).some((a) => a.status === "pending_approval");
    $("q-reply").textContent = res.reply + (waiting ? `\n\n${t("quick_needs_approval")}` : "");
    $("q-text").value = "";
  } catch (err) {
    $("q-reply").textContent = `${err.message}${err.detail ? ` (${err.detail})` : ""}`;
  }
  $("q-send").disabled = false;
});
$("q-text").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); $("q-form").requestSubmit(); }
});

async function init() {
  let lang = "";
  try { lang = localStorage.getItem("jarvis.ui_language") || ""; } catch (_) { /* ignore */ }
  if (!lang) { try { lang = (await api("GET", "/api/settings")).ui_language; } catch (_) { lang = "en"; } }
  setLanguage(lang || "en");
  await initModeBar();
  await refresh();
  setInterval(() => { if (!document.hidden) refresh(); }, 3000);
  $("q-text").focus();
}
init();
