// 0.7.0: Integrations, Extensions (MCP servers + plugins) and Workflows dialogs.
// Everything is built with DOM nodes (no innerHTML): service names, tool descriptions and workflow outputs come
// from third parties and are shown as text only. Secrets are typed into password fields and never displayed.
import { api } from "./api.js";
import { t } from "./i18n.js";
import { el } from "./dashboard.js";

function btn(text, onClick, className = "btn") {
  const b = el("button", { className, text, attrs: { type: "button" } });
  b.addEventListener("click", async () => {
    b.disabled = true;
    try { await onClick(); } catch (err) { report(err); } finally { b.disabled = false; }
  });
  return b;
}

function report(err) {
  alert(`${err.message || err}${err.detail ? `: ${err.detail}` : ""}`);
}

function chip(text, kind = "") {
  return el("span", { className: `chip ${kind}`, text });
}

function section(title, ...children) {
  return el("section", { className: "panel-section" }, el("h3", { text: title }), ...children);
}

function input(placeholder, type = "text", value = "") {
  const node = el("input", { attrs: { type, placeholder, "aria-label": placeholder, autocomplete: "off" } });
  node.value = value;
  return node;
}

function pre(value) {
  return el("pre", { className: "code-block", text: typeof value === "string" ? value : JSON.stringify(value, null, 2), dir: "ltr" });
}

const STATUS_KIND = { ready: "ok", running: "ok", succeeded: "ok", approved: "ok", disabled: "", stopped: "",
  needs_setup: "warn", pending_review: "warn", waiting_approval: "warn", needs_attention: "warn", changed: "bad",
  blocked_private: "bad", failed: "bad", cancelled: "", queued: "" };

function status(s) { return chip(t(`st_${s}`) !== `st_${s}` ? t(`st_${s}`) : s, STATUS_KIND[s] || ""); }

// ====================================================================== Integrations
export async function renderIntegrations(body) {
  body.replaceChildren(el("p", { text: t("loading") }));
  let data;
  try { data = await api("GET", "/api/integrations"); } catch (err) { body.replaceChildren(el("p", { text: err.message })); return; }
  const rerender = () => renderIntegrations(body);
  const intro = el("p", { className: "hint", text: t("int_intro") });
  const store = data.credential_store || {};
  const storeLine = el("p", { className: "hint", text: `${t("int_store")}: ${store.backend || "?"}${store.persistent === false ? ` (${t("int_store_memory")})` : ""}` });
  const priv = data.private ? el("p", { className: "banner-inline warn", text: t("int_private") }) : null;
  const list = el("div", { className: "card-list" });
  for (const s of data.integrations) list.append(integrationCard(s, rerender));
  body.replaceChildren(intro, storeLine, ...(priv ? [priv] : []), list, webhooksSection(data.webhooks || [], rerender));
}

function integrationCard(s, rerender) {
  const card = el("article", { className: "card" });
  const enabled = el("input", { attrs: { type: "checkbox", "aria-label": `${t("int_enabled")}: ${s.title}` } });
  enabled.checked = s.status !== "disabled";
  enabled.addEventListener("change", async () => {
    try { await api("PUT", `/api/integrations/${s.id}`, { enabled: enabled.checked }); } catch (err) { report(err); }
    rerender();
  });
  const head = el("div", { className: "card-head" }, el("label", { className: "check" }, enabled, el("strong", { text: s.title })),
    status(s.status), chip(s.verification.startsWith("mocked") ? t("int_mocked") : s.verification, "warn"));
  card.append(head);
  if (s.todo) card.append(el("p", { className: "hint", text: `${t("int_todo")}: ${s.todo}` }));
  if (s.setup) card.append(el("p", { className: "hint", text: s.setup }));
  const details = el("details", {}, el("summary", { text: t("int_configure") }));
  const config = el("textarea", { className: "code-input", attrs: { rows: "4", "aria-label": t("int_config"), spellcheck: "false" } });
  config.value = JSON.stringify(s.config || {}, null, 2);
  details.append(el("label", { text: t("int_config") }), config,
    btn(t("save"), async () => {
      let parsed;
      try { parsed = JSON.parse(config.value || "{}"); } catch (_) { throw new Error(t("int_bad_json")); }
      await api("PUT", `/api/integrations/${s.id}`, { config: parsed });
      rerender();
    }));
  const kinds = [...(s.secret_kinds || []), ...(s.optional_secrets || []), ...(s.auth === "oauth2" ? ["client_secret"] : [])];
  const kind = input(t("int_secret_kind"), "text", kinds[0] || "");
  const value = input(t("int_secret_value"), "password");
  details.append(el("p", { className: "hint", text: `${t("int_secrets_saved")}: ${(s.secrets_saved || []).join(", ") || "-"}` }),
    el("div", { className: "row" }, kind, value, btn(t("int_save_secret"), async () => {
      await api("POST", `/api/integrations/${s.id}/secret`, { kind: kind.value.trim(), value: value.value });
      value.value = "";
      rerender();
    })));
  card.append(details);
  const actions = el("div", { className: "actions" });
  if (s.auth === "oauth2") {
    actions.append(btn(s.connected ? t("int_reconnect") : t("int_connect"), async () => {
      const r = await api("POST", `/api/integrations/${s.id}/connect`);
      window.open(r.authorize_url, "_blank", "noopener");
    }, "btn btn-primary"));
  }
  actions.append(btn(t("int_test"), async () => {
    const r = await api("POST", `/api/integrations/${s.id}/health`);
    alert(r.ok ? `${t("int_ok")} ${r.account || r.detail || ""}` : `${t("int_failed")}: ${r.code} ${r.detail || ""}`);
  }), btn(t("int_disconnect"), async () => {
    await api("DELETE", `/api/integrations/${s.id}/secrets`);
    rerender();
  }, "btn btn-quiet"));
  card.append(actions);
  return card;
}

function webhooksSection(hooks, rerender) {
  const name = input(t("hook_name"));
  const created = el("div");
  const list = el("ul", { className: "plain-list" });
  for (const h of hooks) {
    list.append(el("li", {}, el("span", { text: `${h.name} (${h.id})` }), btn(t("delete"), async () => {
      await api("DELETE", `/api/webhooks/${h.id}`);
      rerender();
    }, "btn btn-quiet")));
  }
  return section(t("hooks_title"), el("p", { className: "hint", text: t("hooks_intro") }),
    el("div", { className: "row" }, name, btn(t("hook_create"), async () => {
      const r = await api("POST", "/api/webhooks", { name: name.value.trim() || "webhook" });
      created.replaceChildren(el("p", { className: "hint", text: t("hook_once") }), pre(r.url));
    })), created, list);
}

// ====================================================================== Extensions (MCP servers + plugins)
export async function renderExtensions(body) {
  body.replaceChildren(el("p", { text: t("loading") }));
  let data;
  try { data = await api("GET", "/api/external"); } catch (err) { body.replaceChildren(el("p", { text: err.message })); return; }
  const rerender = () => renderExtensions(body);
  const warn = el("p", { className: "banner-inline warn", text: t("ext_warning") });
  const sandbox = el("p", { className: "hint", text: data.network_sandbox ? t("ext_sandbox_yes") : t("ext_sandbox_no") });
  const servers = el("div", { className: "card-list" });
  for (const s of data.servers.filter((x) => !x.plugin)) servers.append(serverCard(s, rerender));
  const plugins = el("div", { className: "card-list" });
  for (const p of data.plugins) plugins.append(pluginCard(p, data.servers.find((s) => s.plugin === p.id), rerender));
  body.replaceChildren(warn, sandbox, section(t("ext_servers"), addServerForm(rerender), servers),
    section(t("ext_plugins"), pluginInstallForm(rerender), plugins));
}

function addServerForm(rerender) {
  const id = input("id (e.g. files-demo)");
  const name = input(t("ext_name"));
  const transport = el("select", { attrs: { "aria-label": "transport" } });
  for (const v of ["stdio", "http"]) transport.append(Object.assign(el("option", { text: v }), { value: v }));
  const command = input(t("ext_command"));
  const args = el("textarea", { className: "code-input", attrs: { rows: "2", placeholder: t("ext_args"), "aria-label": t("ext_args") } });
  const url = input("https://…/mcp");
  const network = el("select", { attrs: { "aria-label": t("ext_network") } });
  for (const v of ["none", "allowed"]) network.append(Object.assign(el("option", { text: t(`ext_net_${v}`) }), { value: v }));
  const form = el("details", {}, el("summary", { text: t("ext_add") }), id, name, transport, command, args, url, network,
    btn(t("ext_add"), async () => {
      await api("POST", "/api/external/servers", { id: id.value.trim(), name: name.value.trim() || id.value.trim(),
        transport: transport.value, command: command.value.trim(), url: url.value.trim(), network: network.value,
        args: args.value.split("\n").map((x) => x.trim()).filter(Boolean) });
      rerender();
    }, "btn btn-primary"));
  return form;
}

function serverCard(s, rerender) {
  const card = el("article", { className: "card" });
  const enabled = el("input", { attrs: { type: "checkbox", "aria-label": `${t("int_enabled")}: ${s.name}` } });
  enabled.checked = s.enabled;
  enabled.addEventListener("change", async () => {
    try { await api("PUT", `/api/external/servers/${s.id}`, { enabled: enabled.checked }); } catch (err) { report(err); }
    rerender();
  });
  card.append(el("div", { className: "card-head" }, el("label", { className: "check" }, enabled, el("strong", { text: s.name })),
    status(s.state), chip(s.isolation)));
  if (s.command) card.append(el("p", { className: "hint", dir: "ltr", text: [s.command, ...(s.args || [])].join(" ") }));
  if (s.url) card.append(el("p", { className: "hint", dir: "ltr", text: s.url }));
  if (s.last_error) card.append(el("p", { className: "hint bad", text: s.last_error }));
  card.append(toolsList(s, rerender));
  card.append(el("div", { className: "actions" },
    btn(t("ext_discover"), async () => { await api("POST", `/api/external/servers/${s.id}/discover`); rerender(); }),
    btn(t("ext_stop"), async () => { await api("POST", `/api/external/servers/${s.id}/stop`); rerender(); }),
    ...(s.plugin ? [] : [btn(t("delete"), async () => { await api("DELETE", `/api/external/servers/${s.id}`); rerender(); }, "btn btn-quiet")])));
  return card;
}

function toolsList(s, rerender) {
  const list = el("ul", { className: "plain-list" });
  for (const tool of s.tools) {
    const confirmEach = el("input", { attrs: { type: "checkbox", "aria-label": t("ext_confirm_each") } });
    confirmEach.checked = tool.confirm_each_call !== false;
    const row = el("li", {}, el("strong", { text: tool.name }), status(tool.state),
      el("span", { className: "hint", text: ` ${tool.description.slice(0, 300)}` }));
    if (tool.state === "approved") {
      row.append(btn(t("ext_revoke"), async () => { await api("DELETE", `/api/external/servers/${s.id}/tools/${encodeURIComponent(tool.name)}`); rerender(); }, "btn btn-quiet"));
    } else {
      row.append(el("label", { className: "check" }, confirmEach, t("ext_confirm_each")),
        btn(t("ext_approve"), async () => {
          await api("PUT", `/api/external/servers/${s.id}/tools/${encodeURIComponent(tool.name)}`, { confirm_each_call: confirmEach.checked });
          rerender();
        }));
    }
    list.append(row);
  }
  if (!s.tools.length) list.append(el("li", { className: "hint", text: t("ext_no_tools") }));
  return list;
}

function pluginInstallForm(rerender) {
  const path = input(t("plg_path"));
  const found = el("ul", { className: "plain-list" });
  return el("div", {}, el("p", { className: "hint", text: t("plg_intro") }), el("div", { className: "row" }, path,
    btn(t("plg_discover"), async () => {
      const r = await api("POST", "/api/plugins/discover", { path: path.value.trim() });
      found.replaceChildren(...r.candidates.map((c) => el("li", {},
        el("span", { text: c.valid ? `${c.name} ${c.version} (${c.id})` : `${c.source}: ${c.problem}` }),
        ...(c.valid && !c.installed ? [btn(t("plg_install"), async () => {
          await api("POST", "/api/plugins/install", { path: c.source });
          rerender();
        })] : []))));
    })), found);
}

function pluginCard(p, server, rerender) {
  const card = el("article", { className: "card" });
  card.append(el("div", { className: "card-head" }, el("strong", { text: `${p.name} ${p.version}` }),
    chip(p.active ? t("plg_active") : t("plg_inactive"), p.active ? "ok" : ""), ...(p.intact ? [] : [chip(t("plg_modified"), "bad")])));
  if (p.description) card.append(el("p", { className: "hint", text: p.description }));
  if (server) card.append(toolsList(server, rerender));
  card.append(el("div", { className: "actions" },
    p.active ? btn(t("plg_deactivate"), async () => { await api("POST", `/api/plugins/${p.id}/deactivate`); rerender(); })
      : btn(t("plg_activate"), async () => { await api("POST", `/api/plugins/${p.id}/activate`); rerender(); }),
    ...(p.active ? [btn(t("ext_discover"), async () => { await api("POST", `/api/external/servers/${p.server}/discover`); rerender(); })] : []),
    btn(t("plg_remove"), async () => { await api("DELETE", `/api/plugins/${p.id}`); rerender(); }, "btn btn-quiet")));
  return card;
}

// ====================================================================== Workflows
const EXAMPLE = {
  name: "Morning summary",
  trigger: { type: "daily", time: "08:00" },
  tasks: [
    { id: "mail", kind: "integration", service: "gmail", action: "search", params: { query: "is:unread newer_than:1d" } },
    { id: "summary", kind: "agent", after: ["mail"], prompt: "Summarise these e-mails: {{tasks.mail.output}}" },
  ],
  budget: { max_seconds: 900, max_tokens: 20000, max_cost_usd: 0 },
};

export async function renderWorkflows(body) {
  body.replaceChildren(el("p", { text: t("loading") }));
  let data; let runs;
  try {
    data = await api("GET", "/api/workflows");
    runs = await api("GET", "/api/workflow-runs?limit=20");
  } catch (err) { body.replaceChildren(el("p", { text: err.message })); return; }
  const rerender = () => renderWorkflows(body);
  const list = el("div", { className: "card-list" });
  for (const w of data.workflows) list.append(workflowCard(w, rerender));
  if (!data.workflows.length) list.append(el("p", { className: "hint", text: t("wf_none") }));
  const editor = el("textarea", { className: "code-input", attrs: { rows: "10", spellcheck: "false", "aria-label": t("wf_definition") } });
  editor.value = JSON.stringify(EXAMPLE, null, 2);
  const create = el("details", {}, el("summary", { text: t("wf_new") }), el("p", { className: "hint", text: t("wf_new_hint") }), editor,
    btn(t("save"), async () => {
      let definition;
      try { definition = JSON.parse(editor.value); } catch (_) { throw new Error(t("int_bad_json")); }
      await api("POST", "/api/workflows", { definition, enabled: true });
      rerender();
    }, "btn btn-primary"));
  const runList = el("div", { className: "card-list" });
  for (const r of runs.runs) runList.append(runCard(r, rerender));
  body.replaceChildren(el("p", { className: "hint", text: t("wf_intro") }), create, section(t("wf_saved"), list),
    section(t("wf_runs"), runList));
}

function workflowCard(w, rerender) {
  const enabled = el("input", { attrs: { type: "checkbox", "aria-label": `${t("int_enabled")}: ${w.name}` } });
  enabled.checked = w.enabled;
  enabled.addEventListener("change", async () => {
    try { await api("PUT", `/api/workflows/${w.id}/enabled`, { enabled: enabled.checked }); } catch (err) { report(err); }
    rerender();
  });
  const trig = w.trigger || {};
  return el("article", { className: "card" },
    el("div", { className: "card-head" }, el("label", { className: "check" }, enabled, el("strong", { text: w.name })),
      chip(`${t("wf_trigger")}: ${trig.type}${trig.time ? ` ${trig.time}` : ""}`),
      ...(w.next_run_at ? [chip(`${t("wf_next")}: ${new Date(w.next_run_at).toLocaleString()}`)] : [])),
    el("p", { className: "hint", text: `${w.definition.tasks.length} ${t("wf_tasks")}` }),
    el("div", { className: "actions" },
      btn(t("wf_run"), async () => { await api("POST", `/api/workflows/${w.id}/run`); rerender(); }, "btn btn-primary"),
      btn(t("delete"), async () => { await api("DELETE", `/api/workflows/${w.id}`); rerender(); }, "btn btn-quiet")));
}

function runCard(r, rerender) {
  const card = el("article", { className: "card" });
  const head = el("div", { className: "card-head" }, el("strong", { text: r.name }), status(r.status),
    chip(`${r.progress.done}/${r.progress.total}`), chip(r.trigger));
  card.append(head);
  if (r.error) card.append(el("p", { className: "hint bad", text: r.error }));
  const details = el("details", {}, el("summary", { text: t("wf_details") }));
  details.addEventListener("toggle", async () => {
    if (!details.open || details.dataset.loaded) return;
    details.dataset.loaded = "1";
    try {
      const full = await api("GET", `/api/workflow-runs/${r.id}`);
      details.append(...full.tasks.map((task) => taskRow(r.id, task, rerender)),
        pre(full.log.map((l) => `${l.at} ${l.task_id || "-"} ${l.message}`).join("\n")));
    } catch (err) { details.append(el("p", { text: err.message })); }
  });
  card.append(details);
  if (["queued", "running", "waiting_approval", "needs_attention"].includes(r.status)) {
    card.append(btn(t("wf_cancel"), async () => { await api("POST", `/api/workflow-runs/${r.id}/cancel`); rerender(); }, "btn btn-stop"));
  }
  return card;
}

function taskRow(runId, task, rerender) {
  const row = el("div", { className: "task-row" }, el("strong", { text: task.name }), status(task.status));
  if (task.error) row.append(el("span", { className: "hint bad", text: ` ${task.error}` }));
  if (task.status === "waiting_approval" && task.approval) {
    const a = task.approval;
    row.append(el("p", { text: a.summary || "" }));
    if (a.untrusted_input) row.append(el("p", { className: "hint warn", text: t("wf_untrusted") }));
    if (a.arguments || a.preview || a.prompt) row.append(pre(a.preview || a.arguments || a.prompt));
    row.append(el("div", { className: "actions" },
      btn(t("approve"), async () => { await api("POST", `/api/workflow-runs/${runId}/tasks/${task.id}/decision`, { approve: true }); rerender(); }, "btn btn-danger"),
      btn(t("reject"), async () => { await api("POST", `/api/workflow-runs/${runId}/tasks/${task.id}/decision`, { approve: false }); rerender(); })));
  }
  if (task.status === "needs_attention") {
    row.append(el("p", { className: "hint warn", text: t("wf_attention") }), el("div", { className: "actions" },
      ...["retry", "skip", "cancel"].map((action) => btn(t(`wf_${action}`), async () => {
        await api("POST", `/api/workflow-runs/${runId}/tasks/${task.id}/resolve`, { action });
        rerender();
      }))));
  }
  return row;
}
