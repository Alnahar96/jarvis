"use strict";

// JARVIS 0.1 UI. Plain JavaScript, no dependencies.
// Security: all user/model content is inserted with textContent (never innerHTML).
(() => {
  const CSRF = document.querySelector('meta[name="csrf-token"]').content;
  const SESSION_KEY = "jarvis.session_id";
  const $ = (id) => document.getElementById(id);
  const els = {
    transcript: $("transcript"), form: $("composer"), input: $("message"), send: $("send"),
    orb: $("orb"), orbLabel: $("orb-label"), mode: $("mode-badge"), sessionId: $("session-id"),
    clear: $("clear-history"), activity: $("activity-list"), activityEmpty: $("activity-empty"),
    audit: $("audit-list"), auditSummary: $("audit-summary"), refreshAudit: $("refresh-audit"),
    drawer: $("drawer"), drawerToggle: $("drawer-toggle"), drawerClose: $("drawer-close"),
    tasks: $("task-list"), notes: $("note-list"),
    banner: $("banner"), bannerText: $("banner-text"), bannerReload: $("banner-reload"),
  };
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  let sessionId = null;
  try { sessionId = localStorage.getItem(SESSION_KEY); } catch (_) { /* storage unavailable */ }
  let busy = false;

  class ApiError extends Error {
    constructor(status, code, message, requestId) {
      super(message); this.status = status; this.code = code; this.requestId = requestId;
    }
  }

  function newKey() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  }

  async function api(method, path, body, idempotencyKey) {
    const headers = { "Accept": "application/json" };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    if (method !== "GET") headers["X-CSRF-Token"] = CSRF;
    if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;
    let res;
    try {
      res = await fetch(path, {
        method, headers, credentials: "same-origin", cache: "no-store",
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch (_) {
      throw new ApiError(0, "network_error", "JARVIS is not reachable. Is the server running?");
    }
    let data = null;
    try { data = await res.json(); } catch (_) { /* non-JSON */ }
    if (!res.ok) {
      const code = (data && data.error && data.error.code) || `http_${res.status}`;
      const message = (data && data.error && data.error.message) || res.statusText;
      if (res.status === 401 || code === "csrf_failed") {
        showBanner("Your local session ended (JARVIS was restarted). Reload the page to continue.");
      }
      throw new ApiError(res.status, code, message, data && data.request_id);
    }
    return data;
  }

  // ------------------------------------------------------------------ UI helpers
  function el(tag, opts = {}, ...children) {
    const node = document.createElement(tag);
    if (opts.className) node.className = opts.className;
    if (opts.text !== undefined) node.textContent = opts.text;
    if (opts.dir) node.dir = opts.dir;
    if (opts.attrs) for (const [k, v] of Object.entries(opts.attrs)) node.setAttribute(k, v);
    for (const child of children) if (child) node.appendChild(child);
    return node;
  }

  function setState(state, label) {
    els.orb.dataset.state = state;
    els.orbLabel.textContent = label || { idle: "Idle", thinking: "Thinking…", error: "Error" }[state];
  }

  function showBanner(text) {
    els.bannerText.textContent = text;
    els.banner.hidden = false;
  }

  function setSession(id) {
    sessionId = id;
    els.sessionId.textContent = id || "new";
    try {
      if (id) localStorage.setItem(SESSION_KEY, id); else localStorage.removeItem(SESSION_KEY);
    } catch (_) { /* ignore */ }
  }

  function scrollToEnd(node) {
    node.scrollIntoView({ block: "end", behavior: reducedMotion ? "auto" : "smooth" });
  }

  function sourceTag(source, provider) {
    if (source === "system") return el("span", { className: "tag tag-system", text: "system" });
    if (source === "user") return null;
    const kind = provider && provider.kind === "real" ? "real" : "fake";
    const label = kind === "fake" ? "fake provider" : `model: ${provider.model || provider.name}`;
    return el("span", { className: `tag tag-${kind}`, text: label });
  }

  function addMessage({ role, content, source, provider, requestId, actions, error }) {
    const li = el("li", { className: `msg msg-${role}` });
    li.appendChild(el("div", { className: "bubble", text: content, dir: "auto" }));
    const meta = el("div", { className: "meta" });
    if (role === "assistant") {
      const tag = error ? el("span", { className: "tag tag-error", text: "error" }) : sourceTag(source, provider);
      if (tag) meta.appendChild(tag);
    }
    if (requestId) meta.appendChild(el("code", { text: requestId, attrs: { title: "Request ID" } }));
    for (const action of actions || []) {
      meta.appendChild(el("span", { className: `tag tag-${action.status}`, text: `${action.tool}: ${action.status}` }));
    }
    if (meta.childNodes.length) li.appendChild(meta);
    for (const action of actions || []) {
      if (action.status === "pending_approval" && action.approval) li.appendChild(approvalCard(action.approval));
    }
    els.transcript.appendChild(li);
    scrollToEnd(li);
    return li;
  }

  function approvalCard(approval) {
    const box = el("div", { className: "approval", attrs: { role: "group", "aria-label": "Confirmation required" } });
    box.appendChild(el("p", { text: approval.summary, dir: "auto" }));
    const expires = new Date(approval.expires_at);
    box.appendChild(el("p", { className: "muted", text: `One-time confirmation · expires ${expires.toLocaleTimeString()}` }));
    const confirm = el("button", { className: "btn btn-danger", text: "Confirm", attrs: { type: "button" } });
    const cancel = el("button", { className: "btn", text: "Cancel", attrs: { type: "button" } });
    const row = el("div", { className: "actions" }, confirm, cancel);
    box.appendChild(row);
    const decide = async (decision) => {
      confirm.disabled = true; cancel.disabled = true;
      setState("thinking");
      try {
        const res = await api("POST", `/api/approvals/${encodeURIComponent(approval.id)}`,
          { session_id: sessionId, decision });
        row.replaceWith(el("p", { className: "muted", text: decision === "approve" ? "Confirmed." : "Cancelled." }));
        logActivity(res.request_id, [{ tool: res.action.tool, status: res.action.status === "rejected" ? "rejected" : res.action.status }]);
        if (res.action.tool === "clear_history" && res.action.status === "ok") {
          els.transcript.replaceChildren();
        }
        addMessage({ role: "assistant", content: res.reply, source: "system", requestId: res.request_id });
        setState("idle");
      } catch (err) {
        row.replaceWith(el("p", { className: "muted", text: `Not executed: ${err.message}` }));
        setState("error", "Error");
      }
      refreshSideData();
    };
    confirm.addEventListener("click", () => decide("approve"));
    cancel.addEventListener("click", () => decide("reject"));
    return box;
  }

  function logActivity(requestId, actions) {
    for (const action of actions) {
      const li = el("li");
      li.appendChild(el("span", { className: `tag tag-${action.status}`, text: action.status }));
      li.appendChild(document.createTextNode(` ${action.tool} `));
      li.appendChild(el("code", { text: requestId || "" }));
      if (action.error_code) li.appendChild(document.createTextNode(` (${action.error_code})`));
      els.activity.prepend(li);
    }
    els.activityEmpty.hidden = els.activity.childElementCount > 0;
  }

  // ------------------------------------------------------------------ data panels
  async function refreshTasksAndNotes() {
    try {
      const [tasks, notes] = await Promise.all([api("GET", "/api/tasks"), api("GET", "/api/notes")]);
      els.tasks.replaceChildren(...(tasks.tasks.length ? tasks.tasks.map((task) =>
        el("li", { className: task.status === "done" ? "done" : "", text: `#${task.id} ${task.title}`, dir: "auto" }))
        : [el("li", { className: "muted", text: "No tasks." })]));
      els.notes.replaceChildren(...(notes.notes.length ? notes.notes.map((note) =>
        el("li", { text: `#${note.id} ${note.text}`, dir: "auto" }))
        : [el("li", { className: "muted", text: "No notes." })]));
    } catch (_) { /* banner already shown for auth errors */ }
  }

  async function refreshAudit() {
    try {
      const data = await api("GET", "/api/audit?limit=50");
      const s = data.summary;
      els.auditSummary.textContent =
        `${s.events_total} events · provider calls: ${s.provider_calls} · external provider calls: ${s.external_provider_calls}`;
      els.audit.replaceChildren(...data.events.map((e) => el("li", {
        text: `${e.timestamp.slice(11, 19)} ${e.event_type} ${e.tool || e.provider || ""} → ${e.status}` +
          `${e.error_code ? ` (${e.error_code})` : ""}${e.external ? " EXTERNAL" : ""}`,
      })));
    } catch (_) { /* ignore */ }
  }

  function refreshSideData() {
    refreshAudit();
    if (!els.drawer.hidden) refreshTasksAndNotes();
  }

  // ------------------------------------------------------------------ chat
  async function sendMessage(text) {
    if (busy) return;
    busy = true; els.send.disabled = true;
    addMessage({ role: "user", content: text, source: "user" });
    setState("thinking");
    const body = { message: text };
    if (sessionId) body.session_id = sessionId;
    try {
      const res = await api("POST", "/api/chat", body, newKey());
      setSession(res.session_id);
      addMessage({
        role: "assistant", content: res.reply, source: res.reply_source === "system" ? "system" : "provider",
        provider: res.provider, requestId: res.request_id, actions: res.actions,
      });
      logActivity(res.request_id, res.actions);
      setState(res.partial ? "error" : "idle", res.partial ? "Partial result" : undefined);
    } catch (err) {
      if (err.code === "session_not_found") setSession(null);
      addMessage({ role: "assistant", content: `${err.message} (${err.code})`, requestId: err.requestId, error: true });
      setState("error");
    } finally {
      busy = false; els.send.disabled = false;
      refreshSideData();
    }
  }

  els.form.addEventListener("submit", (event) => {
    event.preventDefault();
    const text = els.input.value;
    if (!text.trim()) return;
    els.input.value = "";
    sendMessage(text);
    els.input.focus();
  });

  els.input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      els.form.requestSubmit();
    }
  });

  els.clear.addEventListener("click", async () => {
    if (!sessionId) return;
    const count = els.transcript.querySelectorAll(".msg").length;
    const ok = window.confirm(
      `Permanently delete the conversation history of session ${sessionId} (${count} messages shown)?\n` +
      "Tasks and notes are not affected.");
    if (!ok) return;
    try {
      const res = await api("DELETE", `/api/sessions/${encodeURIComponent(sessionId)}`);
      els.transcript.replaceChildren();
      setSession(null);
      logActivity(null, [{ tool: "clear_history", status: "ok" }]);
      addMessage({ role: "assistant", content: `History cleared (${res.deleted_messages} messages deleted).`, source: "system" });
    } catch (err) {
      addMessage({ role: "assistant", content: `${err.message} (${err.code})`, error: true });
    }
    refreshSideData();
  });

  function setDrawer(open) {
    els.drawer.hidden = !open;
    els.drawerToggle.setAttribute("aria-expanded", String(open));
    if (open) { refreshTasksAndNotes(); els.drawerClose.focus(); } else { els.drawerToggle.focus(); }
  }
  els.drawerToggle.addEventListener("click", () => setDrawer(els.drawer.hidden));
  els.drawerClose.addEventListener("click", () => setDrawer(false));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !els.drawer.hidden) setDrawer(false);
  });
  els.refreshAudit.addEventListener("click", refreshAudit);
  els.bannerReload.addEventListener("click", () => window.location.reload());

  // ------------------------------------------------------------------ startup
  async function init() {
    try {
      const health = await fetch("/health", { cache: "no-store" }).then((r) => r.json());
      const p = health.provider;
      els.mode.textContent = p.kind === "fake" ? "FAKE provider · offline" : `Model: ${p.model || p.name}`;
      els.mode.classList.toggle("real", p.kind !== "fake");
    } catch (_) {
      els.mode.textContent = "server unreachable";
      setState("error");
    }
    if (sessionId) {
      try {
        const data = await api("GET", `/api/sessions/${encodeURIComponent(sessionId)}/messages`);
        for (const m of data.messages) {
          addMessage({
            role: m.role, content: m.content, requestId: m.request_id,
            source: m.source === "system" ? "system" : (m.role === "user" ? "user" : "provider"),
            provider: { kind: m.source === "fake" ? "fake" : "real", name: m.source },
          });
        }
        setSession(sessionId);
      } catch (err) {
        if (err.code === "session_not_found" || err.status === 422) setSession(null);
      }
    }
    refreshAudit();
    els.input.focus();
  }
  init();
})();
