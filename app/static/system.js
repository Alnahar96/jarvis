// 0.6: operating modes, privacy indicator, resource meter, hardware profile and the System dialog.
import { api } from "./api.js";
import { t } from "./i18n.js";
import { el } from "./dashboard.js";

const $ = (id) => document.getElementById(id);
let modesState = null;
let meterTimer = null;

function btn(text, onClick, className = "btn") {
  const b = el("button", { className, text, attrs: { type: "button" } });
  b.addEventListener("click", onClick);
  return b;
}

function modeLabel(m) { return t(`mode_${m.name}`) !== `mode_${m.name}` ? t(`mode_${m.name}`) : (m.label || m.name); }

// ------------------------------------------------------------------ top bar: mode selector + privacy badge
export async function initModeBar() {
  const select = $("mode-select");
  if (!select) return;
  try { modesState = await api("GET", "/api/modes"); } catch (_) { return; }
  renderModeBar();
  select.addEventListener("change", async () => {
    const wanted = select.value;
    try {
      modesState = { ...(await api("PUT", "/api/modes/current", { mode: wanted })) };
      modesState = await api("GET", "/api/modes");
    } catch (err) {
      alert(`${err.message}${err.detail ? `: ${err.detail}` : ""}`);
    }
    renderModeBar();
    document.dispatchEvent(new CustomEvent("jarvis:mode", { detail: modesState }));
  });
  startMeter();
}

function renderModeBar() {
  const select = $("mode-select");
  if (!select || !modesState) return;
  select.replaceChildren(...modesState.modes.map((m) => {
    const opt = el("option", { text: modeLabel(m) });
    opt.value = m.name;
    return opt;
  }));
  select.value = modesState.current;
  const effective = modesState.effective;
  select.title = effective ? `${effective.label}: ${effective.purpose || ""}` : "";
  const badge = $("privacy-badge");
  const priv = modesState.privacy && modesState.privacy.private;
  badge.hidden = !priv;
  badge.textContent = priv ? `🔒 ${t("private_on")}` : "";
  badge.title = priv ? t("private_on_hint") : "";
  document.body.classList.toggle("is-private", Boolean(priv));
}

export function currentModes() { return modesState; }

// ------------------------------------------------------------------ resource meter (polls only while visible)
function startMeter() {
  const tick = async () => {
    if (document.hidden) return;
    try {
      const r = await api("GET", "/api/system/resources");
      const meter = $("res-meter");
      const s = r.sample || {};
      meter.textContent = `CPU ${Math.round(s.cpu_percent ?? 0)}% · RAM ${Math.round(s.ram_used_percent ?? 0)}%`;
      meter.dataset.level = r.level;
      meter.title = r.reasons && r.reasons.length ? r.reasons.join("; ") : t("res_normal");
      const notice = (r.notices || []).slice(-1)[0];
      const banner = $("res-banner");
      if (banner) {
        const show = r.level !== "normal" && notice;
        banner.hidden = !show;
        if (show) banner.textContent = notice.text;
      }
    } catch (_) { /* server restarting */ }
  };
  tick();
  clearInterval(meterTimer);
  meterTimer = setInterval(tick, 15000);
}

// ------------------------------------------------------------------ browser report: audio devices + screen
export async function reportClient() {
  const report = { screen: { width: screen.width, height: screen.height, dpr: window.devicePixelRatio || 1 } };
  try {
    if (navigator.mediaDevices && navigator.mediaDevices.enumerateDevices) {
      const devices = await navigator.mediaDevices.enumerateDevices();
      const inputs = devices.filter((d) => d.kind === "audioinput");
      const outputs = devices.filter((d) => d.kind === "audiooutput");
      Object.assign(report, {
        audio_inputs: inputs.length, audio_outputs: outputs.length,
        input_labels: inputs.map((d) => d.label).filter(Boolean).slice(0, 16),
        output_labels: outputs.map((d) => d.label).filter(Boolean).slice(0, 16),
        labels_visible: inputs.some((d) => d.label),
      });
    }
  } catch (_) { /* no device access */ }
  try { await api("POST", "/api/system/client", report); } catch (_) { /* ignore */ }
}

// ------------------------------------------------------------------ System dialog
const EDITABLE = [
  ["max_concurrent_runs", "number"], ["watch_interval_s", "number"], ["background_indexing", ["on", "pause_on_pressure", "off"]],
  ["model_idle_unload_s", "number"], ["ram_pressure_percent", "number"], ["cpu_pressure_percent", "number"],
  ["battery_low_percent", "number"], ["gpu", ["off", "auto"]], ["vram_budget_mb", "number"],
  ["isolated_memory_mb", "number"], ["hands_free_voice", "bool"], ["wake_word", "bool"],
];
const PRIVACY_KEYS = ["cloud_ai", "web", "external_audio", "cloud_vision", "model_download", "network_check", "integrations", "external_processes"];

function table(headers, rows) {
  return el("table", { className: "data-table" },
    el("thead", {}, el("tr", {}, ...headers.map((h) => el("th", { text: h })))),
    el("tbody", {}, ...rows.map((r) => el("tr", {}, ...r.map((c) => el("td", { text: c === true ? "✓" : c === false ? "—" : String(c ?? "") }))))));
}

export async function renderSystem(container) {
  container.replaceChildren(el("p", { className: "muted", text: "…" }));
  let state, hardware, resources;
  try {
    [state, hardware, resources] = await Promise.all([api("GET", "/api/modes"), api("GET", "/api/system/hardware"),
      api("GET", "/api/system/resources")]);
  } catch (err) { container.replaceChildren(el("p", { className: "error-text", text: err.message })); return; }
  modesState = state;
  renderModeBar();
  const parts = [];

  // current mode
  const eff = state.effective;
  parts.push(el("h3", { text: t("sys_mode") }),
    el("p", {}, el("strong", { text: eff.label }), document.createTextNode(` — ${eff.purpose || ""}`)));
  if (state.auto) parts.push(el("p", { className: "muted", text: `${t("auto_reason")}: ${(state.auto.reasons || []).join("; ")}` }));
  if (state.explicit_settings && state.explicit_settings.length) {
    parts.push(el("p", { className: "muted", text: `${t("explicit_settings")}: ${state.explicit_settings.join(", ")}` }));
  }

  // comparison
  parts.push(el("h3", { text: t("sys_compare") }), table(
    [t("col_mode"), t("col_cloud"), t("col_background"), t("col_parallel"), t("col_local_models"), t("col_voice"), t("col_idle_ram")],
    state.comparison.map((r) => [r.label, r.cloud_ai, r.background_indexing, r.parallel_tasks, r.local_models,
      r.hands_free_voice ? t("voice_hands_free") : t("voice_ptt"), r.idle_ram || ""])));

  // privacy for non-private modes
  const privBox = el("div", { className: "row-wrap" });
  const base = {};
  for (const key of PRIVACY_KEYS) {
    const id = `priv-${key}`;
    const cb = el("input", { attrs: { type: "checkbox", id } });
    cb.checked = state.current === "private" ? true : Boolean(state.privacy[key]);
    base[key] = cb;
    privBox.append(el("label", { attrs: { for: id } }, cb, document.createTextNode(` ${t(`priv_${key}`)}`)));
  }
  parts.push(el("h3", { text: t("sys_privacy") }), el("p", { className: "muted", text: t("sys_privacy_hint") }), privBox,
    btn(t("save"), async () => {
      const body = Object.fromEntries(Object.entries(base).map(([k, cb]) => [k, cb.checked]));
      try { await api("PUT", "/api/modes/base-privacy", body); renderSystem(container); } catch (err) { alert(err.message); }
    }));

  // custom profiles
  const form = el("div", { className: "profile-form" });
  const name = el("input", { attrs: { id: "prof-name", maxlength: "32", placeholder: "uni" } });
  const label = el("input", { attrs: { id: "prof-label", maxlength: "40", placeholder: t("prof_label") } });
  const baseSel = el("select", { attrs: { id: "prof-base" } }, ...["eco", "light", "hybrid", "power", "private"].map((m) => {
    const o = el("option", { text: t(`mode_${m}`) }); o.value = m; return o;
  }));
  baseSel.value = "light";
  form.append(el("label", { attrs: { for: "prof-name" }, text: t("prof_name") }), name,
    el("label", { attrs: { for: "prof-label" }, text: t("prof_label") }), label,
    el("label", { attrs: { for: "prof-base" }, text: t("prof_base") }), baseSel);
  const inputs = {};
  for (const [key, kind] of EDITABLE) {
    const id = `prof-${key}`;
    let input;
    if (Array.isArray(kind)) {
      input = el("select", { attrs: { id } }, el("option", { text: "—" }), ...kind.map((v) => { const o = el("option", { text: v }); o.value = v; return o; }));
    } else if (kind === "bool") {
      input = el("select", { attrs: { id } }, el("option", { text: "—" }), ...["true", "false"].map((v) => { const o = el("option", { text: v }); o.value = v; return o; }));
    } else {
      input = el("input", { attrs: { id, type: "number", step: "any", placeholder: "—" } });
    }
    inputs[key] = [input, kind];
    form.append(el("label", { attrs: { for: id }, text: key }), input);
  }
  form.append(btn(t("save"), async () => {
    const overrides = {};
    for (const [key, [input, kind]] of Object.entries(inputs)) {
      if (input.value === "" || input.value === "—") continue;
      overrides[key] = kind === "number" ? Number(input.value) : kind === "bool" ? input.value === "true" : input.value;
    }
    try {
      await api("POST", "/api/modes/profiles", { name: name.value.trim(), label: label.value.trim() || null, base: baseSel.value, overrides });
      renderSystem(container);
    } catch (err) { alert(`${err.message}${err.detail ? `: ${err.detail}` : ""}`); }
  }, "btn btn-primary"));
  const customs = state.modes.filter((m) => m.custom);
  parts.push(el("h3", { text: t("sys_profiles") }),
    customs.length ? el("ul", {}, ...customs.map((m) => el("li", {}, document.createTextNode(`${m.label} (${m.base}) `),
      btn(t("delete"), async () => { try { await api("DELETE", `/api/modes/profiles/${encodeURIComponent(m.name)}`); renderSystem(container); } catch (err) { alert(err.message); } }, "btn btn-quiet"))))
      : el("p", { className: "muted", text: t("no_profiles") }),
    el("details", {}, el("summary", { text: t("new_profile") }), form));

  // resources
  const s = resources.sample || {};
  parts.push(el("h3", { text: t("sys_resources") }), table([t("col_item"), t("col_value")], [
    [t("res_level"), `${resources.level}${resources.reasons.length ? ` (${resources.reasons.join("; ")})` : ""}`],
    ["CPU", `${Math.round(s.cpu_percent ?? 0)}%`],
    ["RAM", `${Math.round(s.ram_used_percent ?? 0)}% (${s.ram_available_mb ?? "?"} MB ${t("free")})`],
    ["JARVIS", `${s.jarvis_rss_mb ?? "?"} MB (+${s.jarvis_children_rss_mb ?? 0} MB ${t("workers")})`],
    [t("battery"), s.battery_percent === null || s.battery_percent === undefined ? "—" : `${s.battery_percent}% ${s.charging ? "⚡" : ""}`],
    [t("res_tasks"), `${resources.tasks.running}/${resources.tasks.limit} (${t("waiting")}: ${resources.tasks.waiting})`],
    [t("res_background"), resources.background_paused ? t("paused") : t("running")],
  ]));

  // hardware
  const hwRows = [];
  for (const [section, info] of Object.entries(hardware)) {
    if (!info || typeof info !== "object" || !("status" in info)) continue;
    hwRows.push([section, info.status, summarize(section, info.value), info.source, info.reason || info.note || ""]);
  }
  parts.push(el("h3", { text: t("sys_hardware") }),
    table([t("col_item"), t("col_status"), t("col_value"), t("col_source"), t("col_note")], hwRows),
    btn(t("refresh"), async () => { await api("POST", "/api/system/hardware/refresh"); await reportClient(); renderSystem(container); }));

  // 0.6: desktop experience (tray, global hotkeys, quick window)
  try {
    const desk = await api("GET", "/api/desktop");
    const rows = [[t("desk_tray"), desk.tray.running ? t("desk_running") : t("desk_off"), desk.tray.reason || ""]];
    for (const b of desk.hotkeys.bindings) rows.push([`${b.combo} → ${t(`desk_action_${b.action}`)}`, t(`desk_hk_${b.status}`), b.reason || ""]);
    if (!desk.hotkeys.bindings.length) rows.push([t("desk_hotkeys"), t("desk_off"), desk.hotkeys.reason || ""]);
    const quick = el("a", { text: t("desk_open_quick"), attrs: { href: "/quick", target: "_blank", rel: "noopener" } });
    parts.push(el("h3", { text: t("desk_title") }), table([t("col_item"), t("col_status"), t("col_note")], rows),
      el("p", { className: "muted" }, quick, document.createTextNode(` · ${t("desk_note")}`)));
  } catch (_) { /* older server */ }
  container.replaceChildren(...parts);
}

function summarize(section, v) {
  if (v === null || v === undefined) return "—";
  if (section === "cpu") return `${v.model || "?"} · ${v.physical_cores}/${v.logical_cores} cores`;
  if (section === "memory") return `${Math.round(v.total_mb / 1024)} GB`;
  if (section === "gpus") return v.length ? v.map((g) => `${g.name}${g.dedicated_mb ? ` (${Math.round(g.dedicated_mb / 1024)} GB)` : ""}`).join(", ") : "—";
  if (section === "cuda") return v.usable ? "usable (tested)" : v.driver_present ? "driver only" : "—";
  if (section === "storage") return `${v.data_volume_free_gb} / ${v.data_volume_total_gb} GB free`;
  if (section === "power") return v.has_battery ? `${v.battery_percent}%${v.charging ? " ⚡" : ""}${v.power_scheme ? ` · ${v.power_scheme}` : ""}` : (v.power_scheme || "mains");
  if (section === "network") return `${v.interfaces_up} interface(s) up`;
  if (section === "displays") return Array.isArray(v) ? v.map((d) => `${d.width}×${d.height}${d.scale ? ` @${d.scale}x` : ""}`).join(", ") : "—";
  if (section === "audio") return `${v.inputs} in / ${v.outputs} out`;
  if (section === "os") return `${v.system} ${v.release}`;
  if (section === "backends") return Object.entries(v.packages || {}).filter(([, ok]) => ok).map(([k]) => k).join(", ") || "—";
  return JSON.stringify(v).slice(0, 80);
}
