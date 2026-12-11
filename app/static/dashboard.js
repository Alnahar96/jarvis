// 0.3 dashboard: emergency STOP, control indicator, live execution timeline, approval previews,
// files (folders, explorer, search, upload, document view, history), computer & screen, system, permissions.
// All untrusted text is inserted with textContent only.
import { api } from "./api.js";
import { language, t } from "./i18n.js";

const $ = (id) => document.getElementById(id);

export function el(tag, opts = {}, ...children) {
  const node = document.createElement(tag);
  if (opts.className) node.className = opts.className;
  if (opts.text !== undefined && opts.text !== null) node.textContent = String(opts.text);
  if (opts.dir) node.dir = opts.dir;
  for (const [k, v] of Object.entries(opts.attrs || {})) node.setAttribute(k, v);
  for (const child of children) if (child) node.append(child);
  return node;
}

function button(text, className = "btn", onClick = null, attrs = {}) {
  const b = el("button", { className, text, attrs: { type: "button", ...attrs } });
  if (onClick) b.addEventListener("click", onClick);
  return b;
}

function fmtBytes(n) {
  if (n === null || n === undefined) return "";
  const units = ["B", "KB", "MB", "GB"];
  let i = 0; let v = n;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i += 1; }
  return `${v.toFixed(i ? 1 : 0)} ${units[i]}`;
}

function time(iso) {
  try { return new Date(iso).toLocaleTimeString(language()); } catch (_) { return iso; }
}

function errorLine(err) { return el("p", { className: "error-text", text: `${err.message} (${err.code})` }); }

// ------------------------------------------------------------------ STOP and control indicator
export async function emergencyStop() {
  try {
    const res = await api("POST", "/api/stop");
    showControl({ stopped: true, cancelled: res.cancelled_runs });
  } catch (err) { alert(`${t("stop_failed")}: ${err.message}`); }
}

// 0.6: a modal dialog makes the rest of the page inert, including the STOP buttons. Every dialog therefore gets
// its own STOP strip that mirrors the banner (emergency stop always reachable, stop a running screen watch).
let lastControl = {};
export function ensureDialogStop(dlg) {
  if (dlg.querySelector(".dialog-stop")) return;
  const strip = el("div", { className: "dialog-stop", attrs: { role: "status" } },
    el("span", { className: "dialog-stop-text" }),
    button(t("watch_stop"), "btn dialog-watch-stop", async () => { await api("DELETE", "/api/screen/watch"); pollControl(); }),
    button(t("stop"), "btn btn-stop", emergencyStop));
  const head = dlg.querySelector(".dialog-head");
  if (head) head.after(strip); else dlg.prepend(strip);
  mirrorControl();
}

function mirrorControl() {
  for (const strip of document.querySelectorAll(".dialog-stop")) {
    const banner = $("control-banner");
    strip.querySelector(".dialog-stop-text").textContent = banner.hidden ? "" : $("control-text").textContent;
    strip.classList.toggle("active", !banner.hidden);
    strip.querySelector(".dialog-watch-stop").hidden = !(lastControl.watching && !lastControl.stopped);
  }
}

function showControl(info) {
  lastControl = info;
  const banner = $("control-banner");
  const text = $("control-text");
  const rearm = $("control-rearm");
  if (info.stopped) {
    text.textContent = t("stopped_banner", { n: info.cancelled ?? 0 });
    banner.dataset.kind = "stopped"; banner.hidden = false; rearm.hidden = false;
  } else if (info.capturing) {
    text.textContent = t("capturing_banner"); banner.dataset.kind = "capture"; banner.hidden = false; rearm.hidden = true;
  } else if (info.watching) {
    const w = info.watch || {};
    const mins = w.ends_at ? Math.max(0, Math.round((w.ends_at * 1000 - Date.now()) / 60000)) : 0;
    text.textContent = t("watching_banner", { until: t(`watch_until_${w.until}`), min: mins });
    banner.dataset.kind = "capture"; banner.hidden = false; rearm.hidden = true;
  } else if (info.controlling) {
    text.textContent = t("controlling_banner"); banner.dataset.kind = "control"; banner.hidden = false; rearm.hidden = true;
  } else {
    banner.hidden = true;
  }
  $("watch-stop").hidden = !(info.watching && !info.stopped);
  mirrorControl();
}

let controlTimer = null;
export async function pollControl() {
  try {
    const caps = await api("GET", "/api/capabilities");
    state.caps = caps;
    showControl({ stopped: caps.stop.latched, capturing: caps.vision.capturing, controlling: caps.desktop.active,
      watching: caps.vision.watching, watch: caps.vision.watch });
  } catch (_) { /* server down: the main banner handles it */ }
}

export function startControlPolling() {
  if (controlTimer) return;
  pollControl();
  controlTimer = setInterval(pollControl, 2500);
}

async function rearm() {
  await api("POST", "/api/stop/rearm");
  pollControl();
}

const state = { caps: null, runTimer: null, runId: null, sessionId: null, folders: [], cwd: null };

// ------------------------------------------------------------------ execution timeline
const STATE_ORDER = ["pending", "planning", "executing", "verifying", "awaiting_approval", "paused", "stopping", "completed", "failed", "cancelled"];

export function renderRun(run) {
  const box = $("timeline");
  if (!box) return;
  box.replaceChildren();
  if (!run) { box.append(el("p", { className: "muted", text: t("no_runs") })); return; }
  const head = el("div", { className: "run-head" });
  // 0.5: a finished run shows its checked outcome; the lifecycle state stays visible in the steps below
  const badge = run.outcome && ["completed", "failed", "cancelled"].includes(run.state)
    ? el("span", { className: `run-state outcome-${run.outcome.toLowerCase()}`, text: t(`outcome_${run.outcome}`) })
    : el("span", { className: `run-state state-${run.state}`, text: t(`state_${run.state}`) });
  head.append(badge,
    el("span", { className: "muted", dir: "auto", text: run.goal }));
  if (["planning", "executing", "verifying"].includes(run.state)) {
    head.append(button(t("pause_task"), "btn btn-quiet", async () => {
      await api("POST", `/api/runs/${run.id}/pause`); refreshRun(run.id);
    }));
  }
  const pendingNow = (run.approvals || []).some((a) => a.status === "pending");
  if (run.resumable && !pendingNow) {
    head.append(button(t("resume_task"), "btn btn-primary", () => resumeRun(run.id)));
  }
  if (!["completed", "failed", "cancelled"].includes(run.state)) {
    head.append(button(t("cancel_task"), "btn btn-quiet", async () => {
      await api("POST", `/api/runs/${run.id}/cancel`); refreshRun(run.id);
    }));
  }
  box.append(head);
  if (run.outcome) {  // 0.5: the checked objective-level outcome, separate from the lifecycle state
    const outcome = el("p", { className: `outcome outcome-${run.outcome.toLowerCase()}`,
      text: `${t("outcome_label")}: ${t(`outcome_${run.outcome}`)}` });
    box.append(outcome);
    const detail = run.outcome_detail || {};
    if (detail.unfinished && detail.unfinished.length) {
      const ul = el("ul", { className: "muted small" });
      for (const item of detail.unfinished.slice(0, 6)) ul.append(el("li", { dir: "auto", text: item }));
      box.append(ul);
    }
  }
  if (run.state === "stopping") {
    box.append(el("p", { className: "muted", text: t("stopping_hint") }));
  }
  if (run.state === "paused" && run.paused_reason) {
    box.append(el("p", { className: "muted", text: `${t("paused_because")}: ${t(`reason_${run.paused_reason}`)}` }));
  }
  const steps = el("ol", { className: "state-steps", attrs: { "aria-label": t("states") } });
  const reached = new Set(run.events.filter((e) => e.kind === "state").map((e) => e.state));
  for (const s of STATE_ORDER) {
    if (["failed", "cancelled", "awaiting_approval", "paused", "stopping"].includes(s) && !reached.has(s)) continue;
    steps.append(el("li", { className: reached.has(s) ? (s === run.state ? "current" : "done") : "", text: t(`state_${s}`) }));
  }
  box.append(steps);
  if (run.plan && run.plan.steps) {
    const plan = el("div", { className: "plan" });
    plan.append(el("h3", { text: t("plan") }));
    for (const step of run.plan.steps) {
      const line = el("p", { dir: "auto", text: `${step.n}. ${step.agent} — ${step.task}` });
      plan.append(line);
      if (step.needs_approval && step.needs_approval.length) {
        plan.append(el("p", { className: "muted small", text: `${t("needs_approval")}: ${step.needs_approval.slice(0, 8).join(", ")}` }));
      }
    }
    box.append(plan);
  }
  const modelPlan = run.plan && run.plan.model_plan;
  if (modelPlan && modelPlan.steps) {
    const plan = el("div", { className: "plan" });
    plan.append(el("h3", { text: `${t("task_plan")}${modelPlan.version > 1 ? ` (v${modelPlan.version})` : ""}` }));
    const ol = el("ol", { className: "model-plan" });
    for (const step of modelPlan.steps) {
      ol.append(el("li", { className: `step-${step.status}`, dir: "auto", text: `${step.title} · ${t(`step_${step.status}`)}` }));
    }
    plan.append(ol);
    if (modelPlan.reason) plan.append(el("p", { className: "muted small", dir: "auto", text: modelPlan.reason }));
    box.append(plan);
  }
  if (run.report) box.append(renderReport(run.report));
  const list = el("ol", { className: "timeline-list" });
  for (const ev of run.events) {
    if (ev.kind === "state" || ev.kind === "plan") continue;
    let detail = "";
    try { const d = ev.detail ? JSON.parse(ev.detail) : null; if (d && d.error) detail = d.error; else if (d && d.verified !== undefined) detail = `verified: ${d.verified}`; } catch (_) { detail = ""; }
    const li = el("li", { className: `ev ev-${ev.kind}` });
    li.append(el("span", { className: "muted small", dir: "ltr", text: time(ev.ts) }),
      el("span", { className: `tag tag-${ev.status || "info"}`, text: ev.status || ev.kind }),
      el("span", { dir: "auto", text: ` ${t(`ev_${ev.kind}`)}${ev.agent ? ` · ${ev.agent}` : ""}${ev.tool ? ` · ${ev.tool}` : ""}${detail ? ` · ${detail}` : ""}` }));
    list.append(li);
  }
  box.append(list);
  const pending = (run.approvals || []).filter((a) => a.status === "pending");
  if (pending.length > 1) {
    const row = el("div", { className: "actions" });
    row.append(el("span", { className: "muted", text: t("pending_n", { n: pending.length }) }),
      button(t("approve_all_task"), "btn btn-danger", () => decideAll(run.id, "approve")),
      button(t("reject_all_task"), "btn", () => decideAll(run.id, "reject")));
    box.append(row);
  }
}

function renderReport(report) {
  const card = el("div", { className: "report-card" });
  card.append(el("h3", { text: t("report") }));
  const a = report.actions || {};
  card.append(el("p", { text: t("report_counts", { ok: a.ok || 0, verified: a.verified || 0, failed: a.failed || 0 }) }));
  if (report.artifacts && report.artifacts.length) {
    const ul = el("ul", { className: "artifacts" });
    for (const path of report.artifacts) {
      const link = el("a", { text: path, dir: "auto", attrs: { href: `/api/files/download?path=${encodeURIComponent(path)}`, download: "" } });
      ul.append(el("li", {}, link));
    }
    card.append(el("p", { className: "muted small", text: t("report_files") }), ul);
  }
  if (report.limitations && report.limitations.length) {
    card.append(el("p", { className: "muted small", text: `${t("report_open")}: ${report.limitations.join(", ")}` }));
  }
  const meta = [`${t("resumes")}: ${report.resumes || 0}`, `${t("model_calls")}: ${report.provider_calls || 0}`];
  if (report.tokens) meta.push(`${t("tokens")}: ${report.tokens}`);
  card.append(el("p", { className: "muted small", text: meta.join(" · ") }));
  return card;
}

async function resumeRun(runId) {
  try {
    const res = await api("POST", `/api/runs/${runId}/resume`, { session_id: state.sessionId });
    document.dispatchEvent(new CustomEvent("jarvis:continued", { detail: res }));
  } catch (err) {
    document.dispatchEvent(new CustomEvent("jarvis:continued", { detail: { error: err.message } }));
  }
  refreshRun(runId);
}

async function decideAll(runId, decision) {
  const res = await api("POST", `/api/runs/${runId}/decide-all`, { session_id: state.sessionId, decision });
  document.dispatchEvent(new CustomEvent("jarvis:batch-decided", { detail: res }));
  refreshRun(runId);
}

export async function refreshRun(runId) {
  if (!runId) return;
  try { renderRun(await api("GET", `/api/runs/${runId}`)); } catch (_) { /* gone */ }
}

export function watchActiveRun(sessionId) {
  state.sessionId = sessionId;
  stopWatching();
  if (!sessionId) return;
  state.runTimer = setInterval(async () => {
    try {
      const data = await api("GET", `/api/runs/active?session_id=${encodeURIComponent(sessionId)}`);
      if (data.run) renderRun(data.run);
    } catch (_) { stopWatching(); }
  }, 700);
}

export function stopWatching() { if (state.runTimer) clearInterval(state.runTimer); state.runTimer = null; }
export function setSessionForRuns(sessionId) { state.sessionId = sessionId; }

// ------------------------------------------------------------------ approval previews
export function renderPreview(preview) {
  if (!preview) return null;
  const box = el("div", { className: "preview" });
  if (preview.operations) {
    box.append(el("p", { className: "muted", text: t("planned_ops", { n: preview.count ?? preview.operations.length }) }));
    const list = el("ol", { className: "ops" });
    for (const op of preview.operations.slice(0, 60)) {
      list.append(el("li", { dir: "ltr", text: `${op.op}  ${op.src || ""}${op.dst ? `  →  ${op.dst}` : ""}${op.note ? `  (${op.note})` : ""}` }));
    }
    box.append(list);
  }
  if (preview.diff) {
    box.append(el("p", { className: "muted", text: `${preview.path || ""} · ${preview.description || ""}` }));
    const pre = el("pre", { className: "diff", dir: "ltr" });
    for (const line of preview.diff.split("\n").slice(0, 300)) {
      pre.append(el("span", { className: line.startsWith("+") ? "add" : line.startsWith("-") ? "del" : "", text: `${line}\n` }));
    }
    box.append(pre);
  }
  if (preview.command) {
    box.append(el("p", { className: "muted", text: t("sandbox_command") }));
    box.append(el("pre", { className: "diff", dir: "ltr", text: preview.command.join(" ") }));
    box.append(el("p", { className: "muted small", dir: "ltr", text: `${preview.working_directory} · network: ${preview.isolation.network} · limits: ${preview.limits.timeout_s}s / ${preview.limits.memory_mb} MB` }));
  }
  return box;
}

// ------------------------------------------------------------------ files workspace
export async function renderFiles(container) {
  container.replaceChildren(el("p", { className: "muted", text: "…" }));
  let data;
  try { data = await api("GET", "/api/folders"); } catch (err) { container.replaceChildren(errorLine(err)); return; }
  state.folders = data.folders;
  container.replaceChildren();
  const grid = el("div", { className: "files-grid" });
  const left = el("div", { className: "files-left" });
  const right = el("div", { className: "files-right" });
  grid.append(left, right);
  container.append(grid);

  // Authorized folders
  left.append(el("h3", { text: t("authorized_folders") }));
  const flist = el("ul", { className: "item-list" });
  for (const f of data.folders) {
    const li = el("li", { className: "folder-item" });
    const open = button(f.label, "linklike", () => browse(right, f.label));
    li.append(open, el("span", { className: `tag tag-${f.access === "readwrite" ? "ok" : "info"}`, text: f.access === "readwrite" ? t("read_write") : t("read_only") }));
    if (f.external_ai) li.append(el("span", { className: "tag tag-warn", text: t("cloud_ai_allowed") }));
    if (f.managed) li.append(el("span", { className: "tag", text: t("managed") }));
    li.append(el("div", { className: "muted small", dir: "ltr", text: f.path }));
    if (!f.managed) {
      const ext = el("input", { attrs: { type: "checkbox", "aria-label": t("cloud_ai_allowed") } });
      ext.checked = f.external_ai;
      ext.addEventListener("change", async () => {
        if (ext.checked && !confirm(t("cloud_ai_warning"))) { ext.checked = false; return; }
        await api("PATCH", `/api/folders/${f.id}`, { external_ai: ext.checked });
      });
      const lab = el("label", { className: "small" }, ext, document.createTextNode(` ${t("cloud_ai_allowed")}`));
      const watch = el("input", { attrs: { type: "checkbox", "aria-label": t("watch_folder") } });
      watch.checked = !!f.watch;
      watch.addEventListener("change", async () => { await api("PATCH", `/api/folders/${f.id}`, { watch: watch.checked }); });
      const wlab = el("label", { className: "small", attrs: { title: t("watch_hint") } }, watch, document.createTextNode(` ${t("watch_folder")}`));
      if (f.last_scan_at) wlab.append(el("span", { className: "muted small", dir: "ltr", text: ` · ${time(f.last_scan_at)}` }));
      const trusted = el("input", { attrs: { type: "checkbox", "aria-label": t("trusted_code") } });
      trusted.checked = !!f.trusted_code;
      trusted.addEventListener("change", async () => {
        if (trusted.checked && !confirm(t("trusted_code_warning"))) { trusted.checked = false; return; }
        await api("PATCH", `/api/folders/${f.id}`, { trusted_code: trusted.checked });
      });
      const tlab = el("label", { className: "small" }, trusted, document.createTextNode(` ${t("trusted_code")}`));
      li.append(lab, wlab, tlab, button(t("reindex"), "btn btn-quiet", async (e) => {
        e.target.disabled = true;
        const r = await api("POST", `/api/folders/${f.id}/index`);
        e.target.disabled = false;
        li.append(el("div", { className: "muted small", text: t("index_report", r) }));
      }), button(t("revoke"), "btn btn-quiet", async () => {
        if (!confirm(t("revoke_confirm", { label: f.label }))) return;
        await api("DELETE", `/api/folders/${f.id}`); renderFiles(container);
      }));
    }
    flist.append(li);
  }
  left.append(flist, el("p", { className: "muted small", text: t("index_stats", { docs: Object.values(data.index.documents).reduce((a, b) => a + b, 0), chunks: data.index.chunks }) }));

  // Add folder
  const form = el("form", { className: "add-folder" });
  const path = el("input", { attrs: { type: "text", required: "", placeholder: t("folder_path_placeholder"), "aria-label": t("folder_path"), dir: "ltr" } });
  const access = el("select", { attrs: { "aria-label": t("access") } },
    el("option", { text: t("read_only"), attrs: { value: "read" } }), el("option", { text: t("read_write"), attrs: { value: "readwrite" } }));
  const extAi = el("input", { attrs: { type: "checkbox" } });
  const msg = el("p", { className: "muted small" });
  form.append(el("h3", { text: t("add_folder") }), path, access,
    el("label", { className: "small" }, extAi, document.createTextNode(` ${t("cloud_ai_allowed")}`)),
    button(t("authorize"), "btn btn-primary", null, { type: "submit" }), msg);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (extAi.checked && !confirm(t("cloud_ai_warning"))) return;
    try {
      await api("POST", "/api/folders", { path: path.value.trim(), access: access.value, external_ai: extAi.checked });
      renderFiles(container);
    } catch (err) { msg.textContent = `${t("error")}: ${err.code}`; }
  });
  left.append(form);

  // Upload
  const up = el("input", { attrs: { type: "file", accept: ".pdf,.docx,.xlsx,.pptx,.txt,.md,.csv,.json,.xml,.yaml,.yml,.html,.py,.java,.js,.ts,.sql,.png,.jpg,.jpeg", "aria-label": t("upload") } });
  const upMsg = el("p", { className: "muted small" });
  up.addEventListener("change", async () => {
    const file = up.files && up.files[0];
    if (!file) return;
    upMsg.textContent = t("uploading");
    try {
      const res = await api("POST", `/api/files/upload?name=${encodeURIComponent(file.name)}`, undefined,
        { raw: await file.arrayBuffer(), contentType: "application/octet-stream" });
      upMsg.textContent = t("uploaded", { path: res.document.path });
      showDocument(right, res.document.path);
    } catch (err) { upMsg.textContent = `${t("error")}: ${err.code}`; }
  });
  left.append(el("h3", { text: t("upload") }), up, el("p", { className: "muted small", text: t("upload_note") }), upMsg);

  // Search
  const sform = el("form", { className: "file-search" });
  const q = el("input", { attrs: { type: "search", placeholder: t("search_files_placeholder"), "aria-label": t("search_files"), dir: "auto" } });
  const mode = el("select", { attrs: { "aria-label": t("search_mode") } },
    ...["auto", "name", "content", "semantic"].map((m) => el("option", { text: t(`mode_${m}`), attrs: { value: m } })));
  sform.append(q, mode, button(t("search"), "btn", null, { type: "submit" }));
  sform.addEventListener("submit", async (e) => {
    e.preventDefault();
    right.replaceChildren(el("p", { className: "muted", text: "…" }));
    try {
      const res = await api("GET", `/api/files/search?q=${encodeURIComponent(q.value)}&mode=${mode.value}`);
      right.replaceChildren(el("h3", { text: t("results_n", { n: res.results.length }) }));
      const list = el("ul", { className: "item-list" });
      for (const hit of res.results) {
        const li = el("li");
        li.append(button(hit.path, "linklike", () => showDocument(right, hit.path)),
          el("span", { className: "muted small", text: ` ${hit.match.join("+")} · ${hit.score}${hit.page ? ` · p.${hit.page}` : ""}` }));
        if (hit.snippet) li.append(el("div", { className: "snippet", dir: "auto", text: hit.snippet }));
        list.append(li);
      }
      right.append(list);
    } catch (err) { right.replaceChildren(errorLine(err)); }
  });
  right.append(el("p", { className: "muted", text: t("files_intro") }));
  container.prepend(sform);
  container.append(el("h3", { text: t("file_history") }), await historyList());
}

async function browse(target, path) {
  target.replaceChildren(el("p", { className: "muted", text: "…" }));
  try {
    const data = await api("GET", `/api/files/list?path=${encodeURIComponent(path)}`);
    target.replaceChildren();
    const crumbs = el("div", { className: "crumbs", dir: "ltr" });
    const parts = data.path.split("/");
    parts.forEach((p, i) => {
      crumbs.append(button(p, "linklike", () => browse(target, parts.slice(0, i + 1).join("/"))));
      if (i < parts.length - 1) crumbs.append(document.createTextNode(" / "));
    });
    target.append(crumbs);
    const list = el("ul", { className: "item-list explorer" });
    for (const e of data.entries) {
      const li = el("li");
      li.append(el("span", { className: "icon", attrs: { "aria-hidden": "true" }, text: e.type === "dir" ? "📁" : "📄" }),
        button(e.name, "linklike", () => (e.type === "dir" ? browse(target, e.path) : showDocument(target, e.path))),
        el("span", { className: "muted small", text: e.type === "dir" ? "" : ` ${fmtBytes(e.size)}${e.kind ? ` · ${e.kind}` : ""}` }));
      list.append(li);
    }
    if (!data.entries.length) list.append(el("li", { className: "muted", text: t("empty_folder") }));
    target.append(list);
  } catch (err) { target.replaceChildren(errorLine(err)); }
}

async function showDocument(target, path) {
  target.replaceChildren(el("p", { className: "muted", text: "…" }));
  try {
    const data = await api("GET", `/api/files/document?path=${encodeURIComponent(path)}`);
    const d = data.document;
    target.replaceChildren(el("h3", { dir: "auto", text: d.title || d.name }));
    target.append(el("p", { className: "muted small", dir: "ltr", text: `${d.path} · ${d.kind} · ${fmtBytes(d.size)} · ${d.pages || 0} ${d.unit}(s)${d.ocr_used ? " · OCR" : ""}${d.language ? ` · ${d.language}` : ""}` }));
    if (d.status === "error") target.append(el("p", { className: "error-text", text: `${t("unreadable")}: ${d.error}` }));
    if (data.injection_signals.length) {
      target.append(el("p", { className: "warn-box", text: `${t("injection_found")}: ${data.injection_signals.join(" · ")}` }));
    }
    if (d.warnings.length) target.append(el("p", { className: "muted small", text: `${t("warnings")}: ${d.warnings.join(", ")}` }));
    if (data.key_terms.length) target.append(el("p", { dir: "auto", text: `${t("key_terms")}: ${data.key_terms.join(", ")}` }));
    if (data.summary.length) {
      target.append(el("h4", { text: t("local_summary") }));
      const ul = el("ul", { className: "summary" });
      for (const s of data.summary) ul.append(el("li", { dir: "auto", text: `${s.text}${s.page ? `  [${d.unit} ${s.page}]` : ""}` }));
      target.append(ul);
    }
    if (d.outline.length) {
      target.append(el("h4", { text: t("outline") }));
      const ol = el("ul", { className: "outline" });
      for (const o of d.outline.slice(0, 30)) ol.append(el("li", { dir: "auto", text: `${"  ".repeat(Math.max(0, (o.level || 1) - 1))}${o.title}${o.page ? ` · ${o.page}` : o.line ? ` · L${o.line}` : ""}` }));
      target.append(ol);
    }
    target.append(el("p", { className: "muted small", text: d.external_ai ? t("doc_cloud_yes") : t("doc_cloud_no") }));
  } catch (err) { target.replaceChildren(errorLine(err)); }
}

async function historyList() {
  const box = el("div");
  try {
    const data = await api("GET", "/api/files/history");
    const list = el("ul", { className: "item-list compact" });
    const seen = new Set();
    for (const op of data.operations.slice(0, 40)) {
      const li = el("li", { dir: "ltr" });
      li.append(el("span", { className: `tag tag-${op.status === "done" ? "ok" : op.status === "undone" ? "info" : "error"}`, text: op.status }),
        document.createTextNode(` ${op.op} ${op.src || ""}${op.dst ? ` → ${op.dst}` : ""} `), el("span", { className: "muted small", text: time(op.at) }));
      if (op.undoable && !seen.has(op.batch_id)) {
        seen.add(op.batch_id);
        li.append(button(t("undo"), "btn btn-quiet", async (e) => {
          e.target.disabled = true;
          try { const r = await api("POST", "/api/files/undo", { batch_id: op.batch_id }); e.target.replaceWith(el("span", { className: "muted small", text: r.verified ? t("undone") : t("undo_partial") })); }
          catch (err) { e.target.replaceWith(el("span", { className: "error-text", text: err.code })); }
        }));
      }
      list.append(li);
    }
    if (!data.operations.length) list.append(el("li", { className: "muted", text: t("no_file_ops") }));
    box.append(list);
  } catch (err) { box.append(errorLine(err)); }
  return box;
}

// ------------------------------------------------------------------ computer, screen, system
export async function renderControl(container) {
  container.replaceChildren(el("p", { className: "muted", text: "…" }));
  let comp; let screen; let sys;
  try {
    [comp, screen, sys] = await Promise.all([api("GET", "/api/computer"), api("GET", "/api/screen"), api("GET", "/api/system")]);
  } catch (err) { container.replaceChildren(errorLine(err)); return; }
  container.replaceChildren();
  const grid = el("div", { className: "control-grid" });

  // System resources
  const sysBox = el("section", { className: "card" }, el("h3", { text: t("system_resources") }));
  sysBox.append(meter(t("cpu"), sys.cpu_percent), meter(t("ram"), sys.memory.used_percent, `${sys.memory.available_gb} GB ${t("free_lc")}`));
  for (const d of sys.disks.slice(0, 3)) sysBox.append(meter(`${t("disk")} ${d.mount}`, d.used_percent, `${d.total_gb} GB`));
  if (sys.battery) sysBox.append(meter(t("battery"), sys.battery.percent, sys.battery.plugged_in ? t("plugged") : ""));
  const procs = el("ul", { className: "item-list compact" });
  for (const p of sys.top_processes.slice(0, 6)) procs.append(el("li", { dir: "ltr", text: `${p.name} · ${p.memory_mb} MB` }));
  sysBox.append(el("h4", { text: t("top_processes") }), procs, el("p", { className: "muted small", text: `JARVIS: ${sys.jarvis_memory_mb} MB` }));

  // Computer control
  const ccBox = el("section", { className: "card" }, el("h3", { text: t("computer_control") }));
  const st = comp.status;
  ccBox.append(el("p", { className: st.available ? "" : "muted", text: st.available ? `${t("backend")}: ${st.backend} · UIA: ${st.ui_automation ? "✓" : "–"} · ${t("max_actions")}: ${st.max_actions_per_task}` : `${t("unavailable")}: ${st.reason}` }));
  ccBox.append(el("h4", { text: t("app_allowlist") }));
  const apps = el("ul", { className: "item-list compact" });
  for (const app of comp.apps) {
    const cb = el("input", { attrs: { type: "checkbox", "aria-label": app.name } });
    cb.checked = app.enabled;
    cb.addEventListener("change", () => api("PATCH", "/api/computer/apps", { id: app.id, enabled: cb.checked }));
    apps.append(el("li", {}, el("label", {}, cb, document.createTextNode(` ${app.name} `)), el("span", { className: "muted small", text: app.installed ? "" : t("not_installed") })));
  }
  ccBox.append(apps);
  if (comp.windows) {
    ccBox.append(el("h4", { text: t("open_windows") }));
    const wl = el("ul", { className: "item-list compact" });
    for (const w of comp.windows.slice(0, 12)) wl.append(el("li", { dir: "auto", text: `${w.foreground ? "▶ " : ""}${w.title} · ${w.process}${w.responding === false ? ` · ${t("not_responding")}` : ""}` }));
    ccBox.append(wl);
  }
  if (comp.history.length) {
    ccBox.append(el("h4", { text: t("action_history") }));
    const hl = el("ul", { className: "item-list compact" });
    for (const h of comp.history.slice(0, 10)) hl.append(el("li", { dir: "auto", text: `${h.action} · ${h.target} · ${h.status}${h.verified === true ? " ✓" : h.verified === false ? " ✗" : ""}` }));
    ccBox.append(hl);
  }

  // Screen
  const scBox = el("section", { className: "card" }, el("h3", { text: t("screen") }));
  const vs = screen.status;
  scBox.append(el("p", { className: "muted small", text: `${t("ocr")}: ${vs.ocr ? "✓" : "–"} · ${t("kept_for")}: ${vs.retention_hours} h · ${t("no_continuous")}` }));
  const preview = el("div", { className: "screen-preview" });
  const monitors = await api("GET", "/api/screen/monitors").then((r) => r.monitors).catch(() => []);
  const targetSel = el("select", { attrs: { "aria-label": t("capture_target") } });
  targetSel.append(el("option", { text: t("whole_screen"), attrs: { value: "screen" } }));
  for (const m of monitors) {
    targetSel.append(el("option", { text: `${t("monitor")} ${m.index + 1}${m.primary ? ` (${t("primary")})` : ""} · ${m.width}×${m.height}`, attrs: { value: `monitor:${m.index}` } }));
  }
  targetSel.append(el("option", { text: t("active_window"), attrs: { value: "active_window" } }));
  const targetBody = () => {
    const [target, index] = targetSel.value.split(":");
    return target === "monitor" ? { target, monitor: Number(index) } : { target };
  };
  const capture = button(t("capture_now"), "btn", async () => {
    capture.disabled = true;
    try {
      const shot = await api("POST", "/api/screen/capture", targetBody());
      showShot(preview, shot.shot_id, shot);
    } catch (err) { preview.replaceChildren(errorLine(err)); }
    capture.disabled = false;
  });
  capture.disabled = !vs.available;
  scBox.append(el("div", { className: "actions" }, targetSel, capture), el("p", { className: "muted small", text: t("capture_note") }), preview);
  const shots = el("ul", { className: "item-list compact" });
  const list = screen.shots.slice(0, 8);
  list.forEach((s, i) => {
    const li = el("li", { dir: "auto" });
    li.append(button(`${time(s.created_at)} · ${s.window_title || s.target}`, "linklike", () => showShot(preview, s.id, null)),
      el("span", { className: "muted small", text: ` · ${t("redactions")}: ${s.redactions}${s.sent_external ? ` · ${t("sent_cloud")}` : ""}` }));
    if (list[i + 1]) {
      li.append(button(t("compare_previous"), "btn btn-quiet", async () => {
        try { showDiff(preview, await api("POST", "/api/screen/compare", { before: list[i + 1].id, after: s.id })); } catch (err) { preview.replaceChildren(errorLine(err)); }
      }));
    }
    li.append(button(t("delete"), "btn btn-quiet", async () => { await api("DELETE", `/api/screen/${s.id}`); renderControl(container); }));
    shots.append(li);
  });
  scBox.append(shots, renderWatch(targetBody), await renderScreenPrivacy());
  grid.append(sysBox, ccBox, scBox);
  container.append(grid);
}

function showDiff(target, diff) {
  const lines = [diff.changed ? t("diff_changed", { p: diff.changed_percent }) : t("diff_same")];
  if (diff.regions.length) lines.push(`${t("diff_regions")}: ${diff.regions.slice(0, 3).map((r) => `${r[2]}×${r[3]} @ ${r[0]},${r[1]}`).join(" · ")}`);
  for (const line of diff.text_added.slice(0, 6)) lines.push(`+ ${line}`);
  for (const line of diff.text_removed.slice(0, 6)) lines.push(`− ${line}`);
  for (const e of diff.new_errors) lines.push(`⚠ ${e.type}: ${e.text}`);
  target.replaceChildren(el("pre", { className: "ocr", dir: "auto", text: lines.join("\n") }));
}

function renderWatch(targetBody) {
  const box = el("div", { className: "watch-box" }, el("h4", { text: t("watch_title") }));
  const until = el("select", { attrs: { "aria-label": t("watch_until") } });
  for (const u of ["change", "error", "text"]) until.append(el("option", { text: t(`watch_until_${u}`), attrs: { value: u } }));
  const textIn = el("input", { attrs: { type: "text", dir: "auto", placeholder: t("watch_text_ph"), maxlength: "200" } });
  const minutes = el("input", { attrs: { type: "number", min: "1", max: "30", value: "5", "aria-label": t("watch_minutes") } });
  const out = el("p", { className: "muted small", attrs: { role: "status" } });
  const start = button(t("watch_start"), "btn", async () => {
    try {
      await api("POST", "/api/screen/watch", { ...targetBody(), until: until.value, text: textIn.value || null,
        duration_s: Number(minutes.value) * 60 });
      out.textContent = t("watch_running"); pollControl();
    } catch (err) { out.textContent = `${err.message}`; }
  });
  api("GET", "/api/screen/watch").then((w) => {
    if (w.watching) out.textContent = t("watch_running");
    else if (w.result) out.textContent = `${t("watch_last")}: ${t(`watch_result_${w.result.reason}`) !== `watch_result_${w.result.reason}` ? t(`watch_result_${w.result.reason}`) : w.result.reason}`;
  }).catch(() => {});
  box.append(el("div", { className: "actions" }, until, textIn, el("label", { className: "muted small" }, minutes, ` ${t("minutes")}`), start), out,
    el("p", { className: "muted small", text: t("watch_note") }));
  return box;
}

async function renderScreenPrivacy() {
  const box = el("div", { className: "watch-box" }, el("h4", { text: t("screen_privacy") }));
  let cfg;
  try { cfg = await api("GET", "/api/screen/privacy"); } catch (err) { box.append(errorLine(err)); return box; }
  box.append(el("p", { className: "muted small", dir: "ltr", text: `${t("always_excluded")}: ${cfg.protected_apps.join(", ")}` }));
  const apps = el("input", { attrs: { type: "text", dir: "ltr", placeholder: "olk.exe, teams.exe", "aria-label": t("excluded_apps") } });
  apps.value = cfg.excluded_apps.join(", ");
  const regions = el("ul", { className: "item-list compact" });
  const current = cfg.sensitive_regions.slice();
  const draw = () => {
    regions.replaceChildren();
    current.forEach((r, i) => regions.append(el("li", { dir: "auto" }, el("span", { text: `${r.label || t("region")} · ${r.w}×${r.h} @ ${r.x},${r.y} ` }),
      button(t("delete"), "btn btn-quiet", () => { current.splice(i, 1); draw(); }))));
  };
  draw();
  const nums = ["x", "y", "w", "h"].map((k) => el("input", { attrs: { type: "number", placeholder: k, "aria-label": k, step: "1", class: "num" } }));
  const label = el("input", { attrs: { type: "text", placeholder: t("region_label"), maxlength: "60" } });
  const add = button(t("add_region"), "btn btn-quiet", () => {
    const [x, y, w, h] = nums.map((n) => Number(n.value));
    if (!(w > 0 && h > 0)) return;
    current.push({ x, y, w, h, label: label.value }); nums.forEach((n) => { n.value = ""; }); label.value = ""; draw();
  });
  const out = el("p", { className: "muted small", attrs: { role: "status" } });
  const save = button(t("save"), "btn btn-primary", async () => {
    try {
      await api("PUT", "/api/screen/privacy", { excluded_apps: apps.value.split(",").map((a) => a.trim()).filter(Boolean), sensitive_regions: current });
      out.textContent = t("saved");
    } catch (err) { out.textContent = err.message; }
  });
  box.append(el("label", { className: "muted small", text: t("excluded_apps") }), apps,
    el("p", { className: "muted small", text: t("sensitive_regions_note") }), regions,
    el("div", { className: "actions" }, ...nums, label, add), el("div", { className: "actions" }, save), out,
    el("p", { className: "muted small", text: t("retention_note", { h: cfg.retention_hours }) }));
  return box;
}

function meter(label, percent, extra = "") {
  const wrap = el("div", { className: "meter" });
  const bar = el("div", { className: "meter-bar", attrs: { role: "meter", "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": String(percent), "aria-label": label } });
  const fill = el("div", { className: `meter-fill ${percent > 85 ? "hot" : ""}` });
  fill.style.width = `${Math.max(0, Math.min(100, percent))}%`;
  bar.append(fill);
  wrap.append(el("div", { className: "meter-label" }, el("span", { text: label }), el("span", { className: "muted", dir: "ltr", text: `${percent}% ${extra}` })), bar);
  return wrap;
}

function showShot(target, id, shot) {
  target.replaceChildren(el("img", { className: "shot", attrs: { src: `/api/screen/${id}.png`, alt: t("screenshot_alt") } }));
  if (shot) {
    target.append(el("p", { className: "muted small", text: `${shot.width}×${shot.height} · ${t("redactions")}: ${shot.redactions}${shot.excluded_apps_hidden ? ` · ${t("apps_hidden", { n: shot.excluded_apps_hidden })}` : ""}${shot.exclusion_check === "unavailable" ? ` · ${t("exclusion_unchecked")}` : ""}` }));
    const sum = shot.summary;
    if (sum && sum.attention) {
      const items = [...sum.errors.map((e) => `⚠ ${e.text || e.type}`), ...sum.dialogs.map((d) => `🗔 ${d.title}${d.text ? `: ${d.text}` : ""}`)];
      target.append(el("ul", { className: "item-list compact attention" }, ...items.slice(0, 6).map((x) => el("li", { dir: "auto", text: x }))));
    }
    if (shot.text) target.append(el("pre", { className: "ocr", dir: "auto", text: shot.text.slice(0, 1500) }));
  }
}

// ------------------------------------------------------------------ permissions
export async function renderPermissions(container) {
  container.replaceChildren(el("p", { className: "muted", text: "…" }));
  let data; let stop;
  try { [data, stop] = await Promise.all([api("GET", `/api/permissions?lang=${language()}`), api("GET", "/api/stop")]); }
  catch (err) { container.replaceChildren(errorLine(err)); return; }
  container.replaceChildren(el("p", { className: "muted", text: t("permissions_intro") }));
  const table = el("table", { className: "scopes" });
  table.append(el("thead", {}, el("tr", {}, el("th", { text: t("capability") }), el("th", { text: t("mode") }))));
  const body = el("tbody");
  for (const s of data.scopes) {
    const sel = el("select", { attrs: { "aria-label": s.scope } }, ...s.modes.map((m) => el("option", { text: t(`scope_${m}`), attrs: { value: m } })));
    sel.value = s.mode;
    sel.addEventListener("change", async () => {
      try { await api("PATCH", "/api/permissions", { scope: s.scope, mode: sel.value }); sel.dataset.saved = "1"; }
      catch (err) { alert(err.code); sel.value = s.mode; }
    });
    body.append(el("tr", {}, el("td", {}, el("strong", { dir: "ltr", text: s.scope }), el("div", { className: "muted small", text: s.description })), el("td", {}, sel)));
  }
  table.append(body);
  container.append(table);
  // 0.4: per-tool overrides (can only tighten: always ask, or off)
  const details = el("details", { className: "tool-perms" });
  details.append(el("summary", { text: t("tool_permissions") }), el("p", { className: "muted small", text: t("tool_permissions_intro") }));
  const ttable = el("table", { className: "scopes" });
  ttable.append(el("thead", {}, el("tr", {}, el("th", { text: t("tool") }), el("th", { text: t("default_rule") }), el("th", { text: t("override") }))));
  const tbody = el("tbody");
  for (const tool of data.tools || []) {
    const sel = el("select", { attrs: { "aria-label": tool.tool } },
      ...["inherit", "ask", "off"].map((m) => el("option", { text: t(`tool_mode_${m}`), attrs: { value: m } })));
    sel.value = tool.override;
    sel.addEventListener("change", async () => {
      try { await api("PATCH", "/api/permissions/tools", { tool: tool.tool, mode: sel.value }); }
      catch (err) { alert(err.code); sel.value = tool.override; }
    });
    tbody.append(el("tr", {}, el("td", { dir: "ltr", text: tool.tool }),
      el("td", { className: "muted small", dir: "ltr", text: `${tool.permission}${tool.scopes.length ? ` · ${tool.scopes.join(", ")}` : ""}` }),
      el("td", {}, sel)));
  }
  ttable.append(tbody);
  details.append(ttable);
  container.append(details);
  const st = el("p", { className: stop.latched ? "error-text" : "muted", text: stop.latched ? t("stop_latched") : t("stop_ready") });
  container.append(el("h3", { text: t("emergency_stop") }), st);
  if (stop.latched) container.append(button(t("rearm"), "btn", async () => { await rearm(); renderPermissions(container); }));
  container.append(el("h3", { text: t("action_history") }), await actionHistory());
}

async function actionHistory() {
  const box = el("div");
  try {
    const data = await api("GET", "/api/actions?limit=40");
    const list = el("ul", { className: "item-list compact" });
    for (const a of data.actions) {
      list.append(el("li", { dir: "ltr" }, el("span", { className: `tag tag-${a.status}`, text: a.status }),
        document.createTextNode(` ${a.event_type}${a.tool ? ` · ${a.tool}` : ""}${a.agent ? ` · ${a.agent}` : ""}${a.error_code ? ` · ${a.error_code}` : ""} `),
        el("span", { className: "muted small", text: time(a.timestamp) })));
    }
    box.append(list);
  } catch (err) { box.append(errorLine(err)); }
  return box;
}

export function initDashboard() {
  $("stop-all").addEventListener("click", emergencyStop);
  $("control-stop").addEventListener("click", emergencyStop);
  $("control-rearm").addEventListener("click", rearm);
  $("watch-stop").addEventListener("click", async () => { await api("DELETE", "/api/screen/watch"); pollControl(); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Pause" || (e.ctrlKey && e.altKey && e.key.toLowerCase() === "s")) { e.preventDefault(); emergencyStop(); }
  });
  startControlPolling();
}
