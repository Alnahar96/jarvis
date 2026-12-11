// First-run wizard (0.5). Plain module, no inline code (strict CSP). EN/DE/AR with RTL.
import { api } from "/static/api.js";

const T = {
  en: {},
  de: {
    title: "JARVIS einrichten", s_provider: "KI", s_mic: "Mikrofon", s_folders: "Ordner", s_desktop: "Computer", s_finish: "Fertig",
    provider_h: "Welche KI soll JARVIS verwenden?", provider_p: "Das kannst du später ändern. Nichts kostet Geld, solange du bezahlte Nutzung nicht selbst einschaltest.",
    gemini_t: "Google Gemini (kostenlose Stufe)", gemini_d: "Beste Antworten. Braucht Internet und einen kostenlosen API-Schlüssel aus Google AI Studio. Google darf Daten der kostenlosen Stufe zur Verbesserung nutzen.",
    ollama_t: "Ollama (auf diesem Computer)", ollama_d: "Privat und kostenlos. Ollama muss installiert sein; ohne Grafikkarte langsamer.",
    fake_t: "Vorerst keine KI", fake_d: "Nur einfache Befehle (Aufgaben, Notizen, Uhrzeit). Eine KI kannst du später hinzufügen.",
    key_l: "Gemini-API-Schlüssel", key_p: "Wird nur in der privaten .env-Datei auf diesem Computer gespeichert, nie wieder angezeigt und nur an Google gesendet.",
    model_l: "Lokales Modell", save_test: "Speichern und testen",
    mic_h: "Mikrofontest", mic_p: "Sag etwas. Der Pegel wird nur in diesem Browser gemessen – nichts wird aufgenommen oder gesendet.", mic_start: "Test starten",
    folders_h: "Welche Ordner darf JARVIS verwenden?", folders_p: "JARVIS sieht nur Ordner, die du hier hinzufügst. Nur-Lesen ist am sichersten.",
    folder_l: "Ordnerpfad", read: "nur lesen", readwrite: "lesen und ändern", add: "Hinzufügen",
    desktop_h: "Prüfung der Computersteuerung", desktop_p: "Prüft, ob JARVIS Fenster über Windows UI Automation sieht. „Ausprobieren“ öffnet einmal den Editor – schließe ihn danach selbst.",
    check: "Prüfen", try: "Ausprobieren (Editor öffnen)", finish_h: "Fertig", finish: "JARVIS verwenden", diag: "Diagnosebericht herunterladen",
    ok: "OK", failed: "Fehlgeschlagen", saved: "Gespeichert", mic_ok: "Mikrofon funktioniert", mic_quiet: "Kein Ton erkannt – Mikrofon prüfen",
    mic_denied: "Kein Zugriff auf das Mikrofon", not_available: "Nicht verfügbar", added: "Hinzugefügt", windows: "Fenster sichtbar",
    no_models: "Keine Modelle gefunden",
    s_mode: "Modus", mode_h: "Wie viel von diesem Computer darf JARVIS nutzen?",
    mode_p: "Der Betriebsmodus ändert nur den Ressourcenverbrauch (und bei Privat, was den Computer verlassen darf) - nie Berechtigungen. Du kannst ihn jederzeit oben ändern.",
    mode_l: "Betriebsmodus", recommended: "empfohlen", detected: "Erkannt", mode_saved: "Modus gespeichert",
  },
  ar: {
    title: "إعداد JARVIS", s_provider: "الذكاء الاصطناعي", s_mic: "الميكروفون", s_folders: "المجلدات", s_desktop: "الحاسوب", s_finish: "تم",
    provider_h: "أي ذكاء اصطناعي يستخدم JARVIS؟", provider_p: "يمكنك تغيير ذلك لاحقًا. لا شيء مدفوع ما لم تفعّل الاستخدام المدفوع بنفسك.",
    gemini_t: "Google Gemini (المستوى المجاني)", gemini_d: "أفضل الإجابات. يحتاج إلى الإنترنت ومفتاح API مجاني من Google AI Studio. قد تستخدم Google بيانات المستوى المجاني لتحسين منتجاتها.",
    ollama_t: "Ollama (على هذا الحاسوب)", ollama_d: "خاص ومجاني. يتطلب تثبيت Ollama؛ أبطأ على حاسوب بدون بطاقة رسومية.",
    fake_t: "بدون ذكاء اصطناعي حاليًا", fake_d: "أوامر بسيطة فقط (مهام، ملاحظات، الوقت). يمكنك إضافة ذكاء اصطناعي لاحقًا.",
    key_l: "مفتاح Gemini API", key_p: "يُحفظ فقط في ملف ‎.env‎ الخاص على هذا الحاسوب، ولا يُعرض مرة أخرى ولا يُرسل إلا إلى Google.",
    model_l: "النموذج المحلي", save_test: "حفظ واختبار",
    mic_h: "اختبار الميكروفون", mic_p: "قل شيئًا. يُقاس المستوى في هذا المتصفح فقط - لا يُسجَّل أو يُرسل شيء.", mic_start: "بدء الاختبار",
    folders_h: "أي المجلدات يمكن لـ JARVIS استخدامها؟", folders_p: "لا يرى JARVIS إلا المجلدات التي تضيفها هنا. القراءة فقط هي الأكثر أمانًا.",
    folder_l: "مسار المجلد", read: "قراءة فقط", readwrite: "قراءة وتعديل", add: "إضافة",
    desktop_h: "فحص التحكم بالحاسوب", desktop_p: "يتحقق مما إذا كان JARVIS يرى النوافذ عبر Windows UI Automation. «جرّب» يفتح المفكرة مرة واحدة - أغلقها بنفسك بعد ذلك.",
    check: "فحص", try: "جرّب (فتح المفكرة)", finish_h: "تم", finish: "ابدأ استخدام JARVIS", diag: "تنزيل تقرير التشخيص",
    ok: "تم", failed: "فشل", saved: "حُفظ", mic_ok: "الميكروفون يعمل", mic_quiet: "لم يُكتشف صوت - تحقق من الميكروفون",
    mic_denied: "لا يوجد إذن للميكروفون", not_available: "غير متاح", added: "أُضيف", windows: "نوافذ ظاهرة",
    no_models: "لم يُعثر على نماذج",
    s_mode: "الوضع", mode_h: "ما مقدار ما يمكن لـ JARVIS استخدامه من هذا الحاسوب؟",
    mode_p: "وضع التشغيل يغيّر استهلاك الموارد فقط (وفي الوضع الخاص ما يمكن أن يغادر الحاسوب) - ولا يغيّر الأذونات أبدًا. يمكنك تغييره في أي وقت من الشريط العلوي.",
    mode_l: "وضع التشغيل", recommended: "موصى به", detected: "المكتشف", mode_saved: "حُفظ الوضع",
  },
};
const EN = {
  s_provider: "AI", s_folders: "Folders",
  ok: "OK", failed: "Failed", saved: "Saved", mic_ok: "Microphone works", mic_quiet: "No sound detected - check the microphone",
  mic_denied: "No access to the microphone", not_available: "Not available", added: "Added", windows: "windows visible",
  no_models: "No models found",
  s_mode: "Mode", recommended: "recommended", detected: "Detected", mode_saved: "Mode saved",
};
let lang = (localStorage.getItem("jarvis.lang") || navigator.language || "en").slice(0, 2);
if (!["en", "de", "ar"].includes(lang)) lang = "en";
const $ = (id) => document.getElementById(id);
const tr = (k) => (T[lang] && T[lang][k]) || EN[k] || k;

function applyLang() {
  document.documentElement.lang = lang;
  document.documentElement.dir = lang === "ar" ? "rtl" : "ltr";
  $("setup-lang").value = lang;
  document.querySelectorAll("[data-t]").forEach((el) => {
    if (!el.dataset.en) el.dataset.en = el.textContent;
    el.textContent = lang === "en" ? el.dataset.en : (T[lang][el.dataset.t] || el.dataset.en);
  });
}

function say(el, text, ok) {
  el.textContent = text;
  el.className = ok === undefined ? "" : (ok ? "ok-text" : "err-text");
}

function provider() { return document.querySelector("input[name=prov]:checked").value; }

async function loadOllama() {
  const box = $("ollama-model");
  box.textContent = "";
  try {
    const info = await api("GET", "/api/setup/ollama");
    const names = info.models.length ? info.models : info.recommended;
    for (const name of names) {
      const opt = document.createElement("option");
      opt.value = name; opt.textContent = name + (info.models.includes(name) ? "" : " (ollama pull " + name + ")");
      box.append(opt);
    }
    $("ollama-note").textContent = info.note || "";
  } catch (e) { $("ollama-note").textContent = e.message; }
}

function showProviderBoxes() {
  $("gemini-box").hidden = provider() !== "gemini";
  $("ollama-box").hidden = provider() !== "ollama";
  if (provider() === "ollama") loadOllama();
}

async function saveProvider() {
  const out = $("provider-result");
  const body = { provider: provider() };
  if (body.provider === "gemini" && $("gemini-key").value.trim()) body.api_key = $("gemini-key").value.trim();
  if (body.provider === "ollama") body.model = $("ollama-model").value;
  say(out, "…");
  try {
    const res = await api("POST", "/api/setup/provider", body);
    $("gemini-key").value = "";
    const ok = res.check && res.check.reachable !== false;
    say(out, ok ? tr("saved") + " - " + tr("ok") : tr("saved") + " - " + tr("failed") + " (" + (res.check.error_code || "") + ")", ok);
    refreshSummary();
  } catch (e) { say(out, tr("failed") + ": " + (e.code || e.message), false); }
}

let micStream = null;
async function micTest() {
  const out = $("mic-result");
  const bar = $("mic-level");
  try {
    micStream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (_) { say(out, tr("mic_denied"), false); return; }
  const ctx = new AudioContext();
  const analyser = ctx.createAnalyser();
  ctx.createMediaStreamSource(micStream).connect(analyser);
  const data = new Uint8Array(analyser.fftSize);
  let peak = 0;
  const started = performance.now();
  await new Promise((resolve) => {
    const tick = () => {
      analyser.getByteTimeDomainData(data);
      let max = 0;
      for (const v of data) max = Math.max(max, Math.abs(v - 128));
      peak = Math.max(peak, max);
      bar.style.width = Math.min(100, Math.round(max / 1.28)) + "%";
      if (performance.now() - started < 4000) requestAnimationFrame(tick); else resolve();
    };
    tick();
  });
  micStream.getTracks().forEach((t) => t.stop());
  ctx.close();
  bar.style.width = "0%";
  say(out, peak > 8 ? tr("mic_ok") : tr("mic_quiet"), peak > 8);
}

function renderFolders(list) {
  const ul = $("folder-list");
  ul.textContent = "";
  for (const f of list) {
    const li = document.createElement("li");
    li.textContent = f.label + " - " + (f.access === "read" ? tr("read") : tr("readwrite"));
    ul.append(li);
  }
}

async function addFolder(path) {
  const out = $("folder-result");
  try {
    await api("POST", "/api/folders", { path, access: $("folder-access").value, external_ai: false });
    say(out, tr("added"), true);
    $("folder-path").value = "";
    const st = await api("GET", "/api/setup/status");
    renderFolders(st.folders);
    renderSummary(st);
  } catch (e) { say(out, tr("failed") + ": " + (e.code || e.message), false); }
}

async function desktopCheck(launch) {
  const out = $("desktop-result");
  say(out, "…");
  try {
    const r = await api("POST", "/api/setup/desktop-check", { launch_test: launch });
    if (!r.available) { say(out, tr("not_available") + (r.reason ? ": " + r.reason : ""), false); return; }
    let text = tr("ok") + " - " + (r.windows_visible ?? 0) + " " + tr("windows");
    if (r.launch_test) text += " - Notepad: " + (r.launch_test.ok ? tr("ok") : tr("failed"));
    say(out, text, !r.launch_test || r.launch_test.ok);
  } catch (e) { say(out, tr("failed") + ": " + (e.code || e.message), false); }
}

// 0.6: operating mode with the recommendation from the detected hardware
async function initMode() {
  const select = $("mode-choice");
  let state;
  let rec = null;
  try {
    [state, rec] = await Promise.all([api("GET", "/api/modes"), api("GET", "/api/modes/recommendation").catch(() => null)]);
  } catch (_) { $("step-mode").hidden = true; return; }
  try {
    const hw = await api("GET", "/api/system/hardware");
    const v = (k) => (hw[k] && hw[k].value) || {};
    const gpus = Array.isArray(v("gpus")) ? v("gpus").map((g) => g.name).join(", ") : "";
    $("mode-hardware").textContent = `${tr("detected")}: ${v("cpu").model || "CPU"} · ${v("cpu").logical_cores || "?"} cores · `
      + `${Math.round((v("memory").total_mb || 0) / 1024)} GB RAM${gpus ? ` · ${gpus}` : ""}`
      + (rec ? ` - ${rec.reasons.join("; ")}` : "");
  } catch (_) { /* hardware is optional here */ }
  select.replaceChildren();
  for (const m of state.modes) {
    const opt = document.createElement("option");
    opt.value = m.name;
    opt.textContent = (m.label || m.name) + (rec && rec.mode === m.name ? ` (${tr("recommended")})` : "");
    select.append(opt);
  }
  select.value = state.current;
  select.addEventListener("change", async () => {
    try {
      await api("PUT", "/api/modes/current", { mode: select.value });
      say($("mode-result"), tr("mode_saved"), true);
      refreshSummary();
    } catch (e) { say($("mode-result"), tr("failed") + ": " + (e.code || e.message), false); }
  });
}

async function finish() {
  await api("POST", "/api/setup/finish");
  window.location.href = "/";
}

async function init() {
  applyLang();
  $("setup-lang").addEventListener("change", (e) => {
    lang = e.target.value; localStorage.setItem("jarvis.lang", lang); applyLang(); refreshSummary();
  });
  document.querySelectorAll("input[name=prov]").forEach((r) => r.addEventListener("change", showProviderBoxes));
  $("save-provider").addEventListener("click", saveProvider);
  $("mic-test").addEventListener("click", micTest);
  $("add-folder").addEventListener("click", () => { const p = $("folder-path").value.trim(); if (p) addFolder(p); });
  $("desktop-check").addEventListener("click", () => desktopCheck(false));
  $("desktop-try").addEventListener("click", () => desktopCheck(true));
  $("finish").addEventListener("click", finish);
  const st = await api("GET", "/api/setup/status");
  const current = document.querySelector(`input[name=prov][value="${st.provider}"]`);
  if (current) { current.checked = true; showProviderBoxes(); }
  renderFolders(st.folders);
  const box = $("suggested");
  for (const s of st.suggested_folders) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "btn btn-quiet"; b.textContent = "+ " + s.name;
    b.addEventListener("click", () => { $("folder-path").value = s.path; });
    box.append(b);
  }
  renderSummary(st);
  initMode();
}

const PROVIDER_NAMES = { fake: "fake_t", gemini: "gemini_t", ollama: "ollama_t" };
function providerLabel(name) {
  const el = document.querySelector(`[data-t="${PROVIDER_NAMES[name]}"]`);
  return el ? el.textContent : name;
}

function renderSummary(st) {
  const summary = $("summary");
  summary.textContent = "";
  for (const line of [`${tr("s_provider")}: ${providerLabel(st.provider)}`,
                      `${tr("s_folders")}: ${st.folders.map((f) => f.label).join(", ") || "-"}`,
                      `${tr("s_mode")}: ${st.mode || st.profile}`]) {
    const li = document.createElement("li"); li.textContent = line; summary.append(li);
  }
}

async function refreshSummary() {
  try { renderSummary(await api("GET", "/api/setup/status")); } catch (_) { /* optional */ }
}
init();
